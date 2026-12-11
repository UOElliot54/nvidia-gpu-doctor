# NVIDIA GPU Doctor

Experimental Linux diagnostics and controlled recovery for NVIDIA GPUs. GPU Doctor checks whether Linux can see the card on PCIe, whether a driver has bound to it, and whether NVIDIA Management Library (NVML) can manage it. Each stage is measured independently.

The repair targets are bare-metal Ubuntu 24.04 LTS and 26.04 LTS. Python 3.10 or newer is sufficient. The audit uses Linux tools when available and reports missing commands and inaccessible evidence. No Python packages are required.

## Install and audit

```sh
git clone https://github.com/UOElliot54/nvidia-gpu-doctor.git
cd nvidia-gpu-doctor
sudo ./gpu-doctor audit --expected-gpu "RTX 5060 Ti 16GB"
```

`git clone` copies the public repository. `cd` selects the checkout so the executable path resolves. `sudo` lets the audit read restricted journals. `--expected-gpu` supplies a model hint even when PCI discovery fails. A successful audit prints the findings and output directory. Unavailable evidence can appear as `NOT TESTED` in an otherwise usable report. Audit writes local reports. A plain `./gpu-doctor` also runs an audit.

```text
FAIL         NVIDIA PCIe discovery
NOT TESTED   NVIDIA management per GPU
FAIL         Expected GPU model
PASS         APT dependencies
PASS         Current kernel logs
NOT TESTED   Previous boot logs
NOT TESTED   CUDA workload and stress validation
Finding      PCI_ENUMERATION_MISSING
Compare a documented slot and a known-good installed kernel. Check firmware slot settings and link evidence.
Report       /path/to/nvidia-gpu-doctor/gpu-doctor-reports/report-...
```

Example output uses the simulated RTX 5060 Ti case.

## Modes

| Invocation | Behavior |
| --- | --- |
| `./gpu-doctor audit` | Collect PCIe, boot, kernel module, package and NVIDIA evidence. |
| `./gpu-doctor plan` | Generate recovery proposals and simulate APT transactions. |
| `sudo ./gpu-doctor repair` | Select and approve one action, then collect a post-check. |
| `./gpu-doctor repair --dry-run` | Preview actions without applying them. |
| `./gpu-doctor validate` | Check PCI enumeration, NVIDIA binding and NVML for each GPU. |
| `./gpu-doctor system` | Print a hardware and BIOS reference with search terms for the detected board. |
| `./gpu-doctor compare BEFORE AFTER` | Compare two private JSON reports or report directories. |
| `./gpu-doctor export REPORT --output share.json` | Save a JSON report with identifying information omitted. |
| `./gpu-doctor --help` | Show modes. Add `--help` to a mode for its options. |

`--json` writes JSON to stdout and progress to stderr. `--report-dir DIR` selects a local output base. `--html` adds standalone HTML. `--quiet` suppresses probe progress. `--pci-port BDF` is for a bridge you independently mapped to the target slot.

Private `report.json` contains raw output, package inventory, boot configuration and identifiers. `report.md` summarizes the result. Approved actions add `before.json`, `after.json` and `action.json`. Review and share the output of `export`.

## Identify the BIOS menu for your system

```sh
./gpu-doctor system | tee ~/gpu-doctor-system.txt
```

`system` reads local hardware and firmware details and prints two BIOS search queries. `tee` displays the output and saves a plain-text copy in your home directory. Copy that file to the device you'll use for the lookup. The summary excludes hostname, serial number, UUID and raw logs. It requires no network access. Add `--json` to `system` for structured output.

## RTX 5060 Ti absent on PCIe

If a rescan already failed on the current configuration, record that fact in the plan.

```sh
sudo ./gpu-doctor plan --expected-gpu "RTX 5060 Ti 16GB" --rescan-already-tried
```

Follow the [first physical validation procedure](docs/TESTING.md#first-physical-validation) for a kernel comparison, board-slot checks and sanitized export. If a kernel sees the GPU, run `validate` and build a fresh `plan` there.

## Scope and documentation

The initial release is verified with fixtures and read-only software checks. Physical recovery and compute validation are pending. Branch availability depends on local APT indexes. The utility does not flash firmware, change boot configuration, reset bridges, remove packages, or start stress tests. An absent device may require firmware or physical investigation.

- [Architecture](docs/ARCHITECTURE.md) · [Diagnostics](docs/DIAGNOSTICS.md) · [Recovery](docs/RECOVERY.md)
- [Safety](docs/SAFETY.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Testing](docs/TESTING.md)
- [Blackwell](docs/BLACKWELL.md) · [Research](docs/RESEARCH.md) · [Project status](PROJECT_STATUS.md)
- [Decisions](DECISIONS.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
