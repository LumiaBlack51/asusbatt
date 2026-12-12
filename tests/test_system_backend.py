from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class SystemBackendTests(unittest.TestCase):
    """Run the production shell logic against files, never real sysfs/services."""

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(dir=os.environ.get("ASUSBATT_TEST_TMP"))
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.battery = self.root / "power/BAT0"
        self.battery.mkdir(parents=True)
        self.threshold = self.battery / "charge_control_end_threshold"
        for name, value in {
            "charge_control_end_threshold": "80", "capacity": "75", "status": "Charging",
            "power_now": "20000000", "energy_now": "50000000", "energy_full": "64000000",
            "voltage_now": "8300000",
        }.items():
            (self.battery / name).write_text(value + "\n")
        ac = self.root / "power/AC0"
        ac.mkdir()
        (ac / "online").write_text("1\n")
        self.config = self.root / "asusbatt.conf"
        self.config.write_text("DEFAULT_LIMIT=80\n")
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        self.state = self.state_dir / "state"
        self.state.write_text("MODE=default\nLIMIT=80\nRESTORE_TO=\nUNTIL_EPOCH=\n")
        self.runtime = self.root / "runtime"
        self.log = self.root / "systemctl.log"
        self.disabled = self.root / "disabled"
        bindir = self.root / "bin"
        bindir.mkdir()
        (bindir / "systemctl").write_text('''#!/bin/sh
printf '%s threshold=%s\\n' "$*" "$(cat "$ASUSBATT_TEST_THRESHOLD" 2>/dev/null)" >> "$ASUSBATT_TEST_LOG"
[ "$*" != "$ASUSBATT_TEST_FAIL" ] || exit 42
if [ -n "$ASUSBATT_TEST_CONTENDER" ] && [ "$2" = "--now" ]; then
  # Try to enter temp while the guard still appears active. On enable,
  # systemd also waits synchronously for the oneshot to finish.
  /bin/bash "$ASUSBATT_TEST_CONTENDER" temp 1h
  if [ "$1" = enable ]; then exec /bin/bash "$ASUSBATT_TEST_CONTENDER" reapply; fi
fi
case "$1" in
  is-active|is-enabled) [ ! -e "$ASUSBATT_TEST_DISABLED" ]; exit $? ;;
  show) printf '%s\\n' "${ASUSBATT_TEST_RESULT:-success}" ;;
  disable) touch "$ASUSBATT_TEST_DISABLED" ;;
esac
exit 0
''')
        (bindir / "date").write_text('''#!/bin/sh
if [ "$1" = '+%s' ]; then printf '%s\\n' "$ASUSBATT_TEST_EPOCH"; else exec /usr/bin/date "$@"; fi
''')
        for path in bindir.iterdir():
            path.chmod(0o755)
        source = (Path(__file__).resolve().parents[1] / "system/asusbatt").read_text()
        for before, after in {
            'CONFIG_FILE="/etc/asusbatt.conf"': f'CONFIG_FILE="{self.config}"',
            'STATE_DIR="/var/lib/asusbatt"': f'STATE_DIR="{self.state_dir}"',
            'POWER_SUPPLY_DIR="/sys/class/power_supply"': f'POWER_SUPPLY_DIR="{self.battery.parent}"',
            'RUNTIME_DIR="/run/asusbatt"': f'RUNTIME_DIR="{self.runtime}"',
            '  if (( EUID != 0 )); then exec sudo -- "$0" "$@"; fi': '  # Test sandbox: no sudo.',
            'install -d -m 700 -o root -g root "$RUNTIME_DIR"': 'install -d -m 700 "$RUNTIME_DIR"',
        }.items():
            self.assertIn(before, source)
            source = source.replace(before, after)
        self.script = self.root / "asusbatt"
        self.script.write_text(source)
        self.env = dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ["PATH"],
                        ASUSBATT_TEST_LOG=str(self.log), ASUSBATT_TEST_DISABLED=str(self.disabled),
                        ASUSBATT_TEST_THRESHOLD=str(self.threshold), ASUSBATT_TEST_EPOCH="2000000000")

    def run_backend(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["/bin/bash", str(self.script), *args], env=self.env,
                              capture_output=True, text=True, check=check)

    def test_disable_during_temp_restores_before_stopping_service(self) -> None:
        self.run_backend("set", "70")
        self.run_backend("temp", "1h")
        self.assertEqual("100", self.threshold.read_text().strip())
        self.run_backend("disable-boot")
        self.assertEqual("70", self.threshold.read_text().strip())
        self.assertIn("MODE=default", self.state.read_text())
        self.assertIn("LIMIT=70", self.state.read_text())
        self.assertTrue(self.disabled.exists())
        self.assertIn("disable --now asusbatt-guard.timer threshold=70", self.log.read_text())

    def test_failed_restore_keeps_automatic_recovery_enabled(self) -> None:
        self.run_backend("temp", "1h")
        self.threshold.unlink()
        self.threshold.mkdir()
        result = self.run_backend("disable-boot", check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(self.disabled.exists())
        self.assertIn("MODE=temp", self.state.read_text())

    def test_temp_cannot_race_service_changes_but_oneshot_can_reapply(self) -> None:
        # Use real competing processes and flock, with no wait for a held
        # lock since the service manager is waiting for this very process.
        contender = self.root / "contender"
        contender.write_text(self.script.read_text().replace("flock -w 10", "flock -n"))
        self.env["ASUSBATT_TEST_CONTENDER"] = str(contender)
        self.run_backend("set", "70")
        for command in ("enable-boot", "disable-boot"):
            with self.subTest(command=command):
                result = self.run_backend(command)
                self.assertEqual("70", self.threshold.read_text().strip())
                self.assertIn("MODE=default", self.state.read_text())
                self.assertIn("Another asusbatt operation", result.stderr)
                if command == "enable-boot":
                    self.assertIn("Battery sample: requested=70", result.stdout)
        self.assertTrue(self.disabled.exists())
        refused = self.run_backend("temp", "1h", check=False)
        self.assertNotEqual(0, refused.returncode)
        self.assertIn("Enable automatic restore first", refused.stderr)
        self.assertEqual("70", self.threshold.read_text().strip())

    def test_failed_service_changes_report_failure_and_release_locks(self) -> None:
        self.run_backend("set", "70")
        self.run_backend("temp", "1h")
        for command, failure in (
            ("disable-boot", "disable --now asusbatt-guard.timer"),
            ("enable-boot", "enable --now asusbatt-apply.service asusbatt-guard.timer"),
            ("disable-boot", "disable asusbatt-apply.service"),
        ):
            with self.subTest(failure=failure):
                self.env["ASUSBATT_TEST_FAIL"] = failure
                result = self.run_backend(command, check=False)
                self.assertEqual(42, result.returncode)
                self.assertEqual("70", self.threshold.read_text().strip())
                self.assertIn("MODE=default", self.state.read_text())
        self.assertTrue(self.disabled.exists())
        del self.env["ASUSBATT_TEST_FAIL"]
        self.run_backend("disable-boot")

    def test_expired_temp_restores_saved_limit_on_reapply(self) -> None:
        self.run_backend("set", "70")
        self.run_backend("temp", "1h")
        self.env["ASUSBATT_TEST_EPOCH"] = "2000003601"
        self.run_backend("reapply")
        self.assertEqual("70", self.threshold.read_text().strip())
        self.assertIn("MODE=default", self.state.read_text())

    def test_sustained_over_limit_charge_warns_and_records_energy(self) -> None:
        (self.battery / "capacity").write_text("90\n")
        first = self.run_backend("reapply")
        self.assertNotIn("WARNING", first.stderr)
        self.env["ASUSBATT_TEST_EPOCH"] = "2000000061"
        second = self.run_backend("reapply")
        self.assertIn("still charging above", second.stderr)
        self.assertIn("energy_uWh=50000000", second.stdout)
        self.assertIn("full_uWh=64000000", second.stdout)
        self.assertIn("OVER_LIMIT_COUNT=2", (self.state_dir / "health").read_text())

    def test_repeated_immediate_calls_do_not_count_as_sustained_charge(self) -> None:
        (self.battery / "capacity").write_text("90\n")
        self.run_backend("reapply")
        again = self.run_backend("reapply")
        self.assertNotIn("WARNING", again.stderr)
        self.assertIn("OVER_LIMIT_COUNT=1", (self.state_dir / "health").read_text())

    def test_frequent_observations_do_not_delay_sustained_warning(self) -> None:
        (self.battery / "capacity").write_text("90\n")
        for offset, count in ((0, 1), (20, 1), (29, 1), (30, 2), (40, 2), (60, 3)):
            with self.subTest(offset=offset):
                self.env["ASUSBATT_TEST_EPOCH"] = str(2000000000 + offset)
                result = self.run_backend("reapply")
                self.assertEqual(count >= 2, "still charging above" in result.stderr)
                self.assertIn(f"OVER_LIMIT_COUNT={count}\n", (self.state_dir / "health").read_text())

    def test_gaps_clock_reversals_and_stopped_charging_restart_observation(self) -> None:
        (self.battery / "capacity").write_text("90\n")
        for offset, status, warning in (
            (0, "Charging", False), (180, "Charging", True),
            (361, "Charging", False), (381, "Charging", False),
            (370, "Charging", False), (391, "Charging", False),
            (400, "Charging", True), (410, "Not charging", False),
            (450, "Charging", False),
        ):
            with self.subTest(offset=offset):
                (self.battery / "status").write_text(status + "\n")
                self.env["ASUSBATT_TEST_EPOCH"] = str(2000000000 + offset)
                self.assertEqual(warning, "still charging above" in self.run_backend("reapply").stderr)

    def test_upgrading_preserves_first_qualifying_observation(self) -> None:
        (self.battery / "capacity").write_text("90\n")
        health = self.state_dir / "health"
        health.write_text("SAMPLE_EPOCH=2000000020\nOVER_LIMIT_SINCE=2000000000\nOVER_LIMIT_COUNT=1\n")
        self.env["ASUSBATT_TEST_EPOCH"] = "2000000030"
        self.assertIn("still charging above", self.run_backend("reapply").stderr)
        self.assertIn("OVER_LIMIT_LAST_COUNTED=2000000030\n", health.read_text())

    def test_above_limit_but_stopped_is_not_reported_as_charging(self) -> None:
        (self.battery / "capacity").write_text("100\n")
        (self.battery / "status").write_text("Not charging\n")
        (self.battery / "power_now").write_text("0\n")
        self.run_backend("reapply")
        self.env["ASUSBATT_TEST_EPOCH"] = "2000000061"
        self.assertNotIn("WARNING", self.run_backend("reapply").stderr)
        status = self.run_backend("status").stdout
        self.assertIn("does not actively discharge", status)
        self.assertIn("hardware enforcement unverified", status)

    def test_status_reports_failed_apply_even_when_timer_active(self) -> None:
        self.env["ASUSBATT_TEST_RESULT"] = "timeout"
        output = self.run_backend("status").stdout
        self.assertIn("automatic apply failed", output)
        self.assertIn("Last automatic apply result: timeout", output)

    def test_lock_directory_and_file_are_private(self) -> None:
        self.run_backend("temp", "1h")
        self.assertEqual(0o700, self.runtime.stat().st_mode & 0o777)
        self.assertEqual(0o600, (self.runtime / "lock").stat().st_mode & 0o777)
        self.assertEqual(0o600, (self.runtime / "automation.lock").stat().st_mode & 0o777)

    def test_config_last_line_without_newline_is_read(self) -> None:
        self.config.write_text("DEFAULT_LIMIT=70")
        self.run_backend("restore")
        self.assertEqual("70", self.threshold.read_text().strip())

    def test_two_disconnected_adapters_do_not_abort_sampling(self) -> None:
        (self.root / "power/AC0/online").write_text("0\n")
        second = self.root / "power/AC1"
        second.mkdir()
        (second / "online").write_text("0\n")
        self.assertIn("online=0", self.run_backend("reapply").stdout)


if __name__ == "__main__":
    unittest.main()
