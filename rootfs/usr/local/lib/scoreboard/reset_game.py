import sys

sys.path.insert(0, "/opt/CTFd")

from CTFd import create_app  # noqa: E402
from CTFd.cache import clear_challenges, clear_ratings, clear_standings  # noqa: E402
from CTFd.models import (  # noqa: E402
    Awards,
    Challenges,
    Ratings,
    Solves,
    Submissions,
    Unlocks,
    db,
)
from CTFd.plugins.CTFd_first_blood import FirstBloodAward  # noqa: E402

app = create_app()
with app.app_context():
    # First blood awards refuse to outlive or predecease their solve
    FirstBloodAward.query.delete(synchronize_session=False)
    for model in (Awards, Solves, Submissions, Unlocks, Ratings):
        model.query.delete(synchronize_session=False)
    for challenge in Challenges.query.all():
        challenge.state = "hidden"
        if challenge.function not in (None, "", "static") and challenge.initial:
            challenge.value = challenge.initial
    db.session.commit()
    clear_standings()
    clear_challenges()
    clear_ratings()
