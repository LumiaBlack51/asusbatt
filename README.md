# asusbatt

`asusbatt` is a small CLI for ASUS laptops on Linux. It manages the
`charge_control_end_threshold` sysfs setting without needing a resident
background process.

## Features

- Keep the normal charge limit at `80%`
- Temporarily disable the limit for `24h`, then restore it automatically
- Cancel the temporary unlimited mode early
- Disable the charge limit indefinitely
- Query the current battery threshold and the saved mode

## Install

```bash
python3 -m pip install --user .
```

If your Python user scripts directory is not already on `PATH`, add it once or
link the installed command into a directory that is already on `PATH`.

## Usage

```bash
asusbatt status
asusbatt limit
asusbatt temp
asusbatt cancel-temp
asusbatt off
asusbatt enable-boot
asusbatt disable-boot
```

If writing to sysfs needs elevated privileges, `asusbatt` will use `sudo` for
just the privileged operation.

## Commands

- `asusbatt status`
- `asusbatt limit [VALUE]`
- `asusbatt temp [--hours 24]`
- `asusbatt cancel-temp`
- `asusbatt off`
- `asusbatt enable-boot`
- `asusbatt disable-boot`

`temp` uses `systemd-run` when available, otherwise it falls back to `at`.
Without one of those schedulers installed, the command exits with an error
instead of silently leaving the battery unlimited forever.

To keep the saved/default mode across reboot, enable boot persistence once:

```bash
asusbatt enable-boot
```

## System backend and 0.2.0 update

The installed CLI uses the root-owned `/usr/local/bin/asusbatt` backend when
available. Install or update that component with `sudo bash system/install.sh`.
The installer preserves the saved limit and makes a backup under
`/var/backups/asusbatt/`. Install the Python CLI with
`python3 -m pip install --user --no-build-isolation --no-deps .`.

Boot persistence requires this backend; the Python implementation no longer
generates a service containing a fixed snapshot of the current limit. Both boot
and resume reapplication read the latest saved state and temporary deadline.

`disable-boot` now ends a temporary override and restores its saved limit before
stopping automatic reapplication. The backend stores its lock in a root-only
`/run/asusbatt/` directory. Each automatic apply records the battery percentage,
status, power, energy and full-charge estimate in the system journal. Sustained
charging more than two percentage points above the limit emits a warning after
two observations at least thirty seconds apart. `status` also shows the last
systemd apply result and any currently observed over-limit charging.

The ASUS driver exposes a cached threshold, not a hardware measurement of limit
enforcement. These checks detect suspicious behavior; they cannot force faulty
firmware to obey the limit or discharge a battery already above it.
