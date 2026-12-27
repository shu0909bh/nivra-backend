"""Production bootstrap for Render's existing Gunicorn command."""

import os
import subprocess
import sys
from pathlib import Path

workers = 1
threads = 4
timeout = 90
accesslog = None


def on_starting(server):
    if os.environ.get("NIVRA_BOOTSTRAP") != "1":
        return
    root = Path(__file__).resolve().parent

    def manage(*args):
        subprocess.run(
            [sys.executable, "manage.py", *args], cwd=root, check=True, timeout=105
        )

    manage("migrate", "--noinput")
    manage("collectstatic", "--noinput", "--verbosity", "0")
    try:
        manage("sync_nse")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        server.log.warning(
            "NSE catalogue refresh unavailable. Private data may be limited."
        )
