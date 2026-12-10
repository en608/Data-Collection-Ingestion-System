#!/usr/bin/env python3
"""Package reviewed source, offline HTML guides, and checksums; never user data.

Run with the development Python environment (markdown-it-py required).
The Windows user does not need Python to use the resulting package.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import unicodedata
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
import zipfile

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = (
    '.env.example', '.gitignore', '.dockerignore', 'compose.yaml', 'compose.offline.yaml', 'README.md',
    'START-HERE.md', 'START-WINDOWS.cmd', 'STOP-WINDOWS.cmd', 'STATUS-WINDOWS.cmd',
)
SOURCE_DIRS = ('backend', 'frontend', 'scripts', 'docs')
EXCLUDED_PARTS = {
    '.git', '.venv', 'venv', 'node_modules', '__pycache__', '.pytest_cache',
    '.ruff_cache', 'dist', 'data', 'logs', 'releases', 'output', 'tmp',
    'htmlcov', '.mypy_cache', '.idea', '.vscode',
}
EXCLUDED_SUFFIXES = {'.pyc', '.pyo', '.db', '.sqlite', '.sqlite3', '.log', '.pem', '.key', '.tsbuildinfo'}
REQUIRED = (
    'backend/requirements.lock', 'frontend/package-lock.json',
    'scripts/windows/manage.ps1', 'docs/windows-deployment.md',
    'docs/ragflow-deployment.md', 'docs/release-verification.md',
)
WINDOWS_DEVICES = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}


def windows_name(name: str) -> bool:
    return bool(name) and not (
        name.endswith(('.', ' '))
        or any(ord(char) < 32 or ord(char) == 127 or char in '<>:"/\\|?*' for char in name)
        or name.split('.')[0].upper() in WINDOWS_DEVICES
    )


def permitted(path: PurePosixPath) -> bool:
    if not all(windows_name(part) for part in path.parts):
        return False
    if any(part in EXCLUDED_PARTS or part.endswith('.egg-info') for part in path.parts):
        return False
    if path.name in {'.DS_Store', '.coverage'} or path.suffix.lower() in EXCLUDED_SUFFIXES:
        return False
    if path.name.startswith('.env') and str(path) != '.env.example':
        return False
    return not path.is_absolute() and '..' not in path.parts


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render_guide(source: str, name: str) -> bytes:
    md = MarkdownIt('commonmark', {'html': False}).enable('table')
    tokens = md.parse(source)
    heading_ids = set()
    for index, token in enumerate(tokens):
        if token.type != 'heading_open':
            continue
        heading = tokens[index + 1].content.lower()
        slug = ''.join(char for char in heading if char in '-_' or not unicodedata.category(char).startswith(('P', 'S')))
        slug = re.sub(r'\s+', '-', slug.strip()) or 'section'
        candidate, suffix = slug, 0
        while candidate in heading_ids:
            suffix += 1
            candidate = f'{slug}-{suffix}'
        heading_ids.add(candidate)
        token.attrSet('id', candidate)
    for token in tokens:
        for child in token.children or []:
            if child.type == 'link_open':
                href = child.attrGet('href') or ''
                parsed = urlsplit(href)
                if not parsed.scheme and not parsed.netloc and parsed.path.endswith('.md'):
                    child.attrSet('href', href.replace(parsed.path, parsed.path[:-3] + '.html', 1))
    body = md.renderer.render(tokens, md.options, {})
    title_match = re.search(r'^#\s+(.+)$', source, re.MULTILINE)
    title = html.escape(title_match.group(1) if title_match else name)
    home = '../START-HERE.html' if name.startswith('docs/') else 'START-HERE.html'
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
:root{{color-scheme:light;font-family:"Segoe UI","Microsoft YaHei",Arial,sans-serif;color:#18302e;background:#f1f5f3}}
body{{margin:0;line-height:1.8}}main{{max-width:1020px;margin:32px auto;background:white;padding:36px 48px;border-radius:16px;box-shadow:0 4px 32px #17302e0a}}
nav{{font-size:14px;border-bottom:1px solid #dce7e2;padding-bottom:16px}}a{{color:#086c59;text-underline-offset:3px}}h1{{font-size:30px;line-height:1.4}}h2{{margin-top:38px;font-size:23px;border-bottom:1px solid #dce7e2;padding-bottom:8px}}h3{{margin-top:28px;font-size:19px}}p,li{{overflow-wrap:anywhere}}code{{font-family:Consolas,monospace;font-size:.91em;background:#edf3f0;border-radius:4px;padding:2px 5px}}pre{{padding:18px;background:#152d29;color:#e4f0e9;border-radius:8px;overflow:auto;line-height:1.65}}pre code{{background:none;padding:0;color:inherit;white-space:pre}}table{{display:block;overflow-x:auto;border-collapse:collapse;max-width:100%;font-size:14px}}th,td{{border:1px solid #dce7e2;padding:10px 14px;vertical-align:top;min-width:100px}}th{{background:#edf3f0;text-align:left}}blockquote{{border-left:4px solid #31967c;margin-left:0;padding:6px 20px;background:#edf7f2}}img{{max-width:100%}}footer{{margin-top:48px;border-top:1px solid #dce7e2;padding-top:16px;color:#5a706b;font-size:13px}}
@media(max-width:700px){{main{{padding:24px 18px;margin:0;border-radius:0}}h1{{font-size:25px}}}}
@media print{{body,main{{background:white;box-shadow:none;margin:0;padding:0}}nav{{display:none}}pre{{color:black;background:#f4f4f4;white-space:pre-wrap}}pre code{{white-space:pre-wrap}}h2,h3{{break-after:avoid}}}}
</style></head><body><main><nav><a href="{home}">知域 Windows 部署包 · 阅读入口</a></nav>{body}<footer>本文随源码包交付，可离线阅读；下载镜像、安装依赖及真实联网功能需要网络。</footer></main></body></html>'''.encode('utf-8')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name', default='Fieldnotes-Windows-20261106')
    parser.add_argument('--output', type=Path, default=ROOT / 'releases')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,90}', args.name) or not windows_name(args.name):
        parser.error('name must be a simple ASCII filename')
    files: dict[str, bytes] = {}
    candidates = [ROOT / name for name in ROOT_FILES]
    for directory in SOURCE_DIRS:
        candidates.extend(path for path in (ROOT / directory).rglob('*') if path.is_file())
    for path in candidates:
        relative = path.relative_to(ROOT).as_posix()
        if not permitted(PurePosixPath(relative)):
            continue
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents if parent != ROOT and ROOT in parent.parents):
            raise SystemExit(f'Refusing symlink: {relative}')
        files[relative] = path.read_bytes()
    for required in (*ROOT_FILES, *REQUIRED):
        if required not in files:
            raise SystemExit(f'Missing required file: {required}')
    for name, data in list(files.items()):
        if name.endswith('.md'):
            files[name[:-3] + '.html'] = render_guide(data.decode('utf-8'), name)
    manifest = {
        'package': args.name,
        'format': 1,
        'note': 'Source and generated guides only; no user data, credentials, or container images. Manifest excludes itself.',
        'files': {name: {'sha256': digest(data), 'bytes': len(data)} for name, data in sorted(files.items())},
    }
    files['MANIFEST.sha256.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    folded_paths: dict[str, str] = {}
    for name in files:
        if name.casefold() in folded_paths:
            raise SystemExit(f'Windows path collision: {folded_paths[name.casefold()]} / {name}')
        folded_paths[name.casefold()] = name
    args.output.mkdir(parents=True, exist_ok=True)
    archive_path = args.output / f'{args.name}.zip'
    with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(f'{args.name}/{name}', (2026, 11, 6, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if name.endswith('.sh') else 0o100644) << 16
            archive.writestr(info, data)
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.testzip() is None, 'ZIP CRC validation failed'
        assert len(archive.namelist()) == len(files), 'Duplicate or missing entries'
        for name, metadata in manifest['files'].items():
            actual = archive.read(f'{args.name}/{name}')
            assert digest(actual) == metadata['sha256'] and len(actual) == metadata['bytes'], name
            assert permitted(PurePosixPath(name)), name
    checksum = digest(archive_path.read_bytes())
    archive_path.with_suffix('.zip.sha256').write_text(f'{checksum}  {archive_path.name}\n', encoding='ascii')
    # Standalone guides retain the same relative paths as the package.
    guide_root = args.output / 'guides'
    for name, data in files.items():
        if name.endswith(('.html', '.md')) or name.startswith('docs/screenshots/'):
            target = guide_root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    print(json.dumps({'zip': str(archive_path), 'files': len(files), 'bytes': archive_path.stat().st_size, 'sha256': checksum, 'guides': str(guide_root)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
