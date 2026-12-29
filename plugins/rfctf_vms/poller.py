import logging
import time

from botocore.exceptions import BotoCoreError, ClientError
from flask.cli import AppGroup
from sqlalchemy.exc import SQLAlchemyError

from CTFd.models import db

from . import service, settings

log = logging.getLogger("rfctf_vms")

cli = AppGroup("rfctf-vms", help="Contestant VMs")


def poll_once(wait=20):
    """Handles the replies that are waiting. Returns how many there were."""
    queue = settings.get(settings.REPLY_QUEUE)
    messages = (
        service.sqs()
        .receive_message(QueueUrl=queue, MaxNumberOfMessages=10, WaitTimeSeconds=wait)
        .get("Messages", [])
    )
    # A transaction from before the wait can't see VMs started during it, and
    # their replies would be dropped as unknown
    db.session.remove()
    for message in messages:
        try:
            service.handle_reply(message["Body"])
        except service.BadReply:
            # Left in the queue: AWS moves it to the dead letter queue
            log.error("can't understand reply %r", message["Body"])
            continue
        service.sqs().delete_message(
            QueueUrl=queue, ReceiptHandle=message["ReceiptHandle"]
        )
    return len(messages)


@cli.command("poll")
def poll():
    """Waits for replies from VMs, forever."""
    # basicConfig() does nothing here: the root logger already has a handler
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("[vm-poller] %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    waiting = None
    while True:
        try:
            # Or it would keep seeing the settings as they were
            db.session.remove()
            if waiting != service.configured():
                waiting = service.configured()
                log.info("waiting for replies" if waiting else "no queues are set, so there is nothing to do")
            if not waiting:
                time.sleep(10)
                continue
            poll_once()
        except (BotoCoreError, ClientError, SQLAlchemyError) as error:
            log.error("trying again in 30s: %s", error)
            db.session.rollback()
            time.sleep(30)
