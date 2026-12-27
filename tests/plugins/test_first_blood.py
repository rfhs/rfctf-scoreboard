"""On top of the plugin's own tests: the same through the web API, on MariaDB."""
import pytest

from CTFd.cache import clear_config
from CTFd.models import Awards, Solves, Teams, Users, db
from CTFd.plugins.CTFd_first_blood import FirstBloodAward, FirstBloodChallenge
from CTFd.utils import set_config

from .conftest import make_challenge, make_user

pytestmark = pytest.mark.usefixtures("game")


def bonuses():
    """The points awarded to each user, by name."""
    db.session.remove()
    return {
        Users.query.get(award.user_id).name: award.value
        for award in FirstBloodAward.query.all()
    }


@pytest.fixture
def solvers(client):
    return [client(make_user(f"p{i}")) for i in range(4)]


def solve_all(solvers, challenge_id):
    for solver in solvers:
        response = solver.solve(challenge_id)
        assert response.get_json()["data"]["status"] == "correct"


def test_bonuses_go_by_solve_order(admin, solvers):
    solve_all(solvers, make_challenge(admin, bonuses=[30, 20, 10]))
    assert bonuses() == {"p0": 30, "p1": 20, "p2": 10}
    assert [Users.query.filter_by(name=f"p{i}").one().score for i in range(4)] == [130, 120, 110, 100]


def test_a_gap_in_the_bonuses(admin, solvers):
    solve_all(solvers, make_challenge(admin, bonuses=[30, "", 10]))
    assert bonuses() == {"p0": 30, "p2": 10}


@pytest.mark.parametrize("empty", ([], [""], ["", ""]))
def test_a_challenge_without_bonuses_can_be_solved(admin, solvers, empty):
    solve_all(solvers, make_challenge(admin, bonuses=empty))
    assert bonuses() == {}


def test_editing_the_bonuses_recalculates(admin, solvers):
    challenge_id = make_challenge(admin, bonuses=[30, 20])
    solve_all(solvers, challenge_id)
    path = f"/challenges/{challenge_id}"
    edit = {"first_blood_bonus[0]": 5, "first_blood_bonus[1]": "", "first_blood_bonus[2]": 1}
    assert admin.api("PATCH", path, edit).status_code == 200
    assert bonuses() == {"p0": 5, "p2": 1}
    assert admin.api("PATCH", path, {"first_blood_bonus[0]": ""}).status_code == 200
    assert bonuses() == {}
    assert FirstBloodChallenge.query.get(challenge_id).first_blood_bonus == []


def test_hidden_and_banned_users_get_nothing(admin, client):
    hidden, banned, seen = (make_user(n) for n in ("hidden", "banned", "seen"))
    admin.api("PATCH", f"/users/{hidden}", {"hidden": True})
    challenge_id = make_challenge(admin, bonuses=[30, 20])
    for user_id in (hidden, banned, seen):
        client(user_id).solve(challenge_id)
    assert bonuses() == {"banned": 30, "seen": 20}
    admin.api("PATCH", f"/users/{banned}", {"banned": True})
    assert bonuses() == {"seen": 30}
    admin.api("PATCH", f"/users/{hidden}", {"hidden": False})
    assert bonuses() == {"hidden": 30, "seen": 20}


def test_deleting_a_solve_moves_everyone_up(admin, solvers):
    challenge_id = make_challenge(admin, bonuses=[30, 20])
    solve_all(solvers, challenge_id)
    first = Solves.query.filter_by(user_id=solvers[0].user_id).one().id
    assert admin.api("DELETE", f"/submissions/{first}").status_code == 200
    assert bonuses() == {"p1": 30, "p2": 20}


def test_deleting_the_challenge_takes_its_awards_along(admin, solvers):
    challenge_id = make_challenge(admin, bonuses=[30, 20])
    solve_all(solvers, challenge_id)
    assert admin.api("DELETE", f"/challenges/{challenge_id}").status_code == 200
    db.session.remove()
    assert FirstBloodChallenge.query.count() == Solves.query.count() == 0
    assert FirstBloodAward.query.count() == Awards.query.count() == 0


def test_teams(admin, client):
    set_config("user_mode", "teams")
    challenge_id = make_challenge(admin, bonuses=[30, 20])
    teams = []
    for name in ("red", "blue"):
        user_id = make_user(f"{name}-player")
        team = Teams(name=name, password="password", captain_id=user_id)
        team.members.append(Users.query.get(user_id))
        db.session.add(team)
        db.session.commit()
        teams.append(team.id)
        assert client(user_id).solve(challenge_id).get_json()["data"]["status"] == "correct"
    assert {a.team_id: a.value for a in FirstBloodAward.query.all()} == dict(zip(teams, (30, 20)))
    assert admin.api("DELETE", f"/teams/{teams[0]}").status_code == 200
    db.session.remove()
    assert {a.team_id: a.value for a in FirstBloodAward.query.all()} == {teams[1]: 30}


def test_players_see_the_bonuses(admin, player):
    challenge_id = make_challenge(admin, bonuses=[30, 20])
    view = player.api("GET", f"/challenges/{challenge_id}").get_json()["data"]["view"]
    assert "Bonus for 1st solve: <b>30</b>" in view
    assert "tune in" in view
    # The medals on the Solves tab
    assert '--first-blood-bonus: "1st +30"' in view
    assert '--first-blood-bonus: "2nd +20"' in view
    # The theme's own form, or the Submit button does nothing
    assert "submitChallenge()" in view


def test_only_places_with_a_bonus_are_marked(admin, player):
    def view(**fields):
        challenge_id = make_challenge(admin, **fields)
        return player.api("GET", f"/challenges/{challenge_id}").get_json()["data"]["view"]

    gap = view(name="gap", bonuses=[30, "", 10])
    assert "nth-of-type(1)" in gap and "nth-of-type(3)" in gap
    assert "nth-of-type(2)" not in gap
    assert "--first-blood" not in view(name="empty", bonuses=[""])


def test_settings_can_change_before_a_mode_is_chosen(app):
    """The setup page does this on a new scoreboard."""
    from CTFd.models import Configs

    Configs.query.filter_by(key="user_mode").delete()
    db.session.commit()
    clear_config()
    Configs.query.filter_by(key="ctf_name").one().value = "New name"
    db.session.commit()
    assert Configs.query.filter_by(key="ctf_name").one().value == "New name"
