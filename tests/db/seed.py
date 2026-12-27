"""Fills an empty CTFd with a small made-up game. Runs inside a container.

Works with every CTFd version the tests start from, so it only uses models and
fields they all have. Everything is fixed, except password hashes and VM keys.
"""
import datetime
import io
import os
import sys
import time
from collections import namedtuple

sys.path.insert(0, "/opt/CTFd")

from CTFd import create_app  # noqa: E402

app = create_app()
app.app_context().push()

from CTFd.models import (  # noqa: E402
    Admins,
    Awards,
    Brackets,
    ChallengeComments,
    Challenges,
    ChallengeTopics,
    Fails,
    Flags,
    Hints,
    HintUnlocks,
    Notifications,
    Pages,
    Tags,
    TeamFieldEntries,
    TeamFields,
    Teams,
    Topics,
    Tracking,
    UserFieldEntries,
    UserFields,
    Users,
    UserTokens,
    db,
)
from CTFd.plugins.challenges import CHALLENGE_CLASSES  # noqa: E402
from CTFd.utils import set_config  # noqa: E402
from CTFd.utils.uploads import get_uploader  # noqa: E402

Request = namedtuple("Request", "form remote_addr access_route environ headers")
DAY = datetime.datetime(2026, 8, 8, 12)
NOW = int(time.time())


def add(*rows):
    for row in rows:
        db.session.add(row)
    db.session.commit()
    return rows[0] if len(rows) == 1 else rows


for key, value in {
    "user_mode": "teams",
    "setup": True,
    "ctf_name": "Test CTF",
    "ctf_theme": os.environ.get("SEED_THEME", "rfhstheme"),
    "start": NOW - 86400,
    "end": NOW + 86400,
    "challenge_visibility": "private",
    "score_visibility": "public",
    "account_visibility": "public",
    "registration_visibility": "public",
    "verify_emails": True,
    "theme_header": '<br><br><h3 style="margin-top:30px; margin-bottom:0px; text-align:center" id="gameend"></h3>',
}.items():
    set_config(key, value)

add(
    Pages(title="Test CTF", route="index", content="<h1>Ünïcödé 📡</h1>", draft=False),
    Pages(title="Rules", route="rules", content="# Rules", draft=False, format="markdown"),
    Notifications(title="Welcome", content="**hello**", date=DAY),
)
add(Admins(name="admin", email="admin@example.com", password="admin-password", verified=True, hidden=True))
bracket = add(Brackets(name="Students", description="", type="teams"))

teams = []
for t, name in enumerate(("red", "blue", "gr'een", "ghosts")):
    team = add(Teams(name=name, password="team-password", hidden=name == "ghosts", bracket_id=bracket.id if t == 0 else None))
    for u in range(3):
        user = Users(name=f"{name}-{u}", email=f"t{t}u{u}@example.com", password="player-password", verified=True)
        team.members.append(user)
    db.session.commit()
    team.captain_id = team.members[0].id
    db.session.commit()
    teams.append(team)
add(
    Users(name="teamless", email="teamless@example.com", password="player-password", verified=True),
    Users(name="banned", email="banned@example.com", password="player-password", banned=True),
    Users(name="unverified", email="unverified@example.com", password="player-password"),
)

fields = add(
    UserFields(name="Badge", description="", field_type="text", editable=True, public=True),
    TeamFields(name="On site", description="", field_type="boolean", editable=True, public=True),
)
add(
    UserFieldEntries(field_id=fields[0].id, value='He said "73"', user_id=teams[0].members[0].id),
    TeamFieldEntries(field_id=fields[1].id, value=True, team_id=teams[0].id),
)

# (name, type, value, extra), more of each type than are solved
specs = (
    [(f"standard {i}", "standard", 100 * i, {}) for i in range(1, 4)]
    + [(f"dynamic {i}", "dynamic", None, {"initial": 500, "minimum": 100, "decay": 3}) for i in range(1, 3)]
    + [
        ("blood 1", "firstblood", 100, {"first_blood_bonus[0]": "30", "first_blood_bonus[1]": "", "first_blood_bonus[2]": "10"}),
        ("blood 2", "firstblood", 50, {"first_blood_bonus[0]": "5"}),
        ("unsolved blood", "firstblood", 70, {"first_blood_bonus[0]": "7"}),
    ]
)
challenges = {}
for name, kind, value, extra in specs:
    data = dict(extra, name=name, category="rf", description=f"About {name}: 433 MHz ± 5 %", state="visible", type=kind)
    if value:
        data["value"] = value
    if kind == "dynamic":
        data["function"] = "logarithmic"
    else:
        data["function"] = "static"
    model = CHALLENGE_CLASSES[kind].challenge_model
    if not hasattr(Challenges, "function") and kind != "dynamic":
        data.pop("function")
    challenge = add(model(**data))
    challenges[name] = challenge
    add(Flags(challenge_id=challenge.id, type="static", content=f"flag for {name}"))
add(Flags(challenge_id=challenges["standard 1"].id, type="regex", content="fl[a4]g", data="case_insensitive"))
challenges["standard 3"].state = "hidden"
challenges["standard 2"].requirements = {"prerequisites": [challenges["standard 1"].id]}
challenges["standard 1"].next_id = challenges["standard 2"].id
db.session.commit()

topic = add(Topics(value="sdr"))
hint = add(Hints(challenge_id=challenges["standard 1"].id, content="Listen closely", cost=10))
add(
    Hints(challenge_id=challenges["standard 1"].id, content="Free", cost=0, requirements={"prerequisites": [hint.id]}),
    Tags(challenge_id=challenges["standard 1"].id, value="sdr"),
    ChallengeTopics(challenge_id=challenges["standard 1"].id, topic_id=topic.id),
    ChallengeComments(content="check the antenna", author_id=1, challenge_id=challenges["standard 1"].id, date=DAY),
)

from CTFd.models import ChallengeFiles  # noqa: E402

location = get_uploader().upload(file_obj=io.BytesIO(bytes(range(256)) * 64), filename="signal.iq")
add(ChallengeFiles(type="challenge", location=location, challenge_id=challenges["standard 1"].id))


def attempt(user, name, right=True):
    challenge = challenges[name]
    request = Request({"submission": f"flag for {name}" if right else "wrong 📻"}, "192.0.2.7", ["192.0.2.7"], {"REMOTE_ADDR": "192.0.2.7"}, {})
    cls = CHALLENGE_CLASSES[challenge.type]
    (cls.solve if right else cls.fail)(user=user, team=user.team, challenge=challenge, request=request)


red, blue, green, ghosts = ([m for m in team.members] for team in teams)
attempt(blue[0], "standard 1", right=False)
for who, names in (
    (ghosts[0], ("blood 1",)),
    (red[0], ("standard 1", "standard 2", "dynamic 1", "blood 1")),
    (blue[1], ("standard 1", "dynamic 1", "blood 1", "blood 2")),
    (green[2], ("dynamic 1", "blood 1", "blood 2")),
):
    for name in names:
        attempt(who, name)

add(
    HintUnlocks(user_id=red[1].id, team_id=teams[0].id, target=hint.id, type="hints", date=DAY),
    Awards(user_id=red[1].id, team_id=teams[0].id, name="Hint", value=-10, category="hints", date=DAY),
    Awards(user_id=blue[0].id, team_id=teams[1].id, name="Best costume", value=25, icon="crown", date=DAY),
    Tracking(ip="192.0.2.7", user_id=red[0].id, date=DAY),
    UserTokens(user_id=1, expiration=DAY + datetime.timedelta(days=3650), value="ctfd_" + "0" * 64),
)

try:
    from CTFd.plugins.rfctf_vms.models import VirtualMachine
except ImportError:
    pass
else:
    add(
        VirtualMachine(user_id=red[0].id, transaction_id="00000000-0000-4000-8000-000000000001", hostname="alpha-bravo", fqdn="alpha-bravo.contestant.test", state="ready", private_key="PRIVATE", public_key="ssh-ed25519 AAAA", requested_at=DAY),
        VirtualMachine(user_id=blue[0].id, transaction_id="00000000-0000-4000-8000-000000000002", hostname="mike-november", state="provisioning", private_key="PRIVATE", public_key="ssh-ed25519 AAAA", requested_at=DAY),
    )

from CTFd.cache import cache  # noqa: E402

cache.clear()
