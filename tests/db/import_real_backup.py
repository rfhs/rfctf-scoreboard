import collections
import json
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checks import check_data, check_migrations, schema_differences  # noqa: E402

from scoreboard import IMAGE, Browser, Scoreboard, docker  # noqa: E402

ADD_USERS = """
import sys
sys.path.insert(0, "/opt/CTFd")
from CTFd import create_app
with create_app().app_context():
    from CTFd.models import Admins, db
    db.session.add(Admins(name="import-check", email="import-check@invalid.example", password="import-check", verified=True, hidden=True))
    db.session.commit()
"""


def as_zip(path, directory):
    if path.is_file():
        return path
    target = Path(directory) / "export.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(path.rglob("*")):
            if file.is_file():
                archive.write(file, file.relative_to(path))
    return target


def without_duplicates(rows):
    """CTFd reads the first row of a setting that is there twice."""
    seen = {}
    for row in sorted(rows, key=lambda row: row["id"]):
        seen.setdefault(row["key"], row)
    return list(seen.values())


def check(path):
    lines = [f"== {path.name}"]
    board = Scoreboard()
    try:
        with tempfile.TemporaryDirectory() as directory:
            export = as_zip(path, directory)
            with zipfile.ZipFile(export) as archive:
                before = {
                    Path(name).stem: json.loads(content)["results"] if (content := archive.read(name)) else []
                    for name in archive.namelist()
                    if name.startswith("db/") and name.endswith(".json")
                }
                uploads = {n for n in archive.namelist() if n.startswith("uploads/") and not n.endswith("/")}
            board.run(IMAGE)
            docker("cp", export, f"{board.name}:/tmp/export.zip")
            board.exec("scoreboard-import", "/tmp/export.zip")
        state = board.inspect_db()
        check_migrations(state)
        lines += [f"  schema: {table}: {what}" for table, what in schema_differences(state)]
        before["config"] = without_duplicates(before["config"])
        state["data"]["config"] = without_duplicates(state["data"]["config"])
        check_data(before, state["data"])
        found = set(board.shell("cd /data; find uploads -type f").stdout.split("\n"))
        assert uploads <= found, f"{len(uploads - found)} uploaded files are missing"

        board.shell(f"cat > /tmp/add.py <<'X'\n{ADD_USERS}\nX\ncd /opt/CTFd; as_ctfd python /tmp/add.py")
        admin = Browser(board.url, "import-check", "import-check")
        for page in ("/", "/scoreboard", "/teams", "/challenges", "/admin/statistics", "/admin/challenges", "/admin/users", "/admin/submissions", "/admin/config"):
            assert admin.get(page).status_code == 200, page
        kinds = collections.Counter(c["type"] for c in before["challenges"])
        for kind in kinds:
            one = next(c["id"] for c in before["challenges"] if c["type"] == kind)
            assert admin.api("GET", f"/challenges/{one}").json()["success"], f"challenge {one}"
            assert admin.get(f"/admin/challenges/{one}").status_code == 200, f"challenge {one}"
        lines.append(
            f"  ok: {len(before['users'])} users, {len(before['teams'])} teams, "
            f"{sum(kinds.values())} challenges ({', '.join(f'{n} {k}' for k, n in kinds.items())}), "
            f"{len(before['solves'])} solves, {len(uploads)} files"
        )
        return True, lines
    except Exception as error:
        return False, [*lines, f"  FAILED: {type(error).__name__}: {error}"]
    finally:
        board.remove()


paths = [Path(argument).expanduser().resolve() for argument in sys.argv[1:]]
if not paths or not all(path.exists() for path in paths):
    sys.exit("usage: tests/import-real-backup <export.zip or unpacked export directory>...")
failed = False
with ThreadPoolExecutor(4) as pool:
    for ok, lines in pool.map(check, paths):
        print("\n".join(lines), flush=True)
        failed |= not ok
sys.exit(failed)
