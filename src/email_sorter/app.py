"""The app as it runs on a PC: the sorter and the control panel in one background program."""

from __future__ import annotations

import http.client
import json
import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser

from . import config as cfg
from . import panel
from .state import State
from .watch import watch

TASK = "Email Sorter"  # the scheduled task that scripts/install.ps1 makes
START_SECONDS = 30

log = logging.getLogger("email_sorter")


def ready() -> bool:
    """Whether there is anything to do yet. Broken settings count, so that the sorter reports what is wrong."""
    if not cfg.exists():
        return False
    try:
        cfg.get_password(cfg.load().email)
    except cfg.ConfigError:
        return False
    return True


def serve(*, connect=None, ask=None, port: int | None = None) -> int:
    """Runs until it is stopped. Only one can run at a time."""
    woken = threading.Event()

    def pause(seconds: float) -> None:
        woken.wait(seconds)
        woken.clear()

    try:
        server = panel.Server(panel.Panel(woken.set, connect, ask), port)
    except OSError as e:
        if is_running():
            log.info("The app is already running")
            return 0
        raise cfg.ConfigError(f"Port {panel.port()} cannot be used, probably because another program has it. Set {panel.PORT_ENV} to another one. ({e})") from e
    threading.Thread(target=server.serve_forever, name="panel", daemon=True).start()
    log.info("The control panel is ready")
    try:
        while not ready():
            pause(60)
        watch(State(cfg.data_dir() / "state.db"), pause=pause, connect=connect, ask=ask)
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.shutdown()
        server.server_close()
    return 0


def is_running() -> bool:
    conn = http.client.HTTPConnection("127.0.0.1", panel.port(), timeout=3)
    try:
        conn.request("GET", "/hello")
        return json.loads(conn.getresponse().read()).get("app") == "email-sorter"
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def _start() -> None:
    """Start the app in the background: as the scheduled task if there is one, so that only one is ever started."""
    if os.name == "nt":
        hidden = subprocess.CREATE_NO_WINDOW
        if subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True, creationflags=hidden).returncode == 0:
            return
        apart = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        apart = {"start_new_session": True}
    nowhere = subprocess.DEVNULL
    subprocess.Popen([sys.executable, "-m", "email_sorter", "app"], stdin=nowhere, stdout=nowhere, stderr=nowhere, **apart)


def open_panel(show=webbrowser.open) -> None:
    panel.secret()  # a data folder that cannot be used shows here at once. Without it, the app has no log to give the reason in
    if not is_running():
        _start()
        deadline = time.monotonic() + START_SECONDS
        while not is_running():
            if time.monotonic() > deadline:
                raise cfg.ConfigError(f"The app did not start. The reason should be in {cfg.data_dir() / 'email-sorter.log'}")
            time.sleep(0.3)
    show(panel.address())
