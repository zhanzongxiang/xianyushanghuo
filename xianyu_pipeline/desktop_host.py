"""Private parent/child lifecycle protocol for the Electron host."""
from __future__ import annotations

import json
import os
import sys
import threading
import time


class DesktopHost:
    def __init__(self):
        self.closing = threading.Event()

    def start(self, server, state):
        def listen():
            for line in sys.stdin:
                try:
                    command = json.loads(line)
                except ValueError:
                    continue
                if command == {"command": "shutdown"}:
                    break
            # EOF also stops the service if the desktop process disappears.
            with state.control_lock:
                self.closing.set()
                state.stop_event.set()
            while True:
                with state.lock:
                    running = state.running
                if not running:
                    break
                time.sleep(0.1)
            server.shutdown()

        threading.Thread(target=listen, name="DesktopLifecycle", daemon=True).start()
        print(json.dumps({"event": "desktop-ready", "port": server.server_address[1],
                          "token": os.environ.get("XIANYU_DESKTOP_TOKEN", "")}), flush=True)
