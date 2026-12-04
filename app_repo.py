"""The app being shipped and each ticket's run folder. Where the app is (APP_DIR, by default ../shipkit), git in
it, running its tests, starting it on a free port, and the files each stage leaves for the next in runs/<ticket>/.
Code the agents write (the app, its tests) always runs with app_env(): no keys or tokens in its environment."""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")
APP_DIR = Path(os.environ.get("APP_DIR", HERE.parent / "shipkit")).resolve()
RUNS = Path(os.environ.get("RUNS_DIR", HERE / "runs")).resolve()
SAFE_NAMES = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "SYSTEMROOT", "PLAYWRIGHT_BROWSERS_PATH")
DEMO_PAYMENT_KEY = "pay_demo_4f9c2e"    # Shipkit's pretend payment key when it runs on a laptop; not a real secret


def app_env(**extra):
    """The environment for the app and its tests: only harmless names, never the model key or a GitHub token."""
    env = {name: os.environ[name] for name in SAFE_NAMES if name in os.environ}
    return {**env, "PYTHONDONTWRITEBYTECODE": "1", "SHIPKIT_PAYMENT_KEY": DEMO_PAYMENT_KEY, **extra}


def git(*args, cwd=None):
    """Run git in the app's repository and return its output."""
    done = subprocess.run(["git", *args], cwd=cwd or APP_DIR, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def tests_pass(folder=None, paths=("tests",)):
    """Run the app's tests in a folder: (True or False, pytest's last line, such as '27 passed in 1.31s')."""
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *paths],
                          cwd=folder or APP_DIR, capture_output=True, text=True, env=app_env())
    return done.returncode == 0, (done.stdout.strip().splitlines() or ["no output"])[-1]


def passed_count(summary):
    """27 from '27 passed in 1.31s'."""
    found = re.search(r"(\d+) passed", summary)
    return int(found.group(1)) if found else 0


@contextmanager
def running_app(folder=None):
    """The app on a free port with its own fresh database. Yields the address, such as http://127.0.0.1:5123."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = app_env(SHIPKIT_DB=str(Path(tempfile.mkdtemp()) / "run.db"))
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                              cwd=folder or APP_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError(f"the app did not start from {folder or APP_DIR}")
        yield f"http://127.0.0.1:{port}"
    finally:
        server.terminate()
        server.wait(timeout=10)


def run_dir(ticket):
    folder = RUNS / str(ticket)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def save(ticket, name, data):
    """Leave a stage's result for the next stage: runs/<ticket>/<name>.json."""
    (run_dir(ticket) / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def load(ticket, name):
    path = RUNS / str(ticket) / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else None
