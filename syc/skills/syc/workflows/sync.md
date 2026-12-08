# Sync

Run `syc sync` once after a batch of writes, not after every write. With no
positional names it syncs the selected instance. Use `syc -i NAME sync` to
select one explicitly.

To push changes from a writer and then pull them on a replica that shares the
same cloud sync target, put the writer first and the replica second:

```sh
syc sync server desktop
```

`syc sync [INSTANCE ...]` processes positional names in order and stops at the
first failure. Do not combine positional names with `-i`.

1. Check the exit code. Stdout is one JSON result; `structuredContent.instances`
   lists attempted instances in order with `instance`, `ok`, and `message`.
2. Exit 0 means each attempted instance advanced its sync timestamp and
   reported successful sync statistics. It does not prove that replicas have
   identical data. Read back a specific note on the replica if you need to
   verify it arrived.
3. On exit 1, report the failed instance and its message to the user and stop.
   Do not loop or retry automatically. If sync did not appear to run, check
   that sync is enabled, the instance is logged in to a SiYuan account, and a
   sync provider is configured.

A large sync can run for minutes, and a proxy in front of the instance may
drop the HTTP connection while SiYuan keeps syncing. When the connection drops,
`syc` does not resend the request. It polls the instance's sync status until
that sync finishes, for up to 900 seconds per instance by default. Change the
limit with `--recovery-timeout SECONDS`. HTTP and API errors still fail
immediately.

Exit 1 therefore means the sync failed or its outcome is unknown; a message
with `Outcome unknown` means no result appeared within the limit. Either way,
stop and report it. Do not sync a replica after it: the replica may pull stale
data.

For a status-only check, use `syc call sync '{"action":"status"}'` on the
selected instance.
