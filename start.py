"""Local-only setup and runner for Windows, macOS and Linux."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API = ROOT
# The two repositories are cloned next to each other. Also accept the original
# frontend directory when both projects use their old checkout names.
frontend_name = "stock-frontend" if ROOT.name.lower() == "stock-backend" else "nivra-frontend"
WEB = ROOT.parent / frontend_name
ENV = API / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
DJANGO_PORT = 8011
VITE_PORT = 5181
HOME = f"http://127.0.0.1:{VITE_PORT}/"
HEALTH = f"http://127.0.0.1:{DJANGO_PORT}/api/health/"
LOCAL = dict(os.environ)
# Never inherit a production database, other project's broker key, or hosted API.
for key in (
    "SECRET_KEY",
    "DJANGO_SECRET_KEY",
    "UPSTOX_ACCESS_TOKEN",
    "HISTORY_PROVIDER",
    "NEO_CONSUMER_KEY",
    "RENDER_EXTERNAL_HOSTNAME",
):
    LOCAL.pop(key, None)
LOCAL.update(
    DATABASE_URL="",
    RENDER="false",
    APP_ENV="local",
    DEBUG="true",
    ALLOWED_HOSTS="localhost,127.0.0.1",
    VITE_API_URL="/api",
    CORS_ALLOWED_ORIGINS=f"http://127.0.0.1:{VITE_PORT},http://localhost:{VITE_PORT}",
    NIVRA_API_PORT=str(DJANGO_PORT),
    NO_PROXY="localhost,127.0.0.1,::1",
    no_proxy="localhost,127.0.0.1,::1",
    OPENBLAS_NUM_THREADS="1",
    PYTHONUTF8="1",
)


def step(message):
    print(f"\n[Nivra] {message}", flush=True)


def run(command, cwd=API):
    subprocess.run(list(map(str, command)), cwd=cwd, env=LOCAL, check=True)


def set_upstox(config):
    if not sys.stdin.isatty():
        raise RuntimeError(
            "Use --upstox in an interactive terminal or edit the backend .env file."
        )
    token = getpass.getpass(
        "Paste Upstox access token (hidden), then press Enter. Leave empty to cancel: "
    ).strip()
    if not token:
        raise RuntimeError("Cancelled, no token was changed.")
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,8192}", token):
        raise RuntimeError(
            "Use the token value alone, without Bearer, spaces or quotes."
        )
    text = config.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^\s*(?:export\s+)?UPSTOX_ACCESS_TOKEN\s*=.*$", "", text)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=config.parent, prefix=".env.", delete=False
    ) as out:
        out.write(text.rstrip() + "\nUPSTOX_ACCESS_TOKEN=" + token + "\n")
    try:
        os.replace(out.name, config)
    finally:
        Path(out.name).unlink(missing_ok=True)
    step("Saved the token in the backend .env file for local use. Keep this file private.")


def setup(configured, prompt_token):
    if (
        not API.joinpath("manage.py").is_file()
        or not WEB.joinpath("package-lock.json").is_file()
    ):
        raise RuntimeError(
            f"Open the Nivra backend and clone the frontend next to it at {WEB}."
        )
    if sys.version_info < (3, 12):
        raise RuntimeError("Install Python 3.12 and start again.")
    node = shutil.which("node")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not node or not npm:
        raise RuntimeError("Install Node.js 24 LTS including npm, then reopen VS Code.")
    version = subprocess.check_output([node, "--version"], text=True).strip()
    major, minor = map(int, version.removeprefix("v").split(".")[:2])
    if not (
        (major == 20 and minor >= 19) or (major == 22 and minor >= 12) or major >= 23
    ):
        raise RuntimeError(f"Node {version} is too old. Install Node.js 24 LTS.")
    step(
        f"Using Python {sys.version.split()[0]} and Node {version}. Local folder: {ROOT}"
    )
    config = API / ".env"
    if not config.exists():
        template = (API / ".env.example").read_text(encoding="utf-8")
        config.write_text(
            template.replace(
                "SECRET_KEY=\n", "SECRET_KEY=" + secrets.token_urlsafe(60) + "\n"
            ),
            encoding="utf-8",
        )
    elif not re.search(r"^SECRET_KEY=.+$", config.read_text(encoding="utf-8"), re.M):
        raise RuntimeError(
            "Set a local SECRET_KEY in the backend .env file. Do not use a production key."
        )
    if prompt_token:
        set_upstox(config)
    if not PYTHON.exists():
        step("Creating the private Python environment")
        run([sys.executable, "-m", "venv", ENV])
    pyhash = hashlib.sha256((API / "requirements.txt").read_bytes()).hexdigest()
    pymark = ENV / ".nivra"
    if not pymark.exists() or pymark.read_text() != pyhash:
        step("Installing backend packages")
        run(
            [
                PYTHON,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-r",
                "requirements.txt",
            ]
        )
        run([PYTHON, "-m", "pip", "check"])
        pymark.write_text(pyhash)
    webhash = hashlib.sha256((WEB / "package-lock.json").read_bytes()).hexdigest()
    webmark = WEB / "node_modules" / ".nivra"
    if not webmark.exists() or webmark.read_text() != webhash:
        step("Installing frontend packages")
        run([npm, "ci", "--no-audit", "--no-fund"], WEB)
        webmark.write_text(webhash)
    if configured:
        # Only the explicit file, never a database URL inherited from another app.
        LOCAL.pop("DATABASE_URL", None)
        if not re.search(
            r"^DATABASE_URL=postgres(?:ql)?://",
            config.read_text(encoding="utf-8"),
            re.M,
        ):
            raise RuntimeError(
                "Set DATABASE_URL in the backend .env file to a dedicated PostgreSQL database."
            )
    else:
        from database import start_postgres

        step("Starting the private Nivra PostgreSQL database on 127.0.0.1:55491")
        start_postgres(LOCAL, npm, PYTHON)
    step("Checking Django and applying PostgreSQL migrations")
    run([PYTHON, "manage.py", "check"])
    run([PYTHON, "manage.py", "migrate", "--noinput"])
    if not (API / "staticfiles" / "admin").is_dir():
        run([PYTHON, "manage.py", "collectstatic", "--noinput"])
    marker = ENV / (".configured-sync" if configured else ".last-directory-sync")
    if (
        not marker.exists()
        or time.time() - marker.stat().st_mtime > 86400
        or subprocess.run(
            [
                str(PYTHON),
                "manage.py",
                "shell",
                "-c",
                "from stocks.models import Instrument; import sys; sys.exit(0 if Instrument.objects.filter(active=True).exists() else 1)",
            ],
            env=LOCAL,
            cwd=API,
            stdout=subprocess.DEVNULL,
        ).returncode
    ):
        step("Updating NSE symbols from the instrument directory")
        run([PYTHON, "manage.py", "sync_nse"])
        marker.touch()
    return node


def wait_http(process, url):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError("A server stopped. See its message above.")
        try:
            with client.open(url, timeout=2) as response:
                if url.endswith("/api/health/") and not json.load(response).get("ok"):
                    raise RuntimeError("Database health check failed.")
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError(f"Server did not start at {url}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Test both local servers and then stop them",
    )
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument(
        "--configured-db",
        action="store_true",
        help="Use the dedicated PostgreSQL URL in the backend .env instead of bundled PostgreSQL",
    )
    parser.add_argument(
        "--upstox",
        action="store_true",
        help="Save or replace your local Upstox access token via a hidden prompt",
    )
    args = parser.parse_args()
    if args.configured_db and args.check:
        parser.error("Use --check only with the included local database.")
    for port in [DJANGO_PORT, VITE_PORT]:
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                raise RuntimeError(
                    f"Port {port} is already in use. Close the previous Nivra run first."
                ) from None
    node = setup(args.configured_db, args.upstox)
    processes = []
    try:
        step(f"Starting Django on port {DJANGO_PORT}")
        processes.append(
            subprocess.Popen(
                [
                    str(PYTHON),
                    "manage.py",
                    "runserver",
                    "--noreload",
                    f"127.0.0.1:{DJANGO_PORT}",
                ],
                cwd=API,
                env=LOCAL,
            )
        )
        wait_http(processes[-1], HEALTH)
        step("Starting React")
        processes.append(
            subprocess.Popen(
                [
                    node,
                    "node_modules/vite/bin/vite.js",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(VITE_PORT),
                    "--strictPort",
                ],
                cwd=WEB,
                env=LOCAL,
            )
        )
        wait_http(processes[-1], HOME)
        wait_http(processes[-1], HOME + "api/health/")
        step("Both servers ready. Open " + HOME)
        if args.check:
            run([PYTHON, "manage.py", "test", "--noinput"])
            run([node, "node_modules/vite/bin/vite.js", "build"], WEB)
            step("Local checks passed.")
            return
        if not args.no_open:
            webbrowser.open(HOME)
        step("Keep this terminal open. Press Ctrl+C to stop both servers.")
        while all(p.poll() is None for p in processes):
            time.sleep(1)
        raise RuntimeError("A server stopped unexpectedly. See its message above.")
    finally:
        for p in reversed(processes):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    p.kill()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Nivra stopped.")
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"\nNivra could not start. {error}")
