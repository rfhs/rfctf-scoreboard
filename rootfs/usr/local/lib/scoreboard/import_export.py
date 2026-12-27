import json
import sys
import zipfile

sys.path.insert(0, "/opt/CTFd")

from CTFd import create_app  # noqa: E402
from CTFd.cache import clear_challenges, clear_standings  # noqa: E402
from CTFd.models import db  # noqa: E402
from CTFd.plugins.dynamic_challenges import DynamicChallenge  # noqa: E402
from CTFd.utils.exports import import_ctf  # noqa: E402

COLUMNS = ("dynamic_initial", "dynamic_minimum", "dynamic_decay", "dynamic_function")


def restore_dynamic_scoring(path):
    """CTFd's importer inserts these values and then runs a migration that
    overwrites them with the empty columns they once replaced."""
    with zipfile.ZipFile(path) as export:
        if "db/dynamic_challenge.json" not in export.namelist():
            return
        content = export.read("db/dynamic_challenge.json")
    table = DynamicChallenge.__table__
    for row in json.loads(content)["results"] if content else []:
        values = {column: row[column] for column in COLUMNS if column in row}
        if values:
            db.session.execute(table.update().where(table.c.id == row["id"]).values(values))
    db.session.commit()
    clear_challenges()
    clear_standings()


app = create_app()
with app.app_context():
    # CTFd's own import_ctf command exits with 0 when the import fails
    import_ctf(sys.argv[1])
    restore_dynamic_scoring(sys.argv[1])
