import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from package_desktop import package, validate


@pytest.fixture
def desktop_package(tmp_path):
    folder = tmp_path / 'Desktop'
    for name in ('XianYuMaterialDesktop.exe', 'resources/app.asar',
                 'resources/backend/XianYuMaterialPipeline_v60_electron_backend.exe',
                 'resources/backend/_internal/certifi/cacert.pem'):
        item = folder / name
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(b'fixture')
    sample = {'telegram_api_id': 0, 'telegram_api_hash': '', 'data_server_enabled': False}
    example = tmp_path / 'example.json'
    example.write_text(json.dumps(sample), encoding='utf-8')
    (folder / 'test.local.json').write_text(json.dumps(sample), encoding='utf-8')
    (folder / 'resources/test.example.json').write_text(json.dumps(sample), encoding='utf-8')
    return folder, example, tmp_path / 'Desktop.zip'


def test_desktop_archive_includes_clean_configuration_and_ca_bundle(desktop_package):
    folder, example, archive = desktop_package
    package(folder, example, archive)
    with ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        assert json.loads(zipped.read('Desktop/test.local.json')) == json.loads(example.read_text())
        assert json.loads(zipped.read('Desktop/resources/test.example.json')) == json.loads(example.read_text())
        assert 'Desktop/resources/backend/_internal/certifi/cacert.pem' in zipped.namelist()
    with pytest.raises(ValueError, match='already exists'):
        package(folder, example, archive)


@pytest.mark.parametrize('filename', ['sample_data/output/task.json', 'resources/account.session',
                                    'resources/login.key', 'resources/login.pem', 'telegram-settings.json',
                                    'database-tunnel.json', 'logs/runtime.txt', 'resources/account.session-wal',
                                    'resources/account.session-shm', 'resources/account.sqlite3',
                                    'quark_browser_profile_v2/Cookies', 'telegram-tdlib-account/db.binlog',
                                    '.product-drafts/records.json', '.server-sync/queue.json',
                                    'resources/backend/_internal/qrcode/ACCOUNT.local.json',
                                    'resources/backend/_internal/qrcode/WORKBENCH-TASKS.JSON',
                                    'resources/backend/_internal/qrcode/telegram-settings.json',
                                    'resources/backend/_internal/qrcode/account.db',
                                    'resources/backend/_internal/qrcode/Cookies',
                                    'resources/test.before-v62.0123456789abcdef.local.json',
                                    'resources/backend/_internal/qrcode/.test.before-v62.fixture.local.json.fixture.tmp',
                                    'resources/backend/_internal/qrcode/runtime.log.1'])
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


@pytest.mark.parametrize('filename', [
    'resources/backend/_internal/config/pipeline.local.json',
    'resources/backend/_internal/workbench-tasks.json',
])
def test_desktop_archive_rejects_extra_local_configuration_and_history(desktop_package, filename):
    folder, example, archive = desktop_package
    item = folder / filename
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_text(json.dumps({'fixture': 'PRIVATE'}), encoding='utf-8')
    with pytest.raises(ValueError):
        package(folder, example, archive)
    assert not archive.exists()


def test_desktop_archive_rejects_account_values_in_embedded_sample(desktop_package):
    folder, example, archive = desktop_package
    (folder / 'resources/test.example.json').write_text(
        json.dumps({'quark_cookie': 'PRIVATE'}), encoding='utf-8')
    with pytest.raises(ValueError):
        package(folder, example, archive)
    assert not archive.exists()


@pytest.mark.parametrize('configuration', ['test.local.json', 'resources/test.example.json'])
def test_desktop_archive_requires_both_configuration_templates(desktop_package, configuration):
    folder, example, archive = desktop_package
    (folder / configuration).unlink()
    with pytest.raises(ValueError, match='configuration'):
        package(folder, example, archive)
    assert not archive.exists()


@pytest.mark.parametrize('configuration', ['test.local.json', 'resources/test.example.json'])
@pytest.mark.parametrize('contents', ['invalid-json', '{"recent_message_limit":17}'])
def test_desktop_archive_requires_exact_clean_templates(desktop_package, configuration, contents):
    folder, example, archive = desktop_package
    (folder / configuration).write_text(contents, encoding='utf-8')
    with pytest.raises(ValueError, match='configuration'):
        package(folder, example, archive)
    assert not archive.exists()


@pytest.mark.parametrize('filename', [
    'personal-notes.txt', 'resources/account.json',
    'resources/backend/_internal/settings.json',
    'resources/backend/_internal/unknown-package/readme.txt',
])
def test_desktop_archive_rejects_files_outside_distribution_allowlist(desktop_package, filename):
    folder, example, archive = desktop_package
    item = folder / filename
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_text('PRIVATE', encoding='utf-8')
    with pytest.raises(ValueError, match='allowlist'):
        package(folder, example, archive)
    assert not archive.exists()


def test_desktop_archive_preserves_electron_and_backend_resources(desktop_package):
    folder, example, archive = desktop_package
    filenames = (
        'chrome_100_percent.pak', 'chrome_200_percent.pak', 'dxcompiler.dll',
        'electron_wer.dll', 'LICENSE', 'LICENSES.chromium.html', 'version',
        'locales/en-US.pak', 'locales/es-419.pak', 'locales/fil.pak',
        'resources/start_database_tunnel.ps1',
        'resources/backend/_internal/python314.dll',
        'resources/backend/_internal/_ssl.pyd',
        'resources/backend/_internal/base_library.zip',
        'resources/backend/_internal/tdjson.libs/tdjson.dll',
        'resources/backend/_internal/psycopg_binary.libs/libpq.dll',
        'resources/backend/_internal/qrcode/tests/test_qrcode.py',
        'resources/backend/_internal/sqlalchemy-2.0.55.dist-info/licenses/LICENSE',
        'resources/backend/_internal/h2-4.4.1.dist-info/licenses/LICENSE',
        'resources/backend/_internal/hpack-4.2.0.dist-info/licenses/LICENSE',
        'resources/backend/_internal/hyperframe-6.1.0.dist-info/licenses/LICENSE',
        'resources/backend/_internal/playwright/driver/package/browsers.json',
        'resources/backend/_internal/tzdata/zoneinfo/UTC',
        'resources/backend/_internal/xianyu_pipeline/static/workbench.js',
        'resources/backend/_internal/third_party/QuarkPan.LICENSE',
    )
    for filename in filenames:
        item = folder / filename
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(b'fixture')
    package(folder, example, archive)
    with ZipFile(archive) as zipped:
        assert {f'Desktop/{filename}' for filename in filenames} <= set(zipped.namelist())
        assert 'Desktop/resources/backend/_internal/certifi/cacert.pem' in zipped.namelist()


def installer_fixture(desktop_package):
    folder, example, _ = desktop_package
    (folder / 'test.local.json').unlink()
    (folder / 'resources/backend/XianYuMaterialPipeline_v60_electron_backend.exe').rename(
        folder / 'resources/backend/XianYuMaterialPipeline.exe')
    (folder / 'resources/app-update.yml').write_text('provider: github\nowner: zhanzongxiang\nrepo: xianyushanghuo\n')
    return folder, example


def test_installer_validates_blank_template_without_runtime_config(desktop_package):
    folder, example = installer_fixture(desktop_package)
    assert validate(folder, example, installer=True)


@pytest.mark.parametrize('enabled', [True, 1, 0, '', None])
def test_installer_requires_explicitly_disabled_cloud_sync(desktop_package, enabled):
    folder, example = installer_fixture(desktop_package)
    sample = json.loads(example.read_text(encoding='utf-8'))
    sample.update(data_server_backend='http', data_server_url='https://47.113.126.29',
                  data_server_enabled=enabled)
    example.write_text(json.dumps(sample), encoding='utf-8')
    (folder / 'resources/test.example.json').write_text(json.dumps(sample), encoding='utf-8')
    with pytest.raises(ValueError, match='synchronization disabled'):
        validate(folder, example, installer=True)


def test_installer_allows_disabled_https_cloud_template(desktop_package):
    folder, example = installer_fixture(desktop_package)
    sample = json.loads(example.read_text(encoding='utf-8'))
    sample.update(data_server_backend='http', data_server_url='https://47.113.126.29',
                  data_server_enabled=False, data_server_token='', data_server_db_password='')
    example.write_text(json.dumps(sample), encoding='utf-8')
    (folder / 'resources/test.example.json').write_text(json.dumps(sample), encoding='utf-8')
    assert validate(folder, example, installer=True)


@pytest.mark.parametrize('credential', ['data_server_token', 'data_server_db_password'])
def test_installer_rejects_cloud_or_database_credentials_even_when_sync_is_off(desktop_package, credential):
    folder, example = installer_fixture(desktop_package)
    sample = json.loads(example.read_text(encoding='utf-8'))
    sample.update(data_server_backend='http', data_server_url='https://47.113.126.29')
    sample[credential] = 'PRIVATE'
    example.write_text(json.dumps(sample), encoding='utf-8')
    (folder / 'resources/test.example.json').write_text(json.dumps(sample), encoding='utf-8')
    with pytest.raises(ValueError, match='account values'):
        validate(folder, example, installer=True)


def test_installer_rejects_local_configuration_even_when_blank(desktop_package):
    folder, example = installer_fixture(desktop_package)
    (folder / 'test.local.json').write_text(example.read_text())
    with pytest.raises(ValueError, match='writable local'):
        validate(folder, example, installer=True)


def test_installer_requires_update_feed(desktop_package):
    folder, example = installer_fixture(desktop_package)
    (folder / 'resources/app-update.yml').unlink()
    with pytest.raises(ValueError, match='update configuration'):
        validate(folder, example, installer=True)
