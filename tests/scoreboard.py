"""Drives whole scoreboard containers from outside, for the db and browser suites."""
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

import requests

TESTS = Path(__file__).resolve().parent
IMAGE = os.environ.get("IMAGE", "rfctf-scoreboard:latest")


def docker(*args, check=True, **kwargs):
    result = subprocess.run(["docker", *map(str, args)], capture_output=True, text=True, **kwargs)
    if check and result.returncode:
        raise AssertionError(f"docker {' '.join(map(str, args))}\n{result.stdout}{result.stderr}")
    return result


class Scoreboard:
    """One /data volume and the container that currently uses it."""

    def __init__(self):
        self.name = f"scoreboard-test-{uuid.uuid4().hex[:12]}"
        # In memory: creating a database waits for the disk hundreds of times.
        # Docker forgets such a volume once nothing uses it, hence the holder.
        docker("volume", "create", "--opt", "type=tmpfs", "--opt", "device=tmpfs", self.name)
        self.holder = f"{self.name}-data"
        docker(
            "run", "--detach", "--name", self.holder, "--volume", f"{self.name}:/data",
            "--init", "--no-healthcheck", "--entrypoint", "sleep", IMAGE, "infinity",
        )

    def run(self, image, *options, wait=True):
        """Starts a container of the image on the data, replacing the last one."""
        self.stop()
        docker(
            "run", "--detach", "--name", self.name, "--stop-timeout", 120,
            "--volume", f"{self.name}:/data", "--volume", f"{TESTS}:/tests:ro",
            "--publish", "127.0.0.1::8000", *options, image,
        )
        if wait:
            self.wait_healthy()
        return self

    def state(self):
        return json.loads(docker("inspect", "--format", "{{json .State}}", self.name).stdout)

    def wait_healthy(self, timeout=240):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.state()
            if not state["Running"]:
                raise AssertionError(f"the container stopped:\n{self.logs()[-6000:]}")
            if state["Health"]["Status"] == "healthy":
                port = docker("port", self.name, 8000).stdout.split(":")[-1].strip()
                self.url = f"http://127.0.0.1:{port}"
                return
            time.sleep(0.3)
        raise AssertionError(f"not healthy after {timeout}s:\n{self.logs()[-6000:]}")

    def wait_stopped(self, timeout=240):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.state()
            if not state["Running"]:
                return state["ExitCode"]
            time.sleep(0.3)
        raise AssertionError(f"still running after {timeout}s:\n{self.logs()[-6000:]}")

    def logs(self):
        result = docker("logs", self.name)
        return result.stdout + result.stderr

    def messages(self):
        return "\n".join(re.findall(r"^\[scoreboard\] .*", self.logs(), re.M))

    def exec(self, *command, check=True):
        return docker("exec", self.name, *command, check=check)

    def shell(self, script, check=True):
        prelude = ". /usr/local/lib/scoreboard/common.sh; load_secrets; "
        return self.exec("bash", "-c", prelude + script, check=check)

    def python(self, script, check=True):
        return self.shell(f"cd /opt/CTFd; as_ctfd python {script}", check=check)

    def on_data(self, image, script):
        """Runs a script on the data without starting the scoreboard."""
        return docker("run", "--rm", "--volume", f"{self.name}:/data", "--entrypoint", "bash", image, "-c", script).stdout

    def stop(self):
        docker("stop", "--time", 120, self.name, check=False)
        docker("rm", "--force", self.name, check=False)

    def remove(self):
        self.stop()
        docker("rm", "--force", self.holder, check=False)
        docker("volume", "rm", "--force", self.name)

    def inspect_db(self):
        return json.loads(self.python("/tests/db/inspect_db.py").stdout)

    def seed(self):
        self.python("/tests/db/seed.py")

    def standings(self):
        found = requests.get(f"{self.url}/api/v1/scoreboard", timeout=30).json()["data"]
        return [[team["name"], team["score"]] for team in found]


class Browser:
    """A logged-in user, without a real browser."""

    def __init__(self, url, name, password):
        self.url = url
        self.session = requests.Session()
        self.nonce = self._nonce(self.session.get(f"{url}/login", timeout=30))
        page = self.post("/login", name=name, password=password)
        assert "/login" not in page.url, f"{name} could not log in"
        self.nonce = self._nonce(page)

    @staticmethod
    def _nonce(page):
        return re.search(r"'csrfNonce': \"(\w+)\"", page.text).group(1)

    def get(self, path):
        return self.session.get(self.url + path, timeout=30)

    def post(self, path, **form):
        return self.session.post(self.url + path, data={"nonce": self.nonce, **form}, timeout=30)

    def api(self, method, path, body=None):
        # CTFd only looks for the token in the header when there is a JSON body
        if method != "GET" and body is None:
            body = {}
        return self.session.request(
            method, f"{self.url}/api/v1{path}", json=body, timeout=30, headers={"CSRF-Token": self.nonce}
        )
