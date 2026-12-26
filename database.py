"""Run a dedicated loopback PostgreSQL 16 cluster. Never touch the system service."""

from __future__ import annotations

import atexit
import os
import secrets
import subprocess
import sys
from pathlib import Path

PORT = 55491
ROOT = Path(__file__).resolve().parent
STORE = ROOT / ".nivra-local"


def start_postgres(env, npm, python):
    platform = {"win32": "windows-x64", "linux": "linux-x64"}.get(sys.platform)
    if not platform:
        raise RuntimeError(
            "Use a configured PostgreSQL database for this platform. See START-HERE.md."
        )
    folder = ROOT / "postgres"
    binaries = (
        folder / "node_modules" / "@embedded-postgres" / platform / "native" / "bin"
    )
    ext = ".exe" if os.name == "nt" else ""
    init, ctl = (binaries / (name + ext) for name in ("initdb", "pg_ctl"))
    if not init.exists() or not ctl.exists():
        print("Installing PostgreSQL 16 binaries in the project folder...", flush=True)
        subprocess.run(
            [npm, "ci", "--no-audit", "--no-fund", "--include=optional"],
            cwd=folder,
            env=env,
            check=True,
        )
    if not init.exists() or not ctl.exists():
        raise RuntimeError(
            "PostgreSQL package unavailable. Check npm and your 64-bit operating system."
        )
    STORE.mkdir(mode=0o700, exist_ok=True)
    data = STORE / "pg16"
    secret = STORE / "db-password"
    if not secret.exists():
        if (data / "PG_VERSION").exists():
            raise RuntimeError(
                "Restore .nivra-local/db-password from your matching backup."
            )
        with open(secret, "x", encoding="ascii") as out:
            if os.name != "nt":
                os.chmod(secret, 0o600)
            out.write(secrets.token_hex(32))
    if not (data / "PG_VERSION").exists():
        subprocess.run(
            [
                str(init),
                "-D",
                str(data),
                "-U",
                "nivra_local",
                "--pwfile=" + str(secret),
                "-A",
                "scram-sha-256",
                "--no-locale",
                "--encoding=UTF8",
            ],
            env=env,
            check=True,
        )
    command = [str(ctl), "-D", str(data)]
    if (
        subprocess.run(
            command + ["status"], stdout=subprocess.DEVNULL, env=env
        ).returncode
        != 0
    ):
        opts = f"-h 127.0.0.1 -p {PORT}"
        if os.name != "nt":
            opts += " -k ''"
        subprocess.run(
            command + ["start", "-w", "-l", str(STORE / "postgres.log"), "-o", opts],
            env=env,
            check=True,
        )

        def stop():
            subprocess.run(command + ["stop", "-w", "-m", "fast"], env=env, check=False)

        atexit.register(stop)
    url = (
        "postgresql://nivra_local:"
        + secret.read_text(encoding="ascii").strip()
        + f"@127.0.0.1:{PORT}/"
    )
    # The bootstrap role is used solely inside this project's dedicated cluster.
    bootstrap = """
import os, psycopg
with psycopg.connect(os.environ["DATABASE_URL"],autocommit=True,connect_timeout=6) as db:
    if not db.execute("SELECT 1 FROM pg_database WHERE datname = 'nivra'").fetchone():
        db.execute("CREATE DATABASE nivra")
"""
    subprocess.run(
        [str(python), "-c", bootstrap],
        env={**env, "DATABASE_URL": url + "postgres"},
        check=True,
    )
    env["DATABASE_URL"] = url + "nivra"
