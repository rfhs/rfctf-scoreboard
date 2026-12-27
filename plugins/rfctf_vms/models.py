import datetime

from CTFd.models import db

PROVISIONING = "provisioning"
READY = "ready"
RESTARTING = "restarting"


class VirtualMachine(db.Model):
    __tablename__ = "rfctf_vms"

    # Not a foreign key: deleting a user must not make us forget a VM that is
    # still running on AWS.
    user_id = db.Column(db.Integer, primary_key=True, autoincrement=False)
    transaction_id = db.Column(db.String(36), nullable=False, unique=True)
    hostname = db.Column(db.String(64), nullable=False)
    fqdn = db.Column(db.String(255))
    state = db.Column(db.String(16), nullable=False, default=PROVISIONING)
    private_key = db.Column(db.Text, nullable=False)
    public_key = db.Column(db.Text, nullable=False)
    requested_at = db.Column(
        db.DateTime, nullable=False, default=datetime.datetime.utcnow
    )

    @property
    def ready(self):
        return self.state == READY
