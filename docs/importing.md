# Importing a CTFd export

An import **replaces everything**: challenges, accounts, scores and settings. The current data is backed up first, and put back if the import fails.

1. On the old scoreboard, destroy all VMs. An export made while they run contains their private keys, and the import doesn't know about them.
2. Export: Admin Panel → Config → Backup → Export.
3. Copy the file in and import it:

   ```sh
   docker cp export.zip scoreboard:/tmp/export.zip
   docker exec scoreboard scoreboard-import /tmp/export.zip
   ```

The settings on Admin Panel → VMs are replaced as well. An export from a scoreboard that didn't have them leaves them empty: note them down before, and fill them in after.

Use this command rather than the import in the admin panel. CTFd's own importer loses the scoring settings of `dynamic` challenges ([CTFd#3075](https://github.com/CTFd/CTFd/pull/3075)), and leaves a half-imported database behind when it fails.

To check an export beforehand, on a throwaway scoreboard:

```sh
tests/import-real-backup export.zip
```

Exports from CTFd 3.5.1 up to the version in `versions.env` have been imported this way.

## Moving from the old scoreboard

1. Do the above, and check that the scoreboard looks right on `127.0.0.1:8000`.
2. Fill in the settings on Admin Panel → VMs. Then start, restart and destroy one VM as an admin. This is the only part the tests can't cover, because they use a stand-in for AWS.
3. Point the proxy at the new scoreboard, and remove its old `location /vm` block ([reverse-proxy.md](reverse-proxy.md)).
4. Stop the old VM poller. Two of them would take each other's replies from the queue.
