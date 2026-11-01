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
