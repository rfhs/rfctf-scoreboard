# RFCTF scoreboard

The scoreboard of the [RF Hackers Sanctuary](https://rfhackers.com) RF Capture the Flag: an unmodified release of [CTFd](https://github.com/CTFd/CTFd) with our plugins and logo, in one Docker image.

| Part | What it adds |
|---|---|
| [`plugins/rfctf_vms`](plugins/rfctf_vms) | A cloud VM for each contestant: start, restart, destroy, key download. Admins manage everyone's |
| [`plugins/rfctf_reset`](plugins/rfctf_reset) | Admin page to hide all challenges, wipe scores and wipe notifications between games |
| [`plugins/rfctf_countdown`](plugins/rfctf_countdown) | The time left in the game |
| [CTFd_first_blood](https://github.com/rfhs/CTFd_first_blood) | Bonus points for the first solves of a challenge. Our fork of [the original](https://github.com/krzys-h/CTFd_first_blood) by krzys-h, by way of [Feals-404's fork](https://github.com/Feals-404/CTFd_first_blood) |
| [ctfd-discord-webhook-plugin](https://github.com/sigpwny/ctfd-discord-webhook-plugin) | Announces solves on Discord. Patched here so that a slow Discord doesn't slow a flag submission down |
| [`themes/rfhstheme`](themes/rfhstheme) | Our logo. Everything else comes from CTFd's own theme |

MariaDB, Redis, CTFd and the VM poller all run in the image, under supervisord. Everything that has to survive is in one directory on the host.

## Run it

```sh
cp scoreboard.env.example scoreboard.env   # and fill it in
sudo ./run-scoreboard
```

It listens on `127.0.0.1:8000` and keeps its data in `/srv/rfctf-scoreboard`; the top of [`run-scoreboard`](run-scoreboard) lists the settings that change this. HTTPS belongs to a proxy in front: see [docs/reverse-proxy.md](docs/reverse-proxy.md).

`scoreboard.env` is never committed. The database password and CTFd's secret key are generated on the first start and kept with the data.

## Look after it

| To | Run |
|---|---|
| Upgrade | `run-scoreboard --rehearse`, then `run-scoreboard --pull` ([details](docs/upgrading.md)) |
| Back up | `docker exec scoreboard scoreboard-backup` |
| Go back to a backup | `run-scoreboard --restore <name>` |
| Load a CTFd export | [docs/importing.md](docs/importing.md) |
| Reset scores and hide the challenges for the next event | `docker exec scoreboard scoreboard-reset --yes` (backs up first), or Admin Panel → Between games (**doesn't** back up) |

## Contestant VMs

| | Player, during the game | Player, before or after | Admin, any time |
|---|---|---|---|
| Start, restart | their own | no | anyone's |
| See the address and the desktops' password, download the key | their own | no | anyone's |
| Destroy | their own | their own | anyone's, or all |

Players need a verified email address. A VM deletes itself 24 hours after the end that the game had when the VM was created. One that an admin starts between events runs until it is destroyed.

Set it up on Admin Panel → VMs; only the AWS region and keys are in `scoreboard.env`. It is off until both queues are set. [docs/contestant-vms.md](docs/contestant-vms.md) explains the settings, how the scoreboard, AWS and [rfctf-container](https://github.com/rfhs/rfctf-container) work together, and what to check when a VM never becomes ready.

## Security

Attacking the scoreboard is part of our game. [docs/security.md](docs/security.md) says what keeps players apart, what to check in AWS before a game, and what is left open on purpose.

## Build and test it

```sh
./build            # the versions pinned in versions.env
./build --latest   # the newest CTFd release
tests/run          # every test suite
```

`FIRST_BLOOD_SOURCE=<directory> ./build` uses a local checkout of that plugin. The suites are described in [tests/README.md](tests/README.md).

To move to a new CTFd release, change `CTFD_VERSION` in `versions.env`. If the database suite then reports a different schema, `UPDATE_SCHEMA=1 tests/run db` rewrites `tests/db/schema.txt`, so the change shows up in review.

CI runs everything on each push and publishes `ghcr.io/rfhs/rfctf-scoreboard` from `main` once all of it passes. Every Monday it also tests the newest CTFd release, without publishing.

## License

Our code is under the Apache License 2.0, see [LICENSE](LICENSE), like CTFd, CTFd_first_blood and ctfd-discord-webhook-plugin. Everything else in the image keeps its own license.
