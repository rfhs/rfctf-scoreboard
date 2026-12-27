"""Prints the database as JSON: its schema, rows and migration state. Runs
inside a container of any version, with DATABASE_URL set."""
import base64
import datetime
import glob
import json
import os
import re
import sys

import pymysql
from sqlalchemy.engine.url import make_url

url = make_url(os.environ["DATABASE_URL"])
connection = pymysql.connect(host=url.host, user=url.username, password=url.password, database=url.database, charset="utf8mb4")


def rows(query, *args):
    with connection.cursor(pymysql.cursors.DictCursor) as cursor:
        cursor.execute(query, args)
        return cursor.fetchall()


def plain(value):
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value


def schema():
    tables = {}
    for row in rows("SELECT table_name AS t, table_collation AS c FROM information_schema.tables WHERE table_schema = DATABASE()"):
        tables[row["t"]] = [f"collation {row['c']}"]
    for row in rows(
        "SELECT table_name AS t, column_name AS c, column_type AS ty, is_nullable AS n, column_default AS d, extra AS e, collation_name AS co "
        "FROM information_schema.columns WHERE table_schema = DATABASE()"
    ):
        parts = ["column", row["c"], row["ty"], "null" if row["n"] == "YES" else "not null", f"default {row['d']}", row["e"], row["co"] or ""]
        tables[row["t"]].append(" ".join(p for p in parts if p))
    for row in rows(
        "SELECT table_name AS t, index_name AS i, MAX(non_unique) AS n, GROUP_CONCAT(column_name ORDER BY seq_in_index) AS c "
        "FROM information_schema.statistics WHERE table_schema = DATABASE() GROUP BY table_name, index_name"
    ):
        tables[row["t"]].append(f"{'index' if row['n'] else 'unique'} {row['i']} ({row['c']})")
    for row in rows(
        "SELECT k.table_name AS t, k.constraint_name AS n, k.column_name AS c, k.referenced_table_name AS rt, k.referenced_column_name AS rc, r.delete_rule AS d "
        "FROM information_schema.key_column_usage k JOIN information_schema.referential_constraints r "
        "ON r.constraint_schema = k.constraint_schema AND r.constraint_name = k.constraint_name AND r.table_name = k.table_name "
        "WHERE k.table_schema = DATABASE() AND k.referenced_table_name IS NOT NULL"
    ):
        tables[row["t"]].append(f"foreign key {row['n']} ({row['c']}) -> {row['rt']} ({row['rc']}) on delete {row['d'].lower()}")
    for row in rows("SELECT table_name AS t, check_clause AS c FROM information_schema.check_constraints WHERE constraint_schema = DATABASE()"):
        tables[row["t"]].append(f"check {row['c']}")
    return {table: sorted(lines) for table, lines in sorted(tables.items())}


def data(tables):
    result = {}
    for table in tables:
        found = [{k: plain(v) for k, v in row.items()} for row in rows(f"SELECT * FROM `{table}`")]
        result[table] = sorted(found, key=lambda row: json.dumps(row, sort_keys=True))
    return result


def revisions(directory):
    """Every revision and the ones nothing follows, from the files alone."""
    found, followed = set(), set()
    for path in glob.glob(os.path.join(directory, "*.py")):
        text = open(path).read()
        match = re.search(r"^revision = [\"'](.+?)[\"']", text, re.M)
        if match:
            found.add(match.group(1))
            followed.update(re.findall(r"[\"'](\w+)[\"']", re.search(r"^down_revision = (.*)", text, re.M).group(1)))
    return sorted(found - followed)


def migrations():
    # A setting can be there twice; CTFd uses the first
    config = {row["key"]: row["value"] for row in rows("SELECT `key`, value FROM config ORDER BY id DESC")}
    state = {"core": {"newest": revisions("/opt/CTFd/migrations/versions"), "current": [r["version_num"] for r in rows("SELECT version_num FROM alembic_version")]}}
    for directory in glob.glob("/opt/CTFd/CTFd/plugins/*/migrations"):
        plugin = directory.split("/")[-2]
        state[plugin] = {"newest": revisions(directory), "current": [config.get(f"{plugin}_alembic_version")]}
    return state


tables = schema()
json.dump({"schema": tables, "data": data(tables), "migrations": migrations()}, sys.stdout)
