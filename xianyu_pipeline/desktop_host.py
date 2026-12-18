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

    def start(self, server, state, *, is_busy=None):
        def listen():
            for line in sys.stdin:
                try:
                    command = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(command, dict) and set(command) == {"command", "ticket"}
                        and command["command"] == "prepare-update"
                        and isinstance(command["ticket"], str) and len(command["ticket"]) == 32):
                    with state.control_lock:
                        with state.lock:
                            busy = state.running
                        extra = is_busy() if is_busy else False
                        if isinstance(extra, dict):
                            reasons = extra.get("reasons", [])
                        elif isinstance(extra, (list, tuple, set)):
                            reasons = list(extra)
                        elif extra:
                            reasons = ["后台任务"]
                        else:
                            reasons = []
                        accepted = not busy and not reasons
                        if accepted:
                            self.closing.set()
                    print(json.dumps({"event": "desktop-update", "ticket": command["ticket"],
                                      "accepted": accepted, "reasons": reasons}), flush=True)
                    if accepted:
                        break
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
