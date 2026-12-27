import sys
import time

sys.path.insert(0, "/opt/CTFd")

from CTFd import create_app  # noqa: E402

with create_app().app_context():
    from CTFd.utils import set_config

    set_config("start", int(time.time()) - 3600)
    set_config("end", int(time.time()) + 3600)
