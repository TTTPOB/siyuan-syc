"""Instance configuration and session-local selection."""

import json
import os
import socket
import sqlite3
import time
import tomllib
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import click

SESSION_ENV_VARS = (("dsh", "DSH_SESSION_ID"),)
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class Instance:
    url: str
    headers_file: Path
    user_agent: str = field(default=BROWSER_USER_AGENT, repr=False)
    daily_notebook: str | None = None

    def headers(self) -> dict[str, str]:
        try:
            raw = json.loads(self.headers_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise click.ClickException(
                f"Cannot read headers JSON: {self.headers_file}"
            ) from None
        if not isinstance(raw, dict) or not all(
            isinstance(value, str) for value in raw.values()
        ):
            raise click.ClickException(
                f"Expected a flat JSON object of string headers: {self.headers_file}"
            )
        headers = {
            key: value for key, value in raw.items() if key.lower() != "user-agent"
        }
        headers["User-Agent"] = self.user_agent
        return headers


def config_dir() -> Path:
    override = os.environ.get("SYC_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser() / "syc"


def current_session() -> tuple[str, str] | None:
    for harness, env_var in SESSION_ENV_VARS:
        if value := os.environ.get(env_var):
            return harness, value
    return None


def load_instances(root: Path) -> dict[str, Instance]:
    path = root / "config.toml"
    try:
        with path.open("rb") as handle:
            config = tomllib.load(handle)
    except FileNotFoundError:
        raise click.ClickException(f"Configuration file not found: {path}") from None
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        raise click.ClickException(f"Cannot read TOML configuration: {path}") from None
    entries = config.get("instances", {})
    if not isinstance(entries, dict):
        raise click.ClickException(f"Expected an [instances] table in {path}")
    instances: dict[str, Instance] = {}
    for name, entry in entries.items():
        if not isinstance(entry, dict):
            raise click.ClickException(f"Expected an instance table for {name!r}")
        url = entry.get("url")
        if not isinstance(url, str) or not _valid_url(url):
            raise click.ClickException(
                f"Instance {name!r}: url must be an HTTP(S) base URL without credentials, query or fragment"
            )
        headers_file = entry.get("headers_file")
        if not isinstance(headers_file, str) or not headers_file:
            raise click.ClickException(
                f"Instance {name!r}: headers_file must be a path"
            )
        user_agent = entry.get("user_agent", BROWSER_USER_AGENT)
        if (
            not isinstance(user_agent, str)
            or not user_agent.strip()
            or "\r" in user_agent
            or "\n" in user_agent
        ):
            raise click.ClickException(
                f"Instance {name!r}: user_agent must be a non-empty single line"
            )
        daily_notebook = entry.get("daily_notebook")
        if daily_notebook is not None and (
            not isinstance(daily_notebook, str) or not daily_notebook.strip()
        ):
            raise click.ClickException(
                f"Instance {name!r}: daily_notebook must be a non-empty notebook ID"
            )
        instances[name] = Instance(
            url.rstrip("/"),
            root / Path(headers_file).expanduser(),
            user_agent,
            daily_notebook=daily_notebook,
        )
    return instances


def _valid_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        _ = parts.port  # Validate the configured port, if present.
    except ValueError:
        return False
    return (
        parts.scheme in {"http", "https"}
        and bool(parts.hostname)
        and parts.username is None
        and not any(c in url for c in "?# \r\n\t")
    )


_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (
        """
        CREATE TABLE IF NOT EXISTS sessions (
            harness TEXT NOT NULL, session_id TEXT NOT NULL, instance TEXT NOT NULL,
            updated_at REAL NOT NULL, PRIMARY KEY (harness, session_id)
        )
        """,
        (),
    ),
    (f"PRAGMA user_version = {_SCHEMA_VERSION}", ()),
)
_Statement = tuple[str, tuple[str | int | float | None, ...]]


def _checked_version(db: sqlite3.Connection) -> int:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > _SCHEMA_VERSION:
        raise click.ClickException(f"Unsupported session database version: {version}")
    return version


@contextmanager
def _open_state(path: Path) -> Iterator[sqlite3.Connection | None]:
    if not path.exists():
        yield None
        return
    with closing(
        sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
    ) as db:
        yield db if _checked_version(db) == _SCHEMA_VERSION else None


def _write(path: Path, *statements: _Statement) -> None:
    batch = (*_MIGRATIONS, *statements)
    if (address := os.environ.get("DSH_SQLITE_BROKER")) is not None:
        # Check the schema without opening a local write connection.
        with _open_state(path):
            pass
        request = {
            "db": str(path.absolute()),
            "statements": [{"sql": sql, "params": params} for sql, params in batch],
        }
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(10)
                connection.connect(address)
                connection.sendall((json.dumps(request) + "\n").encode("utf-8"))
                with connection.makefile("rb") as response:
                    reply = json.loads(response.readline())
        except (OSError, ValueError) as exc:
            raise click.ClickException(f"SQLite broker at {address}: {exc}") from exc
        if not reply["ok"]:
            raise click.ClickException(f"SQLite broker at {address}: {reply['error']}")
        return

    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _checked_version(db)
        for sql, params in batch:
            db.execute(sql, params)


def get_session_instance(path: Path, session: tuple[str, str]) -> str | None:
    with _open_state(path) as db:
        if (
            db is None
            or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'"
            ).fetchone()
        ):
            return None
        row = db.execute(
            "SELECT instance FROM sessions WHERE harness = ? AND session_id = ?",
            session,
        ).fetchone()
    return row[0] if row else None


def set_session_instance(path: Path, session: tuple[str, str], instance: str) -> None:
    harness, session_id = session
    _write(
        path,
        (
            """
            INSERT INTO sessions (harness, session_id, instance, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT (harness, session_id) DO UPDATE SET
                instance = excluded.instance, updated_at = excluded.updated_at
            """,
            (harness, session_id, instance, time.time()),
        ),
        (
            """
            DELETE FROM sessions WHERE rowid IN (
                SELECT rowid FROM sessions WHERE harness = ?
                ORDER BY updated_at DESC, rowid DESC LIMIT -1 OFFSET 9999
            )
            """,
            (harness,),
        ),
    )


class NoSelectedInstance(click.ClickException):
    """No precedence rule selected an instance."""


def _choices(instances: dict[str, Instance]) -> str:
    listing = "\n".join(f"{name}  {item.url}" for name, item in instances.items())
    return (
        f"Configured instances:\n{listing or '(none)'}\n"
        "Select one with `syc use <name>` or `syc -i <name> ...`."
    )


def require_instance(instances: dict[str, Instance], name: str) -> Instance:
    if name not in instances:
        raise click.ClickException(f"Unknown instance {name!r}.\n{_choices(instances)}")
    return instances[name]


def resolve_instance(
    instances: dict[str, Instance], state: Path, flag: str | None
) -> tuple[str, str]:
    if flag is not None:
        name, source = flag, "flag"
    elif name := os.environ.get("SYC_INSTANCE"):
        source = "env"
    elif (session := current_session()) and (
        saved := get_session_instance(state, session)
    ) is not None:
        name, source = saved, "session"
    elif len(instances) == 1:
        name, source = next(iter(instances)), "only"
    else:
        raise NoSelectedInstance(f"No instance selected.\n{_choices(instances)}")

    require_instance(instances, name)
    return name, source
