import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scoreboard import IMAGE, Scoreboard, docker  # noqa: E402

TEST_IMAGE = os.environ.get("TEST_IMAGE", "rfctf-scoreboard:test")


@pytest.fixture
def image():
    return IMAGE


@pytest.fixture
def board():
    board = Scoreboard()
    yield board
    # pytest shows this when the test failed
    print("\n".join(line for line in board.logs().splitlines() if '"GET /' not in line and "alembic" not in line))
    board.remove()


@pytest.fixture(scope="session")
def aws():
    """A fake AWS: options for a container that connect it, and the VM settings."""
    name = f"scoreboard-aws-{uuid.uuid4().hex[:12]}"
    docker("network", "create", name)
    docker(
        "run", "--detach", "--name", name, "--network", name, "--volume",
        f"{Path(__file__).resolve().parent}:/tests:ro", "--entrypoint", "bash", TEST_IMAGE, "-c",
        "/opt/moto/bin/moto_server -H 0.0.0.0 -p 5000 > /dev/null 2>&1 & "
        "until (exec 3<> /dev/tcp/127.0.0.1/5000) 2> /dev/null; do sleep 0.2; done; "
        "exec /opt/venv/bin/python /tests/fake_aws.py http://127.0.0.1:5000 test",
    )
    with subprocess.Popen(["docker", "logs", "--follow", name], stdout=subprocess.PIPE, text=True) as logs:
        assert logs.stdout.readline() == "ready\n"
        logs.kill()
    queues = f"http://{name}:5000/123456789012/test"
    options = [
        "--network", name,
        "--env", f"AWS_ENDPOINT_URL=http://{name}:5000",
        "--env", "AWS_ACCESS_KEY_ID=test",
        "--env", "AWS_SECRET_ACCESS_KEY=test",
    ]
    settings = {
        "rfctf_vm_request_queue": f"{queues}-queue.fifo",
        "rfctf_vm_reply_queue": f"{queues}-response.fifo",
        "rfctf_vm_image_id": "ami-0123456789abcdef0",
        "rfctf_vm_instance_type": "t3.large",
        "rfctf_vm_domain": "contestant.test",
        "rfctf_vm_hosted_zone": "Z0123456789",
        "rfctf_vm_ssh_import_ids": "gh:one",
        "rfctf_vm_reap_hours": "24",
    }
    yield SimpleNamespace(options=options, settings=settings)
    docker("rm", "--force", "--volumes", name)
    docker("network", "rm", name)
