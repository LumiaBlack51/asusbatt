# Source provenance

This repository imports a previously local, independently developed tool.
Import commit dates are publication dates, not the original deployment dates.

The `incident-2026-11-01` tag preserves the Bash backend, timer, service and
resume hook deployed before the November 1, 2026 diagnostic update. The backend
was recovered from the system backup made before replacement. Its SHA-256 is:

```
fdf6d464021ce06d752a753a556d9f4177bc297c1e8b83bb7fbb1930f3bb7ba8
```

The accompanying Python package is the local 0.1.0 snapshot; its CLI delegated
to this Bash backend on the affected machine. This historical tag is evidence
for support and comparison, not a recommended installation version.

The `v0.2.0` tag preserves the subsequent diagnostic/recovery update installed
after the incident. It adds private locking, safe temporary-mode termination,
dynamic boot restoration and battery telemetry. Neither version implements an
independent hardware readback of the ASUS charge limit.

The `v0.2.1` tag is the first publication-ready release. It adds installation
transaction coverage, normal sudo authentication, a system-backend requirement
for the CLI and public documentation. It was prepared after both the incident
and the local 0.2.0 installation; it must not be presented as the incident-time
revision.

No host configuration, saved battery state, serial numbers, credentials or
unfiltered system journals are included in the repository.
