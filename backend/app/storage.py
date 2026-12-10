"""Content-addressed original files, stored atomically beneath DATA_DIR.

The configured data directory is trusted. Paths stored in rows are not: reads
accept only our source_files/<sha256>.<extension> layout, and directory-relative
opens refuse symlinks. Original filenames are display metadata, never paths.
"""
import hashlib
import fcntl
import os
from pathlib import Path
import re
import stat
from uuid import uuid4


_STORED_NAME = re.compile(r"[a-f0-9]{64}\.[a-z0-9]{1,10}\Z")


def _root(data_dir: Path | str | None) -> Path:
    if data_dir is None:
        from .config import get_settings
        data_dir = get_settings().data_dir
    return Path(data_dir).expanduser().resolve()


def _source_fd(data_dir: Path | str | None, *, create: bool = False) -> int:
    root = _root(data_dir)
    if create:
        root.mkdir(parents=True, exist_ok=True)
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if create:
            try:
                os.mkdir("source_files", mode=0o700, dir_fd=root_fd)
            except FileExistsError:
                pass
        return os.open("source_files", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
    finally:
        os.close(root_fd)


def _stored_name(file_path: str) -> str:
    if not isinstance(file_path, str) or not file_path.startswith("source_files/"):
        raise ValueError("原文件路径必须位于 source_files 目录。")
    name = file_path[len("source_files/"):]
    if not _STORED_NAME.fullmatch(name):
        raise ValueError("原文件路径无效，禁止目录越界。")
    return name


def _display_name(value: str) -> str:
    value = str(value).replace("\\", "/").rsplit("/", 1)[-1]
    value = "".join(char for char in value if ord(char) >= 32 and ord(char) != 127)
    return value.strip(" .")[:200] or "source.bin"


def _reuse_existing(directory_fd: int, name: str, digest: str, size: int) -> bool:
    """Refresh a verified original so orphan cleanup does not see it as stale."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(fd, "rb") as existing:
            metadata = os.fstat(existing.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != size:
                return False
            if hashlib.file_digest(existing, "sha256").hexdigest() != digest:
                return False
            current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            if (current.st_ino, current.st_dev) != (metadata.st_ino, metadata.st_dev):
                return False
            os.utime(name, None, dir_fd=directory_fd, follow_symlinks=False)
        return True
    except OSError:
        # Missing/corrupt/symlink destinations are replaced atomically below.
        return False


def save_source_file(content: bytes, file_name: str, *, file_mime: str = "application/octet-stream",
                     data_dir: Path | str | None = None) -> dict:
    """Persist exact bytes; return relative path and display metadata.

    Concurrent identical writes converge on the same complete file. os.replace
    replaces a destination symlink itself, never its target. Temporary files are
    created exclusively and removed if writing fails.
    """
    if not isinstance(content, bytes) or not content:
        raise ValueError("原文件必须为非空 bytes。")
    display_name = _display_name(file_name)
    suffix = Path(display_name).suffix.lower().lstrip(".")
    if file_mime == "application/pdf":
        suffix = "pdf"
    elif not re.fullmatch(r"[a-z0-9]{1,10}", suffix):
        suffix = "bin"
    digest = hashlib.sha256(content).hexdigest()
    name = f"{digest}.{suffix}"
    result = {"file_path": f"source_files/{name}", "file_name": display_name,
              "file_mime": file_mime, "file_size": len(content), "file_sha256": digest}
    temporary = f".upload-{uuid4().hex}.tmp"
    directory_fd = _source_fd(data_dir, create=True)
    try:
        # Writers and orphan cleanup share a directory lock. A saved/reused file
        # receives a fresh mtime before its database row is committed.
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        if _reuse_existing(directory_fd, name, digest, len(content)):
            return result
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory_fd)
        with os.fdopen(fd, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        os.close(directory_fd)
    return result


def resolve_source_path(file_path: str, *, data_dir: Path | str | None = None) -> Path:
    """Validate a stored path and return it for internal file-serving helpers.

    Use read_source_file when consuming bytes: its no-follow open additionally
    prevents a symlink swap between path validation and the actual read.
    """
    name = _stored_name(file_path)
    directory_fd = _source_fd(data_dir)
    try:
        metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("原文件必须为普通文件，禁止符号链接。")
    finally:
        os.close(directory_fd)
    return _root(data_dir) / "source_files" / name


def read_source_file(file_path: str, *, data_dir: Path | str | None = None,
                     expected_sha256: str | None = None) -> bytes:
    name = _stored_name(file_path)
    directory_fd = _source_fd(data_dir)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError("原文件必须为普通文件。")
            content = source.read()
    finally:
        os.close(directory_fd)
    digest = hashlib.sha256(content).hexdigest()
    if digest != name.split(".", 1)[0] or (expected_sha256 is not None and digest != expected_sha256):
        raise ValueError("原文件校验失败，内容与记录不一致。")
    return content
