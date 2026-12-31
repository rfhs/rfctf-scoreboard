"""Tries every route there is, CTFd's included, as somebody who shouldn't get
far. A new one that answers has to be added here, after a look at what it does.
"""
import pytest

from CTFd.models import Teams, Users, db
from CTFd.plugins.rfctf_vms import service
from CTFd.utils import set_config
from CTFd.utils.security.auth import generate_user_token

from .conftest import make_challenge, make_user
from .test_vms import ready_vm, vm_of

VISITORS = set("""
GET /
GET /<path:route>
GET /api/v1/
GET /api/v1/brackets
GET /api/v1/notifications
GET /api/v1/notifications/<notification_id>
GET /api/v1/scoreboard
GET /api/v1/scoreboard/top/<int:count>
GET /api/v1/swagger.json
GET /api/v1/teams
GET /api/v1/teams/<int:team_id>
GET /api/v1/teams/<team_id>/awards
GET /api/v1/teams/<team_id>/fails
GET /api/v1/teams/<team_id>/solves
GET /api/v1/users
GET /api/v1/users/<int:user_id>
GET /api/v1/users/<user_id>/awards
GET /api/v1/users/<user_id>/fails
GET /api/v1/users/<user_id>/solves
GET /confirm
POST /confirm
GET /confirm/<data>
POST /confirm/<data>
GET /debug
GET /files
GET /files/<path:path>
GET /healthcheck
GET /login
POST /login
GET /logout
GET /notifications
GET /plugins/CTFd_first_blood/assets/<path:path>
GET /plugins/challenges/assets/<path:path>
GET /plugins/dynamic_challenges/assets/<path:path>
GET /plugins/flags/assets/<path:path>
GET /plugins/rfctf_countdown/assets/<path:path>
GET /privacy
GET /register
POST /register
GET /reset_password
POST /reset_password
GET /reset_password/<data>
POST /reset_password/<data>
GET /robots.txt
GET /scoreboard
GET /setup
POST /setup
GET /share/<type>
GET /share/<type>/assets/<path>
GET /static/<path:filename>
GET /swaggerui/<path:filename>
GET /teams
GET /teams/<int:team_id>
GET /themes/<theme>/static/<path:path>
GET /tos
GET /users
GET /users/<int:user_id>
""".strip().splitlines())
# As well as those
PLAYERS = set("""
GET /api/v1/challenges
GET /api/v1/challenges/<challenge_id>
PUT /api/v1/challenges/<challenge_id>/ratings
GET /api/v1/challenges/<challenge_id>/solution
GET /api/v1/challenges/<challenge_id>/solves
POST /api/v1/challenges/attempt
GET /api/v1/hints/<hint_id>
POST /api/v1/shares
GET /api/v1/solutions/<solution_id>
DELETE /api/v1/teams/me
GET /api/v1/tokens
POST /api/v1/tokens
GET /api/v1/teams/me
PATCH /api/v1/teams/me
GET /api/v1/teams/me/awards
GET /api/v1/teams/me/fails
POST /api/v1/teams/me/members
GET /api/v1/teams/me/solves
DELETE /api/v1/tokens/<token_id>
GET /api/v1/tokens/<token_id>
POST /api/v1/unlocks
GET /api/v1/users/me
PATCH /api/v1/users/me
GET /api/v1/users/me/awards
GET /api/v1/users/me/fails
GET /api/v1/users/me/solves
GET /challenges
GET /events
GET /my-vm
POST /my-vm/<any(start, restart, destroy):action>
GET /my-vm/key
GET /profile
GET /settings
GET /team
GET /teams/invite
POST /teams/invite
GET /teams/join
POST /teams/join
GET /teams/new
GET /user
""".strip().splitlines())

pytestmark = pytest.mark.usefixtures("aws")


def refused(response):
    return (
        response.status_code in (401, 403, 405)
        or response.status_code == 302
        and response.headers["Location"].split("?")[0] in ("/login", "/register")
    )


def make_team(name, user_id):
    team = Teams(name=name, password="password")
    team.members.append(Users.query.get(user_id))
    db.session.add(team)
    db.session.commit()
    team.captain_id = user_id
    db.session.commit()


def routes(app, victim):
    """Method, rule and address of each, asking for the victim's things."""
    values = {"path": "x", "theme": "core", "data": "x", "type": "solve"}
    for rule in sorted(app.url_map.iter_rules(), key=str):
        actions = [None]
        if "action" in rule.arguments:
            actions = rule._converters["action"].items
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            for action in actions:
                arguments = {name: values.get(name, victim) for name in rule.arguments}
                if action:
                    arguments["action"] = action
                yield f"{method} {rule}", method, rule.build(arguments)[1]


@pytest.mark.parametrize("who", ("visitor", "player", "player's token"))
def test_every_route(app, aws, game, admin, client, who):
    set_config("user_mode", "teams")
    victim, intruder = make_user("victim", id=7001), make_user("intruder", id=8001)
    make_team("victims", victim)
    make_team("intruders", intruder)
    make_challenge(admin)
    ready_vm(aws, victim)
    vm = vm_of(victim)
    secrets = [vm.fqdn, vm.hostname, vm.transaction_id, vm.desktop_password, vm.private_key.splitlines()[3]]
    token = generate_user_token(Users.query.get(intruder)).value
    user_id = {"visitor": None, "player": intruder}.get(who)
    app.config["PROPAGATE_EXCEPTIONS"] = False

    answered = set()
    # Deleting last: the intruder may delete their own team
    for name, method, path in sorted(routes(app, victim), key=lambda route: route[1] == "DELETE"):
        browser = client(user_id)
        headers = {"CSRF-Token": browser.nonce}
        if who == "player's token":
            headers = {"Authorization": f"Token {token}"}
        fields = {"user_id": victim, "uid": victim, "id": victim, "user": "victim", "scoreboard-uid": victim}
        as_json = path.startswith("/api/") or who == "player's token"
        body = {"json": fields} if as_json else {"data": {**fields, "nonce": browser.nonce}}
        if method == "GET":
            body = {"content_type": "application/json"} if as_json else {}
        response = browser.http.open(path, method=method, headers=headers, query_string=fields, **body)
        if not refused(response):
            answered.add(name)
        if name != "GET /events":
            for secret in secrets:
                assert secret not in response.text, name
        response.close()

    app.config["PROPAGATE_EXCEPTIONS"] = None
    allowed = VISITORS if who == "visitor" else VISITORS | PLAYERS
    assert answered - allowed == set()
    assert vm_of(victim).ready
    assert {r["scoreboard-uid"] for r in aws.requests()} <= {str(intruder)}
    assert Users.query.get(victim).name == "victim"
    assert not Users.query.filter(Users.type == "admin", Users.id != admin.user_id).count()


@pytest.mark.parametrize("why", ("banned", "unverified", "logged out"))
def test_who_lost_access_gets_no_key(app, aws, game, client, why):
    user_id = make_user("someone")
    ready_vm(aws, user_id)
    browser = client(user_id)
    assert "PRIVATE KEY" in browser.get("/my-vm/key").text
    if why == "logged out":
        browser.get("/logout")
    else:
        setattr(Users.query.get(user_id), *{"banned": ("banned", True), "unverified": ("verified", False)}[why])
        db.session.commit()
        app.cache.clear()
        browser = client(user_id)
    for path in ("/my-vm", "/my-vm/key"):
        response = browser.get(path)
        assert response.status_code in (302, 403)
        assert "PRIVATE KEY" not in response.text and service.get(user_id).fqdn not in response.text


def test_players_cannot_promote_themselves(app, player):
    player.api("PATCH", "/users/me", {"type": "admin", "verified": True, "hidden": True, "id": 1})
    user = Users.query.get(player.user_id)
    assert (user.type, user.hidden) == ("user", False)
    assert player.get("/admin/vms").status_code == 302


def test_registering_does_not_make_an_admin(app, client):
    set_config("verify_emails", False)
    client().post("/register", name="n", email="n@example.com", password="password", type="admin", verified="1", id="1")
    assert Users.query.filter_by(name="n").one().type == "user"


@pytest.mark.parametrize("website", ("javascript:alert(1)", "data:text/html,x", "//example.com"))
def test_websites_have_to_be_web_addresses(app, player, website):
    assert player.api("PATCH", "/users/me", {"website": website}).status_code == 400
