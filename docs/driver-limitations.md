# ASUS driver limitations and reporting

## What a successful threshold write establishes

In the Linux v7.0 `asus_wmi` implementation,
`charge_control_end_threshold_store()` sends the requested value through WMI,
checks the transport and firmware return values, and saves the number in
`charge_end_threshold`. The corresponding `show()` method returns that saved
number. The source comments state that no DSDT method is available to read the
threshold. A successful write acknowledges the request; a matching readback does
not independently verify continued enforcement by the EC/firmware.

[Upstream Linux v7.0 source](https://github.com/torvalds/linux/blob/v7.0/drivers/platform/x86/asus-wmi.c#L1529-L1561)

The public `asusbatt` status output labels this number as a cache and shows the
requested target separately. Reapplication can recover a lost setting if the
firmware accepts it. Telemetry can flag suspicious behavior, but cannot replace a
hardware readback interface or identify every firmware reporting inconsistency.

## Initialization can change the threshold

The same v7.0 source initializes the battery extension by sending a 100% request.
Upstream commit `186bf9031666` addressed this unsolicited initialization change
and represented an unknown threshold as `-ENODATA`. Later compatibility work
means that kernel version comparisons alone are insufficient to select a fix.
This is a known driver/userspace interoperability issue; removing the boot reset
does not create an actual hardware readback method.

- [Initialization in Linux v7.0](https://github.com/torvalds/linux/blob/v7.0/drivers/platform/x86/asus-wmi.c#L1565-L1587)
- [Upstream change 186bf9031666](https://github.com/torvalds/linux/commit/186bf9031666)
- [Subsequent userspace compatibility discussion](https://lists.openwall.net/linux-kernel/2026/07/10/1841)

A setting applied successfully after initialization can address that boot window.
A later battery-percentage jump cannot be attributed to initialization alone
without evidence of a new reset or another failure.

## What to report

A useful report distinguishes the requested threshold, cached readout and actual
reported charging behavior. Include the laptop model, BIOS, distribution and
kernel version; note whether the system was awake, asleep or off; and supply a
minimal timeline of percentage, power and energy readings. Clarify which helper
revision was in use. Redact hostnames, usernames, serial numbers and unrelated
journal entries before sharing logs.

For ASUS, useful questions include whether firmware exposes an actual limit/query
interface, whether EC updates address retention or battery-gauge reporting, and
whether the interface can be documented for Linux maintainers. For distribution
or kernel maintainers, provide a reproducible failure and relevant upstream
references. This project has not established a security vulnerability, a specific
kernel root cause, or proof that a reported percentage jump reflects physical
charging to full capacity.
