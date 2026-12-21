"""Validate and archive an Electron desktop distribution without account state."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile


_ROOT_FILES = frozenset({
    'xianyumaterialdesktop.exe', 'test.local.json', 'readme.md', 'license',
    'license.electron.txt', 'licenses.chromium.html', 'version',
    'chrome_100_percent.pak', 'chrome_200_percent.pak', 'resources.pak',
    'icudtl.dat', 'snapshot_blob.bin', 'v8_context_snapshot.bin',
    'd3dcompiler_47.dll', 'dxcompiler.dll', 'dxil.dll', 'electron_wer.dll',
    'ffmpeg.dll', 'libegl.dll', 'libglesv2.dll', 'vk_swiftshader.dll',
    'vk_swiftshader_icd.json', 'vulkan-1.dll',
})
_RESOURCE_FILES = frozenset({'app.asar', 'test.example.json', 'start_database_tunnel.ps1', 'app-update.yml', 'elevate.exe'})
_BACKEND_EXECUTABLE = 'xianyumaterialpipeline_v60_electron_backend.exe'
_BACKEND_PACKAGES = frozenset({
    'bcrypt', 'certifi', 'cryptg', 'cryptography', 'greenlet', 'h2', 'hpack', 'httpx', 'hyperframe', 'nacl',
    'pil', 'playwright', 'psycopg', 'psycopg_binary', 'psycopg_binary.libs',
    'pymysql', 'qrcode', 'setuptools', 'sqlalchemy', 'tdjson', 'tdjson.libs', 'tzdata',
})
_BACKEND_DISTRIBUTIONS = _BACKEND_PACKAGES | {'pillow', 'pluggy'}
_STATE_DIRECTORIES = frozenset({
    'sample_data', 'data', 'node_modules', '.local-browsers', 'logs',
    'telegram_browser_profile', 'quark_browser_profile', 'qianniu_browser_profile',
    '.product-drafts', '.server-sync', '.channel-catalog', '.channel-previews',
    '.channel-avatars', '.previews', '.unverified', '.telegram-api-downloads',
    '.telegram-tdlib-downloads',
})
_STATE_FILES = frozenset({
    'telegram-settings.json', 'database-tunnel.json', 'pipeline-browser.json',
    'workbench-tasks.json', 'manifest.json', 'channels.json', 'channel-catalog.json',
    'name-memory.json', 'cookies', 'login data', 'local state', 'history',
    'preferences', 'secure preferences',
})
_STATE_SUFFIXES = ('.session', '.session-journal', '.session-wal', '.session-shm',
                   '.sqlite3', '.sqlite3-wal', '.sqlite3-shm', '.sqlite', '.sqlite-wal',
                   '.sqlite-shm', '.db', '.db-wal', '.db-shm', '.key', '.log')


def _contains_state(relative: Path) -> bool:
    parts = tuple(part.lower() for part in relative.parts)
    name = parts[-1]
    return (
        any(part in _STATE_DIRECTORIES or part.startswith((
            'telegram_browser_profile', 'quark_browser_profile', 'qianniu_browser_profile',
        )) or '-tdlib-' in part for part in parts)
        or name in _STATE_FILES or name.endswith(_STATE_SUFFIXES)
        or bool(re.search(r'\.log\.\d+$', name))
        or name.lstrip('.').startswith('test.before-v62.')
        or (name.endswith('.local.json') and parts != ('test.local.json',))
        or (name.endswith('.pem') and parts != (
            'resources', 'backend', '_internal', 'certifi', 'cacert.pem',
        ))
    )


def _allowlisted(relative: Path, *, directory: bool) -> bool:
    parts = tuple(part.lower() for part in relative.parts)
    if len(parts) == 1:
        return parts[0] in ({'resources', 'locales'} if directory else _ROOT_FILES)
    if parts[0] == 'locales':
        return not directory and len(parts) == 2 and bool(
            re.fullmatch(r'[a-z]{2,3}(?:-[a-z0-9]{2,3})?\.pak', parts[1]))
    if parts[0] != 'resources':
        return False
    if len(parts) == 2:
        return parts[1] == 'backend' if directory else parts[1] in _RESOURCE_FILES
    if parts[1] != 'backend':
        return False
    if len(parts) == 3:
        return parts[2] == '_internal' if directory else parts[2] in {_BACKEND_EXECUTABLE, 'xianyumaterialpipeline.exe'}
    if parts[2] != '_internal':
        return False
    runtime = parts[3:]
    if len(runtime) == 1 and not directory:
        return runtime[0] == 'base_library.zip' or runtime[0].endswith(('.dll', '.pyd'))
    # Package trees include their own tests, metadata, native libraries and assets.
    if runtime[0] in _BACKEND_PACKAGES:
        return True
    metadata = re.fullmatch(r'([a-z0-9_]+)-[0-9][a-z0-9_.+!-]*\.dist-info', runtime[0])
    if metadata and metadata.group(1) in _BACKEND_DISTRIBUTIONS:
        return True
    if runtime[0] == 'xianyu_pipeline':
        return len(runtime) == 1 or runtime[1] == 'static'
    return runtime == ('third_party',) or runtime == ('third_party', 'quarkpan.license')


def validate(folder: Path, example: Path, *, installer: bool = False) -> list[Path]:
    folder, example = folder.resolve(), example.resolve()
    sample = json.loads(example.read_text(encoding='utf-8'))
    if not isinstance(sample, dict):
        raise ValueError('Sample configuration must be a JSON object')
    if sample.get('data_server_enabled') is not False:
        raise ValueError('Sample configuration must have cloud synchronization disabled')
    secrets = ('telegram_api_id', 'telegram_api_hash', 'quark_cookie',
               'data_server_db_password', 'data_server_token', 'browser_executable_path')
    if any(sample.get(key) for key in secrets):
        raise ValueError('Sample configuration contains account values')
    backend = 'XianYuMaterialPipeline.exe' if installer else 'XianYuMaterialPipeline_v60_electron_backend.exe'
    for required in ('XianYuMaterialDesktop.exe', 'resources/app.asar', 'resources/backend/' + backend):
        if not (folder / required).is_file():
            raise ValueError('Desktop distribution is incomplete')
    files = []
    for path in sorted(folder.rglob('*')):
        relative = path.relative_to(folder)
        if path.is_symlink() or not path.resolve().is_relative_to(folder) or _contains_state(relative):
            raise ValueError('Desktop distribution contains runtime or account state')
        if not _allowlisted(relative, directory=path.is_dir()):
            raise ValueError('Desktop distribution contains a file outside the allowlist: '
                             + relative.as_posix())
        if path.is_file():
            files.append(path)
    if installer and (folder / 'test.local.json').exists():
        raise ValueError('Installer must not contain a writable local configuration')
    if installer and not (folder / 'resources/app-update.yml').is_file():
        raise ValueError('Installer update configuration is missing')
    for configuration in (('resources/test.example.json',) if installer else ('test.local.json', 'resources/test.example.json')):
        try:
            contents = json.loads((folder / configuration).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise ValueError('Desktop configuration missing or invalid: ' + configuration) from None
        if contents != sample:
            raise ValueError('Desktop configuration differs from clean sample: ' + configuration)
    return files


def package(folder: Path, example: Path, archive: Path) -> None:
    folder, example, archive = folder.resolve(), example.resolve(), archive.resolve()
    if archive.exists():
        raise ValueError('Desktop archive already exists')
    files = validate(folder, example)
    temporary = archive.with_name('.' + archive.name + '.' + uuid4().hex + '.tmp')
    try:
        with ZipFile(temporary, 'w', compression=ZIP_DEFLATED, compresslevel=6) as output:
            for path in files:
                output.write(path, folder.name + '/' + path.relative_to(folder).as_posix())
        with ZipFile(temporary) as result:
            if result.testzip() is not None:
                raise ValueError('Desktop archive failed CRC validation')
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('example', type=Path)
    parser.add_argument('archive', type=Path, nargs='?')
    parser.add_argument('--validate-installer', action='store_true')
    args = parser.parse_args()
    if args.validate_installer:
        files = validate(args.folder, args.example, installer=True)
        print(f'Installer clean distribution: PASS ({len(files)} files)')
    elif args.archive:
        package(args.folder, args.example, args.archive)
    else:
        parser.error('archive is required unless --validate-installer is used')
