import datetime
import re
import threading
import time

import pytest
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_ssh_private_key,
)

from CTFd.models import Users, db
from CTFd.plugins.rfctf_vms import service
from CTFd.plugins.rfctf_vms.models import VirtualMachine
from CTFd.plugins.rfctf_vms.poller import poll_once
from CTFd.utils import set_config

from .conftest import HOUR, make_user

pytestmark = pytest.mark.usefixtures("aws")

PHASES = ("before", "during", "after")
UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def vm_of(user_id):
    db.session.remove()
    return service.get(user_id)


def ready_vm(aws, user_id):
    """Gives the user a running VM and empties the queues."""
    service.start(user_id)
    (request,) = aws.requests()
    aws.answer(request)
    poll_once(wait=0)
    assert vm_of(user_id).ready


# --- Who may do what -------------------------------------------------------


@pytest.mark.parametrize("phase", PHASES)
def test_player_starts_only_during_the_game(aws, game, player, phase):
    game(phase)
    response = player.post("/my-vm/start")
    if phase == "during":
        assert response.status_code == 302
        assert vm_of(player.user_id).user_id == player.user_id
        assert len(aws.requests()) == 1
    else:
        assert response.status_code == 403
        assert vm_of(player.user_id) is None
        assert aws.requests() == []


@pytest.mark.parametrize("phase", PHASES)
def test_player_restarts_only_during_the_game(aws, game, player, phase):
    ready_vm(aws, player.user_id)
    game(phase)
    response = player.post("/my-vm/restart")
    if phase == "during":
        assert response.status_code == 302
        assert [r["action"] for r in aws.requests()] == ["reboot-host"]
    else:
        assert response.status_code == 403
        assert aws.requests() == []
        assert vm_of(player.user_id).ready


@pytest.mark.parametrize("phase", PHASES)
def test_player_destroys_own_vm_any_time(aws, game, player, phase):
    ready_vm(aws, player.user_id)
    game(phase)
    assert player.post("/my-vm/destroy").status_code == 302
    assert vm_of(player.user_id) is None
    assert [r["action"] for r in aws.requests()] == ["destroy-host"]


@pytest.mark.parametrize("phase", PHASES)
def test_player_sees_access_details_only_during_the_game(aws, game, player, phase):
    ready_vm(aws, player.user_id)
    vm = vm_of(player.user_id)
    fqdn, key = vm.fqdn, vm.private_key
    game(phase)
    page = player.get("/my-vm")
    download = player.get("/my-vm/key")
    assert page.status_code == 200
    if phase == "during":
        for port in (2201, 2202, 2203, 2204):
            assert f"ssh -i RFCTF_Key root@{fqdn} -p {port}" in page.text
        assert download.status_code == 200
        assert download.text == key.rstrip("\n") + "\n"
        assert "RFCTF_Key" in download.headers["Content-Disposition"]
    else:
        assert fqdn not in page.text
        assert download.status_code == 403
        assert "PRIVATE KEY" not in download.text


@pytest.mark.parametrize("phase", PHASES)
def test_admin_does_everything_any_time(aws, game, admin, phase):
    other = make_user("other")
    game(phase)
    for start, user_id, base in (
        (lambda: admin.post("/admin/vms/start", user="other"), other, f"/admin/vms/{other}"),
        (lambda: admin.post("/my-vm/start"), admin.user_id, "/my-vm"),
    ):
        assert start().status_code == 302
        (request,) = aws.requests()
        assert (request["action"], request["scoreboard-uid"]) == ("create-host", str(user_id))
        fqdn = aws.answer(request)
        poll_once(wait=0)

        assert fqdn in admin.get("/admin/vms").text
        assert "PRIVATE KEY" in admin.get(f"{base}/key").text
        assert admin.post(f"{base}/restart").status_code == 302
        assert admin.post(f"{base}/destroy").status_code == 302
        assert [r["action"] for r in aws.requests()] == ["reboot-host", "destroy-host"]
        assert vm_of(user_id) is None


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("who", ("player", "visitor"))
def test_only_admins_reach_the_admin_pages(aws, game, client, player, phase, who):
    victim = make_user("victim")
    ready_vm(aws, victim)
    game(phase)
    browser = player if who == "player" else client()
    for method, path, form in (
        ("get", "/admin/vms", {}),
        ("get", f"/admin/vms/{victim}/key", {}),
        ("post", "/admin/vms/start", {"user": who}),
        ("post", f"/admin/vms/{victim}/restart", {}),
        ("post", f"/admin/vms/{victim}/destroy", {}),
        ("post", "/admin/vms/destroy-all", {}),
    ):
        response = getattr(browser, method)(path, **form)
        assert response.status_code == 302, path
        assert "/login" in response.headers["Location"], path
        assert "PRIVATE KEY" not in response.text
    assert aws.requests() == []
    assert vm_of(victim).ready
    assert VirtualMachine.query.count() == 1


def test_visitors_are_sent_to_the_login_page(aws, game, client):
    visitor = client()
    for response in (
        visitor.get("/my-vm"),
        visitor.get("/my-vm/key"),
        visitor.post("/my-vm/start"),
        visitor.post("/my-vm/destroy"),
    ):
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]
    assert aws.requests() == []


def test_a_player_only_ever_gets_their_own_vm(aws, game, client):
    """IDs whose digits run together, like the old tokens' flaw: 1 and 12."""
    first, second = make_user("first", id=1001), make_user("second", id=10012)
    ready_vm(aws, first)
    ready_vm(aws, second)
    key = vm_of(second).private_key.strip()
    intruder = client(second)
    for extra in (f"?uid={first}", f"?user_id={first}", f"/{first}"):
        response = intruder.get(f"/my-vm/key{extra}")
        assert response.status_code == 404 or response.text.strip() == key
    intruder.post("/my-vm/destroy", uid=first, user_id=first, user="first")
    assert [r["scoreboard-uid"] for r in aws.requests()] == [str(second)]
    assert vm_of(first).ready


def test_requests_without_the_csrf_nonce_are_refused(aws, game, player, admin):
    ready_vm(aws, player.user_id)
    for browser, path in (
        (player, "/my-vm/start"),
        (player, "/my-vm/destroy"),
        (admin, f"/admin/vms/{player.user_id}/destroy"),
        (admin, "/admin/vms/destroy-all"),
    ):
        assert browser.http.post(path).status_code == 403
        assert browser.post(path, nonce="wrong").status_code == 403
    assert vm_of(player.user_id).ready
    assert aws.requests() == []


def test_actions_need_a_post(aws, game, player, admin):
    ready_vm(aws, player.user_id)
    assert player.get("/my-vm/destroy").status_code in (404, 405)
    assert admin.get(f"/admin/vms/{player.user_id}/destroy").status_code in (404, 405)
    assert vm_of(player.user_id).ready


def test_unverified_players_cannot_start(aws, game, client):
    unverified = client(make_user("unverified", verified=False))
    response = unverified.post("/my-vm/start")
    assert "/confirm" in response.headers["Location"]
    assert aws.requests() == []


def test_banned_players_cannot_start(aws, game, client):
    assert client(make_user("banned", banned=True)).post("/my-vm/start").status_code == 403
    assert aws.requests() == []


def test_everything_is_gone_when_no_queues_are_configured(app, game, player, admin):
    app.config["RFCTF_SQS_SEND_URL"] = None
    assert player.get("/my-vm").status_code == 404
    assert player.post("/my-vm/start").status_code == 404
    assert admin.get("/admin/vms").status_code == 404


# --- The life of a VM ------------------------------------------------------


def test_lifecycle_and_message_formats(aws, game, player):
    player.post("/my-vm/start")
    (create,) = aws.requests()
    assert list(create) == [
        "transaction-id",
        "hostname",
        "action",
        "sshpubkey",
        "scoreboard-uid",
    ]
    assert UUID.fullmatch(create["transaction-id"])
    assert re.fullmatch(r"[a-z]+-[a-z]+", create["hostname"])
    assert create["action"] == "create-host"
    assert create["scoreboard-uid"] == str(player.user_id)
    kind, blob, comment = create["sshpubkey"].split(" ")
    assert (kind, comment) == ("ssh-ed25519", f"player@{create['hostname']}")
    assert "being created" in player.get("/my-vm").text

    # The key the player downloads fits the one AWS was given
    private = load_ssh_private_key(player.get("/my-vm/key").data, None)
    public = private.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH)
    assert public.decode() == f"{kind} {blob}"

    fqdn = aws.answer(create)
    assert poll_once(wait=0) == 1
    assert aws.replies_left() == 0
    assert fqdn in player.get("/my-vm").text

    same_vm = {
        "transaction-id": create["transaction-id"],
        "hostname": create["hostname"],
        "scoreboard-uid": str(player.user_id),
    }
    player.post("/my-vm/restart")
    (reboot,) = aws.requests()
    assert reboot == {**same_vm, "action": "reboot-host"}
    assert "restarting" in player.get("/my-vm").text
    aws.answer(reboot)
    poll_once(wait=0)
    assert fqdn in player.get("/my-vm").text

    player.post("/my-vm/destroy")
    (destroy,) = aws.requests()
    assert destroy == {**same_vm, "action": "destroy-host"}
    assert "have a VM" in player.get("/my-vm").text

    # And a new one is really new
    player.post("/my-vm/start")
    (again,) = aws.requests()
    assert again["transaction-id"] != create["transaction-id"]
    assert again["sshpubkey"] != create["sshpubkey"]


def test_starting_twice_gives_one_vm(aws, game, player):
    player.post("/my-vm/start")
    player.post("/my-vm/start")
    assert "already has a VM" in player.get("/my-vm").text
    assert len(aws.requests()) == 1


def test_starting_at_the_same_moment_gives_one_vm(app, aws, game):
    user_id = make_user("racer")
    barrier = threading.Barrier(6)
    results = []

    def click():
        with app.app_context():
            barrier.wait()
            try:
                service.start(user_id)
                results.append("started")
            except service.VmError:
                results.append("refused")
            finally:
                db.session.remove()

    threads = [threading.Thread(target=click) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["refused"] * 5 + ["started"]
    assert len(aws.requests()) == 1


def test_restart_waits_until_the_vm_exists(aws, game, player):
    player.post("/my-vm/restart")
    assert "no VM to restart" in player.get("/my-vm").text
    player.post("/my-vm/start")
    aws.requests()
    player.post("/my-vm/restart")
    assert "still being created" in player.get("/my-vm").text
    assert aws.requests() == []


def test_destroy_while_it_is_being_created(aws, game, player):
    player.post("/my-vm/start")
    (create,) = aws.requests()
    player.post("/my-vm/destroy")
    assert [r["transaction-id"] for r in aws.requests()] == [create["transaction-id"]]

    # The late reply must not bring it back
    aws.answer(create)
    poll_once(wait=0)
    assert aws.replies_left() == 0
    assert vm_of(player.user_id) is None


@pytest.mark.parametrize("action", ("start", "restart", "destroy"))
def test_nothing_changes_when_aws_fails(app, aws, game, player, action):
    if action != "start":
        ready_vm(aws, player.user_id)
    app.config["RFCTF_SQS_SEND_URL"] = "http://127.0.0.1:5000/123456789012/missing.fifo"
    assert player.post(f"/my-vm/{action}").status_code == 302
    assert "try again" in player.get("/my-vm").text
    vm = vm_of(player.user_id)
    assert vm is None if action == "start" else vm.ready

    app.config["RFCTF_SQS_SEND_URL"] = aws.requests_url
    player.post(f"/my-vm/{action}")
    assert len(aws.requests()) == 1


@pytest.mark.parametrize(
    "reply",
    (
        "",
        "nonsense",
        "{tx},host.test",
        "{tx},host.test,failed,192.0.2.1,us-east-1,i-0123",
        '{tx},"><script>alert(1)</script>,working,192.0.2.1,us-east-1,i-0123',
        "{tx},host.test -oProxyCommand=x,working,192.0.2.1,us-east-1,i-0123",
    ),
)
def test_bad_replies_change_nothing(aws, game, player, reply):
    service.start(player.user_id)
    (create,) = aws.requests()
    body = reply.format(tx=create["transaction-id"])
    if body:
        aws.reply(body)
        poll_once(wait=0)
        # Left for AWS to move to the dead letter queue
        assert aws.replies_left() == 1
    else:
        with pytest.raises(service.BadReply):
            service.handle_reply(body)
    assert vm_of(player.user_id).state == "provisioning"


def test_good_replies_are_handled_next_to_bad_ones(aws, game):
    users = [make_user(f"user{i}") for i in range(12)]
    for user_id in users:
        service.start(user_id)
    aws.reply("nonsense")
    requests = aws.requests()
    assert len(requests) == 12
    for request in requests:
        aws.answer(request)
        aws.answer(request)
    while poll_once(wait=0):
        pass
    assert all(vm_of(user_id).ready for user_id in users)
    assert aws.replies_left() == 1


def test_vm_started_while_the_poller_waits(app, aws, game):
    user_id = make_user("late")
    service.reap()
    assert VirtualMachine.query.count() == 0  # the poller's view from before

    def start_and_answer():
        with app.app_context():
            time.sleep(0.5)
            service.start(user_id)
            aws.answer(aws.requests()[0])
            db.session.remove()

    other = threading.Thread(target=start_and_answer)
    other.start()
    assert poll_once(wait=10) == 1
    other.join()
    assert vm_of(user_id).ready


def test_a_deleted_users_vm_can_still_be_destroyed(aws, game, admin):
    user_id = make_user("leaver")
    ready_vm(aws, user_id)
    assert admin.api("DELETE", f"/users/{user_id}").status_code == 200
    assert Users.query.get(user_id) is None
    assert f"deleted user {user_id}" in admin.get("/admin/vms").text
    admin.post(f"/admin/vms/{user_id}/destroy")
    assert [r["scoreboard-uid"] for r in aws.requests()] == [str(user_id)]


def test_admin_starts_by_name_or_id(aws, game, admin):
    ana, digits = make_user("ana"), make_user("12345")
    admin.post("/admin/vms/start", user=" ana ")
    assert vm_of(ana)
    admin.post("/admin/vms/start", user="12345")
    assert vm_of(digits)
    admin.post("/admin/vms/start", user=str(admin.user_id))
    assert vm_of(admin.user_id)
    admin.post("/admin/vms/start", user="nobody")
    assert "no user" in admin.get("/admin/vms").text
    assert VirtualMachine.query.count() == 3


def test_admin_destroys_all(aws, game, admin):
    users = [make_user(f"user{i}") for i in range(3)]
    for user_id in users:
        ready_vm(aws, user_id)
    admin.post("/admin/vms/destroy-all")
    assert "Destroyed 3 VMs" in admin.get("/admin/vms").text
    assert sorted(r["scoreboard-uid"] for r in aws.requests()) == sorted(map(str, users))
    assert VirtualMachine.query.count() == 0


# --- Cleaning up after the game --------------------------------------------


def started_at(user_id, when):
    service.start(user_id)
    service.get(user_id).requested_at = when
    db.session.commit()


def test_reaped_24_hours_after_the_end(aws, game):
    end = datetime.datetime(2026, 8, 9, 18)
    set_config("end", int(end.replace(tzinfo=datetime.timezone.utc).timestamp()))
    during, between = make_user("during"), make_user("between")
    started_at(during, end - datetime.timedelta(hours=2))
    started_at(between, end + datetime.timedelta(hours=2))
    aws.requests()

    for hours in (-1, 0, 23.99):
        assert service.reap(end + datetime.timedelta(hours=hours)) == (0, 0)
    assert VirtualMachine.query.count() == 2

    assert service.reap(end + datetime.timedelta(hours=24)) == (1, 0)
    assert [r["scoreboard-uid"] for r in aws.requests()] == [str(during)]
    # One an admin started since then belongs to the next event
    assert vm_of(between)
    assert service.reap(end + datetime.timedelta(days=60)) == (0, 0)

    # and goes when that one is over
    next_end = end + datetime.timedelta(days=90)
    set_config("end", int(next_end.replace(tzinfo=datetime.timezone.utc).timestamp()))
    assert service.reap(next_end + datetime.timedelta(hours=25)) == (1, 0)


def test_reaping_retries_after_a_failure(app, aws, game):
    now = datetime.datetime.utcnow()
    set_config("end", int(time.time()) - 25 * HOUR)
    started_at(make_user("left"), now - datetime.timedelta(hours=30))
    aws.requests()
    app.config["RFCTF_SQS_SEND_URL"] = "http://127.0.0.1:5000/123456789012/missing.fifo"
    assert service.reap() == (0, 1)
    app.config["RFCTF_SQS_SEND_URL"] = aws.requests_url
    assert service.reap() == (1, 0)


def test_never_reaped_without_an_end_time(aws, app):
    set_config("end", None)
    service.start(make_user("early"))
    assert service.reap(datetime.datetime(2099, 1, 1)) == (0, 0)


def test_the_delay_can_be_changed(app, aws, game):
    set_config("end", int(time.time()) - 2 * HOUR)
    started_at(make_user("left"), datetime.datetime.utcnow() - datetime.timedelta(hours=3))
    app.config["RFCTF_VM_REAP_HOURS"] = 1
    try:
        assert service.reap() == (1, 0)
    finally:
        app.config["RFCTF_VM_REAP_HOURS"] = 24
