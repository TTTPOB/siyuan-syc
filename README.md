# siyuan-syc

`syc` lets agents work with SiYuan instances over native MCP, transfer local
attachments, and sync instances over HTTP. It requires Python 3.11 or later.

Install the release wheel:

```sh
uv tool install https://github.com/TTTPOB/siyuan-syc/releases/download/v0.1.3/siyuan_syc-0.1.3-py3-none-any.whl
```

Follow the [configuration guide](syc/skills/syc/DEPLOYMENT.md) to add an instance and,
optionally, install the skill for DSH, Codex, Claude Code, or OpenCode.
Per-session `syc use` currently supports DSH; other hosts select with `-i` or
`SYC_INSTANCE`. When DSH sets `DSH_SQLITE_BROKER`, `syc use` writes session state
through that Unix socket and reports broker errors without writing directly.
Without it, writes are local. Reads are always local and read-only.

Use `syc instances` to list instances, `syc tools` to discover the selected
instance's tools, and `syc describe TOOL --schema` before `syc call TOOL ARGS`.

## Daily notes

Run `syc daily [YYYY-MM-DD] [--notebook BOX_ID] [--create]` to find daily notes.
Omit the date to use today in the CLI machine's time zone. Set a default
notebook under the corresponding instance in the syc config, for example:

```toml
[instances.server]
url = "https://notes.example.invalid"
headers_file = "headers.json"
daily_notebook = "20260101000000-aaaaaaa"
```

`--notebook` overrides `daily_notebook`. If SiYuan redirects daily notes to
another notebook, `notebook` is the destination and `requested_notebook` is
the ID passed to SiYuan.

The read-only lookup returns SiYuan's selected `id` (or `null`) and reported
`hpath`. It includes documents tagged for the date in the destination notebook,
plus documents at those candidates' paths or at SiYuan's reported path. When
SiYuan cannot choose between same-named documents, `id` and `hpath` are `null`
and `unresolved` contains its message. The command still lists any candidates
it can find; if there are none, it fails. Use IDs to distinguish duplicates.

On SiYuan 3.8.9, `--create` accepts an explicit date. It refuses ambiguous
lookups and calls the create API only when there are no candidates, then adds
`"created": true` after reading the note back. Without `--create`, an empty
list is a successful lookup when SiYuan reports no ambiguity.

## Markdown export

Use `syc export md ID` to export clean Markdown for another tool such as
Pandoc. Block references become anchor text, not footnotes. Stdout contains
`hpath` and `content`. Add `-o PATH` to write a new file without overwriting
an existing one; stdout then contains `hpath`, `path`, and `bytes`.

To read a note, use `syc call block '{"action":"get_kramdown","id":"20250101120000-abcdefg"}'`
with the document ID instead. `document get` returns metadata only.

## Sync

After a batch of writes, run `syc sync` once on the selected instance. To push
those writes to the cloud and then pull them on a replica, name the writer
first and the replica second:

```sh
syc sync server desktop
```

`syc sync [INSTANCE ...]` processes explicit names in order and stops at the
first failure. Use either positional names or `syc -i NAME sync`, not both.
Stdout contains one JSON result for all attempted instances. Check the exit
code, and on failure report the instance and message to the user; do not loop
or retry automatically. A successful sync does not prove that replicas have
identical data.

Development: `uv sync --extra test && uv run pytest`; build with `uv build`.
