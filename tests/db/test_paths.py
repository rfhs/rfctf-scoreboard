"""Every way a database can arrive at this image, and the same checks after each."""
import json
import os
import zipfile
from pathlib import Path

import pytest
from checks import SCHEMA, check_data, check_migrations, check_schema, check_works, schema_text

from scoreboard import docker

EXPORTS = Path(__file__).resolve().parent / "exports"

# Images to upgrade from. OLD_IMAGES holds those with an older CTFd, which
# tests/run builds, and PUBLISHED_IMAGES earlier releases of this image.
OLD_IMAGES = os.environ.get("OLD_IMAGES", "rfctf-scoreboard:from-3.8.4").split()
PUBLISHED_IMAGES = os.environ.get("PUBLISHED_IMAGES", "").split()


def tag(image):
    return image.rsplit(":")[-1]


def test_fresh_install(board, image, aws):
    board.run(image, *aws.options)
    state = board.inspect_db()
    if os.environ.get("UPDATE_SCHEMA"):
        SCHEMA.write_text(schema_text(state["schema"]))
    check_schema(state)
    check_migrations(state)
    board.seed()
    check_works(board, vm_settings=aws.settings)


@pytest.mark.parametrize("old", OLD_IMAGES + PUBLISHED_IMAGES, ids=tag)
def test_upgrade(board, image, aws, old):
    board.run(old)
    board.seed()
    before, standings = board.inspect_db()["data"], board.standings()

    board.run(image, *aws.options)
    assert "backing up first" in board.messages()
    after = board.inspect_db()
    check_schema(after, f"{tag(old)} upgrade" if old in OLD_IMAGES else None)
    check_migrations(after)
    check_data(before, after["data"])
    assert board.standings() == standings
    # Nobody has to log in again, and nobody's VM is forgotten
    assert len(after["data"]["rfctf_vms"]) == 2
    if "boots" not in before["rfctf_vms"][0]:
        assert {vm["hostname"]: vm["boots"] for vm in after["data"]["rfctf_vms"]} == {"alpha-bravo": 1, "mike-november": 0}
        assert {vm["expires_at"] for vm in after["data"]["rfctf_vms"]} == {None}
    if "desktop_password" not in before["rfctf_vms"][0]:
        assert {vm["desktop_password"] for vm in after["data"]["rfctf_vms"]} == {None}
    check_works(board, vm_settings=aws.settings)


@pytest.mark.parametrize("version", ("3.7.2", "3.8.4"))
def test_import(board, image, aws, version):
    export = EXPORTS / f"ctfd-{version}.zip"
    with zipfile.ZipFile(export) as archive:
        before = {
            Path(name).stem: json.loads(content)["results"] if (content := archive.read(name)) else []
            for name in archive.namelist() if name.startswith("db/")
        }
    board.run(image, *aws.options)
    docker("cp", export, f"{board.name}:/tmp/export.zip")
    result = board.exec("scoreboard-import", "/tmp/export.zip")
    assert "import finished" in result.stderr
    after = board.inspect_db()
    check_schema(after, f"{version} import")
    check_migrations(after)
    check_data(before, after["data"])
    assert board.standings() == json.loads((EXPORTS / f"ctfd-{version}.standings.json").read_text())
    # The export ended its game relative to the day it was made
    board.python("/tests/db/reopen_game.py")
    check_works(board, vm_settings=aws.settings)

    # and it all survives the next container
    state = board.inspect_db()
    board.run(image, *aws.options)
    assert "backing up" not in board.messages()
    check_data(state["data"], board.inspect_db()["data"])
