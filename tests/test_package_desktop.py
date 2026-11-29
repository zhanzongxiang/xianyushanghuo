import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from package_desktop import package


@pytest.fixture
def desktop_package(tmp_path):
    folder = tmp_path / 'Desktop'
    for name in ('XianYuMaterialDesktop.exe', 'resources/app.asar',
                 'resources/backend/XianYuMaterialPipeline_v57_electron_backend.exe',
                 'resources/backend/_internal/certifi/cacert.pem'):
        item = folder / name
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(b'fixture')
    sample = {'telegram_api_id': 0, 'telegram_api_hash': '', 'data_server_enabled': False}
    example = tmp_path / 'example.json'
    example.write_text(json.dumps(sample), encoding='utf-8')
    (folder / 'test.local.json').write_text(json.dumps(sample), encoding='utf-8')
    return folder, example, tmp_path / 'Desktop.zip'


def test_desktop_archive_includes_clean_configuration_and_ca_bundle(desktop_package):
    folder, example, archive = desktop_package
    package(folder, example, archive)
    with ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        assert json.loads(zipped.read('Desktop/test.local.json')) == json.loads(example.read_text())
        assert 'Desktop/resources/backend/_internal/certifi/cacert.pem' in zipped.namelist()
    with pytest.raises(ValueError, match='already exists'):
        package(folder, example, archive)


@pytest.mark.parametrize('filename', ['sample_data/output/task.json', 'resources/account.session',
                                    'resources/login.key', 'resources/login.pem', 'telegram-settings.json',
                                    'database-tunnel.json', 'logs/runtime.txt', 'resources/account.session-wal',
                                    'resources/account.session-shm', 'resources/account.sqlite3',
                                    'quark_browser_profile_v2/Cookies', 'telegram-tdlib-account/db.binlog',
                                    '.product-drafts/records.json', '.server-sync/queue.json'])
def test_desktop_archive_rejects_runtime_and_account_files(desktop_package, filename):
    folder, example, archive = desktop_package
    item = folder / filename
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_text('PRIVATE', encoding='utf-8')
    with pytest.raises(ValueError, match='runtime or account'):
        package(folder, example, archive)
    assert not archive.exists()


def test_desktop_archive_rejects_changed_config(desktop_package):
    folder, example, archive = desktop_package
    (folder / 'test.local.json').write_text('{"quark_cookie":"PRIVATE"}', encoding='utf-8')
    with pytest.raises(ValueError, match='configuration'):
        package(folder, example, archive)
    assert not archive.exists()
