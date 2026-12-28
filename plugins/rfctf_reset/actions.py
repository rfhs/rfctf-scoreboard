"""What prepares the scoreboard for the next game. Also used by the
scoreboard-reset command. None of these make a backup."""
from CTFd.cache import clear_challenges, clear_ratings, clear_standings
from CTFd.models import (
    Awards,
    Challenges,
    Notifications,
    Ratings,
    Solves,
    Submissions,
    Unlocks,
    db,
)
from CTFd.plugins.CTFd_first_blood import FirstBloodAward


def hide_challenges():
    count = Challenges.query.filter(Challenges.state != "hidden").update(
        {"state": "hidden"}, synchronize_session=False
    )
    db.session.commit()
    clear_challenges()
    clear_standings()
    return count


def wipe_scores():
    count = Submissions.query.count()
    # First blood awards refuse to outlive or predecease their solve
    FirstBloodAward.query.delete(synchronize_session=False)
    for model in (Awards, Solves, Submissions, Unlocks, Ratings):
        model.query.delete(synchronize_session=False)
    for challenge in Challenges.query.all():
        if challenge.function not in (None, "", "static") and challenge.initial:
            challenge.value = challenge.initial
    db.session.commit()
    clear_standings()
    clear_challenges()
    clear_ratings()
    return count


def wipe_notifications():
    count = Notifications.query.delete(synchronize_session=False)
    db.session.commit()
    return count
