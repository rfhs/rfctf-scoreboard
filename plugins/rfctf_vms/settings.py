"""What an admin sets on the VMs page. It is kept in CTFd's config table."""
import os
import re
from typing import Callable, NamedTuple

from flask import current_app

from CTFd.utils import get_config, set_config

SEND_QUEUE = "rfctf_vm_request_queue"
REPLY_QUEUE = "rfctf_vm_reply_queue"
IMAGE_ID = "rfctf_vm_image_id"
INSTANCE_TYPE = "rfctf_vm_instance_type"
DOMAIN = "rfctf_vm_domain"
HOSTED_ZONE = "rfctf_vm_hosted_zone"
SSH_IMPORT_IDS = "rfctf_vm_ssh_import_ids"
REAP_HOURS = "rfctf_vm_reap_hours"


class Invalid(ValueError):
    """The message completes "<label> ..."."""


def _like(pattern, example):
    def check(value):
        if not re.fullmatch(pattern, value):
            raise Invalid(f"should look like {example}")

    return check


def _queue(value):
    region = current_app.config["AWS_REGION"]
    base = os.environ.get("AWS_ENDPOINT_URL") or f"https://sqs.{region}.amazonaws.com"
    _like(
        re.escape(base.rstrip("/")) + r"/[0-9]{12}/[A-Za-z0-9_-]{1,75}\.fifo",
        f"{base.rstrip('/')}/123456789012/name.fifo",
    )(value)


def split_ids(value):
    return [name for name in re.split(r"[\s,]+", value) if name]


def _ssh_import_ids(value):
    for name in split_ids(value):
        _like(r"(gh|lp):[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}", f"gh:name or lp:name, not {name!r}")(name)


class Setting(NamedTuple):
    name: str
    label: str
    help: str
    check: Callable
    required: bool = True
    default: str = ""

    @property
    def value(self):
        # get_config() makes numbers of what looks like one
        value = get_config(self.name)
        return ("" if value is None else str(value).strip()) or self.default


SETTINGS = [
    Setting(IMAGE_ID, "AMI", "The image new VMs start from.", _like(r"ami-([0-9a-f]{8}|[0-9a-f]{17})", "ami-0123456789abcdef0")),
    Setting(INSTANCE_TYPE, "VM size", "The EC2 instance type. It decides what each VM costs.", _like(r"[a-z0-9-]+\.[a-z0-9-]+", "t3.large")),
    Setting(DOMAIN, "Domain", "VMs are named <words>.<domain>.", _like(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", "contestant.example.com")),
    Setting(HOSTED_ZONE, "Route 53 zone", "The ID of the hosted zone that domain is in.", _like(r"Z[A-Z0-9]{1,31}", "Z0123456789ABCDEFGHIJ")),
    Setting(
        SSH_IMPORT_IDS,
        "SSH keys to import",
        "One account per line: gh:name for GitHub, lp:name for Launchpad. Their keys get root on new VMs and in every container on them. If this is empty, nobody but the contestant can log in.",
        _ssh_import_ids,
        required=False,
    ),
    Setting(REAP_HOURS, "Cleanup hours", "How many hours after the game's end a VM deletes itself. Each VM is told when it is created: changing this, or the game's end, doesn't affect VMs that already exist.", _like(r"[0-9]{1,4}(\.[0-9]{1,2})?", "24"), default="24"),
    Setting(SEND_QUEUE, "Request queue", "The SQS queue the Lambda reads. Can't be changed while there are VMs.", _queue),
    Setting(REPLY_QUEUE, "Reply queue", "The SQS queue VMs report to. No other scoreboard may read it. Can't be changed while there are VMs.", _queue),
]
BY_NAME = {setting.name: setting for setting in SETTINGS}
QUEUES = (SEND_QUEUE, REPLY_QUEUE)


def get(name):
    return BY_NAME[name].value


def problems():
    """Why no VM can be started, for admins."""
    found = []
    for setting in SETTINGS:
        if setting.value:
            try:
                setting.check(setting.value)
            except Invalid as error:
                found.append(f"{setting.label} {error}.")
        elif setting.required:
            found.append(f"{setting.label} is not set.")
    return found


def save(values, queues_locked):
    """Saves all of them, or none if there is anything wrong. Returns what is."""
    errors = []
    for setting in SETTINGS:
        value = values[setting.name]
        if value:
            try:
                setting.check(value)
            except Invalid as error:
                errors.append(f"{setting.label} {error}.")
        if queues_locked and setting.name in QUEUES and setting.value and value != setting.value:
            errors.append(f"{setting.label} can't be changed while there are VMs. Destroy them first.")
    if not errors:
        for setting in SETTINGS:
            if values[setting.name] != setting.value:
                set_config(setting.name, values[setting.name])
    return errors
