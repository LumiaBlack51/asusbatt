from __future__ import annotations

import json
from pathlib import Path
import subprocess
import unittest

import test_system_backend as backend_tests


class InstallerTests(unittest.TestCase):
    """Exercise installation transactions in an unprivileged fake filesystem."""

    def setUp(self) -> None:
        self.fixture = backend_tests.SystemBackendTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.env = self.fixture.env
        self.source = self.root / "source"
        self.source.mkdir()
        self.installed = self.root / "usr/local/bin/asusbatt"
        self.units = self.root / "etc/systemd/system"
        for folder in (self.installed.parent, self.units, self.root / "usr/lib/systemd/system-sleep"):
            folder.mkdir(parents=True)
        production = Path(__file__).resolve().parents[1] / "system"
        (self.source / "asusbatt").write_text(self.fixture.script.read_text())
        for name in ("asusbatt-apply.service", "asusbatt-guard.timer", "asusbatt-resume"):
            (self.source / name).write_text((production / name).read_text())
        script = (production / "install.sh").read_text()
        script = "\n".join(
            line for line in script.splitlines()
            if not line.startswith("[[ $EUID == 0 ]]") and not line.startswith("export PATH=")
        ) + "\n"
        for old, new in {
            "/run/asusbatt": self.fixture.runtime,
            "/var/backups/asusbatt": self.root / "backups",
            "/usr/local/bin": self.installed.parent,
            "/etc/systemd/system": self.units,
            "/usr/lib/systemd/system-sleep": self.root / "usr/lib/systemd/system-sleep",
            "/etc/asusbatt.conf": self.fixture.config,
            "/var/lib/asusbatt": self.fixture.state_dir,
        }.items():
            script = script.replace(old, str(new))
        self.installer = self.source / "install.sh"
        self.installer.write_text(script)
        bindir = self.root / "bin"
        (bindir / "install").write_text('''#!/bin/bash
set -e
args=()
while (( $# )); do
  case "$1" in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac
done
if [[ "${ASUSBATT_INSTALL_FAIL:-0}" == 1 && "${args[-1]}" == */asusbatt-apply.service ]]; then exit 42; fi
exec /usr/bin/install "${args[@]}"
''')
        (bindir / "systemctl").write_text('''#!/usr/bin/python3
import json, os, sys
from pathlib import Path
p=Path(os.environ['ASUSBATT_INSTALL_MANAGER'])
state=json.loads(p.read_text()) if p.exists() else {'enabled': [], 'active': [], 'calls': []}
args=sys.argv[1:]
op=args[0]
units=[x for x in args[1:] if x.endswith(('.service','.timer'))]
state['calls'].append(args)
code=0
for u in units:
    exists=(Path(os.environ['ASUSBATT_INSTALL_UNITS'])/u).is_file()
    if op=='show':
        print(('loaded' if exists else 'not-found') if '--property=LoadState' in args else 'success')
    elif op=='is-enabled': code=0 if u in state['enabled'] else 1
    elif op=='is-active': code=0 if u in state['active'] else 1
    elif op in ('start','stop'):
        if not exists: code=5
        elif op=='start' and u not in state['active']: state['active'].append(u)
        elif op=='stop' and u in state['active']: state['active'].remove(u)
    elif op=='enable':
        if u not in state['enabled']: state['enabled'].append(u)
        if '--now' in args and u not in state['active']: state['active'].append(u)
    elif op=='disable':
        if u in state['enabled']: state['enabled'].remove(u)
        if '--now' in args and u in state['active']: state['active'].remove(u)
p.write_text(json.dumps(state))
raise SystemExit(code)
''')
        for name in ("install", "systemctl"):
            (bindir / name).chmod(0o755)
        self.manager = self.root / "manager.json"
        self.env.update(ASUSBATT_INSTALL_MANAGER=str(self.manager), ASUSBATT_INSTALL_UNITS=str(self.units))

    def run_install(self, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["/bin/bash", str(self.installer)], env=self.env,
                              text=True, capture_output=True, check=check)

    def manager_state(self) -> dict:
        return json.loads(self.manager.read_text())

    def test_fresh_install_handles_missing_units_and_enables_guard(self) -> None:
        result = self.run_install()
        self.assertIn("Installed asusbatt 0.2.2", result.stdout)
        self.assertTrue(self.installed.is_file())
        state = self.manager_state()
        self.assertIn("asusbatt-guard.timer", state["enabled"])
        self.assertIn("asusbatt-guard.timer", state["active"])
        self.assertEqual("80", self.fixture.threshold.read_text().strip())

    def test_upgrade_preserves_disabled_guard_and_saved_limit(self) -> None:
        self.run_install()
        state = self.manager_state()
        state.update(enabled=[], active=[])
        self.manager.write_text(json.dumps(state))
        self.fixture.state.write_text("MODE=default\nLIMIT=70\nRESTORE_TO=\nUNTIL_EPOCH=\n")
        self.run_install()
        self.assertEqual([], self.manager_state()["enabled"])
        self.assertEqual([], self.manager_state()["active"])
        self.assertEqual("70", self.fixture.threshold.read_text().strip())

    def test_failed_upgrade_restores_old_executable_and_running_guard(self) -> None:
        self.run_install()
        before = self.installed.read_bytes()
        with (self.source / "asusbatt").open("a") as handle:
            handle.write("\n# Simulated newer executable.\n")
        self.env["ASUSBATT_INSTALL_FAIL"] = "1"
        result = self.run_install(check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("restoring previous files", result.stderr)
        self.assertEqual(before, self.installed.read_bytes())
        self.assertIn("asusbatt-guard.timer", self.manager_state()["active"])

    def test_failed_fresh_install_removes_partial_system_files(self) -> None:
        self.env["ASUSBATT_INSTALL_FAIL"] = "1"
        result = self.run_install(check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(self.installed.exists())
        self.assertFalse((self.units / "asusbatt-apply.service").exists())
        self.assertEqual([], self.manager_state()["enabled"])


if __name__ == "__main__":
    unittest.main()
