import json
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from click.testing import CliRunner

from syc.cli import main
from syc.config import BROWSER_USER_AGENT

TEMPLATE = "Fichiers (%d/%d)<br>Blocs %d/%d<br>Octets %s/%s"
SUCCESS = "Fichiers (0/1)<br>Blocs 0/0<br>Octets 0 B/5 kB"
NEW_SUCCESS = "Fichiers (0/2)<br>Blocs 0/0<br>Octets 0 B/6 kB"
FAILURE = "Échec de la synchronisation : opération en cours"
PERFORM_OK = {"code": 0, "msg": "", "data": None}


@dataclass
class Mock:
    requests: list[tuple[str, str, dict[str, str], bytes]] = field(default_factory=list)
    replies: deque[object] = field(default_factory=deque)

    def attempt(
        self,
        before: tuple[int, str],
        after: tuple[int, str] | None = None,
        *,
        perform: object = PERFORM_OK,
    ) -> None:
        self.replies.extend(
            [
                {"code": 0, "data": {"conf": {"appearance": {"lang": "fr"}}}},
                {"_kernel": {"150": TEMPLATE}},
                sync_info(*before),
                perform,
            ]
        )
        if after is not None:
            self.replies.append(sync_info(*after))

    def paths(self) -> list[tuple[str, str]]:
        return [(method, path) for method, path, _, _ in self.requests]


def sync_info(synced: int, stat: str) -> dict:
    return {
        "code": 0,
        "msg": "",
        "data": {"synced": synced, "stat": stat, "kernels": [], "kernel": "test"},
    }


def version_info(version: str) -> dict:
    return {"code": 0, "data": version}


def attempt_paths(name: str) -> list[tuple[str, str]]:
    return [
        ("POST", f"/{name}/api/setting/getSection"),
        ("GET", f"/{name}/appearance/langs/fr.json"),
        ("POST", f"/{name}/api/sync/getSyncInfo"),
        ("POST", f"/{name}/api/sync/performSync"),
        ("POST", f"/{name}/api/sync/getSyncInfo"),
    ]


def recovery_paths(name: str, polls: int) -> list[tuple[str, str]]:
    paths = attempt_paths(name)
    return paths[:-1] + [("POST", f"/{name}/api/system/version")] + paths[-1:] * polls


@pytest.fixture
def server(config_root: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Mock]:
    mock = Mock()

    class Handler(BaseHTTPRequestHandler):
        def respond(self) -> None:
            headers = {key.lower(): value for key, value in self.headers.items()}
            mock.requests.append(
                (
                    self.command,
                    self.path,
                    headers,
                    self.rfile.read(int(headers.get("content-length", 0))),
                )
            )
            if not mock.replies:
                self.send_error(500, "Unexpected request")
                return
            reply = mock.replies.popleft()
            if reply is None:
                self.close_connection = True
                return
            if isinstance(reply, HTTPStatus):
                self.send_error(reply)
                return
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = respond
        do_POST = respond

        def log_message(self, format: str, *args: object) -> None:
            return

    monkeypatch.setenv("no_proxy", "127.0.0.1,<local>,10.*")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:8181")
    (config_root / "headers.json").write_text(
        '{"Authorization":"Token sample", "user-agent":"wrong", "content-TYPE":"wrong"}'
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        (config_root / "config.toml").write_text(
            f'[instances.server]\nurl = "http://127.0.0.1:{http.server_port}/server"\n'
            'headers_file = "headers.json"\n'
        )
        thread = Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield mock
        finally:
            http.shutdown()
            thread.join()


def test_sync_success_with_lan_stats(server: Mock) -> None:
    stat = SUCCESS + '<br data-type="lanSyncTraffic">&emsp;Réseau local 5 kB'
    server.attempt((1, ""), (2, stat))
    result = CliRunner().invoke(main, ["sync"])
    assert result.exit_code == 0, result.output
    assert result.stderr == "syc: instance=server (only)\n"
    assert json.loads(result.stdout) == {
        "content": [{"type": "text", "text": f"server: {stat}"}],
        "isError": False,
        "structuredContent": {
            "instances": [{"instance": "server", "ok": True, "message": stat}]
        },
    }
    assert server.paths() == attempt_paths("server")
    for method, _, headers, _ in server.requests:
        assert headers["authorization"] == "Token sample"
        assert headers["user-agent"] == BROWSER_USER_AGENT
        if method == "POST":
            assert headers["content-type"] == "application/json"
    assert [
        json.loads(body) if body else None for _, _, _, body in server.requests
    ] == [{"namespace": "appearance"}, None, {}, {}, {}]


@pytest.mark.parametrize(
    ("after", "did_not_run"),
    [((1, FAILURE), False), ((2, FAILURE), False), ((1, SUCCESS), True)],
)
def test_sync_failure_reports_stat(
    server: Mock, after: tuple[int, str], did_not_run: bool
) -> None:
    server.attempt((1, SUCCESS), after)
    result = CliRunner().invoke(main, ["-i", "server", "sync"])
    assert result.exit_code == 1, result.output
    assert result.stderr == "syc: instance=server (flag)\n"
    payload = json.loads(result.stdout)
    assert payload["isError"] is True
    [attempt] = payload["structuredContent"]["instances"]
    assert attempt["instance"] == "server"
    assert attempt["ok"] is False
    assert after[1] in attempt["message"]
    assert ("Sync did not appear to run" in attempt["message"]) is did_not_run
    assert server.paths() == attempt_paths("server")


def test_sync_stops_on_api_rejection(server: Mock) -> None:
    server.attempt((1, SUCCESS), perform={"code": -1, "msg": "Missing field [upload]"})
    result = CliRunner().invoke(main, ["sync"])
    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    assert payload["isError"] is True
    assert "Missing field [upload]" in payload["content"][0]["text"]
    assert server.paths() == attempt_paths("server")[:-1]


@pytest.mark.parametrize(("stat", "ok"), [(NEW_SUCCESS, True), (FAILURE, False)])
def test_sync_checks_advanced_state_after_disconnect(
    server: Mock, monkeypatch: pytest.MonkeyPatch, stat: str, ok: bool
) -> None:
    monkeypatch.setattr("syc.sync.POLL_INTERVAL", 0)
    server.attempt((2, SUCCESS), perform=None)
    server.replies.extend(
        [
            version_info("3.8.11"),
            sync_info(1, stat),
            sync_info(3, SUCCESS),
            None,
            sync_info(4, stat),
        ]
    )

    result = CliRunner().invoke(main, ["sync"])

    assert result.exit_code == (0 if ok else 1), result.output
    payload = json.loads(result.stdout)
    [attempt] = payload["structuredContent"]["instances"]
    assert attempt["ok"] is ok
    assert stat in attempt["message"]
    assert server.paths() == recovery_paths("server", 4)


@pytest.mark.parametrize(
    ("version", "synced"),
    [("3.8.11", 1), ("3.8.11", 2), ("3.8.12-beta.1", 2), ("unknown", 2)],
)
def test_sync_reports_unknown_after_recovery_timeout(
    server: Mock, monkeypatch: pytest.MonkeyPatch, version: str, synced: int
) -> None:
    now = 0.0

    def advance_clock(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr("syc.sync.monotonic", lambda: now)
    monkeypatch.setattr("syc.sync.sleep", advance_clock)
    server.attempt((1, SUCCESS), perform=None)
    server.replies.extend(
        [version_info(version), sync_info(synced, SUCCESS), sync_info(synced, SUCCESS)]
    )

    result = CliRunner().invoke(main, ["sync", "--recovery-timeout", "1"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    [attempt] = payload["structuredContent"]["instances"]
    assert attempt["ok"] is False
    assert "Sync request connection was interrupted" in attempt["message"]
    assert "within 1s. Outcome unknown." in attempt["message"]
    assert "SiYuan /api/sync/performSync: RemoteProtocolError" in attempt["message"]
    assert now == 1
    assert server.paths() == recovery_paths("server", 2)


@pytest.mark.parametrize("version", ["3.8.12", "3.9.0-alpha.1"])
@pytest.mark.parametrize(
    ("synced", "stat", "ok"), [(2, SUCCESS, True), (1, FAILURE, False)]
)
def test_sync_new_versions_publish_terminal_state(
    server: Mock, version: str, synced: int, stat: str, ok: bool
) -> None:
    server.attempt((1, SUCCESS), perform=None)
    server.replies.extend([version_info(version), sync_info(synced, stat)])

    result = CliRunner().invoke(main, ["sync"])

    assert result.exit_code == (0 if ok else 1), result.output
    [attempt] = json.loads(result.stdout)["structuredContent"]["instances"]
    assert attempt["ok"] is ok
    assert stat in attempt["message"]
    assert server.paths() == recovery_paths("server", 1)


@pytest.mark.parametrize("status", [HTTPStatus.FORBIDDEN, HTTPStatus.BAD_GATEWAY])
def test_sync_stops_on_http_error(server: Mock, status: HTTPStatus) -> None:
    server.attempt((1, SUCCESS), perform=status)

    result = CliRunner().invoke(main, ["sync"])

    assert result.exit_code == 1, result.output
    [attempt] = json.loads(result.stdout)["structuredContent"]["instances"]
    assert attempt["message"] == f"SiYuan /api/sync/performSync: HTTP {status.value}"
    assert server.paths() == attempt_paths("server")[:-1]


def test_sync_stops_at_first_failed_instance(
    server: Mock, config_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = config_root / "config.toml"
    config = path.read_text()
    path.write_text(config + config.replace("server", "desktop"))
    monkeypatch.setenv("SYC_INSTANCE", "server")
    server.attempt((1, SUCCESS), (2, SUCCESS))
    server.attempt((3, SUCCESS), (4, FAILURE))
    result = CliRunner().invoke(main, ["sync", "desktop", "server", "desktop"])
    assert result.exit_code == 1, result.output
    assert result.stderr.splitlines() == [
        "syc: instance=desktop (argument)",
        "syc: instance=server (argument)",
    ]
    payload = json.loads(result.stdout)
    assert payload["isError"] is True
    attempts = payload["structuredContent"]["instances"]
    assert [(row["instance"], row["ok"]) for row in attempts] == [
        ("desktop", True),
        ("server", False),
    ]
    assert FAILURE in attempts[1]["message"]
    assert server.paths() == attempt_paths("desktop") + attempt_paths("server")


def test_sync_rejects_ambiguous_instance_selection(server: Mock) -> None:
    result = CliRunner().invoke(main, ["-i", "server", "sync", "desktop"])
    assert result.exit_code == 2
    assert "not both" in result.stderr
    assert not server.requests
