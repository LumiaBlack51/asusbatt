# Changes

## 0.2.2

- Serialize temporary overrides with changes to boot and timer automation.
  The boot service can still reapply the saved limit during startup.
- Count qualifying observations at least 30 seconds apart even when additional
  samples arrive between them. Preserve observation history across upgrades.

## 0.2.1 — public release

- Add MIT licensing, source provenance, installation documentation and CI.
- Make fresh installation tolerate missing units and enable the guard.
- Preserve disabled automation on upgrades and roll back partial installation.
- Require the shared system backend for CLI operations instead of silently using
  the separate legacy user-state scheduler.
- Delegate authentication to sudo without putting passwords in subprocess input.
- Add coverage for installation transactions, CLI routing and authentication.

## 0.2.0 — post-incident local update

- Use a root-only runtime lock directory.
- End temporary full-charge overrides before disabling automation.
- Restore saved limits dynamically at boot/resume instead of embedding a snapshot.
- Label threshold readbacks as cached/unverified and add battery telemetry and
  sustained-over-limit charging warnings.
- Accept configuration files whose last line lacks a newline.

## incident-2026-11-01 — historical source snapshot

Imported from the local files deployed before the diagnostic update. This is a
support snapshot, not a previously published release or a recommended version.
See HISTORY.md for the recovered backend checksum.
