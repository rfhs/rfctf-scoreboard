# Upgrading, and going back

```sh
run-scoreboard --rehearse     # tries the upgrade on a copy of the data, without network
run-scoreboard --pull         # does it
```

The scoreboard is down while it upgrades, usually for less than a minute.

When a container starts with a different image version than the data was last used with, it:

1. Saves the database to `backups/<time>-<old version>-upgrade.sql.gz`. If that fails, nothing else happens.
2. Upgrades MariaDB's own tables, then CTFd's and the plugins'.
3. Starts serving.

If step 2 is interrupted or fails, the next start loads that backup and begins again, whichever image it uses. The last 10 of these backups are kept (`KEEP_UPGRADE_BACKUPS`).

## Going back to an older image

A database can't be downgraded, so an older CTFd refuses to start on newer data. Restore the backup the upgrade made. **Anything that happened since then is lost.**

```sh
ls /srv/rfctf-scoreboard/backups
SCOREBOARD_IMAGE=ghcr.io/rfhs/rfctf-scoreboard:<old tag> \
  run-scoreboard --restore <time>-<old version>-upgrade.sql.gz
```

The database it replaces is kept as `mysql.before-restore-<time>`. Delete it once you're sure.

VMs started after the backup was made are not in it. Destroy them before restoring, or they keep running with nobody to stop them.

## Backups

`docker exec scoreboard scoreboard-backup [label]` saves the database and the uploaded files. They contain password hashes and the private keys of running VMs, so treat them like the live data. These are not deleted automatically.
