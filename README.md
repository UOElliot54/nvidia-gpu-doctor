# NVIDIA GPU Doctor

Choose an Ubuntu driver for the GPUs in front of you, install it with a reviewed APT plan, then check what actually loaded after reboot. You can also test several drivers in sequence and keep a result for each one.

**Experimental · Ubuntu Desktop 24.04 and 26.04 LTS on bare metal.** The RTX 5060 Ti and RTX PRO 5000 Blackwell are covered by simulated tests. Physical GPU and reboot tests are still pending. Start with one driver on a test machine. Have a backup and a way to reach a local or out-of-band console if the display goes blank.

## First install on a fresh desktop

### 1. Prepare Ubuntu

Finish Ubuntu's normal updates and reboot into the updated kernel first. Make sure the Ubuntu **restricted** repository is enabled in Software & Updates. From a terminal on the installed system, run these commands to refresh the index and install the tools.

```sh
sudo apt update
sudo apt install git python3 pciutils ubuntu-drivers-common mokutil kmod
git clone --branch feature/ubuntu-driver-workflows https://github.com/UOElliot54/nvidia-gpu-doctor.git
cd nvidia-gpu-doctor
./gpu-doctor drivers
```

The checkout runs directly with system Python. No pip packages or third-party driver repositories are needed. If you already have this version, start in its directory with `./gpu-doctor drivers`.

**Check the model before continuing.** If the target GPU is missing, stop here. Run `sudo ./gpu-doctor audit` and see [GPU missing from PCIe](docs/TROUBLESHOOTING.md). A package install cannot fix a card that the OS cannot see.

### 2. Preview a driver, then install

On a 5060 Ti, run the following. Substitute `"RTX PRO 5000"` on the workstation. Each invocation asks for a selection. The second one asks for a separate approval.

```sh
sudo ./gpu-doctor install --expected-gpu "RTX 5060 Ti" --dry-run
sudo ./gpu-doctor install --expected-gpu "RTX 5060 Ti"
```

Pick the numbered **Ubuntu recommends** option when available. Both cards require **open** NVIDIA kernel modules. Read the package additions and removals. Save work and stop GPU jobs before typing `INSTALL`. Press Enter alone to exit without applying the plan. Let APT finish, even if a build takes several minutes.

### 3. Verify after reboot

When the tool prints **awaiting-reboot**, reboot normally. Open a terminal in the same checkout.

```sh
sudo ./gpu-doctor resume
sudo ./gpu-doctor status
```

A **pass** means the requested package, kernel module and version matched, and every detected NVIDIA GPU was bound to the driver and visible to `nvidia-smi`. Check your desktop and usual application separately. The tool runs no CUDA jobs or stress tests. If verification fails, keep the results and use the [troubleshooting guide](docs/TROUBLESHOOTING.md).

## How to choose

| Label in the menu | What it means |
| --- | --- |
| Ubuntu recommends | Ubuntu's hardware tool selected this package and it passed GPU Doctor's compatibility filters. |
| `580`, `595` or another number | A release branch. The menu shows the full version from this computer's APT index. Newer branches may add support or introduce regressions. |
| `-open` | NVIDIA's open kernel module with NVIDIA userspace. Required for Blackwell. This differs from the separate Nouveau driver built into Linux. |
| No `-open` | NVIDIA's proprietary kernel module for supported older hardware. Blocked on known Blackwell cards. |
| `-server` | Ubuntu's server and compute packaging. For a normal Desktop install, start with the recommended desktop variant. |
| Production, long-term support, new features | Release tracks from package metadata, when available. Check your application's requirements before changing tracks. |

`drivers` checks local Ubuntu `nvidia-driver-*` packages against **every** detected NVIDIA GPU. It shows desktop and server variants. Other graphics devices such as AMD and Intel are listed with their current bindings and left unmanaged. `drivers --show-blocked` explains exclusions, including aliases that would install a different branch. The install preview also checks the running kernel, dependencies and Secure Boot. No driver is downloaded during discovery.

## Test several drivers

Use a dedicated test machine. This changes real packages and may interrupt graphics or compute. Back up first. Each driver change needs a reboot.

```sh
sudo ./gpu-doctor cycle --all --dry-run
sudo ./gpu-doctor cycle
```

Choose numbers in test order, such as `2,1`, or type `all`. You can also run `sudo ./gpu-doctor cycle --all` or pass space-separated names from `drivers`. Put your preferred driver last. Type `CYCLE` to approve the queue.

- By default, **reboot and run `sudo ./gpu-doctor resume`** each time the tool requests it. It checks the previous driver and prepares the next approved selection automatically.
- For unattended continuation after the first manual reboot, follow the [dedicated lab setup](docs/LAB.md). It requires a separate systemd service and `--auto-reboot`. Keep this off customer machines.
- Use `sudo ./gpu-doctor status` for results and `sudo ./gpu-doctor cancel` to stop future steps. The last installed driver stays in place. To return to a passing branch, choose it with `install` and verify again.

A regular driver failure can advance to the next candidate. A hardware warning, changed kernel or GPU, incomplete verification, or unsafe package transaction stops the run. Initial simulation failures are marked **blocked** and skipped. [Read the results and recovery procedure](docs/DRIVERS.md).

## Remove the Ubuntu NVIDIA driver

```sh
sudo ./gpu-doctor uninstall --dry-run
sudo ./gpu-doctor uninstall
```

Confirm the package list and type `UNINSTALL`. Have a fallback display or console ready. Reboot when requested and run `sudo ./gpu-doctor resume` to check for remaining driver packages and modules.

This purges recognized Ubuntu driver packages and their package-managed settings, including leftover package configuration. It preserves personal files, CUDA toolkits, containers, manual configuration, OS logs and diagnostic records. It refuses unsafe dependent removals and mixed NVIDIA `.run` installations. [Removal scope and limitations](docs/DRIVERS.md#removal-scope).

## Diagnostics and deployment

| Command or guide | Use it for |
| --- | --- |
| `./gpu-doctor` or `sudo ./gpu-doctor audit --html` | Inspect the system and save private reports. Root can access more kernel logs. |
| `./gpu-doctor system` | Check the motherboard, BIOS and running kernel. |
| `sudo ./gpu-doctor validate` | Check current NVIDIA management access outside an install job. |
| `sudo ./gpu-doctor plan`, `sudo ./gpu-doctor repair --dry-run` | Review targeted [recovery actions](docs/RECOVERY.md). |
| `./gpu-doctor compare BEFORE AFTER` | Compare two diagnostic report paths. |
| `./gpu-doctor export REPORT --output share.json` | Create a reduced report. Review it before sharing. |
| [PXE and fleet provisioning](docs/PXE.md) | Use JSON, explicit approvals and exit codes after the first installed boot. |
| [Safety](docs/SAFETY.md) · [Testing](docs/TESTING.md) · [Status](PROJECT_STATUS.md) | Review safeguards, test coverage and remaining validation. |
| [Diagnostics](docs/DIAGNOSTICS.md) · [Blackwell](docs/BLACKWELL.md) · [Sources](docs/RESEARCH.md) | Understand the evidence and compatibility checks. |
| [Architecture](docs/ARCHITECTURE.md) · [Decisions](DECISIONS.md) · [Changelog](CHANGELOG.md) · [License](LICENSE) | Maintain and extend GPU Doctor. |

Use `./gpu-doctor --help` or add `--help` after a command. Reports stay local. Never post raw job directories or audit JSON publicly.
