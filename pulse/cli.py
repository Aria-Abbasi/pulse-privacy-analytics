"""Command line control plane for Pulse."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Annotated

import typer

from pulse import __version__
from pulse.config import Settings
from pulse.storage import Database

app = typer.Typer(add_completion=False, help="Pulse privacy analytics control plane.")


def _settings() -> Settings:
    return Settings.from_env()


@app.command()
def version() -> None:
    """Print the installed version."""
    typer.echo(__version__)


@app.command()
def serve(
    host: Annotated[str | None, typer.Option(help="Bind address")] = None,
    port: Annotated[int | None, typer.Option(help="Bind port")] = None,
    reload: Annotated[bool, typer.Option(help="Reload on source changes")] = False,
) -> None:
    """Run the API server with an inline batch consumer."""
    import uvicorn

    settings = _settings()
    typer.echo(f"Pulse {__version__} listening on http://{host or settings.host}:{port or settings.port}")
    uvicorn.run(
        "pulse.api.app:app",
        host=host or settings.host,
        port=port or settings.port,
        reload=reload,
        log_config=None,
    )


@app.command()
def worker() -> None:
    """Run the batch consumer without the HTTP API."""
    asyncio.run(_worker())


async def _worker() -> None:
    from pulse.service import PulseService

    settings = replace(_settings(), worker_inline=False)
    service = PulseService(settings)
    await service.start()
    if service.consumer is None:
        raise typer.Exit(code=1)
    typer.echo(f"consuming {settings.stream_key} as {settings.consumer_name}")
    stop = asyncio.Event()
    try:
        await service.consumer.run_forever(stop)
    except KeyboardInterrupt:
        typer.echo("shutting down")
    finally:
        await service.stop()


@app.command("site-create")
def site_create(
    name: Annotated[str, typer.Option(help="Display name")],
    domain: Annotated[str, typer.Option(help="Bare hostname, e.g. example.com")],
) -> None:
    """Register a site and print its public key."""
    asyncio.run(_site_create(name, domain))


async def _site_create(name: str, domain: str) -> None:
    settings = _settings()
    database = Database(settings.database_url)
    await database.initialize()
    try:
        site = await database.create_site(name=name, domain=domain)
    finally:
        await database.close()
    typer.echo(f"id:         {site['id']}")
    typer.echo(f"public key: {site['public_key']}")
    typer.echo(f"domain:     {site['domain']}")


@app.command("site-list")
def site_list() -> None:
    """List registered sites."""
    asyncio.run(_site_list())


async def _site_list() -> None:
    settings = _settings()
    database = Database(settings.database_url)
    await database.initialize()
    try:
        sites = await database.list_sites()
    finally:
        await database.close()
    if not sites:
        typer.echo("no sites registered")
        return
    for site in sites:
        typer.echo(f"{site['id']}  {site['public_key']}  {site['name']}  {site['domain']}")


if __name__ == "__main__":
    app()
