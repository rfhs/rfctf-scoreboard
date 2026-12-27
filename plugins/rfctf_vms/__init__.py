import logging
import os

from CTFd.plugins import register_admin_plugin_menu_bar, register_user_page_menu_bar
from CTFd.plugins.migrations import upgrade

from . import models  # noqa: F401  (registers the table)
from .poller import cli
from .routes import blueprint
from .service import configured


def load(app):
    logging.getLogger("rfctf_vms").setLevel(logging.INFO)
    app.config["RFCTF_SQS_SEND_URL"] = os.environ.get("RFCTF_SQS_SEND_URL")
    app.config["RFCTF_SQS_RECEIVE_URL"] = os.environ.get("RFCTF_SQS_RECEIVE_URL")
    app.config["RFCTF_AWS_REGION"] = os.environ.get("AWS_REGION") or "us-east-1"
    app.config["RFCTF_VM_REAP_HOURS"] = float(os.environ.get("RFCTF_VM_REAP_HOURS") or 24)

    upgrade(plugin_name="rfctf_vms")
    app.register_blueprint(blueprint)
    app.cli.add_command(cli)
    if configured(app):
        register_user_page_menu_bar("My VM", "/my-vm")
        register_admin_plugin_menu_bar("VMs", "/admin/vms")
