"""The run-scoreboard script, with its own data directory, name and port."""
import json
import os
import socket
import subprocess
import uuid
from pathlib import Path

import pytest
import requests

from scoreboard import IMAGE, TESTS, docker

SCRIPT = TESTS.parent / "run-scoreboard"
OLD = os.environ.get("OLD_IMAGES", "rfctf-scoreboard:from-3.8.4").split()[-1]


@pytest.fixture
def run(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    name = f"scoreboard-test-{uuid.uuid4().hex[:12]}"
    (tmp_path / "data").mkdir()
    (tmp_path / "scoreboard.env").write_text("WORKERS=1\nREVERSE_PROXY=true\n")

    def run(*arguments, image=IMAGE, check=True):
        environment = {
            **os.environ,
            "SCOREBOARD_IMAGE": image,
            "SCOREBOARD_DATA": str(tmp_path / "data"),
            "SCOREBOARD_ENV": str(tmp_path / "scoreboard.env"),
            "SCOREBOARD_PORT": f"127.0.0.1:{port}",
            "SCOREBOARD_NAME": name,
        }
        result = subprocess.run([SCRIPT, *arguments], env=environment, capture_output=True, text=True)
        assert not check or result.returncode == 0, result.stdout + result.stderr
        return result

    run.name = name
    run.url = f"http://127.0.0.1:{port}"
    yield run
    docker("rm", "--force", name, check=False)
    # Only root in a container may delete what the scoreboard wrote
    docker("run", "--rm", "--volume", f"{tmp_path}:/tmp/cleanup", "--entrypoint", "rm", IMAGE, "-rf", "/tmp/cleanup/data")


def version(run):
    return docker("exec", run.name, "cat", "/data/version").stdout


def users(run):
    return docker(
        "exec", run.name, "bash", "-c",
        ". /usr/local/lib/scoreboard/common.sh; db -sN ctfd -e \"SELECT COUNT(*) FROM users\"",
    ).stdout.strip()


def test_start_rehearse_upgrade_and_go_back(run, tmp_path):
    run(image=OLD)
    assert requests.get(f"{run.url}/healthcheck", timeout=10).status_code == 200
    docker("cp", TESTS / "db" / "seed.py", f"{run.name}:/tmp/seed.py")
    docker("exec", run.name, "bash", "-c", ". /usr/local/lib/scoreboard/common.sh; load_secrets; as_ctfd python /tmp/seed.py")
    old_version, old_users = version(run), users(run)

    assert "works on this data" in run("--rehearse", IMAGE).stdout
    # The live one was not touched, and nothing is left of the rehearsal
    assert version(run) == old_version
    assert docker("exec", run.name, "ls", "/data/backups").stdout == ""
    assert "rehearsal" not in docker("ps", "--all", "--format", "{{.Names}}").stdout
    assert f"{run.name}-rehearsal" not in docker("volume", "ls", "--quiet").stdout

    run()
    assert version(run) != old_version
    assert users(run) == old_users
    settings = json.loads(docker("inspect", run.name).stdout)[0]["HostConfig"]
    assert settings["RestartPolicy"]["Name"] == "unless-stopped"
    assert [b["HostIp"] for b in settings["PortBindings"]["8000/tcp"]] == ["127.0.0.1"]
    assert not settings["Privileged"]

    backup = docker("exec", run.name, "ls", "/data/backups").stdout.strip()
    refused = run(image=OLD, check=False)
    assert refused.returncode != 0 and "newer than this image's" in refused.stderr
    run("--restore", backup, image=OLD)
    assert version(run) == old_version
    assert users(run) == old_users


def test_a_failing_rehearsal_says_so(run, tmp_path):
    run()
    broken = f"{run.name}-broken"
    subprocess.run(
        ["docker", "build", "--quiet", "--tag", broken, "-"],
        input=f"FROM {IMAGE}\nRUN sed -i 's/IMAGE_VERSION=.*/IMAGE_VERSION=9-broken/' /etc/scoreboard/version && ln -sf /bin/false /usr/bin/mariadb-upgrade\n",
        text=True, check=True, capture_output=True,
    )
    try:
        result = run("--rehearse", broken, check=False)
        assert result.returncode != 0 and "FAILED on a copy" in result.stderr
        assert requests.get(f"{run.url}/healthcheck", timeout=10).status_code == 200
    finally:
        docker("rmi", "--force", broken)


def test_it_needs_settings(run, tmp_path):
    (tmp_path / "scoreboard.env").unlink()
    result = run(check=False)
    assert result.returncode != 0 and "copy scoreboard.env.example" in result.stderr
