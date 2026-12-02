import json
import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path

import pytest


@pytest.fixture
def config_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SYC_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("SYC_INSTANCE", raising=False)
    monkeypatch.delenv("DSH_SESSION_ID", raising=False)
    (tmp_path / "config.toml").write_text(
        '[instances.server]\nurl = "https://notes.example.invalid"\nheaders_file = "headers.json"\n',
        encoding="utf-8",
    )
    (tmp_path / "headers.json").write_text("{}", encoding="utf-8")
    return tmp_path


@pytest.fixture(autouse=True)
def no_state_broker(monkeypatch):
    monkeypatch.delenv("DSH_SQLITE_BROKER", raising=False)


@pytest.fixture
def fake_broker(tmp_path, monkeypatch):
    @contextmanager
    def serve(db_path, *, error=None):
        address = tmp_path / "broker.sock"
        monkeypatch.setenv("DSH_SQLITE_BROKER", str(address))
        before = []
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.settimeout(3)
            listener.bind(str(address))
            listener.listen()

            def handle():
                connection, _ = listener.accept()
                with connection, connection.makefile("rb") as reader:
                    connection.settimeout(3)
                    request = json.loads(reader.readline())
                    assert Path(request["db"]) == db_path.absolute()
                    before.append(db_path.read_bytes() if db_path.exists() else None)
                    if error is None:
                        db_path.parent.mkdir(parents=True, exist_ok=True)
                        with closing(sqlite3.connect(db_path)) as db, db:
                            db.execute("BEGIN IMMEDIATE")
                            for statement in request["statements"]:
                                db.execute(
                                    statement["sql"], statement.get("params", [])
                                )
                        reply = {"ok": True}
                    else:
                        reply = {"ok": False, "error": error}
                    connection.sendall((json.dumps(reply) + "\n").encode("utf-8"))

            with ThreadPoolExecutor(max_workers=1) as executor:
                handled = executor.submit(handle)
                yield address, before
                handled.result()
        address.unlink()

    return serve
