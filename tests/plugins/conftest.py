import http.server
import json
import os
import threading
import time
import uuid

import boto3
import pytest
from sqlalchemy.engine.url import make_url

WORKER = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
HOUR = 3600


class FakeDiscord:
    """Takes webhook posts. mode is "ok", "error" or "hang"."""

    def __init__(self):
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.messages.append(json.loads(body)["embeds"][0]["description"])
                fake.arrived.set()
                if fake.mode == "hang":
                    fake.release.wait(30)
                self.send_response(500 if fake.mode == "error" else 200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/webhook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.reset()

    def reset(self):
        self.mode = "ok"
        self.messages = []
        self.arrived = threading.Event()
        self.release = threading.Event()

    def wait(self, count, timeout=5):
        deadline = time.monotonic() + timeout
        while len(self.messages) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.messages


DISCORD = FakeDiscord()

# The plugins read these when they load
os.environ.update(
    AWS_ENDPOINT_URL="http://127.0.0.1:5000",
    AWS_ACCESS_KEY_ID="test",
    AWS_SECRET_ACCESS_KEY="test",
    AWS_REGION="us-east-1",
    DISCORD_WEBHOOK_URL=DISCORD.url,
    DISCORD_WEBHOOK_LIMIT="2",
    DISCORD_WEBHOOK_MESSAGE="{team}|{user}|{fsolves}|{challenge}",
    DISCORD_WEBHOOK_CHALL="yes",
)


class FakeAws:
    """Stands in for the Lambda and the VMs it starts."""

    def __init__(self):
        self.sqs = boto3.client(
            "sqs", endpoint_url=os.environ["AWS_ENDPOINT_URL"], region_name="us-east-1"
        )
        name = uuid.uuid4().hex
        self.requests_url, self.replies_url = (
            self.sqs.create_queue(
                QueueName=f"{name}-{kind}.fifo",
                Attributes={"FifoQueue": "true", "VisibilityTimeout": "600"},
            )["QueueUrl"]
            for kind in ("queue", "response")
        )

    def requests(self):
        """Takes the waiting requests out of the queue."""
        found = []
        while True:
            messages = self.sqs.receive_message(
                QueueUrl=self.requests_url, MaxNumberOfMessages=10
            ).get("Messages", [])
            if not messages:
                return found
            for message in messages:
                found.append(json.loads(message["Body"]))
                self.sqs.delete_message(
                    QueueUrl=self.requests_url, ReceiptHandle=message["ReceiptHandle"]
                )

    def reply(self, body):
        self.sqs.send_message(
            QueueUrl=self.replies_url,
            MessageBody=body,
            MessageGroupId=str(uuid.uuid4()),
            MessageDeduplicationId=str(uuid.uuid4()),
        )

    def answer(self, request):
        fqdn = f"{request['hostname']}.{request.get('domain-name', 'contestant.test')}"
        self.reply(
            f"{request['transaction-id']},{fqdn},working,192.0.2.1,us-east-1,i-0123"
        )
        return fqdn

    def replies_left(self):
        """Replies nobody has deleted, whether they were read or not."""
        attributes = self.sqs.get_queue_attributes(
            QueueUrl=self.replies_url, AttributeNames=["All"]
        )["Attributes"]
        return int(attributes["ApproximateNumberOfMessages"]) + int(
            attributes["ApproximateNumberOfMessagesNotVisible"]
        )


def create_scoreboard():
    from CTFd import create_app
    from CTFd.config import TestingConfig

    class Config(TestingConfig):
        SAFE_MODE = False
        CACHE_TYPE = "redis"
        CACHE_REDIS_URL = f"redis://127.0.0.1:6379/{int(WORKER[2:]) + 1}"
        SQLALCHEMY_DATABASE_URI = str(
            make_url(TestingConfig.SQLALCHEMY_DATABASE_URI).set(
                database=f"scoreboard_{WORKER}"
            )
        ).replace("***", "ctfd")

    return create_app(Config)


# Created before the test modules are collected, because parts of CTFd can only
# be imported once there is an app. pytest-xdist's own process needs none.
SCOREBOARD = create_scoreboard() if "PYTEST_XDIST_WORKER" in os.environ else None


@pytest.fixture
def app():
    from CTFd.cache import cache
    from CTFd.models import db
    from CTFd.utils import set_config

    DISCORD.reset()
    with SCOREBOARD.app_context():
        db.session.remove()
        with db.engine.begin() as connection:
            connection.execute("SET FOREIGN_KEY_CHECKS=0")
            for (table,) in connection.execute("SHOW TABLES").fetchall():
                if table != "alembic_version":
                    connection.execute(f"DELETE FROM `{table}`")
            connection.execute("SET FOREIGN_KEY_CHECKS=1")
        cache.clear()
        for key, value in {
            "setup": True,
            "ctf_name": "RFCTF",
            "ctf_theme": "rfhstheme",
            "user_mode": "users",
            "challenge_visibility": "private",
            "score_visibility": "public",
            "account_visibility": "public",
            "registration_visibility": "public",
            "verify_emails": True,
        }.items():
            set_config(key, value)
        yield SCOREBOARD
        DISCORD.release.set()
        db.session.remove()


@pytest.fixture
def aws(app):
    from CTFd.utils import set_config

    fake = FakeAws()
    for key, value in {
        "rfctf_vm_request_queue": fake.requests_url,
        "rfctf_vm_reply_queue": fake.replies_url,
        "rfctf_vm_image_id": "ami-0123456789abcdef0",
        "rfctf_vm_instance_type": "t3.large",
        "rfctf_vm_domain": "contestant.test",
        "rfctf_vm_hosted_zone": "Z0123456789",
        "rfctf_vm_ssh_import_ids": "gh:one\ngh:two-",
    }.items():
        set_config(key, value)
    return fake


@pytest.fixture
def discord(app):
    app.config["DISCORD_WEBHOOK_URL"] = DISCORD.url
    return DISCORD


def set_phase(phase):
    """Moves the game's start and end around the present."""
    from CTFd.utils import set_config

    now = int(time.time())
    start, end = {
        "before": (now + HOUR, now + 2 * HOUR),
        "during": (now - HOUR, now + HOUR),
        "after": (now - 2 * HOUR, now - HOUR),
    }[phase]
    set_config("start", start)
    set_config("end", end)


@pytest.fixture
def game(app):
    set_phase("during")
    return set_phase


def make_user(name, admin=False, verified=True, **fields):
    from CTFd.models import Admins, Users, db

    user = (Admins if admin else Users)(
        name=name,
        email=f"{name}@example.com",
        password="password",
        type="admin" if admin else "user",
        verified=verified,
        hidden=admin,
        **fields,
    )
    db.session.add(user)
    db.session.commit()
    return user.id


class Client:
    """A browser: follows no redirects and sends the CSRF nonce with forms."""

    def __init__(self, app, user_id=None):
        from CTFd.models import Users
        from CTFd.utils.security.signing import hmac

        self.http = app.test_client()
        self.user_id = user_id
        self.http.get("/login")
        with self.http.session_transaction() as session:
            self.nonce = session["nonce"]
            if user_id is not None:
                session["id"] = user_id
                session["hash"] = hmac(Users.query.get(user_id).password)

    def get(self, path):
        return self.http.get(path)

    def post(self, path, **form):
        return self.http.post(path, data={"nonce": self.nonce, **form})

    def api(self, method, path, body=None):
        return self.http.open(
            f"/api/v1{path}",
            method=method,
            json=body or {},
            headers={"CSRF-Token": self.nonce},
        )

    def solve(self, challenge_id, flag="flag"):
        return self.api(
            "POST",
            "/challenges/attempt",
            {"challenge_id": challenge_id, "submission": flag},
        )


@pytest.fixture
def client(app):
    return lambda user_id=None: Client(app, user_id)


@pytest.fixture
def admin(app):
    return Client(app, make_user("admin", admin=True))


@pytest.fixture
def player(app):
    return Client(app, make_user("player"))


def make_challenge(admin, name="chal", state="visible", bonuses=None, type=None, **fields):
    data = {
        "name": name,
        "category": "rf",
        "description": "tune in",
        "value": 100,
        "state": state,
        "type": type or ("standard" if bonuses is None else "firstblood"),
        **fields,
    }
    for index, bonus in enumerate(bonuses or []):
        data[f"first_blood_bonus[{index}]"] = bonus
    response = admin.api("POST", "/challenges", data)
    assert response.status_code == 200, response.data
    challenge_id = response.get_json()["data"]["id"]
    response = admin.api(
        "POST",
        "/flags",
        {"challenge_id": challenge_id, "type": "static", "content": "flag"},
    )
    assert response.status_code == 200, response.data
    return challenge_id
