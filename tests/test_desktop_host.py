from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

from xianyu_pipeline.desktop_host import DesktopHost


ROOT = Path(__file__).resolve().parents[1]


def test_desktop_stop_waits_for_worker_save(monkeypatch):
    from types import SimpleNamespace
    import io

    state = SimpleNamespace(control_lock=threading.Lock(), lock=threading.Lock(),
                            stop_event=threading.Event(), running=True)
    stopped = threading.Event()
    host = DesktopHost()
    server = SimpleNamespace(server_address=('127.0.0.1', 12345), shutdown=stopped.set)
    monkeypatch.setattr(sys, 'stdin', io.StringIO('not-json' + chr(10) + '{"command":"shutdown"}' + chr(10)))
    host.start(server, state)
    assert state.stop_event.wait(2)
    assert host.closing.is_set() and not stopped.is_set()
    with state.lock:
        state.running = False
    assert stopped.wait(2)


@pytest.mark.parametrize('busy_kind', ['task', 'login', 'idle'])
def test_desktop_update_atomically_rejects_busy_state(monkeypatch, busy_kind, capsys):
    from types import SimpleNamespace
    import io

    state = SimpleNamespace(control_lock=threading.Lock(), lock=threading.Lock(),
                            stop_event=threading.Event(), running=busy_kind == 'task')
    host = DesktopHost()
    accepted = threading.Event()

    class Input:
        def __iter__(self):
            yield json.dumps({'command': 'prepare-update', 'ticket': 'a' * 32})
            accepted.set()
            yield json.dumps({'command': 'shutdown'})

    server_done = threading.Event()
    server = SimpleNamespace(server_address=('127.0.0.1', 12345), shutdown=server_done.set)
    monkeypatch.setattr(sys, 'stdin', Input())
    host.start(server, state, is_busy=lambda: busy_kind == 'login')
    if busy_kind == 'idle':
        assert server_done.wait(2)
        assert host.closing.is_set()
        assert not accepted.is_set()
    else:
        assert accepted.wait(2)
        state.running = False
        assert server_done.wait(2)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    response = next(line for line in lines if line['event'] == 'desktop-update')
    assert response['accepted'] == (busy_kind == 'idle')


@pytest.mark.parametrize('close_pipe', [False, True])
def test_desktop_real_server_owns_dynamic_port_and_exits_on_parent_close(tmp_path, close_pipe):
    config = tmp_path / 'desktop-fixture.json'
    config.write_text(json.dumps({
        'telegram_api_id': 12345, 'telegram_api_hash': 'a' * 32, 'source_channel_url': '',
        'inbox_dir': str(tmp_path / 'inbox'), 'work_dir': str(tmp_path / 'work'),
        'output_dir': str(tmp_path / 'output'), 'data_server_enabled': False,
    }), encoding='utf-8')
    process = subprocess.Popen([sys.executable, str(ROOT / 'run_pipeline.py'), '--config', str(config),
                                '--web-ui', '--no-open-browser', '--web-port', '0', '--desktop'],
                               cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                               env={**os.environ, 'XIANYU_DESKTOP_TOKEN': 'fixture-token'},
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        ready = json.loads(lines.get(timeout=20))
        assert ready['event'] == 'desktop-ready' and ready['token'] == 'fixture-token'
        origin = 'http://127.0.0.1:' + str(ready['port'])
        with urlopen(origin + '/api/config', timeout=5) as response:
            assert json.load(response)['telegram_api_configured']
        request = Request(origin + '/api/config', data=b'{"recent_message_limit":17}',
                          headers={'Origin': origin, 'Content-Type': 'application/json'})
        with urlopen(request, timeout=5) as response:
            assert response.status == 200
        for headers in ({'Host': 'untrusted.invalid'}, {'Host': '127.0.0.1:0'}):
            with pytest.raises(HTTPError) as error:
                urlopen(Request(origin + '/api/config', headers=headers), timeout=5)
            assert error.value.code == 403
        with pytest.raises(HTTPError) as error:
            urlopen(Request(origin + '/api/config', data=b'{}',
                            headers={'Origin': 'https://untrusted.invalid'}), timeout=5)
        assert error.value.code == 403
        if not close_pipe:
            process.stdin.write('{"command":"shutdown"}' + chr(10))
            process.stdin.flush()
        else:
            process.stdin.close()
        assert process.wait(timeout=15) == 0
        with pytest.raises(URLError):
            urlopen(origin + '/api/config', timeout=1)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
