"""What can be done with a VM. Who may do it is decided in routes.py.

The queues' message formats are fixed by the AWS side, which isn't in this
repository. Requests are JSON with exactly the keys sent below. Replies are
"<transaction id>,<fqdn>,working,<ip>,<region>,<instance>".
"""
import datetime
import json
import logging
import os
import random
import re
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

from .models import PROVISIONING, READY, RESTARTING, VirtualMachine

log = logging.getLogger("rfctf_vms")

FQDN = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")

with open(os.path.join(os.path.dirname(__file__), "hostnames.words")) as words:
    WORDS = words.read().split()


class VmError(Exception):
    """The message is shown to the user."""


class BadReply(ValueError):
    pass


def configured(app=None):
    config = (app or current_app).config
    return bool(config["RFCTF_SQS_SEND_URL"] and config["RFCTF_SQS_RECEIVE_URL"])


def sqs():
    client = current_app.extensions.get("rfctf_sqs")
    if client is None:
        client = boto3.client(
            "sqs",
            region_name=current_app.config["RFCTF_AWS_REGION"],
            config=BotoConfig(
                connect_timeout=5, read_timeout=30, retries={"max_attempts": 3}
            ),
        )
        current_app.extensions["rfctf_sqs"] = client
    return client


def _send(action, vm, **extra):
    body = {
        "transaction-id": vm.transaction_id,
        "hostname": vm.hostname,
        "action": action,
        **extra,
        "scoreboard-uid": str(vm.user_id),
    }
    try:
        sqs().send_message(
            QueueUrl=current_app.config["RFCTF_SQS_SEND_URL"],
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


def _new_keypair(hostname):
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(Encoding.PEM, PrivateFormat.OpenSSH, NoEncryption())
    public = key.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH)
    return private.decode(), f"{public.decode()} player@{hostname}"


def get(user_id):
    return VirtualMachine.query.filter_by(user_id=user_id).first()


def start(user_id):
    hostname = _new_hostname()
    private_key, public_key = _new_keypair(hostname)
    vm = VirtualMachine(
        user_id=user_id,
        transaction_id=str(uuid.uuid4()),
        hostname=hostname,
        state=PROVISIONING,
        private_key=private_key,
        public_key=public_key,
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
        _send("create-host", vm, sshpubkey=public_key)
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
    return _destroy_each(VirtualMachine.query)


def _destroy_each(query):
    done = failed = 0
    for (user_id,) in query.with_entities(VirtualMachine.user_id).all():
        try:
            destroy(user_id)
            done += 1
        except VmError:
            failed += 1
    return done, failed


def handle_reply(body):
    """Applies a reply from AWS. Returns the VM, or None if it's gone."""
    fields = [field.strip() for field in body.split(",")]
    if len(fields) < 3 or fields[2] != "working" or not FQDN.fullmatch(fields[1]):
        raise BadReply(body)
    vm = VirtualMachine.query.filter_by(transaction_id=fields[0]).first()
    if vm is None:
        # Destroyed before it was ready
        log.info("reply for unknown transaction %s", fields[0])
        return None
    vm.fqdn = fields[1]
    vm.state = READY
    db.session.commit()
    log.info("%s is ready for user %s", vm.fqdn, vm.user_id)
    return vm


def reap(now=None):
    """Destroys what is left some hours after the game's end."""
    end = int(get_config("end") or 0)
    now = now or datetime.datetime.utcnow()
    if not end:
        return 0, 0
    end = datetime.datetime.utcfromtimestamp(end)
    if now < end + datetime.timedelta(hours=current_app.config["RFCTF_VM_REAP_HOURS"]):
        return 0, 0
    # Between events the end time is long past; a VM an admin starts then
    # belongs to the next event
    done, failed = _destroy_each(
        VirtualMachine.query.filter(VirtualMachine.requested_at < end)
    )
    if done or failed:
        log.info("game over: destroyed %s VMs, %s failed", done, failed)
    return done, failed
