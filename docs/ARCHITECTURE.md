# Architecture

`gpu-doctor` starts the Python CLI without an installation step. It builds a versioned snapshot using the standard library and locally installed Linux commands. Commands receive arrays of arguments. The `Probe` wrapper is replaceable in tests.

| Component | Responsibility |
| --- | --- |
| `probe.py` | Timeouts, exit states, output capture, process-group cancellation and bounded filesystem reads. |
| `diagnostics/system.py` | Host and boot state, module/DKMS information, initramfs and journals. |
| `diagnostics/pci.py` | PCI sysfs, pciutils, device ancestry and address-scoped event correlation. |
| `diagnostics/nvidia.py` | Compare binding and NVML inventory, read GSP details and test for library mismatch. |
| `platforms/apt.py` | Installed packages, local candidates, holds, package alias resolution, modaliases and simulations. |
| `knowledge/blackwell.py` | Architecture hints from verified PCI IDs and product names. |
| `diagnostics/classify.py` | Evidence, contradictions, confidence, uncertainties and next actions. |
| `catalog.py` | Match Ubuntu candidates, recommendations, resolved branch, flavor and hardware support. |
| `transactions.py` | Plan pinned module and package changes, parse APT simulation and restrict scope. |
| `driver_cli.py` | Interactive selection, human previews and JSON interface. |
| `workflows.py`, `journal.py` | Apply an approved job, persist results atomically and verify boot and host identity. |
| `verification.py` | Detect hardware warnings and check the requested installation per GPU. |
| `lab.py`, `deploy/` | Opt-in systemd continuation, installation trust, session and reboot checks. |
| `recovery/` | Derive proposals from live evidence, journal an approved action, execute and recheck. |
| `reporting/` | Write private reports, compare PCI and driver state, and export structural observations. |

PCI enumeration precedes NVIDIA driver binding. A PCI function can be unbound, bound to another driver, or bound to NVIDIA while inaccessible to NVML. DKMS registration, build, installation for an ABI, insertion and attachment represent separate thresholds. `HEALTHY` requires matching enumerated, bound and NVML-visible addresses. Workload readiness remains untested.

Events carry boot context, PCI addresses and live topology associations. Current events contribute to classifications. Previous logs remain investigative evidence. BDFs can change between boots, so comparisons include vendor IDs, device IDs, binding and ancestry.

Schema version 1 includes `system`, `pci`, `kernel`, `logs`, `nvidia`, `packages`, `commands`, `events`, `checks` and `findings`. Command entries record argv, status, exit code, stdout, stderr and truncation. Recovery adds plans and an action record. `before.json` and `after.json` are comparable. Public exports use a restricted sharing schema.

## Driver job lifecycle

The separate job schema is documented in [PXE integration](PXE.md). The root-owned pointer identifies the most recent private job directory. Each transaction moves through checking, applying and awaiting-reboot. The next invocation must observe a new boot ID before checking the installed package. Already satisfied plans are checked in place. A cycle can advance to the next item, finish or stop for review. An interrupted apply has no automatic replay path.

All mutation paths share the recovery lock. Read-only status sees the last atomically published result. The optional systemd unit consumes a job-specific marker and can arm a new one only after a verified disk change. General provisioners can call the same CLI and control reboots externally.
