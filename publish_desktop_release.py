"""Publish only checked installer artifacts to the configured public GitHub repository."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request


REPOSITORY = 'zhanzongxiang/xianyushanghuo'
API = 'https://api.github.com/repos/' + REPOSITORY


def credential() -> str:
    result = subprocess.run(
        ['git', 'credential', 'fill'], input='protocol=https\nhost=github.com\n\n',
        capture_output=True, text=True, check=False, timeout=30,
        env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'},
    )
    fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    value = fields.get('password', '')
    if not value:
        raise RuntimeError('GitHub credential is unavailable; sign in with Git Credential Manager')
    return value


def publish(folder: Path, notes: Path, revision: str) -> dict:
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / 'desktop/package.json').read_text(encoding='utf-8'))
    version = manifest['version']
    tag = 'v' + version
    installer = folder / f'XianYuMaterialDesktop-Setup-{version}.exe'
    blockmap = installer.with_suffix('.exe.blockmap')
    metadata = folder / 'latest.yml'
    assets = [installer, blockmap, metadata]
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('An exact tested commit is required')
    if any(not path.is_file() or path.is_symlink() for path in assets):
        raise ValueError('Expected installer, blockmap, and latest.yml are required')
    from package_desktop import validate
    validate(folder / 'win-unpacked', root / 'config/test.example.json', installer=True)
    token = credential()
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
               'User-Agent': 'XianYuMaterialDesktop-Release', 'X-GitHub-Api-Version': '2022-11-28'}

    def request(url: str, payload=None, method='GET', content_type='application/json'):
        body = json.dumps(payload).encode('utf-8') if isinstance(payload, dict) else payload
        req = urllib.request.Request(url, data=body, method=method,
                                     headers={**headers, 'Content-Type': content_type})
        try:
            with urllib.request.urlopen(req, timeout=300) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'GitHub release operation failed with HTTP {exc.code}') from None

    releases = request(API + '/releases?per_page=100')
    existing = next((release for release in releases if release['tag_name'] == tag), None)
    if existing and not existing['draft']:
        raise ValueError('This version is already published; never replace a live update')
    release = existing or request(API + '/releases', {
        'tag_name': tag, 'target_commitish': revision, 'name': f'桌面安装版 {version}',
        'body': notes.read_text(encoding='utf-8'), 'draft': True, 'prerelease': False,
    }, method='POST')
    already = {asset['name'] for asset in release.get('assets', [])}
    for path in assets:
        if path.name in already:
            raise ValueError('Draft contains an existing asset; inspect it before retrying')
        endpoint = release['upload_url'].split('{', 1)[0] + '?' + urllib.parse.urlencode({'name': path.name})
        print('Uploading ' + path.name, flush=True)
        content_type = 'application/octet-stream' if path != metadata else 'text/yaml'
        uploaded = request(endpoint, path.read_bytes(), method='POST', content_type=content_type)
        if uploaded['size'] != path.stat().st_size or uploaded['state'] != 'uploaded':
            raise RuntimeError('Uploaded asset could not be confirmed; release remains a draft')
        with path.open('rb') as stream:
            expected = 'sha256:' + hashlib.file_digest(stream, 'sha256').hexdigest()
        if uploaded.get('digest') and uploaded['digest'] != expected:
            raise RuntimeError('Uploaded asset hash differs; release remains a draft')
    completed = request(API + '/releases/' + str(release['id']), {
        'draft': False, 'make_latest': 'true', 'body': notes.read_text(encoding='utf-8'),
    }, method='PATCH')
    return {'url': completed['html_url'], 'tag': tag, 'assets': [path.name for path in assets]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('notes', type=Path)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    print(json.dumps(publish(args.folder.resolve(), args.notes, args.commit), ensure_ascii=False))
