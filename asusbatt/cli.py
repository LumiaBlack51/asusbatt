from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from datetime import UTC

from asusbatt.app import DEFAULT_LIMIT, parse_time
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


def system_backend() -> Path:
    backend = Path("/usr/local/bin/asusbatt")
    metadata = backend.stat()
    if not backend.is_file() or metadata.st_uid != 0 or metadata.st_mode & 0o022:
        raise OSError("The system backend must be a root-owned file that other users cannot modify.")
    if not Path("/etc/systemd/system/asusbatt-guard.timer").is_file():
        raise OSError("The system timer is missing.")
    return backend


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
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
    try:
        # All CLI operations share the root-owned backend and restoration state.
        # Do not silently fall back to a separate user-state scheduler.
        backend = system_backend()
        return subprocess.run([str(backend), *commands[args.command]], check=False).returncode
    except OSError as exc:
        parser.exit(1, f"System backend unavailable: {exc}\nInstall it with: sudo bash system/install.sh\n")
