# asusbatt

A small, independent ASUS laptop charge-limit helper for Linux. It writes the
kernel's `charge_control_end_threshold` setting, reapplies the requested limit
at boot/resume and approximately once per minute, and restores temporary
full-charge overrides from a saved wall-clock deadline.

**The displayed threshold is an ASUS driver cache, not an independent hardware
measurement.** This tool can request a limit and flag suspicious charging; it
cannot guarantee that firmware enforces the request. See
[driver limitations](docs/driver-limitations.md).

Developed with AI assistance. This project is not affiliated with ASUS or the
Linux kernel project. Hardware testing has been limited to an ASUS Zenbook S 14
UX5406SA running Zorin OS 18.1 with kernel 7.0.0-42-generic.

## Install

Requirements: Linux with systemd, Bash, coreutils, `flock`, `sudo`, and an ASUS
battery exposing `charge_control_end_threshold`. Python 3.11+ is needed only for
the optional Python CLI.

```bash
git clone https://github.com/LumiaBlack51/asusbatt.git
cd asusbatt
sudo bash system/install.sh
```

The system installer installs `/usr/local/bin/asusbatt`, its service/timer and a
resume hook. On a fresh installation it applies the default 80% target and
enables automatic reapplication. On an upgrade it preserves the saved mode and
previously disabled automation. Existing files are backed up under
`/var/backups/asusbatt/`; failed file installation attempts are rolled back.

The system backend can be used directly:

```bash
/usr/local/bin/asusbatt status
/usr/local/bin/asusbatt default 80
/usr/local/bin/asusbatt temp 24h
/usr/local/bin/asusbatt restore
```

For the Python CLI vocabulary, install it in a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/asusbatt status
```

The Python CLI requires the installed system backend. Installing the wheel alone
is not a complete system installation; it does not install privileged services.

## Python CLI usage

```bash
asusbatt --version
asusbatt status
asusbatt limit 80
asusbatt temp --hours 24
asusbatt cancel-temp
asusbatt off
asusbatt enable-boot
asusbatt disable-boot
```

Use `.venv/bin/asusbatt` instead of `asusbatt` when the virtual environment is not
activated. Mutating commands let `sudo` request authentication normally.

- `limit N` sets the default target and applies it.
- `temp --hours N` requests 100% temporarily, then restores the saved target.
  Expiration includes time asleep or powered off; restoration runs at the next
  boot/resume or automatic apply. Hardware can charge while the OS is off.
- `cancel-temp` restores the default target immediately.
- `off` requests 100% until changed.
- `disable-boot` first ends any temporary override and restores its target, then
  stops automatic reapplication. It aborts if that restoration write fails.
  Concurrent `temp` requests wait for the switch to finish or time out. Once
  the guard stops, a new temporary request requires `enable-boot` first.

Settings are stored in root-owned `/etc/asusbatt.conf` and
`/var/lib/asusbatt/state`. Locking uses root-only `/run/asusbatt/`.

## Diagnostics

```bash
asusbatt status
journalctl -u asusbatt-apply.service --since today
```

Automatic applies record the requested limit, driver cache, percentage, status,
AC presence, power, energy, full-charge estimate and voltage. Warnings are
written to the journal after two qualifying observations at least 30 seconds
apart: the reported level is more than two percentage points above the target,
status is `Charging`, and reported power is at least 1 W when available.
Extra qualifying observations within 30 seconds do not delay the warning.
A nonqualifying sample, a gap over 180 seconds or a backward clock change
restarts the observation period. Status also shows the most recent systemd
apply result and current suspicious charging.
These checks depend on firmware-reported data and can miss inconsistent status
reports. Being above the target while stopped is not treated as ongoing charging;
a charge limit does not actively discharge the battery.

## Tests

```bash
python3 -m unittest discover -s tests -v
bash -n system/asusbatt system/install.sh
```

Tests use temporary files and a fake service manager. They do not change real
battery settings or system services. A passing test suite does not establish
hardware enforcement of the charge limit.

## History and license

[Source provenance](HISTORY.md) distinguishes the `incident-2026-11-01` snapshot,
the post-incident `v0.2.0` revision, and the publication-ready `v0.2.1` release.
Historical tags are retained for support and comparison; use the current release
for installation. See [changes](CHANGELOG.md).

Released under the [MIT License](LICENSE).
