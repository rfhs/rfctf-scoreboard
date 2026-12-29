"""What an admin sets on the VMs page."""
import pytest

from CTFd.models import Configs, db
from CTFd.plugins.rfctf_vms import settings
from CTFd.plugins.rfctf_vms.models import READY, VirtualMachine
from CTFd.plugins.rfctf_vms.poller import poll_once
from CTFd.utils import set_config

from .conftest import FakeAws, make_user

PAGE = "/admin/vms/settings"


def vm_of(user_id):
    db.session.remove()
    return VirtualMachine.query.filter_by(user_id=user_id).first()


def saved():
    db.session.remove()
    names = [setting.name for setting in settings.SETTINGS]
    return {c.key: c.value for c in Configs.query.filter(Configs.key.in_(names)).all() if c.value}


def save(admin, **changes):
    """Submits the whole form, as a browser does."""
    form = {setting.name: setting.value for setting in settings.SETTINGS}
    response = admin.post(PAGE, **{**form, **changes})
    db.session.remove()
    return response


def start(aws, player):
    player.post("/my-vm/start")
    requests = aws.requests()
    return requests[0] if requests else None


def test_what_is_set_is_sent(aws, game, player, admin):
    changes = {
        settings.IMAGE_ID: "ami-0aaaaaaaaaaaaaaaa",
        settings.INSTANCE_TYPE: "m7i.large",
        settings.DOMAIN: "other.example.com",
        settings.HOSTED_ZONE: "ZOTHER",
        settings.SSH_IMPORT_IDS: " gh:three\r\nlp:four, gh:five \r\n",
    }
    assert save(admin, **changes).status_code == 302
    page = admin.get("/admin/vms").text
    assert "Settings saved." in page
    assert 'value="ami-0aaaaaaaaaaaaaaaa"' in page
    create = start(aws, player)
    assert create["image-id"] == "ami-0aaaaaaaaaaaaaaaa"
    assert create["instance-type"] == "m7i.large"
    assert create["domain-name"] == "other.example.com"
    assert create["hosted-zone"] == "ZOTHER"
    assert create["ssh-import-ids"] == ["gh:three", "lp:four", "gh:five"]
    assert create["response-queue"] == aws.replies_url


def test_a_new_scoreboard_has_none(game, admin):
    values = {setting.name: setting.value for setting in settings.SETTINGS}
    assert values.pop(settings.REAP_HOURS) == "24"
    assert set(values.values()) == {""}
    page = admin.get("/admin/vms").text
    for setting in settings.SETTINGS:
        assert (f"{setting.label} is not set." in page) == (setting.required and not setting.default)


@pytest.mark.parametrize("ids, sent", (("", []), ("gh:one", ["gh:one"]), ("gh:a,gh:b lp:c", ["gh:a", "gh:b", "lp:c"])))
def test_ssh_accounts(aws, game, player, admin, ids, sent):
    assert save(admin, **{settings.SSH_IMPORT_IDS: ids}).status_code == 302
    assert start(aws, player)["ssh-import-ids"] == sent


@pytest.mark.parametrize(
    "name", (settings.IMAGE_ID, settings.INSTANCE_TYPE, settings.DOMAIN, settings.HOSTED_ZONE)
)
@pytest.mark.parametrize("value", (None, "bad value"))
def test_no_vm_starts_while_a_setting_is_missing_or_bad(aws, game, client, player, admin, name, value):
    running = client(make_user("running"))
    aws.answer(start(aws, running))
    poll_once(wait=0)
    before = settings.get(name)
    set_config(name, value)
    assert start(aws, player) is None
    assert vm_of(player.user_id) is None
    assert "set up yet" in player.get("/my-vm").text
    label = settings.BY_NAME[name].label
    assert f"{label} {'is not set' if value is None else 'should look like'}" in admin.get("/admin/vms").text

    # What is running can still be looked after
    running.post("/my-vm/restart")
    running.post("/my-vm/destroy")
    assert [r["action"] for r in aws.requests()] == ["reboot-host", "destroy-host"]

    set_config(name, before)
    assert "vm-problems" not in admin.get("/admin/vms").text
    assert start(aws, player)


@pytest.mark.parametrize(
    "name, value",
    (
        (settings.IMAGE_ID, "ami-123"),
        (settings.INSTANCE_TYPE, "large"),
        (settings.DOMAIN, ".contestant.example.com"),
        (settings.DOMAIN, "Example.com"),
        (settings.HOSTED_ZONE, "/hostedzone/Z123"),
        (settings.SSH_IMPORT_IDS, "gh:fine\nZeroChaos-"),
        (settings.SSH_IMPORT_IDS, "gh:$(reboot)"),
        (settings.SSH_IMPORT_IDS, "gh:-o"),
        (settings.REAP_HOURS, "-1"),
        (settings.REAP_HOURS, "soon"),
        (settings.SEND_QUEUE, "https://example.com/123456789012/a.fifo"),
        (settings.REPLY_QUEUE, "http://127.0.0.1:5000/123456789012/not-fifo"),
    ),
)
def test_a_bad_value_saves_nothing(aws, game, admin, name, value):
    other = settings.DOMAIN if name != settings.DOMAIN else settings.HOSTED_ZONE
    fine = {settings.DOMAIN: "fine.example.com", settings.HOSTED_ZONE: "ZFINE"}[other]
    before = saved()
    response = save(admin, **{name: value, other: fine})
    assert response.status_code == 400
    assert "Nothing was saved." in response.text
    assert f"{settings.BY_NAME[name].label} should look like" in response.text
    # What was typed isn't lost
    assert fine in response.text
    assert saved() == before


def test_real_queue_addresses_have_to_be_in_our_region(app, monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL")
    check = settings.BY_NAME[settings.REPLY_QUEUE].check
    check("https://sqs.us-east-1.amazonaws.com/123456789012/replies.fifo")
    for bad in (
        "https://sqs.us-west-2.amazonaws.com/123456789012/replies.fifo",
        "http://sqs.us-east-1.amazonaws.com/123456789012/replies.fifo",
        "https://sqs.us-east-1.amazonaws.com/123456789012/replies.fifo\n",
        "https://sqs.us-east-1.amazonaws.com/123456789012/$(reboot).fifo",
    ):
        with pytest.raises(settings.Invalid):
            check(bad)


def test_the_queues_turn_the_feature_on(aws, game, player, admin):
    queues = {settings.SEND_QUEUE: aws.requests_url, settings.REPLY_QUEUE: aws.replies_url}
    none = dict.fromkeys(queues, "")
    assert save(admin, **none).status_code == 302
    assert player.get("/my-vm").status_code == 404
    assert "/my-vm" not in player.get("/scoreboard").text

    assert save(admin, **queues).status_code == 302
    assert 'href="/my-vm"' in player.get("/scoreboard").text
    fqdn = aws.answer(start(aws, player))
    assert poll_once(wait=0) == 1
    assert fqdn in player.get("/my-vm").text


def test_the_queues_are_locked_while_there_are_vms(aws, game, player, admin):
    other = FakeAws()
    start(aws, player)
    for name, value in (
        (settings.SEND_QUEUE, other.requests_url),
        (settings.REPLY_QUEUE, other.replies_url),
        (settings.SEND_QUEUE, ""),
    ):
        response = save(admin, **{name: value})
        assert response.status_code == 400
        assert "be changed while there are VMs" in response.text
        assert settings.get(settings.SEND_QUEUE) == aws.requests_url
        assert settings.get(settings.REPLY_QUEUE) == aws.replies_url
    assert save(admin, **{settings.DOMAIN: "new.example.com"}).status_code == 302

    player.post("/my-vm/destroy")
    assert save(admin, **{settings.SEND_QUEUE: other.requests_url, settings.REPLY_QUEUE: other.replies_url}).status_code == 302
    assert start(other, player)


def test_vms_from_before_an_upgrade_can_be_looked_after(aws, game, player, admin):
    create = start(aws, player)
    set_config(settings.SEND_QUEUE, None)
    set_config(settings.REPLY_QUEUE, None)
    assert save(admin, **{settings.SEND_QUEUE: aws.requests_url, settings.REPLY_QUEUE: aws.replies_url}).status_code == 302
    aws.answer(create)
    poll_once(wait=0)
    assert vm_of(player.user_id).state == READY


@pytest.mark.parametrize("who", ("player", "visitor"))
def test_only_admins_change_settings(aws, game, client, player, who):
    before = saved()
    browser = player if who == "player" else client()
    response = browser.post(PAGE, **{settings.SSH_IMPORT_IDS: "gh:mallory"})
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    assert saved() == before


def test_settings_need_the_nonce(aws, game, admin):
    before = saved()
    form = {settings.SSH_IMPORT_IDS: "gh:mallory"}
    assert admin.http.post(PAGE, data=form).status_code == 403
    assert admin.post(PAGE, nonce="wrong", **form).status_code == 403
    assert saved() == before


def test_boots_are_counted(aws, game, player, admin):
    create = start(aws, player)
    assert vm_of(player.user_id).boots == 0
    aws.answer(create)
    poll_once(wait=0)
    assert vm_of(player.user_id).boots == 1

    player.post("/my-vm/restart")
    aws.requests()
    assert vm_of(player.user_id).boots == 1
    aws.answer(create)
    poll_once(wait=0)
    assert vm_of(player.user_id).boots == 2

    # Rebooted from inside the VM, twice before the poller looked
    aws.answer(create)
    aws.answer(create)
    poll_once(wait=0)
    vm = vm_of(player.user_id)
    assert (vm.boots, vm.state) == (4, READY)
    assert '<td class="vm-boots">4</td>' in admin.get("/admin/vms").text
    assert "boots" not in player.get("/my-vm").text.lower()

    # Neither of these says that this VM booted
    aws.reply(f"{create['transaction-id']},a.contestant.test,broken,192.0.2.1,us-east-1,i-0")
    aws.reply("00000000-0000-4000-8000-000000000000,a.contestant.test,working,192.0.2.1,us-east-1,i-0")
    poll_once(wait=0)
    assert vm_of(player.user_id).boots == 4

    player.post("/my-vm/destroy")
    aws.requests()
    start(aws, player)
    assert vm_of(player.user_id).boots == 0
