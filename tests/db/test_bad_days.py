"""Interruptions, failures and mistakes must never cost data."""
import os
import re
import time
import zipfile
from pathlib import Path

import pytest
import requests
from checks import check_data, check_works

from scoreboard import docker

OLD = os.environ.get("OLD_IMAGES", "rfctf-scoreboard:from-3.8.4").split()[-1]

EXPORT = Path(__file__).resolve().parent / "exports" / "ctfd-3.8.4.zip"

# A plugin whose migration changes the schema and then waits to be killed
SLOW_PLUGIN = '''
from CTFd.plugins.migrations import upgrade
def load(app):
    upgrade(plugin_name="slow")
'''
SLOW_MIGRATION = '''
import os, time
revision = "aaaaaaaaaaaa"
down_revision = None
def upgrade(op=None):
    op.execute("CREATE TABLE half_done (id INT)")
    op.execute("ALTER TABLE users ADD COLUMN half_done INT")
    op.execute("DELETE FROM awards")
    print("HALFWAY", flush=True)
    time.sleep(int(os.environ["SLOW"]))
    op.execute("DROP TABLE half_done")
'''


def backups(board):
    return board.exec("ls", "/data/backups").stdout.split()


@pytest.fixture
def slow_plugin(tmp_path):
    """Options that add the plugin and make the image count as a new version."""
    plugin = tmp_path / "slow"
    (plugin / "migrations").mkdir(parents=True)
    (plugin / "__init__.py").write_text(SLOW_PLUGIN)
    (plugin / "migrations" / "slow.py").write_text(SLOW_MIGRATION)
    version = tmp_path / "version"
    version.write_text("CTFD_VERSION=9.9.9\nIMAGE_VERSION=9.9.9-slow\n")
    for path in (tmp_path, plugin, plugin / "migrations"):
        path.chmod(0o755)
    return [
        "--volume", f"{plugin}:/opt/CTFd/CTFd/plugins/slow:ro",
        "--volume", f"{version}:/etc/scoreboard/version:ro",
    ]


def kill_halfway(board, image, slow_plugin):
    board.run(image, *slow_plugin, "--env", "SLOW=600", wait=False)
    deadline = time.monotonic() + 120
    while "HALFWAY" not in board.logs():
        assert time.monotonic() < deadline, board.logs()
        time.sleep(0.2)
    docker("kill", board.name)


def test_upgrade_killed_halfway_is_repeated(board, image, slow_plugin):
    board.run(image)
    board.seed()
    before = board.inspect_db()["data"]
    kill_halfway(board, image, slow_plugin)
    kill_halfway(board, image, slow_plugin)

    board.run(image, *slow_plugin, "--env", "SLOW=0")
    assert "didn't finish; starting over" in board.messages()
    after = board.inspect_db()
    assert after["migrations"]["slow"]["current"] == ["aaaaaaaaaaaa"]
    assert "half_done" not in after["data"]
    # This migration deletes the awards, once, from the original data
    for table in ("awards", "first_blood_award"):
        assert after["data"].pop(table) == []
        assert before.pop(table)
    check_data(before, after["data"])
    assert len(backups(board)) == 1


def test_upgrade_killed_halfway_and_back_to_the_old_image(board, image, slow_plugin):
    board.run(image)
    board.seed()
    before = board.inspect_db()["data"]
    kill_halfway(board, image, slow_plugin)

    board.run(image)
    after = board.inspect_db()["data"]
    check_data(before, after)
    assert "half_done" not in after["users"][0] and "half_done" not in after
    check_works(board)


def test_failing_migration_serves_nothing_and_loses_nothing(board, image, slow_plugin, tmp_path):
    board.run(image)
    board.seed()
    before = board.inspect_db()["data"]
    migration = tmp_path / "slow" / "migrations" / "slow.py"
    migration.write_text(migration.read_text().replace("time.sleep", "raise RuntimeError"))
    board.run(image, *slow_plugin, "--env", "SLOW=0", wait=False)
    assert board.wait_stopped() != 0
    assert "the database migration failed" in board.messages()
    assert "Listening at" not in board.logs()
    board.run(image)
    check_data(before, board.inspect_db()["data"])


def test_failed_backup_stops_the_upgrade(board, image):
    board.run(OLD)
    board.seed()
    before = board.inspect_db()["data"]
    version = board.exec("cat", "/data/version").stdout
    board.run(image, "--volume", "/bin/false:/usr/bin/mariadb-dump:ro", wait=False)
    assert board.wait_stopped() != 0
    assert "the backup failed, so the upgrade was not started" in board.messages()
    board.run(OLD)
    assert board.exec("cat", "/data/version").stdout == version
    check_data(before, board.inspect_db()["data"])


def test_downgrade_is_refused(board, image):
    board.run(image)
    board.seed()
    before = board.inspect_db()["data"]
    board.run(OLD, wait=False)
    assert board.wait_stopped() != 0
    assert "newer than this image's" in board.messages()
    board.run(image)
    assert "upgrading" not in board.messages()
    check_data(before, board.inspect_db()["data"])


def test_back_to_the_old_image_with_its_backup(board, image):
    board.run(OLD)
    board.seed()
    before, standings = board.inspect_db()["data"], board.standings()
    board.run(image)
    (backup,) = backups(board)
    board.stop()
    board.on_data(OLD, f"scoreboard-restore {backup}")
    board.run(OLD)
    check_data(before, board.inspect_db()["data"])
    assert board.standings() == standings
    check_works(board)
    # The replaced database is kept
    assert "mysql.before-restore-" in board.exec("ls", "/data").stdout


def test_backup_and_restore(board, image):
    board.run(image, "--restart", "unless-stopped")
    board.seed()
    before, standings = board.inspect_db()["data"], board.standings()
    name = board.exec("scoreboard-backup").stdout.strip()
    board.shell("db ctfd -e 'DELETE FROM users; DELETE FROM challenges'; rm -rf /data/uploads/*")

    board.exec("scoreboard-restore", name, check=False)
    deadline = time.monotonic() + 120
    while "restoring" not in board.messages():
        assert time.monotonic() < deadline, board.logs()
        time.sleep(0.5)
    board.wait_healthy()
    check_data(before, board.inspect_db()["data"])
    assert board.standings() == standings
    check_works(board)
    assert board.exec("scoreboard-restore", "nonsense.sql.gz", check=False).returncode != 0


def test_same_image_again_changes_nothing(board, image):
    board.run(image)
    board.seed()
    before = board.inspect_db()
    secrets = board.exec("sh", "-c", "cat /data/secrets/*").stdout
    for _ in range(2):
        board.run(image)
        assert "upgrading" not in board.messages()
        after = board.inspect_db()
        assert after["schema"] == before["schema"]
        assert after["migrations"] == before["migrations"]
        check_data(before["data"], after["data"])
        check_data(after["data"], before["data"])
        assert board.exec("sh", "-c", "cat /data/secrets/*").stdout == secrets
    assert backups(board) == []


def test_sessions_and_a_clean_shutdown(board, image):
    from scoreboard import Browser

    board.run(image)
    board.seed()
    player = Browser(board.url, "red-1", "player-password")
    docker("stop", "--time", "120", board.name)
    assert board.state()["ExitCode"] == 0
    assert "Shutdown complete" in board.logs()
    docker("start", board.name)
    board.wait_healthy()
    assert "crash recovery" not in board.logs().lower()
    player.url = board.url
    assert "red-1" in player.get("/user").text


def test_killed_services_come_back(board, image):
    board.run(image)
    board.seed()
    before = board.inspect_db()["data"]
    for process in ("mariadbd", "redis-server", "gunicorn"):
        board.exec("pkill", "-KILL", "-f", f"^[^ ]*{process}|/opt/venv/bin/{process}")
        deadline = time.monotonic() + 60
        while True:
            try:
                if requests.get(f"{board.url}/api/v1/scoreboard", timeout=5).ok:
                    break
            except requests.RequestException:
                pass
            assert time.monotonic() < deadline, f"{process} didn't come back"
            time.sleep(0.5)
    check_data(before, board.inspect_db()["data"])


def test_a_service_that_cannot_run_stops_the_container(board, image):
    board.run(image)
    board.shell("chmod 000 /data/redis; chown root /data/redis; mv /usr/bin/redis-server /usr/bin/gone; pkill -KILL redis-server")
    board.wait_stopped(60)
    assert "service failed for good" in board.logs()


def test_import_of_a_broken_file_keeps_everything(board, image):
    board.run(image)
    board.seed()
    before = board.inspect_db()["data"]
    board.shell("db ctfd -e 'DELETE FROM rfctf_vms'; echo garbage > /tmp/broken.zip")
    before["rfctf_vms"] = []
    result = board.exec("scoreboard-import", "/tmp/broken.zip", check=False)
    assert result.returncode != 0 and "the import failed" in result.stderr
    board.wait_healthy()
    check_data(before, board.inspect_db()["data"])


def test_import_that_fails_halfway_is_undone(board, image, tmp_path):
    broken = tmp_path / "broken.zip"
    with zipfile.ZipFile(EXPORT) as good, zipfile.ZipFile(broken, "w") as bad:
        for name in good.namelist():
            content = good.read(name)
            bad.writestr(name, b'{"results": [{"id": "x", "nope' if name == "db/solves.json" else content)
    board.run(image)
    board.seed()
    before, standings = board.inspect_db()["data"], board.standings()
    docker("cp", broken, f"{board.name}:/tmp/broken.zip")
    result = board.exec("scoreboard-import", "--force", "/tmp/broken.zip", check=False)
    assert result.returncode != 0 and "the data from before it is back" in result.stderr
    board.wait_healthy()
    check_data(before, board.inspect_db()["data"])
    assert board.standings() == standings
    check_works(board)


def test_import_refuses_to_forget_running_vms(board, image):
    board.run(image)
    board.seed()
    result = board.exec("scoreboard-import", "/tests/db/exports/ctfd-3.8.4.zip", check=False)
    assert result.returncode != 0 and "2 VMs are running" in result.stderr
    assert len(board.inspect_db()["data"]["rfctf_vms"]) == 2


def test_reset_for_the_next_event(board, image):
    board.run(image)
    board.seed()
    before = board.inspect_db()["data"]
    assert board.exec("scoreboard-reset", check=False).returncode != 0
    board.exec("scoreboard-reset", "--yes")
    after = board.inspect_db()["data"]
    for table in ("submissions", "solves", "awards", "first_blood_award", "unlocks", "ratings"):
        assert after[table] == [], table
    assert {c["state"] for c in after["challenges"]} == {"hidden"}
    assert {c["value"] for c in after["challenges"] if c["name"].startswith("dynamic")} == {500}
    for table in ("users", "teams", "flags", "hints", "first_blood_challenge", "rfctf_vms", "pages", "files"):
        assert after[table] == before[table], table
    assert board.standings() == []
    assert re.search(r"before-reset\.sql\.gz", " ".join(backups(board)))


def test_old_upgrade_backups_are_removed(board, image, tmp_path):
    board.run(image, "--env", "KEEP_UPGRADE_BACKUPS=2")
    board.exec("scoreboard-backup")
    board.shell("for i in 1 2 3; do touch /data/backups/2020010${i}T000000Z-old-upgrade.sql.gz; done")
    version = tmp_path / "version"
    version.write_text("CTFD_VERSION=9.9.9\nIMAGE_VERSION=9.9.9-next\n")
    board.run(image, "--env", "KEEP_UPGRADE_BACKUPS=2", "--volume", f"{version}:/etc/scoreboard/version:ro")
    left = backups(board)
    assert len([name for name in left if name.endswith("-upgrade.sql.gz")]) == 2
    assert "20200103T000000Z-old-upgrade.sql.gz" in left
    assert len([name for name in left if "-upgrade" not in name]) == 2
