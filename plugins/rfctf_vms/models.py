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
    # For the graphical desktops, with the user name "player"
    desktop_password = db.Column(db.String(64))
    requested_at = db.Column(
        db.DateTime, nullable=False, default=datetime.datetime.utcnow
    )

    # When the VM deletes itself, in UTC. It was told when it was created and
    # can't be told again. None means never.
    expires_at = db.Column(db.DateTime)

    # Times it reported in: once per boot, whoever caused it
    boots = db.Column(db.Integer, nullable=False, default=0, server_default="0")

    @property
    def ready(self):
        return self.state == READY

    @property
    def overdue(self):
        # It keeps trying for ten minutes
        grace = datetime.timedelta(minutes=15)
        return bool(self.expires_at) and datetime.datetime.utcnow() > self.expires_at + grace
