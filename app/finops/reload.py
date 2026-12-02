"""Generate fresh simulated system tables up to the current time.

Runs the sandbox generator in a separate process (the app never imports it). The same seed
keeps past days unchanged; the newest hours are added. Only one refresh runs at a time."""
import os
import subprocess
import sys
import time

from . import settings as S

SANDBOX = S.PROJECT / "sandbox"
LOCK = SANDBOX / "data" / ".refresh.lock"
TIMEOUT_SECONDS = 600


def _take_lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime > TIMEOUT_SECONDS:
        LOCK.unlink(missing_ok=True)  # left behind by a crashed refresh
    try:
        os.close(os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        return False


def refresh_data():
    """(succeeded, message)."""
    if not _take_lock():
        return False, "Another refresh is already running. Try again in a minute."
    try:
        done = subprocess.run(
            [sys.executable, "get_data.py", "--refresh"], cwd=SANDBOX, capture_output=True,
            text=True, timeout=TIMEOUT_SECONDS, env={**os.environ, "PYTHONUTF8": "1"})
    except subprocess.TimeoutExpired:
        return False, f"Refresh took longer than {TIMEOUT_SECONDS // 60} minutes and was stopped."
    finally:
        LOCK.unlink(missing_ok=True)
    if done.returncode != 0:
        last = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no details"]
        return False, f"Refresh failed: {last[0]}"
    return True, "Data refreshed."
