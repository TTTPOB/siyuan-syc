import json
import sqlite3
from collections import deque
from contextlib import closing
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from click.testing import CliRunner

from syc.cli import main

DAY = "2026-01-05"
ATTR = "custom-dailynote-20260105"
BOX = "20260101000000-aaaaaaa"
H_PATH = "/Team's journal/2026-01-05"
SELECTED = "20260105000000-aaaaaab"
DUPLICATE = "20260105000000-aaaaaac"
MOVED = "20260105000000-aaaaaad"
GET_INFO = "/api/filetree/getDailyNoteInfo"
GET_TARGET = "/api/filetree/getDocCreateTarget"
AMBIGUOUS = "ambiguous document reuse target"
SQL = "/api/query/sql"
CREATE = "/api/filetree/createDailyNote"
GET_ATTRS = "/api/attr/getBlockAttrs"


def info(note_id="", hpath=H_PATH, title=DAY):
    return {"id": note_id, "hPath": hpath, "title": title, "existed": bool(note_id)}


def target(notebook=BOX):
    return {"target": {"notebook": notebook}, "revision": "sample"}


def candidate(note_id, hpath=H_PATH, title=DAY, *, has_attr=False):
    return {"id": note_id, "hpath": hpath, "title": title, "has_attr": has_attr}


@pytest.fixture
def server(config_root, monkeypatch):
    requests = []
    replies = deque()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, data))
            if not replies:
                self.send_error(500, "Unexpected request")
                return
            reply = replies.popleft()
            if callable(reply):
                reply = reply(data)
            if not (isinstance(reply, dict) and "code" in reply):
                reply = {"code": 0, "msg": "", "data": reply}
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        (config_root / "config.toml").write_text(
            f'[instances.server]\nurl = "http://127.0.0.1:{http.server_port}"\n'
            'headers_file = "headers.json"\n'
        )
        thread = Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield requests, replies
        finally:
            http.shutdown()
            thread.join()


@pytest.fixture
def query(tmp_path):
    path = tmp_path / "blocks.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(
            """
            CREATE TABLE blocks (id, box, hpath, content, type);
            CREATE TABLE attributes (block_id, box, name, value);
            """
        )

    def with_rows(blocks, attrs):
        with closing(sqlite3.connect(path)) as db, db:
            db.executemany("INSERT INTO blocks VALUES (?, ?, ?, ?, ?)", blocks)
            db.executemany("INSERT INTO attributes VALUES (?, ?, ?, ?)", attrs)

        def respond(data):
            assert data["mode"] == "readonly"
            with closing(sqlite3.connect(path)) as db:
                db.row_factory = sqlite3.Row
                return [dict(row) for row in db.execute(data["stmt"])]

        return respond

    return with_rows


@pytest.mark.parametrize("day", ["20260105", "2026-1-05", "2026-02-30", "2026-W01-1"])
def test_daily_rejects_invalid_date(server, day):
    requests, _ = server
    result = CliRunner().invoke(main, ["daily", day, "--notebook", BOX])
    assert result.exit_code == 2
    assert "YYYY-MM-DD" in result.stderr
    assert not requests


def test_daily_notebook_precedence_and_today(server, config_root, monkeypatch):
    class LocalDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 1, 5)

    monkeypatch.setattr("syc.cli.date", LocalDate)
    requests, replies = server
    runner = CliRunner()
    missing = runner.invoke(main, ["daily"])
    assert missing.exit_code == 2
    assert "--notebook BOX_ID" in missing.stderr
    assert "daily_notebook under [instances.server]" in missing.stderr
    assert not requests

    other_box = "20260101000000-bbbbbbb"
    with (config_root / "config.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'daily_notebook = "{BOX}"\n')
    replies.extend([info(), target(), [], info(), target(other_box), []])
    for flags, notebook in [((), BOX), (("--notebook", other_box), other_box)]:
        result = runner.invoke(main, ["daily", *flags])
        assert result.exit_code == 0, result.output
        assert result.stderr == "syc: instance=server (only)\n"
        assert requests[-3] == (GET_INFO, {"notebook": notebook, "date": DAY})
        assert requests[-2] == (
            GET_TARGET,
            {"notebook": notebook, "purpose": "dailyNote"},
        )
        assert json.loads(result.stdout) == {
            "date": DAY,
            "notebook": notebook,
            "hpath": H_PATH,
            "id": None,
            "candidates": [],
        }
    assert [path for path, _ in requests] == [GET_INFO, GET_TARGET, SQL] * 2


def test_daily_finds_path_and_root_attribute_matches_without_creating(server, query):
    requests, replies = server
    notebook = "team's-notebook"
    moved_path = "/Archive/Imported"
    replies.extend(
        [
            info(SELECTED),
            target(notebook),
            query(
                [
                    (SELECTED, notebook, H_PATH, DAY, "d"),
                    (DUPLICATE, notebook, H_PATH, DAY, "d"),
                    (MOVED, notebook, moved_path, "Imported", "d"),
                    ("untagged-import", notebook, moved_path, "Imported", "d"),
                    ("other-notebook", BOX, H_PATH, "Other notebook", "d"),
                    ("child", notebook, H_PATH, "Child", "p"),
                    ("no-attribute", notebook, "/Other", "Other path", "d"),
                ],
                [
                    (SELECTED, notebook, ATTR, "20260105"),
                    (MOVED, notebook, ATTR, "20260105"),
                    (MOVED, notebook, ATTR, "20260105"),
                    ("other-notebook", BOX, ATTR, "20260105"),
                    ("child", notebook, ATTR, "20260105"),
                ],
            ),
        ]
    )
    result = CliRunner().invoke(
        main, ["daily", DAY, "--notebook", notebook, "--create"]
    )
    assert result.exit_code == 0, result.output
    assert [path for path, _ in requests] == [GET_INFO, GET_TARGET, SQL]
    assert json.loads(result.stdout) == {
        "date": DAY,
        "notebook": notebook,
        "hpath": H_PATH,
        "id": SELECTED,
        "candidates": [
            candidate(SELECTED, has_attr=True),
            candidate(DUPLICATE),
            candidate(MOVED, moved_path, "Imported", has_attr=True),
            candidate("untagged-import", moved_path, "Imported"),
        ],
    }


def test_daily_merges_missing_selected_note_and_deduplicates_rows(server):
    requests, replies = server
    duplicate = candidate(DUPLICATE)
    replies.extend(
        [info(SELECTED), target(), [duplicate, duplicate], {ATTR: "20260105"}]
    )
    result = CliRunner().invoke(main, ["daily", DAY, "--notebook", BOX, "--create"])
    assert result.exit_code == 0, result.output
    assert requests[-1] == (GET_ATTRS, {"id": SELECTED})
    assert [path for path, _ in requests] == [GET_INFO, GET_TARGET, SQL, GET_ATTRS]
    payload = json.loads(result.stdout)
    assert payload["id"] == SELECTED
    assert payload["candidates"] == [duplicate, candidate(SELECTED, has_attr=True)]
    assert "created" not in payload


def test_daily_does_not_create_when_only_sql_finds_a_candidate(server):
    requests, replies = server
    found = candidate(MOVED, "/Archive/Imported", "Imported", has_attr=True)
    replies.extend([info(), target(), [found]])
    result = CliRunner().invoke(main, ["daily", DAY, "--notebook", BOX, "--create"])
    assert result.exit_code == 0, result.output
    assert [path for path, _ in requests] == [GET_INFO, GET_TARGET, SQL]
    payload = json.loads(result.stdout)
    assert payload["id"] is None
    assert payload["candidates"] == [found]
    assert "created" not in payload


def test_daily_create_uses_requested_notebook_and_reads_back_through_info(server):
    requests, replies = server
    redirected = "20260101000000-bbbbbbb"
    created_path = "/Archive/Created"
    replies.extend(
        [
            info(),
            target(redirected),
            [],
            {"id": SELECTED},
            info(SELECTED, created_path, "Created"),
            {ATTR: "20260105"},
        ]
    )
    result = CliRunner().invoke(main, ["daily", DAY, "--notebook", BOX, "--create"])
    assert result.exit_code == 0, result.output
    assert [path for path, _ in requests] == [
        GET_INFO,
        GET_TARGET,
        SQL,
        CREATE,
        GET_INFO,
        GET_ATTRS,
    ]
    body = {"notebook": BOX, "date": DAY}
    assert requests[0][1] == requests[3][1] == requests[4][1] == body
    assert requests[-1][1] == {"id": SELECTED}
    assert json.loads(result.stdout) == {
        "date": DAY,
        "notebook": redirected,
        "requested_notebook": BOX,
        "hpath": H_PATH,
        "id": SELECTED,
        "candidates": [candidate(SELECTED, created_path, "Created", has_attr=True)],
        "created": True,
    }


def test_daily_reports_ambiguity_and_finds_untagged_duplicate_in_target(server, query):
    requests, replies = server
    redirected = "20260101000000-bbbbbbb"
    replies.extend(
        [
            {"code": -1, "msg": AMBIGUOUS, "data": None},
            target(redirected),
            query(
                [
                    (SELECTED, redirected, H_PATH, DAY, "d"),
                    (DUPLICATE, redirected, H_PATH, DAY, "d"),
                    (MOVED, BOX, H_PATH, DAY, "d"),
                ],
                [(SELECTED, redirected, ATTR, "20260105")],
            ),
        ]
    )
    result = CliRunner().invoke(main, ["daily", DAY, "--notebook", BOX])
    assert result.exit_code == 0, result.output
    assert [path for path, _ in requests] == [GET_INFO, GET_TARGET, SQL]
    assert requests[1][1] == {"notebook": BOX, "purpose": "dailyNote"}
    assert json.loads(result.stdout) == {
        "date": DAY,
        "notebook": redirected,
        "requested_notebook": BOX,
        "id": None,
        "hpath": None,
        "unresolved": AMBIGUOUS,
        "candidates": [candidate(SELECTED, has_attr=True), candidate(DUPLICATE)],
    }


@pytest.mark.parametrize("create", [False, True])
def test_daily_ambiguity_fails_without_tags_or_when_creating(server, query, create):
    requests, replies = server
    replies.append({"code": -1, "msg": AMBIGUOUS, "data": None})
    flags = ["daily", DAY, "--notebook", BOX]
    if create:
        flags.append("--create")
    else:
        replies.extend([target(), query([(DUPLICATE, BOX, H_PATH, DAY, "d")], [])])
    result = CliRunner().invoke(main, flags)
    assert result.exit_code == 1
    assert not result.stdout
    assert AMBIGUOUS in result.stderr
    if create:
        assert "Cannot create" in result.stderr
        assert [path for path, _ in requests] == [GET_INFO]
    else:
        assert "no documents with the date attribute" in result.stderr
        assert [path for path, _ in requests] == [GET_INFO, GET_TARGET, SQL]


@pytest.mark.parametrize("service_code", [-1, 0])
def test_daily_does_not_create_after_failed_lookup(server, service_code):
    requests, replies = server
    if service_code:
        replies.append(
            {"code": service_code, "msg": "Notebook is locked", "data": None}
        )
    else:
        replies.extend([info(), target()])
    result = CliRunner().invoke(main, ["daily", DAY, "--notebook", BOX, "--create"])
    assert result.exit_code == 1
    assert not result.stdout
    if service_code:
        assert f"{GET_INFO}: API code -1 (Notebook is locked)" in result.stderr
        assert [path for path, _ in requests] == [GET_INFO]
    else:
        assert f"{SQL}: HTTP 500" in result.stderr
        assert [path for path, _ in requests] == [GET_INFO, GET_TARGET, SQL]
