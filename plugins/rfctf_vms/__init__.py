import logging
import os

from CTFd.plugins import register_admin_plugin_menu_bar
from CTFd.plugins.migrations import upgrade

from . import models  # noqa: F401  (registers the table)
from .poller import cli
from .routes import blueprint


def load(app):
    logging.getLogger("rfctf_vms").setLevel(logging.INFO)
    app.config["AWS_REGION"] = os.environ.get("AWS_REGION") or "us-east-1"
    upgrade(plugin_name="rfctf_vms")
    app.register_blueprint(blueprint)
    app.cli.add_command(cli)
    register_admin_plugin_menu_bar("VMs", "/admin/vms")
