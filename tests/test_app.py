from __future__ import annotations

import json
import tempfile
import unittest
from errno import EROFS
from pathlib import Path
from unittest.mock import patch

from asusbatt.app import App, BootPersistence, Scheduler, StateStore, ThresholdManager, observed_mode, parse_time


class FakeScheduler(Scheduler):
    def __init__(self, state_store: StateStore) -> None:
        super().__init__(state_store=state_store)
        self.cancelled: list[dict | None] = []
        self.scheduled: list[tuple[int, int, list[Path]]] = []

    def available_backend(self) -> str | None:
        return "fake"

    def schedule_restore(self, hours: int, limit: int, threshold_files: list[Path]) -> dict:
        self.scheduled.append((hours, limit, threshold_files))
        return {
            "kind": "fake",
            "job_id": "job-1",
            "temporary_until": "2030-01-01T00:00:00+00:00",
        }

    def cancel_restore(self, scheduler_data: dict | None) -> None:
        self.cancelled.append(scheduler_data)


class AppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.sysfs_root = root / "sysfs"
        self.vendor_path = root / "vendor"
        self.state_file = root / "state.json"
        battery_dir = self.sysfs_root / "BAT0"
        battery_dir.mkdir(parents=True)
        (battery_dir / "charge_control_end_threshold").write_text("80\n", encoding="utf-8")
        self.vendor_path.write_text("ASUSTeK COMPUTER INC.\n", encoding="utf-8")

        self.state_store = StateStore(state_file=self.state_file)
        self.app = App(
            threshold_manager=ThresholdManager(sysfs_root=self.sysfs_root, vendor_path=self.vendor_path),
            state_store=self.state_store,
            scheduler=FakeScheduler(self.state_store),
            boot_persistence=BootPersistence(
                state_store=self.state_store,
                threshold_manager=ThresholdManager(sysfs_root=self.sysfs_root, vendor_path=self.vendor_path),
                systemd_system_dir=root / "systemd",
            ),
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def read_threshold(self) -> str:
        return (self.sysfs_root / "BAT0" / "charge_control_end_threshold").read_text(encoding="utf-8").strip()

    def test_set_limit_updates_threshold_and_state(self) -> None:
        result = self.app.set_limit(78)
        self.assertEqual("78", self.read_threshold())
        self.assertEqual(78, result["state"]["default_limit"])
        self.assertEqual("limited", result["state"]["mode"])

    def test_temp_unlimit_saves_restore_info(self) -> None:
        result = self.app.temp_unlimit(24)
        self.assertEqual("100", self.read_threshold())
        self.assertEqual("temporary_unlimited", result["state"]["mode"])
        self.assertEqual("2030-01-01T00:00:00+00:00", result["state"]["temporary_until"])
        self.assertEqual({"kind": "fake", "job_id": "job-1"}, result["state"]["scheduler"])
        hours, limit, threshold_files = self.app.scheduler.scheduled[0]
        self.assertEqual(24, hours)
        self.assertEqual(80, limit)
        self.assertEqual([self.sysfs_root / "BAT0" / "charge_control_end_threshold"], threshold_files)

    def test_cancel_temp_restores_saved_default_limit(self) -> None:
        self.state_store.save(
            {
                "default_limit": 77,
                "mode": "temporary_unlimited",
                "temporary_until": "2030-01-01T00:00:00+00:00",
                "scheduler": {"kind": "fake", "job_id": "job-1"},
                "updated_at": None,
            }
        )
        self.app.cancel_temp()
        self.assertEqual("77", self.read_threshold())
        saved = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual("limited", saved["mode"])
        self.assertIsNone(saved["scheduler"])
        self.assertEqual([{"kind": "fake", "job_id": "job-1"}], self.app.scheduler.cancelled)

    def test_disable_limit_clears_temporary_state(self) -> None:
        self.state_store.save(
            {
                "default_limit": 80,
                "mode": "temporary_unlimited",
                "temporary_until": "2030-01-01T00:00:00+00:00",
                "scheduler": {"kind": "fake", "job_id": "job-1"},
                "updated_at": None,
            }
        )
        result = self.app.disable_limit()
        self.assertEqual("100", self.read_threshold())
        self.assertEqual("unlimited", result["state"]["mode"])
        self.assertIsNone(result["state"]["scheduler"])

    def test_status_reads_vendor_threshold_and_mode(self) -> None:
        status = self.app.status()
        self.assertEqual("ASUSTeK COMPUTER INC.", status["vendor"])
        self.assertEqual({"BAT0": 80}, status["thresholds"])
        self.assertEqual("fake", status["scheduler_backend"])
        self.assertIsNone(parse_time(status["state"]["temporary_until"]))
        self.assertEqual("limited", status["current_mode"])

    def test_observed_mode_handles_custom_values(self) -> None:
        self.assertEqual("custom", observed_mode({"BAT0": 70, "BAT1": 80}, 80, None))
        self.assertEqual("custom", observed_mode({"BAT0": 90}, 80, None))

    @patch("pathlib.Path.write_text", side_effect=OSError(EROFS, "Read-only file system"))
    def test_write_threshold_falls_back_on_read_only_fs(self, _write_text) -> None:
        manager = ThresholdManager(sysfs_root=self.sysfs_root, vendor_path=self.vendor_path)
        with patch.object(manager, "_write_threshold_with_sudo") as sudo_write:
            manager.write_threshold(80)
        sudo_write.assert_called_once()

    @patch("shutil.which", side_effect=lambda name: "/bin/fake" if name in {"systemctl", "sudo"} else None)
    @patch("getpass.getpass", return_value="secret")
    @patch("subprocess.run")
    def test_enable_boot_persistence_writes_service(self, run_mock, _getpass, _which) -> None:
        run_mock.return_value.returncode = 0
        service_path = self.app.enable_boot_persistence()
        self.assertEqual(self.temp_path("systemd") / "asusbatt-apply.service", service_path)
        self.assertTrue(service_path.exists())
        content = service_path.read_text(encoding="utf-8")
        self.assertIn("ExecStart=/bin/sh -lc", content)
        self.assertIn("charge_control_end_threshold", content)

    def temp_path(self, name: str) -> Path:
        return Path(self.tempdir.name) / name


if __name__ == "__main__":
    unittest.main()
