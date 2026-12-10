"""Click entry point for syc."""

import json
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import click

from .config import (
    Instance,
    NoSelectedInstance,
    config_dir,
    current_session,
    load_instances,
    require_instance,
    resolve_instance,
    set_session_instance,
)


@dataclass(frozen=True)
class Context:
    flag: str | None

    def resolve(self, *, report: bool = False) -> tuple[str, str, Instance]:
        root = config_dir()
        instances = load_instances(root)
        name, source = resolve_instance(instances, root / "state.db", self.flag)
        if report:
            click.echo(f"syc: instance={name} ({source})", err=True)
        return name, source, instances[name]


pass_context = click.make_pass_decorator(Context)


def _json(value: Any) -> None:
    click.echo(json.dumps(value, ensure_ascii=False))


@click.group()
@click.version_option(package_name="siyuan-syc")
@click.option(
    "-i",
    "--instance",
    metavar="NAME",
    help="Select a SiYuan instance for this command.",
)
@click.pass_context
def main(ctx: click.Context, instance: str | None) -> None:
    """Work with SiYuan instances over MCP and HTTP."""
    ctx.obj = Context(instance)


@main.command()
@pass_context
def instances(ctx: Context) -> None:
    """List configured instances and the one selected for this command."""
    root = config_dir()
    entries = load_instances(root)
    try:
        selected, _ = resolve_instance(entries, root / "state.db", ctx.flag)
    except NoSelectedInstance:
        selected = None
    _json(
        [
            {"name": name, "url": item.url, "current": name == selected}
            for name, item in entries.items()
        ]
    )


@main.command()
@pass_context
def current(ctx: Context) -> None:
    """Show the resolved instance and its selection source."""
    name, source, instance = ctx.resolve()
    _json({"name": name, "url": instance.url, "source": source})


@main.command()
@click.argument("name")
def use(name: str) -> None:
    """Select an instance for this agent session."""
    session = current_session()
    if session is None:
        raise click.ClickException(
            "No supported agent session found. Use `syc -i <name> ...` or `export SYC_INSTANCE=NAME`."
        )
    root = config_dir()
    require_instance(load_instances(root), name)
    set_session_instance(root / "state.db", session, name)
    _json({"name": name, "source": "session"})


@main.command()
@pass_context
def tools(ctx: Context) -> None:
    """List tools offered by the selected instance."""
    from .mcp_client import list_tools

    _, _, instance = ctx.resolve(report=True)
    _json(
        [
            {
                "name": tool.name,
                "description": (tool.description or "").partition("\n")[0],
            }
            for tool in list_tools(instance)
        ]
    )


@main.command()
@click.argument("tool")
@click.option(
    "--schema",
    is_flag=True,
    help="Include input schema, annotations and output schema.",
)
@pass_context
def describe(ctx: Context, tool: str, schema: bool) -> None:
    """Read a tool's full description and optional schema."""
    from .mcp_client import list_tools

    _, _, instance = ctx.resolve(report=True)
    for entry in list_tools(instance):
        if entry.name == tool:
            keys = {"name", "description"}
            if schema:
                keys.update({"input_schema", "annotations", "output_schema"})
            _json(entry.model_dump(mode="json", by_alias=True, include=keys))
            return
    raise click.ClickException(
        f"Unknown MCP tool {tool!r}; run `syc tools` to list tools."
    )


@main.command()
@click.argument("tool")
@click.argument("args")
@pass_context
def call(ctx: Context, tool: str, args: str) -> None:
    """Call an MCP tool with a JSON object or '-' to read stdin."""
    payload = sys.stdin.read() if args == "-" else args
    try:
        arguments = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise click.BadParameter(
            f"invalid JSON: {exc.msg}", param_hint="ARGS"
        ) from None
    if not isinstance(arguments, dict):
        raise click.BadParameter("expected a JSON object", param_hint="ARGS")
    from .mcp_client import call_tool, result_json

    _, _, instance = ctx.resolve(report=True)
    result = call_tool(instance, tool, arguments)
    _json(result_json(result))
    if result.is_error:
        raise click.exceptions.Exit(1)


@main.command()
@click.argument("names", nargs=-1, metavar="[INSTANCE ...]")
@click.option(
    "--recovery-timeout",
    type=click.IntRange(min=1),
    default=900,
    show_default=True,
    metavar="SECONDS",
    help="Wait this long per instance to verify sync after a transport error.",
)
@pass_context
def sync(ctx: Context, names: tuple[str, ...], recovery_timeout: int) -> None:
    """Sync the selected instance or the given instances in order; stop on failure."""
    from .sync import sync_instance

    if names:
        if ctx.flag is not None:
            raise click.UsageError(
                "Use either -i NAME or positional instance names, not both."
            )
        entries = load_instances(config_dir())
        targets = [
            (name, "argument", require_instance(entries, name)) for name in names
        ]
    else:
        targets = [ctx.resolve()]

    attempts: list[dict[str, str | bool]] = []
    content: list[dict[str, str]] = []
    for name, source, instance in targets:
        click.echo(f"syc: instance={name} ({source})", err=True)
        try:
            ok, message = sync_instance(instance, recovery_timeout=recovery_timeout)
        except click.ClickException as exc:
            ok, message = False, exc.format_message()
        attempts.append({"instance": name, "ok": ok, "message": message})
        content.append({"type": "text", "text": f"{name}: {message}"})
        if not ok:
            break

    is_error = not attempts[-1]["ok"]
    _json(
        {
            "content": content,
            "isError": is_error,
            "structuredContent": {"instances": attempts},
        }
    )
    if is_error:
        raise click.exceptions.Exit(1)


@main.command()
@click.argument("day", required=False, metavar="[YYYY-MM-DD]")
@click.option("--notebook", metavar="BOX_ID", help="Override the daily notebook.")
@click.option("--create", is_flag=True, help="Create the note if no candidates exist.")
@pass_context
def daily(ctx: Context, day: str | None, notebook: str | None, create: bool) -> None:
    """Find daily notes for a date (today by default)."""
    from .daily import daily_note

    if day is None:
        target = date.today()
    else:
        try:
            target = date.fromisoformat(day)
            if target.isoformat() != day:
                raise ValueError
        except ValueError:
            raise click.BadParameter(
                "expected a date in YYYY-MM-DD format", param_hint="YYYY-MM-DD"
            ) from None

    name, _, instance = ctx.resolve(report=True)
    if notebook is None:
        notebook = instance.daily_notebook
    if not notebook or not notebook.strip():
        raise click.UsageError(
            f"Specify --notebook BOX_ID or set daily_notebook under "
            f"[instances.{name}] in config.toml."
        )
    _json(daily_note(instance, notebook, target, create=create))


@main.group()
def asset() -> None:
    """Upload or download attachment files."""


@asset.command()
@click.argument(
    "files",
    nargs=-1,
    required=True,
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
)
@pass_context
def upload(ctx: Context, files: tuple[Path, ...]) -> None:
    """Upload files with distinct basenames."""
    from .assets import upload_assets

    _, _, instance = ctx.resolve(report=True)
    _json(upload_assets(instance, files))


@asset.command()
@click.argument("asset")
@click.option(
    "-o", "output", type=click.Path(dir_okay=False, path_type=Path), metavar="PATH"
)
@click.option("--temp", is_flag=True, help="Save in a new temporary directory.")
@pass_context
def get(ctx: Context, asset: str, output: Path | None, temp: bool) -> None:
    """Download a relative assets/... path without overwriting files."""
    from .assets import get_asset

    if (output is not None) == temp:
        raise click.UsageError("Specify exactly one of -o PATH or --temp.")
    _, _, instance = ctx.resolve(report=True)
    _json(get_asset(instance, asset, output))


@main.group()
def export() -> None:
    """Export documents for use outside SiYuan."""


@export.command()
@click.argument("id")
@click.option(
    "-o", "output", type=click.Path(dir_okay=False, path_type=Path), metavar="PATH"
)
@pass_context
def md(ctx: Context, id: str, output: Path | None) -> None:
    """Export Markdown with block references rendered as anchor text."""
    from .export import export_markdown

    _, _, instance = ctx.resolve(report=True)
    _json(export_markdown(instance, id, output))


@main.command()
@click.argument("host", type=click.Choice(["dsh", "codex", "claude", "opencode"]))
@click.option("--remove", is_flag=True, help="Remove the bundled skill.")
@click.option(
    "--force",
    is_flag=True,
    help="Replace a conflicting skill directory during installation.",
)
def setup(host: str, remove: bool, force: bool) -> None:
    """Install or remove the bundled user-level skill for HOST."""
    from .skill import install_skill, remove_skill, skill_target

    if remove and force:
        raise click.UsageError("--force only applies to installation.")
    target = skill_target(host)
    operation = remove_skill if remove else install_skill
    changed = operation(target, force=force)
    _json({"host": host, "path": str(target), "changed": changed})
