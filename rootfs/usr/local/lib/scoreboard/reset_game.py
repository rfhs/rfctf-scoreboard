import sys

sys.path.insert(0, "/opt/CTFd")

from CTFd import create_app  # noqa: E402

app = create_app()
with app.app_context():
    from CTFd.plugins.rfctf_reset.actions import hide_challenges, wipe_scores

    hide_challenges()
    wipe_scores()
