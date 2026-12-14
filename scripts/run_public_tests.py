"""Run the given public tests (tests/public) against a live service.

If a service already answers at BASE_URL (for example one started with `make run`), the tests use
it. Otherwise this script starts one on PUBLIC_TEST_PORT (default 8765) against DATABASE_URL, waits
until /healthz answers, runs the tests and stops the server, even on Ctrl-C.

    python scripts/run_public_tests.py [extra pytest args...]
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTUP_TIMEOUT_SECONDS = 30


def is_healthy(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/healthz", timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def start_server(port: int, log_path: Path) -> subprocess.Popen:
    command = [sys.executable, "-m", "uvicorn", "--factory", "app.main:create_app",
               "--host", "127.0.0.1", "--port", str(port), "--no-access-log"]
    log = open(log_path, "w")
    return subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)


def wait_until_healthy(base_url: str, server: subprocess.Popen) -> bool:
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if server.poll() is not None:
            return False
        if is_healthy(base_url):
            return True
        time.sleep(0.25)
    return False


def run_pytest(base_url: str, extra_args: list[str]) -> int:
    env = {**os.environ, "BASE_URL": base_url}
    return subprocess.call([sys.executable, "-m", "pytest", "tests/public", *extra_args], cwd=ROOT, env=env)


def main() -> int:
    if not os.environ.get("DATABASE_URL"):
        print("DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2

    existing = os.environ.get("BASE_URL", "").rstrip("/")
    if existing and is_healthy(existing):
        print(f"Using the service already running at {existing}")
        return run_pytest(existing, sys.argv[1:])

    port = int(os.environ.get("PUBLIC_TEST_PORT", "8765"))
    base_url = f"http://127.0.0.1:{port}"
    log_path = Path(tempfile.gettempdir()) / f"schoolsync-public-tests-{port}.log"
    print(f"Starting the service on {base_url} (logs: {log_path})")
    server = start_server(port, log_path)
    try:
        if not wait_until_healthy(base_url, server):
            print(f"The service did not become healthy; see {log_path}", file=sys.stderr)
            return 1
        return run_pytest(base_url, sys.argv[1:])
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    sys.exit(main())
