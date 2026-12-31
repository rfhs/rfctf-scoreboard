"""What can be done with a VM. Who may do it is decided in routes.py.

The message formats are shared with a Lambda and with the VMs' own startup
scripts, neither of which is in this repository: see docs/contestant-vms.md
before changing them.
"""
import calendar
import datetime
import json
import logging
import os
import random
import re
import secrets
import uuid

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from flask import current_app
from sqlalchemy.exc import IntegrityError

from CTFd.models import db
from CTFd.utils import get_config

from . import settings
from .models import PROVISIONING, READY, RESTARTING, VirtualMachine

log = logging.getLogger("rfctf_vms")

FQDN = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")

with open(os.path.join(os.path.dirname(__file__), "hostnames.words")) as words:
    WORDS = words.read().split()


class VmError(Exception):
    """The message is shown to the user."""


class BadReply(ValueError):
    pass


def configured():
    return all(settings.get(name) for name in settings.QUEUES)


def sqs():
    client = current_app.extensions.get("rfctf_sqs")
    if client is None:
        client = boto3.client(
            "sqs",
            region_name=current_app.config["AWS_REGION"],
            config=BotoConfig(
                connect_timeout=5, read_timeout=30, retries={"max_attempts": 3}
            ),
        )
        current_app.extensions["rfctf_sqs"] = client
    return client


def _send(action, vm, **extra):
    if not configured():
        raise VmError("The VM queues aren't set.")
    body = {
        "transaction-id": vm.transaction_id,
        "hostname": vm.hostname,
        "action": action,
        **extra,
        "scoreboard-uid": str(vm.user_id),
    }
    try:
        sqs().send_message(
            QueueUrl=settings.get(settings.SEND_QUEUE),
            MessageGroupId=str(uuid.uuid4()),
            MessageDeduplicationId=str(uuid.uuid4()),
            MessageBody=json.dumps(body),
        )
    except (BotoCoreError, ClientError) as error:
        log.error("%s for user %s failed: %s", action, vm.user_id, error)
        raise VmError(
            "The VM service can't be reached right now. Please try again in a minute."
        ) from error
    log.info("%s %s for user %s", action, vm.hostname, vm.user_id)


def _new_hostname():
    first, second = random.sample(WORDS, 2)
    return f"{first}-{second}"


def _new_password():
    return "-".join(secrets.choice(WORDS) for _ in range(3))


def _new_keypair(hostname):
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(Encoding.PEM, PrivateFormat.OpenSSH, NoEncryption())
    public = key.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH)
    return private.decode(), f"{public.decode()} player@{hostname}"


def get(user_id):
    return VirtualMachine.query.filter_by(user_id=user_id).first()


def _new_expiry(now):
    """When a VM created now has to delete itself, or None for never."""
    end = int(get_config("end") or 0)
    if not end:
        return None
    hours = float(settings.get(settings.REAP_HOURS))
    expiry = datetime.datetime.utcfromtimestamp(end + int(hours * 3600))
    # Between events the last game's end says nothing about this VM
    return expiry if expiry > now else None


def start(user_id):
    if settings.problems():
        raise VmError("VMs aren't set up yet. Please tell the staff.")
    hostname = _new_hostname()
    private_key, public_key = _new_keypair(hostname)
    vm = VirtualMachine(
        user_id=user_id,
        transaction_id=str(uuid.uuid4()),
        hostname=hostname,
        fqdn=f"{hostname}.{settings.get(settings.DOMAIN)}",
        state=PROVISIONING,
        private_key=private_key,
        public_key=public_key,
        desktop_password=_new_password(),
        expires_at=_new_expiry(datetime.datetime.utcnow()),
    )
    # Saved before asking AWS: the primary key is what keeps two clicks at
    # once from starting two VMs
    db.session.add(vm)
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise VmError("This user already has a VM.") from error
    try:
        _send(
            "create-host",
            vm,
            **{
                "sshpubkey": public_key,
                "desktop-password": vm.desktop_password,
                "ssh-import-ids": settings.split_ids(settings.get(settings.SSH_IMPORT_IDS)),
                "image-id": settings.get(settings.IMAGE_ID),
                "instance-type": settings.get(settings.INSTANCE_TYPE),
                "domain-name": settings.get(settings.DOMAIN),
                "hosted-zone": settings.get(settings.HOSTED_ZONE),
                "response-queue": settings.get(settings.REPLY_QUEUE),
                "self-destruct-at": vm.expires_at and calendar.timegm(vm.expires_at.timetuple()),
            },
        )
    except VmError:
        db.session.delete(vm)
        db.session.commit()
        raise
    return vm


def restart(user_id):
    vm = get(user_id)
    if vm is None:
        raise VmError("There is no VM to restart.")
    if vm.state == PROVISIONING:
        raise VmError("This VM is still being created.")
    # Saved first, or a quick reply would be overwritten
    previous, vm.state = vm.state, RESTARTING
    db.session.commit()
    try:
        _send("reboot-host", vm)
    except VmError:
        vm.state = previous
        db.session.commit()
        raise
    return vm


def destroy(user_id):
    vm = get(user_id)
    if vm is None:
        raise VmError("There is no VM to destroy.")
    _send("destroy-host", vm)
    db.session.delete(vm)
    db.session.commit()


def destroy_all():
    """Returns how many were destroyed and how many couldn't be."""
    done = failed = 0
    for (user_id,) in VirtualMachine.query.with_entities(VirtualMachine.user_id).all():
        try:
            destroy(user_id)
            done += 1
        except VmError:
            failed += 1
    return done, failed


def handle_reply(body):
    """Applies what a VM reported. Returns the VM, or None if it's gone."""
    fields = [field.strip() for field in body.split(",")]
    if len(fields) < 3 or fields[2] not in ("working", "self-destruct") or not FQDN.fullmatch(fields[1]):
        raise BadReply(body)
    vm = VirtualMachine.query.filter_by(transaction_id=fields[0]).first()
    if vm is None:
        # Destroyed already
        log.info("reply for unknown transaction %s", fields[0])
        return None
    # Players get this name as a link, and a reply is only as trustworthy as
    # every VM that may write to the queue
    if vm.fqdn and fields[1].lower() != vm.fqdn.lower():
        raise BadReply(body)
    if fields[2] == "self-destruct":
        db.session.delete(vm)
        db.session.commit()
        log.info("%s of user %s deleted itself", fields[1], vm.user_id)
        return None
    vm.fqdn = fields[1]
    vm.state = READY
    vm.boots = VirtualMachine.boots + 1
    db.session.commit()
    log.info("%s is ready for user %s", vm.fqdn, vm.user_id)
    return vm
