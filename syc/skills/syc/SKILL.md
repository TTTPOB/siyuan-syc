---
name: syc
description: Read and edit SiYuan (思源笔记) notes, upload or download note attachments, and trigger SiYuan sync with the syc CLI. Use whenever a task touches SiYuan notebooks, documents, blocks, databases, assets, search, or sync.
---

# SiYuan with syc

`syc` runs official SiYuan MCP tools and uses HTTP for local-file attachment
transfer, Markdown export, and sync. Commands print JSON on stdout. Commands
that reach an instance also print `syc: instance=<name> (<source>)` on stderr
for each instance they attempt.

If `syc` is missing, no instance is configured, or requests fail with HTTP
errors, read [DEPLOYMENT.md](DEPLOYMENT.md).

## Choose the instance first

`syc` picks the instance in this order: `-i NAME`, then `SYC_INSTANCE`, then
this session's `syc use NAME`, then the only configured instance. With several
instances and no selection, commands that reach an instance fail and list the
configured instances. `syc sync INSTANCE ...` selects its instances directly;
do not combine positional names with `-i`.

- In DSH, run `syc use NAME` once per session. Later commands in the same
  session need no flag. If DSH sets `DSH_SQLITE_BROKER`, `use` writes through
  that socket. A broker error is reported without a direct write.
- Other hosts do not have per-session selection yet. Pass `-i NAME` on every
  command.
- A subagent runs in its own session and does not inherit your `syc use`.
  Name the instance in the task you delegate.
- When you cannot tell which instance the user means, ask. Instances can hold
  different data, and replicas of the same notebooks can lag behind each other.

Good: check, then select once.

```sh
syc instances
syc use server
syc call notebook '{"action":"list"}'
```

Good: delegation names the instance.

> Edit the meeting note in SiYuan instance `server`. Run `syc use server`
> before any other `syc` command.

Bad: delegation without an instance.

> Edit the meeting note in SiYuan.

The subagent starts with no selection. Its first command fails, and it may
pick an instance arbitrarily to recover.

## Read the workflow for the task

| Task | Read |
|---|---|
| Find the daily note for a date | `syc daily` (below) |
| Read a whole document body | [`block get_kramdown`](workflows/mcp.md#read-a-whole-document) |
| Export clean Markdown for another tool | [`syc export md`](workflows/mcp.md#export-markdown-for-another-tool) |
| Notes, blocks, search, SQL, databases, any other MCP tool | [workflows/mcp.md](workflows/mcp.md) |
| Put a local file into a note; view or save an attachment | [workflows/assets.md](workflows/assets.md) |
| Sync after a batch of writes, or push from a writer then pull on a replica | [workflows/sync.md](workflows/sync.md) |
| Install, configure, HTTP 403 or connection errors | [DEPLOYMENT.md](DEPLOYMENT.md) |

## Notebook names and IDs

Every notebook parameter, in `syc daily` and in MCP tools, takes a notebook
ID such as `20260101000000-aaaaaaa`, never a name. To turn a name the user
gave into an ID, list the notebooks on the same instance:

```sh
syc call notebook '{"action":"list"}'
```

The text result has one line per notebook:

```text
- journal (id: 20260101000000-aaaaaaa, icon: , closed: false)
- project notes (id: 20260101000001-bbbbbbb, icon: , closed: false)
```

Match the whole name exactly. Names can contain spaces and other characters,
two notebooks may share a name, and a notebook can be renamed while its ID
stays the same. If no notebook or more than one matches, show the user the
list and ask. Look the ID up on each instance you use: the same notebook name
can have a different ID on another instance.

## Daily notes

To find the daily note for a date, run `syc daily` instead of guessing paths
with SQL or search:

```sh
syc daily              # today, in this machine's time zone
syc daily 2026-01-15
syc daily 2026-01-15 --notebook 20260101000000-aaaaaaa   # example ID
```

The notebook comes from `--notebook BOX_ID`, then from `daily_notebook` under
the instance in the syc config:

```toml
[instances.server]
daily_notebook = "20260101000000-aaaaaaa"   # example ID
```

If neither is set, the command fails with exit 2. Ask the user which notebook
holds daily notes and resolve its ID as described above. Do not guess.

The output lists every `candidates` entry with `id`, `hpath`, `title`, and
`has_attr` (the document carries the date attribute). `id` is the note SiYuan
itself selects. Several candidates can share one path; tell them apart by ID,
never by path. An empty list is a successful lookup with exit 0. When SiYuan
cannot choose between same-named documents, `id` and `hpath` are `null` and
`unresolved` holds SiYuan's message. If `requested_notebook` appears, SiYuan
redirects daily notes from that notebook to `notebook`.

`syc daily` is read-only. Add `--create` only when the user wants the note
created: it creates the note for that date only when there are no candidates
and adds `"created": true`. To write into a note, pass its ID to the MCP
`document` or `block` tools. The MCP `dailynote` tool only works on the
server's today and creates the note as a side effect, so use it only when the
user wants that behaviour.

## Rules for every command

- Check the exit code. 0 is success. 1 is either a `call` or `sync` error
  result on stdout with `"isError": true`, or a CLI error with a message on
  stderr. 2 is a usage error.
- Do not retry a failed write automatically. An error or timeout does not
  prove that nothing was written; read the target back first.
- Learn tools from `syc describe` on the instance, not from memory. Tools and
  actions change between SiYuan versions.
