#!/usr/bin/env python3
"""Build the Windows offline application ZIP from a reviewed Docker image tar.

Export beforehand on a host supporting Docker save --platform linux/amd64.
Only the three release tags below are accepted. No containers, volumes, .env,
credentials, or user documents are exported by this script.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REFS = tuple(f'fieldnotes-offline/{part}:20261106' for part in ('backend', 'web', 'db'))
SHA = re.compile(r'^[0-9a-f]{64}$')
spec = importlib.util.spec_from_file_location('source_release', ROOT / 'scripts/package-release.py')
source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(source)


def file_hash(path: Path) -> str:
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def image_manifest(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError('A regular, existing Docker image archive is required')
    with tarfile.open(path, 'r:') as archive:
        members = archive.getmembers()
        names = [item.name for item in members]
        if len(names) != len(set(names)):
            raise ValueError('Duplicate archive members')
        for item in members:
            p = PurePosixPath(item.name)
            if p.is_absolute() or '..' in p.parts or '\\' in item.name or not (item.isfile() or item.isdir()):
                raise ValueError('Unsafe Docker archive entry')

        def read_json(name: str) -> tuple[bytes, object]:
            member = archive.getmember(name)
            if not member.isfile() or member.size > 2 * 1024 * 1024:
                raise ValueError(f'Invalid JSON member: {name}')
            data = archive.extractfile(member).read()
            return data, json.loads(data)

        _, docker_manifest = read_json('manifest.json')
        _, index = read_json('index.json')
        tags = [tag for entry in docker_manifest for tag in entry.get('RepoTags', [])]
        if sorted(tags) != sorted(REFS):
            raise ValueError('Archive must contain exactly the three release image tags')
        # Verify every OCI blob against its content address, including all layers.
        for member in members:
            if not member.isfile() or not member.name.startswith('blobs/sha256/'):
                continue
            expected = member.name.rsplit('/', 1)[1]
            if not SHA.fullmatch(expected):
                raise ValueError('Invalid OCI blob path')
            with archive.extractfile(member) as handle:
                if hashlib.file_digest(handle, 'sha256').hexdigest() != expected:
                    raise ValueError(f'Damaged image blob: {expected}')
        images = []
        for ref in REFS:
            entry = next(entry for entry in docker_manifest if ref in entry['RepoTags'])
            raw_config, config = read_json(entry['Config'])
            config_digest = hashlib.sha256(raw_config).hexdigest()
            if config.get('os') != 'linux' or config.get('architecture') != 'amd64':
                raise ValueError(f'Wrong image platform: {ref}')
            descriptors = [item for item in index['manifests']
                           if item.get('annotations', {}).get('io.containerd.image.name') == f'docker.io/{ref}']
            if len(descriptors) != 1:
                raise ValueError(f'Missing or ambiguous platform manifest: {ref}')
            descriptor = descriptors[0]
            if descriptor.get('platform') != {'architecture': 'amd64', 'os': 'linux'}:
                raise ValueError(f'Unexpected platform descriptor: {ref}')
            platform_digest = descriptor['digest']
            if not platform_digest.startswith('sha256:') or not SHA.fullmatch(platform_digest[7:]):
                raise ValueError('Invalid manifest digest')
            _, platform_manifest = read_json('blobs/sha256/' + platform_digest[7:])
            if archive.getmember('blobs/sha256/' + platform_digest[7:]).size != descriptor['size']:
                raise ValueError('Platform manifest size mismatch')
            if platform_manifest['config']['digest'] != f'sha256:{config_digest}':
                raise ValueError('Config and platform manifest disagree')
            if entry['Config'] != f'blobs/sha256/{config_digest}':
                raise ValueError('Docker config digest mismatch')
            expected_layers = []
            for blob in [platform_manifest['config'], *platform_manifest['layers']]:
                if not isinstance(blob.get('digest'), str) or not blob['digest'].startswith('sha256:') or not SHA.fullmatch(blob['digest'][7:]):
                    raise ValueError('Invalid referenced blob digest')
                blob_path = 'blobs/sha256/' + blob['digest'][7:]
                member = archive.getmember(blob_path)
                if not member.isfile() or member.size != blob['size']:
                    raise ValueError(f'Missing or incomplete referenced blob: {blob_path}')
                if blob is not platform_manifest['config']:
                    expected_layers.append(blob_path)
            if entry['Layers'] != expected_layers or len(config['rootfs']['diff_ids']) != len(expected_layers):
                raise ValueError('Docker and OCI layer lists disagree')
            images.append({'ref': ref, 'id': f'sha256:{config_digest}', 'manifest_id': platform_digest})
    return {
        'format': 1, 'release': '20261106', 'platform': 'linux/amd64',
        'archive': 'images.tar', 'archive_bytes': path.stat().st_size,
        'archive_sha256': file_hash(path), 'images': images,
    }


def collect_source() -> dict[str, bytes]:
    files = {}
    candidates = [ROOT / name for name in (*source.ROOT_FILES, 'compose.offline.yaml')]
    for folder in source.SOURCE_DIRS:
        candidates.extend(path for path in (ROOT / folder).rglob('*') if path.is_file())
    for path in candidates:
        name = path.relative_to(ROOT).as_posix()
        if not source.permitted(PurePosixPath(name)):
            continue
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents if parent != ROOT and ROOT in parent.parents):
            raise ValueError(f'Refusing source symlink: {name}')
        files[name] = path.read_bytes()
    for name in (*source.ROOT_FILES, *source.REQUIRED, 'compose.offline.yaml', 'docs/offline-windows.md', 'docs/offline-verification.md'):
        if name not in files:
            raise ValueError(f'Missing source file: {name}')
    # Preserve the source-only quickstart under a different name. The offline
    # package always opens its own short, accurate entry page.
    files['SOURCE-START-HERE.md'] = files['START-HERE.md']
    files['START-HERE.md'] = '''# 知域 · Windows 离线启动包

本包已经包含前端、后端、Crawl4AI/Chromium 和 PostgreSQL 运行镜像。

运行版本由 `offline/manifest.json` 和镜像决定，替换源码或启动说明不会更新镜像。现有 2026-11-06 镜像是历史版本，不包含当前源码的统一正式入口；使用新版需取得与源码匹配并经过验证的新镜像包。

## 三步启动

1. 在 Windows 11 x64 启动已安装的 Docker Desktop，确认使用 WSL 2 和 Linux containers。尚未安装时，先按 [系统准备步骤](docs/windows-deployment.md) 完成这项一次性准备。
2. 完整解压本包到固定目录，不要直接在 ZIP 预览内运行。
3. 双击 `START-WINDOWS.cmd`。首次校验并导入本地镜像，随后自动打开 <http://127.0.0.1:8080>。这一步无需下载应用依赖或编译源码。

日常双击 `START-WINDOWS.cmd` 启动，`STATUS-WINDOWS.cmd` 查状态，`STOP-WINDOWS.cmd` 停止并保留数据。再次启动会复用镜像与数据库。

## 服务配置

当前源码统一使用真实服务，不提供运行模式切换。未配置服务时页面可打开，对应业务操作会提示缺少配置。网上采集需要网络和 Tavily Key；入库、解析与问答需要可用的 RAGFlow v1.0.0-rc3、Dataset、Embedding 与生成模型配置。本包采用连接远端 RAGFlow 的方式，没有预置账号密钥、RAGFlow 服务或模型。请按下方指南填写已有 `.env` 中的服务参数，保留数据库密码，重新启动后验证实际连接。

已在本机用旧版启动过时，必须保留原 `.env` 和数据卷；把原 `.env` 安全复制到新目录再启动，不能重设数据库密码。同一台电脑不要同时从两个副本启动 `fieldnotes` 项目。

- [离线包使用、升级和故障处理](docs/offline-windows.md)
- [RAGFlow 部署与配置](docs/ragflow-deployment.md)
- [本次离线验证记录](docs/offline-verification.md)

`offline/images.tar` 是实际运行镜像，`offline/manifest.json` 记录平台与校验信息。二者必须一起保留。源码、测试和原始部署说明也随包提供。
'''.encode('utf-8')
    for name, data in list(files.items()):
        if name.endswith('.md'):
            rendered = source.render_guide(data.decode('utf-8'), name)
            rendered = rendered.replace('下载镜像、安装依赖及真实联网功能需要网络。'.encode(),
                                        '本包应用镜像可离线导入；系统准备和真实联网功能需要相应网络与服务。'.encode())
            files[name[:-3] + '.html'] = rendered
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image-archive', type=Path, default=ROOT / 'releases/offline-assets/images.tar')
    parser.add_argument('--name', default='Fieldnotes-Windows-Offline-20261106')
    parser.add_argument('--output', type=Path, default=ROOT / 'releases')
    parser.add_argument('--manifest-only', action='store_true')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,90}', args.name) or not source.windows_name(args.name):
        parser.error('name must be a simple ASCII filename')
    manifest = image_manifest(args.image_archive)
    args.output.mkdir(parents=True, exist_ok=True)
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    if args.manifest_only:
        target = args.output / 'offline-manifest.json'
        target.write_bytes(manifest_bytes)
        print(json.dumps({'manifest': str(target), 'archive_bytes': manifest['archive_bytes'], 'blob_integrity': 'passed'}))
        return
    files = collect_source()
    files['offline/manifest.json'] = manifest_bytes
    file_manifest = {name: {'bytes': len(data), 'sha256': source.digest(data)} for name, data in sorted(files.items())}
    file_manifest['offline/images.tar'] = {'bytes': manifest['archive_bytes'], 'sha256': manifest['archive_sha256']}
    files['MANIFEST.sha256.json'] = (json.dumps({'format': 1, 'package': args.name, 'files': file_manifest}, ensure_ascii=False, indent=2) + '\n').encode()
    folded = set()
    for name in (*files, 'offline/images.tar'):
        if not source.permitted(PurePosixPath(name)) or name.casefold() in folded:
            raise ValueError(f'Unsafe or duplicate Windows path: {name}')
        folded.add(name.casefold())
    target = args.output / f'{args.name}.zip'
    partial = target.with_suffix('.zip.partial')
    with zipfile.ZipFile(partial, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(f'{args.name}/{name}', (2026, 11, 6, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if name.endswith('.sh') else 0o100644) << 16
            archive.writestr(info, data)
        # Docker's OCI layer blobs are already compressed. Store them directly
        # rather than spending time recompressing nearly a gigabyte.
        info = zipfile.ZipInfo(f'{args.name}/offline/images.tar', (2026, 11, 6, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED
        info.external_attr = 0o100644 << 16
        with archive.open(info, 'w', force_zip64=True) as output, args.image_archive.open('rb') as input_file:
            shutil.copyfileobj(input_file, output, 1024 * 1024)
    with zipfile.ZipFile(partial) as archive:
        if archive.testzip() is not None:
            raise ValueError('ZIP CRC validation failed')
        for name, expected in file_manifest.items():
            member = archive.getinfo(f'{args.name}/{name}')
            with archive.open(member) as handle:
                actual = hashlib.file_digest(handle, 'sha256').hexdigest()
            if actual != expected['sha256'] or member.file_size != expected['bytes']:
                raise ValueError(f'Archive checksum mismatch: {name}')
    partial.replace(target)
    checksum = file_hash(target)
    target.with_suffix('.zip.sha256').write_text(f'{checksum}  {target.name}\n', encoding='ascii')
    guide_root = args.output / 'offline-guides'
    for name, data in files.items():
        if name.endswith(('.html', '.md')) or name.startswith('docs/screenshots/'):
            path = guide_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    print(json.dumps({'zip': str(target), 'bytes': target.stat().st_size, 'files': len(files) + 1, 'sha256': checksum,
                      'images': len(manifest['images']), 'guides': str(guide_root)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
