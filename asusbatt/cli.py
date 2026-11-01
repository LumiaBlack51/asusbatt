from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from datetime import UTC

from asusbatt.app import App, AsusBattError, DEFAULT_LIMIT, parse_time
from asusbatt import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="asusbatt",
        description="Manage ASUS laptop battery charge thresholds from the command line.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("status", help="Show the current battery threshold and saved mode.")

    limit_parser = subparsers.add_parser(
        "limit", help=f"Set the normal charge limit. Defaults to {DEFAULT_LIMIT} percent."
    )
    limit_parser.add_argument("value", nargs="?", type=int, default=DEFAULT_LIMIT)

    temp_parser = subparsers.add_parser(
        "temp", help="Disable the limit temporarily, then restore the saved normal limit."
    )
    temp_parser.add_argument("--hours", type=int, default=24, help="Duration for temporary unlimited mode.")

    subparsers.add_parser(
        "cancel-temp",
        help="Cancel the temporary unlimited mode now and restore the saved normal limit.",
    )
    subparsers.add_parser("off", help="Disable the charge limit indefinitely.")
    subparsers.add_parser("enable-boot", help="Reapply the saved mode automatically at boot with systemd.")
    subparsers.add_parser("disable-boot", help="Disable the boot-time systemd reapply service.")

    return parser


def format_thresholds(thresholds: dict[str, int]) -> str:
    return ", ".join(f"{battery}={value}%" for battery, value in sorted(thresholds.items()))


def format_status(result: dict) -> str:
    state = result["state"]
    lines = [
        f"Vendor: {result['vendor']}",
        f"Current threshold: {format_thresholds(result['thresholds'])}",
        f"Current mode: {result['current_mode']}",
        f"Saved default limit: {state.get('default_limit', DEFAULT_LIMIT)}%",
        f"Saved mode: {state.get('mode', 'limited')}",
        f"Boot persistence: {'enabled' if result.get('boot_persistence_enabled') else 'disabled'}",
    ]

    until = parse_time(state.get("temporary_until"))
    if until:
        lines.append(f"Temporary unlimited until: {until.astimezone(UTC).isoformat()}")

    backend = result.get("scheduler_backend")
    lines.append(f"Scheduler backend: {backend or 'none'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # Keep the existing CLI vocabulary while sharing the root-owned saved state.
    # The system backend also handles resume and persistent temporary deadlines.
    backend = Path("/usr/local/bin/asusbatt")
    if backend.is_file() and Path("/etc/systemd/system/asusbatt-guard.timer").is_file():
        if args.command == "temp" and args.hours <= 0:
            parser.error("--hours must be greater than zero")
        commands = {
            "status": ["status"],
            "limit": ["default", str(getattr(args, "value", DEFAULT_LIMIT))],
            "temp": ["temp", f"{getattr(args, 'hours', 24)}h"],
            "cancel-temp": ["restore"],
            "off": ["off"],
            "enable-boot": ["enable-boot"],
            "disable-boot": ["disable-boot"],
        }
        return subprocess.run([str(backend), *commands[args.command]], check=False).returncode
    app = App.build()

    try:
        if args.command == "status":
            print(format_status(app.status()))
            return 0

        if args.command == "limit":
            result = app.set_limit(args.value)
            print(
                f"Normal charge limit set to {result['state']['default_limit']}% "
                f"for {format_thresholds(result['thresholds'])}."
            )
            return 0

        if args.command == "temp":
            result = app.temp_unlimit(args.hours)
            print(
                f"Charge limit disabled for {args.hours}h. "
                f"It will restore to {result['state']['default_limit']}% at "
                f"{result['state']['temporary_until']}."
            )
            return 0

        if args.command == "cancel-temp":
            result = app.cancel_temp()
            print(
                f"Temporary unlimited mode cancelled. "
                f"Restored {format_thresholds(result['thresholds'])}."
            )
            return 0

        if args.command == "off":
            result = app.disable_limit()
            print(f"Charge limit disabled indefinitely for {format_thresholds(result['thresholds'])}.")
            return 0

        if args.command == "enable-boot":
            service_path = app.enable_boot_persistence()
            print(f"Boot persistence enabled with service {service_path}.")
            return 0

        if args.command == "disable-boot":
            app.disable_boot_persistence()
            print("Boot persistence disabled.")
            return 0

        parser.error(f"Unknown command: {args.command}")
        return 2
    except AsusBattError as exc:
        print(f"Error: {exc}")
        return 1
