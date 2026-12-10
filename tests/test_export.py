import json
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from click.testing import CliRunner

from syc.cli import main

DOC_ID = "20250101120000-abcdefg"
HPATH = "/Example"
CONTENT = "# 示例\n\nSome Markdown.\n"
COMMAND = ["export", "md", DOC_ID]


Requests = list[tuple[str, dict]]
Serve = Callable[[dict], AbstractContextManager[Requests]]


@pytest.fixture
def server(config_root: Path, monkeypatch: pytest.MonkeyPatch) -> Serve:
    monkeypatch.setenv("no_proxy", "127.0.0.1")

    @contextmanager
    def serve(response: dict) -> Iterator[Requests]:
        requests: Requests = []
        payload = json.dumps(response).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                requests.append((self.path, json.loads(body)))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: object) -> None:
                return

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
            (config_root / "config.toml").write_text(
                f'[instances.server]\nurl = "http://127.0.0.1:{http.server_port}/prefix"\n'
                'headers_file = "headers.json"\n'
            )
            (config_root / "headers.json").write_text("{}")
            thread = Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01})
            thread.start()
            try:
                yield requests
            finally:
                http.shutdown()
                thread.join()

    return serve


@pytest.fixture
def export_requests(server: Serve) -> Iterator[Requests]:
    with server({"code": 0, "data": {"hPath": HPATH, "content": CONTENT}}) as requests:
        yield requests


def test_export_md_returns_json(export_requests: Requests) -> None:
    result = CliRunner().invoke(main, ["-i", "server", *COMMAND])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"hpath": HPATH, "content": CONTENT}
    assert result.stderr.startswith("syc: instance=server (")
    [(path, body)] = export_requests
    assert path == "/prefix/api/export/exportMdContent"
    assert body == {"id": DOC_ID, "refMode": 3, "embedMode": 0, "yfm": False}
    assert body["yfm"] is False


def test_export_md_writes_utf8_without_overwriting(
    export_requests: Requests, tmp_path: Path
) -> None:
    output = tmp_path / "example.md"
    runner = CliRunner()
    args = [*COMMAND, "-o", str(output)]
    payload = CONTENT.encode("utf-8")
    result = runner.invoke(main, args)
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == payload
    assert json.loads(result.stdout) == {
        "hpath": HPATH,
        "path": str(output),
        "bytes": len(payload),
    }

    output.write_bytes(b"existing")
    collision = runner.invoke(main, args)
    assert collision.exit_code == 1
    assert f"Output already exists: {output}" in collision.stderr
    assert not collision.stdout
    assert output.read_bytes() == b"existing"


def test_export_md_reports_api_error(server: Serve, tmp_path: Path) -> None:
    output = tmp_path / "example.md"
    with server({"code": -1, "msg": "missing document"}):
        result = CliRunner().invoke(main, [*COMMAND, "-o", str(output)])
        assert result.exit_code == 1
        assert not result.stdout
        assert "API code -1 (missing document)" in result.stderr
        assert not output.exists()
