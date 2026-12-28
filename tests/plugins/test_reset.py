"""The admin page that prepares the scoreboard for the next game."""
import re

import pytest

from CTFd.models import (
    Awards,
    Challenges,
    Notifications,
    Solves,
    Submissions,
    Tracking,
    Unlocks,
    Users,
    db,
)
from CTFd.plugins.CTFd_first_blood import FirstBloodAward, FirstBloodChallenge

from .conftest import make_challenge, make_user

PAGE = "/admin/between-games"
ACTIONS = ("hide-challenges", "wipe-scores", "wipe-notifications")


def state():
    """Everything the buttons may change."""
    db.session.remove()
    return {
        "challenges": {c.name: c.state for c in Challenges.query.all()},
        "dynamic value": Challenges.query.filter_by(name="dynamic").one().value,
        **{
            model.__name__: model.query.count()
            for model in (Submissions, Solves, Awards, FirstBloodAward, Unlocks, Notifications)
        },
    }


@pytest.fixture
def played(game, admin, client):
    """A game with some of everything in it."""
    game("during")
    blood = make_challenge(admin, "blood", bonuses=[30, 20])
    dynamic = make_challenge(
        admin, "dynamic", type="dynamic", initial=500, minimum=100, decay=2, function="linear"
    )
    make_challenge(admin, "draft", state="hidden")
    players = [client(make_user(f"p{i}")) for i in range(2)]
    for player in players:
        assert player.solve(blood, "wrong").get_json()["data"]["status"] == "incorrect"
        for challenge in (blood, dynamic):
            assert player.solve(challenge).get_json()["data"]["status"] == "correct"
    db.session.add(Awards(user_id=players[0].user_id, name="by hand", value=5))
    db.session.add(Unlocks(user_id=players[0].user_id, target=1, type="hints"))
    db.session.add_all(Notifications(title=t, content="hello") for t in ("one", "two"))
    db.session.commit()
    before = state()
    assert before == {
        "challenges": {"blood": "visible", "dynamic": "visible", "draft": "hidden"},
        "dynamic value": before["dynamic value"],
        "Submissions": 6,
        "Solves": 4,
        "Awards": 3,
        "FirstBloodAward": 2,
        "Unlocks": 1,
        "Notifications": 2,
    }
    assert before["dynamic value"] < 500
    return before


def test_hide_challenges(played, admin, client, discord):
    discord.reset()
    player = client(Users.query.filter_by(name="p0").one().id)
    assert len(player.api("GET", "/challenges").get_json()["data"]) == 2
    assert admin.post(f"{PAGE}/hide-challenges").status_code == 302
    assert state() == {
        **played,
        "challenges": dict.fromkeys(("blood", "dynamic", "draft"), "hidden"),
    }
    assert player.api("GET", "/challenges").get_json()["data"] == []
    assert "Challenges hidden: 2." in admin.get(PAGE).text
    assert discord.wait(1, timeout=0.5) == []


def test_wipe_scores(played, admin, client):
    assert len(admin.api("GET", "/scoreboard").get_json()["data"]) == 2
    users, tracked = Users.query.count(), Tracking.query.count()
    assert admin.post(f"{PAGE}/wipe-scores").status_code == 302
    assert state() == {
        **played,
        "dynamic value": 500,
        **dict.fromkeys(("Submissions", "Solves", "Awards", "FirstBloodAward", "Unlocks"), 0),
    }
    assert (Users.query.count(), Tracking.query.count()) == (users, tracked)
    assert admin.api("GET", "/scoreboard").get_json()["data"] == []
    assert "Submissions deleted: 6." in admin.get(PAGE).text

    # The next game starts from the beginning, first blood included
    blood = FirstBloodChallenge.query.one().id
    late = client(Users.query.filter_by(name="p1").one().id)
    assert late.solve(blood).get_json()["data"]["status"] == "correct"
    assert [award.value for award in FirstBloodAward.query.all()] == [30]


def test_wipe_notifications(played, admin):
    assert len(admin.api("GET", "/notifications").get_json()["data"]) == 2
    assert admin.post(f"{PAGE}/wipe-notifications").status_code == 302
    assert state() == {**played, "Notifications": 0}
    assert admin.api("GET", "/notifications").get_json()["data"] == []
    assert "Notifications deleted: 2." in admin.get(PAGE).text


@pytest.mark.parametrize("action", ACTIONS)
def test_nothing_to_do_is_fine(app, admin, action):
    for _ in range(2):
        assert admin.post(f"{PAGE}/{action}").status_code == 302
    assert ": 0." in admin.get(PAGE).text


@pytest.mark.parametrize("who", ("player", "visitor"))
def test_only_admins_can_reset(played, client, player, who):
    browser = player if who == "player" else client()
    for response in (browser.get(PAGE), *(browser.post(f"{PAGE}/{a}") for a in ACTIONS)):
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]
    assert state() == played


@pytest.mark.parametrize("action", ACTIONS)
def test_only_a_post_with_the_nonce_resets(played, admin, action):
    path = f"{PAGE}/{action}"
    assert admin.get(path).status_code == 404
    assert admin.http.post(path).status_code == 403
    assert admin.post(path, nonce="wrong").status_code == 403
    assert admin.post(f"{PAGE}/something-else").status_code == 404
    assert state() == played


def test_the_page_asks_for_a_backup_and_a_second_click(played, admin):
    page = admin.get(PAGE).text
    assert "Make a backup first" in page
    assert "/admin/config#backup" in page
    panels = re.findall(r"<details.*?</details>", page, re.S)
    assert len(panels) == len(ACTIONS)
    for action, panel in zip(ACTIONS, panels):
        assert f'action="{PAGE}/{action}"' in panel
        assert "Have you made one?" in panel
        assert " open" not in panel.split(">")[0]
    outside = re.sub(r"<details.*?</details>", "", page, flags=re.S)
    assert f"{PAGE}/" not in outside
    assert f'href="{PAGE}"' in outside
