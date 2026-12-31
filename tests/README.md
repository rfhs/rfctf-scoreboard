# Tests

`tests/run` runs everything against `rfctf-scoreboard:latest`, exactly as CI does. It needs Docker and Python 3, and Chrome or `$(tests/venv) -m playwright install chromium` for the browser suite. `tests/run db browser` runs only those suites; `SUITE_ARGS="-k deleted" tests/run plugins` passes arguments to pytest.

| Suite | What it checks |
|---|---|
| `lint` | shellcheck, hadolint, actionlint, and a scan for secrets |
| `plugins` | Every plugin function through the web, inside the image, on its MariaDB and Redis. AWS is a [moto](https://github.com/getmoto/moto) server and Discord a small fake. Also tries every route, CTFd's included, as somebody who shouldn't get in. Also runs the first blood plugin's own tests |
| `bugs` | The `plugins` suite itself: plants known bugs and expects it to notice |
| `db` | Fresh installs, upgrades and imports all end with the same schema, all data and a working game. Interrupted upgrades, failed backups, downgrades, killed services and broken imports lose nothing |
| `browser` | Submitting flags, the VM pages, editing bonuses, the countdown, and hostile names on the admin pages in Chrome |
| `script` | `run-scoreboard`: start, rehearse, upgrade, go back |

## By hand

- `tests/import-real-backup <export>...` imports real exports into throwaway scoreboards and compares every value. Exports hold players' data: never add one to this repository.
- One real VM: start, restart and destroy it as an admin on a scoreboard with the real queues. Nothing here can check the AWS side.

## Files the database suite compares with

- `db/schema.txt`: the schema of a fresh install. `UPDATE_SCHEMA=1 tests/run db` rewrites it.
- `db/accepted-differences.txt`: where an imported or upgraded database may differ from it, and why.
- `db/exports/`: exports of the made-up game in `db/seed.py`, written by CTFd 3.7.2 and 3.8.4. `db/make-export <version>` makes them again after `seed.py` changes.
