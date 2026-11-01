from __future__ import annotations

import errno
import getpass
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_LIMIT = 80
UNLIMITED_LIMIT = 100
STATE_DIR_ENV = "ASUSBATT_STATE_DIR"
STATE_FILE_ENV = "ASUSBATT_STATE_FILE"
SYSFS_ROOT_ENV = "ASUSBATT_SYSFS_ROOT"
VENDOR_PATH_ENV = "ASUSBATT_VENDOR_PATH"
SYSTEMD_SYSTEM_DIR_ENV = "ASUSBATT_SYSTEMD_SYSTEM_DIR"
SYSTEMD_UNIT = "asusbatt-temp-unlimit"
BOOT_SERVICE_NAME = "asusbatt-apply.service"
HOST_PREFIXES = ("/run/host/usr/bin", "/var/run/host/usr/bin")


def utc_now() -> datetime:
    return datetime.now(UTC)


def isoformat(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).replace(microsecond=0).isoformat()


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def default_state_dir() -> Path:
    xdg_state_home = os.environ.get("XDG_STATE_HOME")
    if xdg_state_home:
        return Path(xdg_state_home) / "asusbatt"
    return Path.home() / ".local" / "state" / "asusbatt"


def default_systemd_system_dir() -> Path:
    host_systemd_dir = Path("/run/host/etc/systemd/system")
    if host_systemd_dir.exists():
        return host_systemd_dir
    return Path(os.environ.get(SYSTEMD_SYSTEM_DIR_ENV, "/etc/systemd/system"))


def resolve_binary(name: str) -> str | None:
    if "/" in name:
        return name if Path(name).exists() else None

    resolved = shutil.which(name)
    if resolved:
        return resolved

    for prefix in HOST_PREFIXES:
        candidate = Path(prefix) / name
        if candidate.exists():
            return str(candidate)

    return None


def is_host_binary(path: str) -> bool:
    return any(path.startswith(f"{prefix}/") for prefix in HOST_PREFIXES)


def translate_host_path(path: str) -> str:
    for prefix in ("/run/host", "/var/run/host"):
        if path.startswith(prefix + "/"):
            return path[len(prefix) :]
    return path


def executable_command(command: list[str], for_host: bool = False) -> list[str]:
    command_name = command[0]
    resolved_command = resolve_binary(command_name)
    if resolved_command:
        if for_host and is_host_binary(resolved_command):
            return [translate_host_path(resolved_command), *command[1:]]
        return [resolved_command, *command[1:]]
    return command


class AsusBattError(RuntimeError):
    """Raised for operational errors that should be shown to the user."""


def privileged_command(command: list[str]) -> tuple[list[str], bool]:
    if os.geteuid() == 0:
        return executable_command(command), False
    sudo_path = resolve_binary("sudo")
    if not sudo_path:
        raise AsusBattError("This operation needs elevated privileges, but sudo was not found.")
    if is_host_binary(sudo_path):
        flatpak_spawn = resolve_binary("flatpak-spawn")
        if flatpak_spawn:
            return (
                [
                    flatpak_spawn,
                    "--host",
                    translate_host_path(sudo_path),
                    "-S",
                    *executable_command(command, for_host=True),
                ],
                True,
            )
    return ([sudo_path, "-S", *executable_command(command)], True)


def run_privileged(command: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    full_command, needs_password = privileged_command(command)
    if needs_password:
        password = getpass.getpass("sudo password: ")
        return subprocess.run(
            full_command,
            input=password + "\n",
            text=True,
            check=check,
        )
    return subprocess.run(full_command, text=True, check=check)


def build_restore_script(limit: int, threshold_files: list[Path]) -> str:
    commands = [f"printf '%s\\n' {limit} > {shlex.quote(str(file_path))}" for file_path in threshold_files]
    return " && ".join(commands)


def build_retrying_restore_script(
    limit: int,
    threshold_files: list[Path],
    *,
    attempts: int = 30,
    sleep_seconds: int = 2,
) -> str:
    blocks: list[str] = []
    for file_path in threshold_files:
        quoted_file = shlex.quote(str(file_path))
        block = " ".join(
            [
                f"target={quoted_file};",
                "attempt=0;",
                f"while [ \"$attempt\" -lt {attempts} ]; do",
                f"if [ -w \"$target\" ] && printf '%s\\n' {limit} > \"$target\"; then",
                "break;",
                "fi;",
                "attempt=$((attempt + 1));",
                f"sleep {sleep_seconds};",
                "done;",
                f"if [ \"$attempt\" -ge {attempts} ]; then",
                "exit 1;",
                "fi;",
            ]
        )
        blocks.append(block)
    return " ".join(blocks)


def desired_limit_for_state(state: dict[str, Any], now: datetime | None = None) -> int:
    now = now or utc_now()
    mode = state.get("mode", "limited")
    default_limit = int(state.get("default_limit", DEFAULT_LIMIT))
    temporary_until = parse_time(state.get("temporary_until"))

    if mode == "unlimited":
        return UNLIMITED_LIMIT
    if mode == "temporary_unlimited" and temporary_until and temporary_until > now:
        return UNLIMITED_LIMIT
    return default_limit


def observed_mode(thresholds: dict[str, int], default_limit: int, temporary_until: datetime | None) -> str:
    values = set(thresholds.values())
    if len(values) != 1:
        return "custom"

    only_value = next(iter(values))
    if only_value == UNLIMITED_LIMIT:
        if temporary_until and temporary_until > utc_now():
            return "temporary_unlimited"
        return "unlimited"
    if only_value == default_limit:
        return "limited"
    return "custom"


class ThresholdManager:
    def __init__(self, sysfs_root: Path | None = None, vendor_path: Path | None = None) -> None:
        self.sysfs_root = sysfs_root or Path(os.environ.get(SYSFS_ROOT_ENV, "/sys/class/power_supply"))
        self.vendor_path = vendor_path or Path(
            os.environ.get(VENDOR_PATH_ENV, "/sys/class/dmi/id/sys_vendor")
        )

    def vendor_name(self) -> str:
        try:
            return self.vendor_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return "unknown"

    def threshold_files(self) -> list[Path]:
        files: list[Path] = []
        if not self.sysfs_root.exists():
            raise AsusBattError(f"Sysfs root not found: {self.sysfs_root}")

        for battery_dir in sorted(self.sysfs_root.glob("BAT*")):
            threshold_file = battery_dir / "charge_control_end_threshold"
            if threshold_file.exists():
                files.append(threshold_file)

        if not files:
            raise AsusBattError(
                "No battery charge threshold files were found. "
                "This machine may not expose charge_control_end_threshold."
            )

        return files

    def read_thresholds(self) -> dict[str, int]:
        values: dict[str, int] = {}
        for file_path in self.threshold_files():
            try:
                values[file_path.parent.name] = int(file_path.read_text(encoding="utf-8").strip())
            except ValueError as exc:
                raise AsusBattError(f"Invalid threshold value in {file_path}") from exc
        return values

    def write_threshold(self, limit: int) -> dict[str, int]:
        values: dict[str, int] = {}
        for file_path in self.threshold_files():
            try:
                file_path.write_text(f"{limit}\n", encoding="utf-8")
            except PermissionError:
                self._write_threshold_with_sudo(file_path, limit)
            except OSError as exc:
                if exc.errno not in {errno.EROFS, errno.EACCES, errno.EPERM}:
                    raise
                self._write_threshold_with_sudo(file_path, limit)
            values[file_path.parent.name] = limit
        return values

    def _write_threshold_with_sudo(self, file_path: Path, limit: int) -> None:
        script = f"printf '%s\\n' {limit} > {shlex.quote(str(file_path))}"
        result = run_privileged(["sh", "-lc", script], check=False)
        if result.returncode != 0:
            raise AsusBattError(f"Failed to write {file_path} with elevated privileges.")


class StateStore:
    def __init__(self, state_file: Path | None = None) -> None:
        default_dir = Path(os.environ.get(STATE_DIR_ENV, default_state_dir()))
        self.state_file = state_file or Path(os.environ.get(STATE_FILE_ENV, default_dir / "state.json"))

    def load(self) -> dict[str, Any]:
        if not self.state_file.exists():
            return {
                "default_limit": DEFAULT_LIMIT,
                "mode": "limited",
                "temporary_until": None,
                "scheduler": None,
                "updated_at": None,
            }

        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise AsusBattError(f"State file is not valid JSON: {self.state_file}") from exc

        data.setdefault("default_limit", DEFAULT_LIMIT)
        data.setdefault("mode", "limited")
        data.setdefault("temporary_until", None)
        data.setdefault("scheduler", None)
        data.setdefault("updated_at", None)
        return data

    def save(self, data: dict[str, Any]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="asusbatt-", suffix=".json", dir=self.state_file.parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
                handle.write("\n")
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, self.state_file)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)


@dataclass
class Scheduler:
    state_store: StateStore

    def available_backend(self) -> str | None:
        if resolve_binary("systemd-run") and resolve_binary("systemctl") and resolve_binary("sudo"):
            return "systemd"
        if resolve_binary("at") and resolve_binary("atrm") and resolve_binary("sudo"):
            return "at"
        return None

    def schedule_restore(self, hours: int, limit: int, threshold_files: list[Path]) -> dict[str, Any]:
        backend = self.available_backend()
        if backend is None:
            raise AsusBattError(
                "No supported privileged scheduler was found. Install sudo + systemd-run or sudo + at."
            )

        until = utc_now() + timedelta(hours=hours)
        if backend == "systemd":
            return self._schedule_systemd(hours, limit, until, threshold_files)
        return self._schedule_at(hours, limit, until, threshold_files)

    def cancel_restore(self, scheduler_data: dict[str, Any] | None) -> None:
        if not scheduler_data:
            return

        kind = scheduler_data.get("kind")
        if kind == "systemd":
            for command in (
                ["systemctl", "stop", f"{SYSTEMD_UNIT}.timer"],
                ["systemctl", "stop", f"{SYSTEMD_UNIT}.service"],
                ["systemctl", "reset-failed", f"{SYSTEMD_UNIT}.timer", f"{SYSTEMD_UNIT}.service"],
            ):
                run_privileged(command, check=False)
            return

        if kind == "at":
            job_id = scheduler_data.get("job_id")
            if job_id:
                run_privileged(["atrm", str(job_id)], check=False)

    def _schedule_systemd(
        self,
        hours: int,
        limit: int,
        until: datetime,
        threshold_files: list[Path],
    ) -> dict[str, Any]:
        self.cancel_restore({"kind": "systemd"})
        restore_script = build_restore_script(limit, threshold_files)
        command = [
            "systemd-run",
            "--quiet",
            f"--unit={SYSTEMD_UNIT}",
            f"--on-active={hours}h",
            "--property=Type=oneshot",
            "/bin/sh",
            "-lc",
            restore_script,
        ]
        result = run_privileged(command, check=False)
        if result.returncode != 0:
            raise AsusBattError("Failed to schedule restore with systemd-run.")

        return {
            "kind": "systemd",
            "job_id": None,
            "temporary_until": isoformat(until),
        }

    def _schedule_at(
        self,
        hours: int,
        limit: int,
        until: datetime,
        threshold_files: list[Path],
    ) -> dict[str, Any]:
        restore_script = build_restore_script(limit, threshold_files) + "\n"
        full_command, needs_password = privileged_command(["at", "now", "+", str(hours), "hours"])
        if needs_password:
            password = getpass.getpass("sudo password: ")
            result = subprocess.run(
                full_command,
                input=password + "\n" + restore_script,
                capture_output=True,
                text=True,
                check=False,
            )
        else:
            result = subprocess.run(
                full_command,
            input=restore_script,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip() or "unknown at failure"
            raise AsusBattError(f"Failed to schedule restore with at: {message}")

        match = re.search(r"job\s+(\d+)", result.stderr + "\n" + result.stdout)
        if not match:
            raise AsusBattError("Temporary restore was scheduled, but the at job ID could not be parsed.")

        return {
            "kind": "at",
            "job_id": match.group(1),
            "temporary_until": isoformat(until),
        }


@dataclass
class BootPersistence:
    state_store: StateStore
    threshold_manager: ThresholdManager
    systemd_system_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.systemd_system_dir is None:
            self.systemd_system_dir = default_systemd_system_dir()

    @property
    def service_path(self) -> Path:
        return self.systemd_system_dir / BOOT_SERVICE_NAME

    def service_enabled(self) -> bool:
        return self.service_path.exists()

    def enable(self) -> Path:
        if not resolve_binary("systemctl"):
            raise AsusBattError("systemctl was not found. Boot persistence requires systemd.")

        state = self.state_store.load()
        threshold_files = self.threshold_manager.threshold_files()
        limit = desired_limit_for_state(state)
        script = build_retrying_restore_script(limit, threshold_files)
        content = self._service_content(script)

        self._write_service_file(content)
        self._run_systemctl(["daemon-reload"])
        self._run_systemctl(["enable", BOOT_SERVICE_NAME])
        return self.service_path

    def disable(self) -> None:
        if not resolve_binary("systemctl"):
            raise AsusBattError("systemctl was not found. Boot persistence requires systemd.")

        self._run_systemctl(["disable", BOOT_SERVICE_NAME], check=False)
        self._remove_service_file()
        self._run_systemctl(["daemon-reload"])

    def _service_content(self, script: str) -> str:
        service_script = script.replace("%", "%%")
        return "\n".join(
            [
                "[Unit]",
                "Description=Reapply ASUS battery charge threshold",
                "Wants=systemd-udev-settle.service",
                "After=systemd-udev-settle.service",
                "After=multi-user.target",
                "",
                "[Service]",
                "Type=oneshot",
                "TimeoutStartSec=90",
                f"ExecStart=/bin/sh -lc {shlex.quote(service_script)}",
                "",
                "[Install]",
                "WantedBy=multi-user.target",
                "",
            ]
        )

    def _write_service_file(self, content: str) -> None:
        service_path = self.service_path
        service_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            service_path.write_text(content, encoding="utf-8")
        except PermissionError:
            self._write_with_sudo(service_path, content)
        except OSError as exc:
            if exc.errno not in {errno.EROFS, errno.EACCES, errno.EPERM}:
                raise
            self._write_with_sudo(service_path, content)

    def _write_with_sudo(self, path: Path, content: str) -> None:
        fd, tmp_name = tempfile.mkstemp(prefix="asusbatt-service-", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
            result = run_privileged(["install", "-m", "644", str(tmp_path), str(path)], check=False)
        finally:
            tmp_path.unlink(missing_ok=True)

        if result.returncode != 0:
            raise AsusBattError(f"Failed to write {path} with elevated privileges.")

    def _remove_service_file(self) -> None:
        service_path = self.service_path
        try:
            service_path.unlink(missing_ok=True)
        except PermissionError:
            result = run_privileged(["rm", "-f", str(service_path)], check=False)
            if result.returncode != 0:
                raise AsusBattError(f"Failed to remove {service_path} with elevated privileges.")

    def _run_systemctl(self, args: list[str], check: bool = True) -> None:
        result = run_privileged(["systemctl", *args], check=False)
        if check and result.returncode != 0:
            raise AsusBattError(f"systemctl {' '.join(args)} failed.")


@dataclass
class App:
    threshold_manager: ThresholdManager
    state_store: StateStore
    scheduler: Scheduler
    boot_persistence: BootPersistence

    @classmethod
    def build(cls) -> "App":
        state_store = StateStore()
        threshold_manager = ThresholdManager()
        return cls(
            threshold_manager=threshold_manager,
            state_store=state_store,
            scheduler=Scheduler(state_store=state_store),
            boot_persistence=BootPersistence(state_store=state_store, threshold_manager=threshold_manager),
        )

    def status(self) -> dict[str, Any]:
        state = self.state_store.load()
        thresholds = self.threshold_manager.read_thresholds()
        default_limit = int(state.get("default_limit", DEFAULT_LIMIT))
        temporary_until = parse_time(state.get("temporary_until"))
        return {
            "vendor": self.threshold_manager.vendor_name(),
            "thresholds": thresholds,
            "state": state,
            "scheduler_backend": self.scheduler.available_backend(),
            "current_mode": observed_mode(thresholds, default_limit, temporary_until),
            "boot_persistence_enabled": self.boot_persistence.service_enabled(),
        }

    def set_limit(self, limit: int) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise AsusBattError("Charge limit must be between 1 and 100.")

        state = self.state_store.load()
        self.scheduler.cancel_restore(state.get("scheduler"))
        thresholds = self.threshold_manager.write_threshold(limit)
        state.update(
            {
                "default_limit": limit,
                "mode": "limited",
                "temporary_until": None,
                "scheduler": None,
                "updated_at": isoformat(utc_now()),
            }
        )
        self.state_store.save(state)
        return {"thresholds": thresholds, "state": state}

    def temp_unlimit(self, hours: int) -> dict[str, Any]:
        if hours <= 0:
            raise AsusBattError("Temporary unlimited mode must last at least 1 hour.")

        state = self.state_store.load()
        default_limit = int(state.get("default_limit", DEFAULT_LIMIT))
        threshold_files = self.threshold_manager.threshold_files()
        schedule_info = self.scheduler.schedule_restore(hours=hours, limit=default_limit, threshold_files=threshold_files)
        try:
            thresholds = self.threshold_manager.write_threshold(UNLIMITED_LIMIT)
        except Exception:
            self.scheduler.cancel_restore({"kind": schedule_info["kind"], "job_id": schedule_info.get("job_id")})
            raise

        state.update(
            {
                "mode": "temporary_unlimited",
                "temporary_until": schedule_info["temporary_until"],
                "scheduler": {
                    "kind": schedule_info["kind"],
                    "job_id": schedule_info.get("job_id"),
                },
                "updated_at": isoformat(utc_now()),
            }
        )
        self.state_store.save(state)
        return {"thresholds": thresholds, "state": state}

    def cancel_temp(self) -> dict[str, Any]:
        state = self.state_store.load()
        default_limit = int(state.get("default_limit", DEFAULT_LIMIT))
        self.scheduler.cancel_restore(state.get("scheduler"))
        thresholds = self.threshold_manager.write_threshold(default_limit)
        state.update(
            {
                "mode": "limited",
                "temporary_until": None,
                "scheduler": None,
                "updated_at": isoformat(utc_now()),
            }
        )
        self.state_store.save(state)
        return {"thresholds": thresholds, "state": state}

    def disable_limit(self) -> dict[str, Any]:
        state = self.state_store.load()
        self.scheduler.cancel_restore(state.get("scheduler"))
        thresholds = self.threshold_manager.write_threshold(UNLIMITED_LIMIT)
        state.update(
            {
                "mode": "unlimited",
                "temporary_until": None,
                "scheduler": None,
                "updated_at": isoformat(utc_now()),
            }
        )
        self.state_store.save(state)
        return {"thresholds": thresholds, "state": state}

    def enable_boot_persistence(self) -> Path:
        return self.boot_persistence.enable()

    def disable_boot_persistence(self) -> None:
        self.boot_persistence.disable()
