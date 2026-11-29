"""Validate and archive an Electron desktop distribution without account state."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile


def package(folder: Path, example: Path, archive: Path) -> None:
    folder, example, archive = folder.resolve(), example.resolve(), archive.resolve()
    if archive.exists():
        raise ValueError('Desktop archive already exists')
    sample = json.loads(example.read_text(encoding='utf-8'))
    secrets = ('telegram_api_id', 'telegram_api_hash', 'quark_cookie', 'data_server_enabled',
               'data_server_db_password', 'data_server_token', 'browser_executable_path')
    if any(sample.get(key) for key in secrets):
        raise ValueError('Sample configuration contains account values')
    for required in ('XianYuMaterialDesktop.exe', 'resources/app.asar',
                     'resources/backend/XianYuMaterialPipeline_v57_electron_backend.exe'):
        if not (folder / required).is_file():
            raise ValueError('Desktop distribution is incomplete')
    if json.loads((folder / 'test.local.json').read_text(encoding='utf-8')) != sample:
        raise ValueError('Desktop configuration differs from clean sample')
    files = sorted(path for path in folder.rglob('*') if path.is_file())
    for path in folder.rglob('*'):
        parts = path.relative_to(folder).parts
        ca_bundle = path.relative_to(folder).as_posix() == 'resources/backend/_internal/certifi/cacert.pem'
        if (path.is_symlink() or any(part.lower() in {
            'sample_data', 'data', 'node_modules', '.local-browsers', 'logs',
            'telegram_browser_profile', 'quark_browser_profile', 'qianniu_browser_profile',
            '.product-drafts', '.server-sync', '.channel-catalog', '.channel-previews',
        } for part in parts) or path.name.lower().endswith(('.session', '.session-journal', '.key', '.log'))
                or path.name.lower().endswith(('.session-wal', '.session-shm', '.sqlite3', '.sqlite3-wal', '.sqlite3-shm'))
                or any(part.lower().startswith(('telegram_browser_profile', 'quark_browser_profile',
                                                'qianniu_browser_profile')) or '-tdlib-' in part.lower()
                       for part in parts)
                or (path.suffix.lower() == '.pem' and not ca_bundle)
                or path.name in {'telegram-settings.json', 'database-tunnel.json', 'pipeline-browser.json'}):
            raise ValueError('Desktop distribution contains runtime or account state')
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
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    package(args.folder, args.example, args.archive)
