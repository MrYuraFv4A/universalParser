from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import typer

from .config import load_config
from .errors import ParserError
from .pipeline import ParseDebug, parse_url
from .render.text import render_text
from .utils.urls import host_of

app = typer.Typer(
    add_completion=False,
    help="Universal web page parser: section, address and useful content.",
)


@app.command()
def main(
    url: str = typer.Argument(..., help="Page URL, e.g. https://example.com/page"),
    output: Path | None = typer.Option(
        None, "-o", "--output", help="TXT report path (default: report_<host>_<time>.txt)"
    ),
    json_out: Path | None = typer.Option(
        None, "--json", help="Also save machine-readable JSON report"
    ),
    render: str = typer.Option(
        "auto", "--render", help="Render mode: auto | http | browser"
    ),
    include_controls: bool = typer.Option(
        False, "--include-controls", help="Include buttons and action labels"
    ),
    debug_removed: Path | None = typer.Option(
        None, "--debug-removed", help="Write removed nodes to JSONL for tuning"
    ),
    config_path: Path | None = typer.Option(
        None, "--config", help="Path to TOML config"
    ),
    timeout: float | None = typer.Option(
        None, "--timeout", help="HTTP timeout in seconds"
    ),
    user_agent: str | None = typer.Option(
        None, "--user-agent", help="Override the browser User-Agent"
    ),
    impersonate: str | None = typer.Option(
        None,
        "--impersonate",
        help="curl_cffi TLS fingerprint to mimic (chrome, firefox, safari, ...); empty disables",
    ),
    headful: bool = typer.Option(
        False, "--headful", help="Show the Playwright browser window"
    ),
    no_stealth: bool = typer.Option(
        False, "--no-stealth", help="Disable Playwright anti-detection patches"
    ),
    browser_profile_dir: Path | None = typer.Option(
        None,
        "--browser-profile-dir",
        help="Persistent Chromium profile (keeps anti-bot cookies between runs)",
    ),
    challenge_wait: float | None = typer.Option(
        None,
        "--challenge-wait",
        help="Seconds to wait for a JavaScript anti-bot challenge to pass",
    ),
    ignore_robots: bool = typer.Option(
        False, "--ignore-robots", help="Do not check robots.txt"
    ),
    quiet: bool = typer.Option(False, "--quiet", help="Do not print the report to stdout"),
) -> None:
    render = render.lower().strip()
    if render not in {"auto", "http", "browser"}:
        raise typer.BadParameter("render must be one of: auto, http, browser")
    if config_path is not None and not config_path.is_file():
        raise typer.BadParameter(f"config file not found: {config_path}")
    config = load_config(config_path)
    if timeout is not None:
        config.fetch.timeout_s = timeout
    if include_controls:
        config.extract.include_controls = True
    if ignore_robots:
        config.fetch.respect_robots = False
    if user_agent:
        config.fetch.user_agent = user_agent
    if impersonate is not None:
        config.fetch.impersonate = impersonate.strip() or None
    if headful:
        config.fetch.headless = False
    if no_stealth:
        config.fetch.stealth = False
    if browser_profile_dir is not None:
        config.fetch.browser_profile_dir = str(browser_profile_dir)
    if challenge_wait is not None:
        config.fetch.challenge_wait_s = challenge_wait

    debug = ParseDebug()
    try:
        report = parse_url(url, config=config, render=render, debug=debug)
    except ParserError as exc:
        typer.secho(f"error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # unexpected: never dump a traceback on the user
        typer.secho(f"unexpected error: {type(exc).__name__}: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc

    target = output or _default_output(url)
    target.parent.mkdir(parents=True, exist_ok=True)
    report_text = report.to_text(width=config.output.txt_width)
    target.write_text(report_text, encoding="utf-8")

    saved: list[Path] = [target]
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(report.to_json(), encoding="utf-8")
        saved.append(json_out)

    if debug_removed is not None:
        debug_removed.parent.mkdir(parents=True, exist_ok=True)
        with debug_removed.open("w", encoding="utf-8") as fh:
            for node in debug.removed:
                fh.write(json.dumps(node, ensure_ascii=False) + "\n")
        saved.append(debug_removed)

    if not quiet:
        _safe_echo(report_text)
    if any("anti-bot challenge" in warning for warning in report.warnings):
        if render == "browser":
            typer.secho(
                "hint: the browser also received an anti-bot page. If it requires a "
                "human check, retry once with `--headful --browser-profile-dir "
                ".browser-profile --challenge-wait 30`, pass the check manually, "
                "then reuse the same profile. CAPTCHAs are not solved automatically.",
                fg=typer.colors.YELLOW,
                err=True,
            )
        else:
            typer.secho(
                "hint: anti-bot protection was detected. Try `--render browser` "
                "(pip install 'universal-parser[browser]'), `--impersonate chrome` "
                "(pip install curl-cffi) or a persistent profile via "
                "`--browser-profile-dir`.",
                fg=typer.colors.YELLOW,
                err=True,
            )
    for path in saved:
        typer.echo(f"saved: {path}", err=True)


def _safe_echo(text: str) -> None:
    """Print Cyrillic and currency symbols even in a cp1251 Windows console."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    typer.echo(text)


def _default_output(url: str) -> Path:
    host = host_of(url) or urlparse(url).netloc or "page"
    host = re.sub(r"[^a-zA-Z0-9._-]+", "_", host).strip("_") or "page"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Path(f"report_{host}_{stamp}.txt")


if __name__ == "__main__":
    app()
