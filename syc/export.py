"""Export Markdown with SiYuan's raw export API."""

import json
from pathlib import Path

import click

from .config import Instance
from .transport import api_error, request

EXPORT_MD = "/api/export/exportMdContent"


def export_markdown(
    instance: Instance, doc_id: str, output: Path | None
) -> dict[str, str | int]:
    response = request(
        instance,
        "POST",
        EXPORT_MD,
        json={"id": doc_id, "refMode": 3, "embedMode": 0, "yfm": False},
    )
    try:
        result = response.json()
    except (json.JSONDecodeError, UnicodeError):
        raise click.ClickException(
            f"SiYuan {EXPORT_MD}: invalid JSON response"
        ) from None
    if result["code"] != 0:
        raise api_error(EXPORT_MD, result)
    hpath, content = result["data"]["hPath"], result["data"]["content"]
    if output is None:
        return {"hpath": hpath, "content": content}

    payload = content.encode("utf-8")
    try:
        with output.open("xb") as handle:
            handle.write(payload)
    except FileExistsError:
        raise click.ClickException(f"Output already exists: {output}") from None
    except OSError as exc:
        raise click.ClickException(f"Cannot write {output}: {exc.strerror}") from None
    return {"hpath": hpath, "path": str(output.absolute()), "bytes": len(payload)}
