import time

import pytest

from CTFd.models import Teams, Users, db
from CTFd.utils import set_config

from .conftest import make_challenge, make_user

pytestmark = pytest.mark.usefixtures("game")


def status(response):
    assert response.status_code == 200
    return response.get_json()["data"]["status"]


def settle():
    """Long enough for a message that shouldn't be sent to show up."""
    time.sleep(0.3)


@pytest.fixture
def challenge(admin, discord):
    challenge_id = make_challenge(admin, name="chal", bonuses=[10])
    discord.messages.clear()
    return challenge_id


def test_solves_are_announced_up_to_the_limit(discord, challenge, client):
    for i in range(3):
        assert status(client(make_user(f"p{i}")).solve(challenge)) == "correct"
        discord.wait(min(i + 1, 2))
    settle()
    assert discord.messages == ["|p0|1st|chal", "|p1|2nd|chal"]


def test_wrong_flags_are_not_announced(discord, challenge, player):
    assert status(player.solve(challenge, "wrong")) == "incorrect"
    settle()
    assert discord.messages == []


def test_nothing_is_announced_outside_the_game(discord, challenge, admin, game):
    game("after")
    assert status(admin.solve(challenge)) == "correct"
    settle()
    assert discord.messages == []


def test_hidden_teams_do_not_count(discord, challenge, client):
    # Switching modes without a restart has to work: that is what setup does
    set_config("user_mode", "teams")
    for name, hidden in (("ghosts", True), ("red", False)):
        user_id = make_user(f"{name}-player")
        team = Teams(name=name, password="password", hidden=hidden)
        team.members.append(Users.query.get(user_id))
        db.session.add(team)
        db.session.commit()
        assert status(client(user_id).solve(challenge)) == "correct"
        discord.wait(len(discord.messages) + 1, timeout=1)
    assert discord.messages[-1] == r"red|red\-player|1st|chal"


def test_published_challenges_are_announced(discord, admin):
    challenge_id = make_challenge(admin, name="new", state="hidden")
    settle()
    assert discord.messages == []
    admin.api("PATCH", f"/challenges/{challenge_id}", {"state": "visible"})
    assert discord.wait(1) == ["Challenge new has been published!"]


def test_names_cannot_carry_links_or_formatting(discord, challenge, client):
    client(make_user("[free flags](https://example.com) @here")).solve(challenge)
    client(make_user("\\[x](y)")).solve(challenge)
    assert discord.wait(2) == [
        r"|\[free flags\]\(https\:\/\/example\.com\) \@here|1st|chal",
        r"|\\\[x\]\(y\)|2nd|chal",
    ]


def test_players_cannot_find_out_which_challenges_are_hidden(discord, admin, player, client):
    hidden = make_challenge(admin, state="hidden")
    for browser in (player, client()):
        answers = [browser.api("PATCH", f"/challenges/{i}", {"state": "visible"}) for i in (hidden, hidden + 1000)]
        assert [a.status_code for a in answers] == [403, 403]
        assert answers[0].data == answers[1].data


@pytest.mark.parametrize("trouble", ("hang", "error", "refused"))
def test_trouble_at_discord_does_not_touch_the_solve(app, discord, challenge, player, trouble):
    discord.mode = trouble
    if trouble == "refused":
        app.config["DISCORD_WEBHOOK_URL"] = "http://127.0.0.1:9/webhook"
    begin = time.monotonic()
    assert status(player.solve(challenge)) == "correct"
    assert time.monotonic() - begin < 3
    db.session.remove()
    assert Users.query.get(player.user_id).score == 110
