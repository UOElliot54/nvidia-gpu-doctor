# Safety and auditability

## Before a change

- Start with `drivers`, `audit` and `--dry-run`. The default command audits. Discovery and driver previews request no package or boot changes. An audit writes private local files. An NVIDIA management query can wake a GPU or cause the system to load an existing driver.
- Use a trusted checkout on a backed-up, idle test host. Stopping applications, arranging a maintenance window and checking a recovery console are operator responsibilities. A failed change can leave the display blank or stop remote work. Preserve an alternate boot option and recovery media.
- The installer requires root, bare-metal Ubuntu 24.04 or 26.04 and a visible NVIDIA device. It checks each card, refuses conflicting bindings and stops on evidence of serious GPU faults. It also checks available NVIDIA reports for compute processes and active thermal or power brake throttling. Some faults can go undetected when logs are missing, rotated, outdated or incomplete.
- One host lock serializes GPU Doctor mutations. Pending driver jobs block other repairs. The lock cannot stop an independent package manager or a firmware change. Keep package updates and other maintenance separate.
- Use trusted Ubuntu sources and keys. The tool adds no PPAs and makes no download-and-execute requests. APT uses the machine's existing repository and authentication configuration. Metadata labels alone cannot authenticate packages. APT hooks and maintainer scripts can alter modules, boot archives and local configuration.

## Driver jobs

The [driver commands](DRIVERS.md) simulate changes, pin target versions, record original settings and recheck the package inventory, holds and plan. The installer rejects unrelated removals, downgrades and changes to held packages. It uses `--no-remove` when a reviewed installation needs no removals. Branch changes and explicit purges allow only recognized NVIDIA driver package removals. APT can still see a change between simulation and execution. The tool never invokes autoremove.

Interactive changes require typing the action. Unattended approval needs both `--yes` and `--ack-disruption`. Cycle approval covers all listed eligible drivers. Their dependency plans are recomputed on each boot. Automated trials should only be authorized on reserved test machines. The [lab service](LAB.md) additionally requires a protected installation, explicit `--auto-reboot`, a first manual reboot, a per-boot marker, an unexpired window for new changes and no detected active users. Normal use leaves reboots to the operator.

The driver installer waits for APT to finish instead of timing it out during a kernel build. Do not interrupt dpkg. Loss of power or forced shutdown can still damage the installation. A saved **applying** state requires operator review and prevents automatic replay. Always verify after reboot.

GPU Doctor does not flash hardware, adjust clocks or power limits, stress the GPU, reset bridges, unload a live driver, disable Secure Boot or edit GRUB. It cannot guarantee hardware health, safe power delivery or driver behavior. Stop on bus loss, unusual electrical symptoms or uncorrected PCIe errors and follow manufacturer procedures.

## Targeted recovery and privacy

The separate [repair command](RECOVERY.md) executes at most one approved action. Its APT operations refuse all removals. Its `--auto` can only load an installed module for a single unbound, non-boot-display GPU in a local session when checks allow. It cannot change packages or reboot. Read the proposed side effects carefully.

Audit directories and driver job files are private. They can contain hostnames, identifiers, local paths, configuration and raw command output. Keep them on trusted storage. Use `export` on an audit or a numbered before/after snapshot to produce a reduced copy, then review it before sharing. PCI IDs and topology remain. No reports are uploaded automatically.
