"""What has to hold for the database after every upgrade, import or restore."""
import difflib
import json
import time
from pathlib import Path

from scoreboard import Browser

HERE = Path(__file__).resolve().parent
SCHEMA = HERE / "schema.txt"


def schema_text(schema):
    lines = []
    for table, details in schema.items():
        lines += [table, *(f"  {line}" for line in details), ""]
    return "\n".join(lines)


def accepted_differences():
    """Lines like "3.7.2 import | users | + index x (y)", with the reason above."""
    lines = (HERE / "accepted-differences.txt").read_text().splitlines()
    return {tuple(p.strip() for p in line.split(" | ")) for line in lines if line and not line.startswith("#")}


def schema_differences(state):
    """How the schema differs from schema.txt, as (table, "+ or - line")."""
    wanted, table = {}, None
    for line in SCHEMA.read_text().splitlines():
        if line.startswith("  "):
            wanted[table].append(line.strip())
        elif line:
            table = line
            wanted[table] = []
    found = set()
    for table in wanted.keys() | state["schema"].keys():
        old, new = set(wanted.get(table, [])), set(state["schema"].get(table, []))
        found |= {(table, f"- {line}") for line in old - new} | {(table, f"+ {line}") for line in new - old}
    return sorted(found)


def check_schema(state, path=None):
    """The schema is the one in schema.txt, which a fresh install has too."""
    accepted = {(t, d) for p, t, d in accepted_differences() if p == path}
    found = set(schema_differences(state))
    unexpected = sorted(found - accepted)
    assert not unexpected, "\n".join(f"{path or 'fresh install'} | {t} | {d}" for t, d in unexpected)
    unused = sorted(accepted - found)
    assert not unused, f"accepted differences that don't occur any more: {unused}"


def check_migrations(state):
    for name, revisions in state["migrations"].items():
        assert len(revisions["newest"]) == 1, f"{name} has more than one newest migration: {revisions}"
        assert revisions["current"] == revisions["newest"], f"{name} is not at its newest migration"
    assert {"core", "CTFd_first_blood", "dynamic_challenges", "rfctf_vms"} <= state["migrations"].keys()


def loose(value):
    """The same value as an export, MariaDB and each version may write it."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value.rstrip("Z").removesuffix(".000000")
        if isinstance(value, (dict, list)):
            return json.dumps(value, sort_keys=True)
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return "" if value is None else str(float(value))
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


# Written by CTFd itself while it starts or while the checks use it
CHANGING_SETTINGS = ("_alembic_version", "ctf_version", "next_update_check", "version_latest", "ctf_theme")


# Columns CTFd itself renamed, keeping their values
RENAMED = {
    ("dynamic_challenge", name): f"dynamic_{name}" for name in ("initial", "minimum", "decay", "function")
}


def check_data(before, after):
    """No table, row or value from before is gone or different. New columns,
    tables and settings may have appeared."""
    for table, rows in before.items():
        if table == "alembic_version":
            continue
        if not rows:
            assert not after.get(table), f"{table} was empty"
            continue
        assert table in after, f"{table} is gone"
        columns = rows[0].keys()
        key = "key" if table == "config" else "id" if "id" in columns else "user_id"
        old = {row[key]: row for row in rows}
        new = {row[key]: row for row in after[table]}
        if table == "config":
            old = {k: v for k, v in old.items() if not k.endswith(CHANGING_SETTINGS)}
        else:
            assert old.keys() == new.keys(), f"{table} has different rows"
        for row_key, row in old.items():
            assert row_key in new, f"{table} {row_key} is gone"
            for column, value in row.items():
                if table == "config" and column == "id":
                    continue
                if column not in new[row_key]:
                    column = RENAMED.get((table, column), column)
                if column not in new[row_key] and value in (None, ""):
                    continue
                assert column in new[row_key], f"{table}.{column} is gone"
                assert loose(value) == loose(new[row_key][column]), f"{table} {row_key} {column}"


def check_works(board, vm_settings=None):
    """The game can go on: people from before log in, solve and use VMs."""
    admin = Browser(board.url, "admin", "admin-password")
    player = Browser(board.url, "blue-2", "player-password")
    assert admin.get("/admin/statistics").status_code == 200

    challenges = {c["name"]: c["id"] for c in player.api("GET", "/challenges").json()["data"]}
    assert "unsolved blood" in challenges and "standard 3" not in challenges
    before = dict(board.standings())
    answer = player.api(
        "POST", "/challenges/attempt",
        {"challenge_id": challenges["unsolved blood"], "submission": "flag for unsolved blood"},
    ).json()
    assert answer["data"]["status"] == "correct"
    assert dict(board.standings())["blue"] == before["blue"] + 70 + 7

    file = player.api("GET", f"/challenges/{challenges['standard 1']}").json()["data"]["files"][0]
    assert player.get(file).content == bytes(range(256)) * 64

    # Deleting goes through the foreign keys
    solve = next(
        s for s in admin.api("GET", "/submissions?type=correct").json()["data"]
        if s["challenge"]["name"] == "unsolved blood"
    )
    assert admin.api("DELETE", f"/submissions/{solve['id']}").status_code == 200
    assert dict(board.standings()) == before

    if vm_settings:
        # The poller is running already and has to notice
        assert "Settings saved." in admin.post("/admin/vms/settings", **vm_settings).text
        assert player.post("/my-vm/start").status_code == 200
        deadline = time.monotonic() + 40
        while "ssh -i RFCTF_Key" not in (page := player.get("/my-vm").text):
            assert time.monotonic() < deadline, page
            time.sleep(0.5)
        assert "PRIVATE KEY" in player.get("/my-vm/key").text
        player.post("/my-vm/destroy")
        assert "have a VM" in player.get("/my-vm").text
