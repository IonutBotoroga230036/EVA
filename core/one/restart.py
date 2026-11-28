"""She restarts herself (v1.3).

Nov 28, 22:30: "Can you restart yourself so I can see the changes?" She had no way, so a computer task (EUR 0.55)
went looking for her window and never restarted anything. Now restart_me starts a small helper in its own
process; the helper waits until the server's port is free and starts E.V.A. again in a new console window (with the
same Python, from her code folder); this server says its last sentence and exits. Every open window notices the
new start (/api/status "boot") and reloads itself, so a changed eva.html shows up too.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from loguru import logger

BOOT = f"{int(time.time())}-{os.getpid()}"          # a new value each start: the windows reload when it changes
SERVER = ["-m", "interfaces.web.server_stream"]


def _code_root() -> Path:
    return Path(__file__).resolve().parents[2]


def helper_cmd(ports) -> list[str]:
    return [sys.executable, "-m", "core.one.restart", "--wait-port", ",".join(str(p) for p in ports)]


def schedule(after_s: float = 4.0, ports=(8001,), spawn=None, exit_fn=None) -> dict:
    """Start the helper now; leave in after_s seconds (time for her to say so)."""
    spawn = spawn or (lambda cmd: subprocess.Popen(cmd, cwd=str(_code_root()), close_fds=True,
                                                  creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                                                  | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)))
    exit_fn = exit_fn or (lambda: os._exit(0))
    try:
        spawn(helper_cmd(ports))
    except OSError as e:
        return {"ok": False, "error": f"couldn't start the restart helper: {e}"}
    logger.info(f"RESTART: back in a few seconds (leaving in {after_s:.0f} s)")
    t = threading.Timer(after_s, exit_fn)
    t.daemon = True
    t.start()
    return {"ok": True, "after_s": after_s}


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def helper(ports, wait_s: float = 40.0) -> int:
    """In its own process: wait for the old server to let go of its ports, then start the new one."""
    end = time.time() + wait_s
    time.sleep(1.0)
    while time.time() < end and not all(_port_free(p) for p in ports):
        time.sleep(0.5)
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen([sys.executable, *SERVER], cwd=str(_code_root()), creationflags=flags)
    return 0


def tool_restart_me(**_):
    try:
        from core import netsec
        ports = [netsec.port(), netsec.https_port()]
    except Exception:
        ports = [8001]
    out = schedule(ports=[p for p in ports if p])
    if not out.get("ok"):
        return {"result": json.dumps(out), "exact": True, "say": "I couldn't restart myself just now, sir."}
    return {"result": json.dumps(out), "exact": True,
            "say": "Restarting now, sir. I'll be back in about fifteen seconds; the window reloads by itself."}


SCHEMAS = [{"type": "function", "function": {
    "name": "restart_me", "description": "Restart yourself (the E.V.A. server) so changes to your code or window "
                                         "take effect: after code_apply, or when he asks. A new console window "
                                         "opens with the new server; his windows reload by themselves.",
    "parameters": {"type": "object", "properties": {}}}}]
FUNCTIONS = {"restart_me": tool_restart_me}
ACTIONS = {"restart_me"}


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--wait-port":
        sys.exit(helper([int(p) for p in sys.argv[2].split(",") if p.strip()]))
