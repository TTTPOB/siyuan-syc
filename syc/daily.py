"""Look up daily notes without guessing notebook paths or document IDs."""

import json
from datetime import date
from typing import Any, NamedTuple, TypedDict

import click

from .config import Instance
from .transport import api_error, request

GET_INFO = "/api/filetree/getDailyNoteInfo"
GET_TARGET = "/api/filetree/getDocCreateTarget"
CREATE = "/api/filetree/createDailyNote"
SQL = "/api/query/sql"
GET_ATTRS = "/api/attr/getBlockAttrs"


class Candidate(TypedDict):
    id: str
    hpath: str
    title: str
    has_attr: bool


class DailyInfo(NamedTuple):
    id: str | None
    hpath: str
    title: str


def _response(
    instance: Instance, endpoint: str, body: dict[str, str]
) -> dict[str, Any]:
    response = request(instance, "POST", endpoint, json=body)
    try:
        result = response.json()
    except (json.JSONDecodeError, UnicodeError):
        raise click.ClickException(
            f"SiYuan {endpoint}: invalid JSON response"
        ) from None
    if not isinstance(result, dict) or type(result.get("code")) is not int:
        raise api_error(endpoint, result if isinstance(result, dict) else {})
    return result


def _post(instance: Instance, endpoint: str, body: dict[str, str]) -> object:
    result = _response(instance, endpoint, body)
    if result["code"] != 0:
        raise api_error(endpoint, result)
    return result.get("data")


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _candidates(
    instance: Instance, notebook: str, attr: str, hpath: str | None
) -> dict[str, Candidate]:
    paths = "SELECT hpath FROM tagged"
    if hpath is not None:
        paths += f" UNION SELECT {_literal(hpath)}"
    box = _literal(notebook)
    # An explicit LIMIT -1 avoids SiYuan's default search row cap.
    stmt = f"""
        WITH tagged AS (
            SELECT DISTINCT b.id, b.hpath
            FROM blocks b
            JOIN attributes a ON a.block_id = b.id AND a.box = b.box
            WHERE b.box = {box} AND b.type = 'd' AND a.name = {_literal(attr)}
        )
        SELECT b.id, b.hpath, b.content AS title, t.id IS NOT NULL AS has_attr
        FROM blocks b
        LEFT JOIN tagged t ON t.id = b.id
        WHERE b.box = {box} AND b.type = 'd' AND b.hpath IN ({paths})
        ORDER BY b.id LIMIT -1
    """
    rows = _post(instance, SQL, {"stmt": stmt, "mode": "readonly"})
    if not isinstance(rows, list):
        raise click.ClickException(f"SiYuan {SQL}: expected a list of rows")
    candidates: dict[str, Candidate] = {}
    for row in rows:
        match row:
            case {
                "id": str(note_id),
                "hpath": str(hpath),
                "title": str(title),
                "has_attr": 0 | 1 as has_attr,
            }:
                candidates[note_id] = {
                    "id": note_id,
                    "hpath": hpath,
                    "title": title,
                    "has_attr": bool(has_attr),
                }
            case _:
                raise click.ClickException(f"SiYuan {SQL}: invalid daily note row")
    return candidates


def _info(instance: Instance, body: dict[str, str]) -> DailyInfo | str:
    result = _response(instance, GET_INFO, body)
    if result["code"] != 0:
        msg = result.get("msg")
        if isinstance(msg, str) and "ambiguous" in msg:
            return msg
        raise api_error(GET_INFO, result)
    match result.get("data"):
        case {
            "id": str(note_id),
            "hPath": str(hpath),
            "title": str(title),
            "existed": bool(existed),
        }:
            return DailyInfo(note_id if existed else None, hpath, title)
        case _:
            raise click.ClickException(f"SiYuan {GET_INFO}: invalid daily note info")


def _target_notebook(instance: Instance, notebook: str) -> str:
    match _post(instance, GET_TARGET, {"notebook": notebook, "purpose": "dailyNote"}):
        case {"target": {"notebook": str(target)}}:
            return target
        case _:
            raise click.ClickException(f"SiYuan {GET_TARGET}: missing target notebook")


def _read_candidate(
    instance: Instance, note_id: str, hpath: str, title: str, attr: str
) -> Candidate:
    attrs = _post(instance, GET_ATTRS, {"id": note_id})
    if not isinstance(attrs, dict):
        raise click.ClickException(f"SiYuan {GET_ATTRS}: expected an attribute object")
    return {"id": note_id, "hpath": hpath, "title": title, "has_attr": attr in attrs}


def daily_note(
    instance: Instance, notebook: str, day: date, *, create: bool
) -> dict[str, object]:
    day_iso = day.isoformat()
    attr = "custom-dailynote-" + day_iso.replace("-", "")
    body = {"notebook": notebook, "date": day_iso}
    info = _info(instance, body)
    if isinstance(info, str) and create:
        raise click.ClickException(f"Cannot create daily note: SiYuan reported {info}")

    target = _target_notebook(instance, notebook)
    # For an existing note the server reports its actual path, not the template path.
    hpath = info.hpath if isinstance(info, DailyInfo) else None
    candidates = _candidates(instance, target, attr, hpath)
    selected = None
    result: dict[str, object] = {"date": day_iso, "notebook": target, "hpath": hpath}
    if isinstance(info, str):
        if not candidates:
            raise click.ClickException(
                f"Cannot resolve daily note: SiYuan reported {info}; "
                "no documents with the date attribute were found."
            )
        result["unresolved"] = info
    else:
        selected = info.id
        if selected is not None and selected not in candidates:
            candidates[selected] = _read_candidate(
                instance, selected, info.hpath, info.title, attr
            )
    if target != notebook:
        result["requested_notebook"] = notebook
    if create and not candidates:
        match _post(instance, CREATE, body):
            case {"id": str(created_id)}:
                pass
            case _:
                raise click.ClickException(f"SiYuan {CREATE}: missing daily note ID")
        readback = _info(instance, body)
        if isinstance(readback, str) or readback.id != created_id:
            detail = f": {readback}" if isinstance(readback, str) else ""
            raise click.ClickException(
                f"SiYuan {GET_INFO}: cannot read back daily note {created_id}{detail}"
            )
        selected = created_id
        candidates[created_id] = _read_candidate(
            instance, created_id, readback.hpath, readback.title, attr
        )
        result["created"] = True

    return {**result, "id": selected, "candidates": list(candidates.values())}
