# Driver jobs and recovery

## What the installer checks

1. Linux must enumerate the target on PCIe. Confirm the model, PCI address and bound driver in `./gpu-doctor drivers`. Hybrid systems can also have Intel or AMD graphics. Changes cover the NVIDIA stack system-wide.
2. GPU Doctor reads the current APT candidates and checks their PCI hardware aliases against all NVIDIA cards. It looks up the distribution's recommendation with `ubuntu-drivers devices`. It rejects transitional packages, unverified hardware matches and incompatible Blackwell versions. You must choose explicitly if no single recommendation is available.
3. The package plan prefers an Ubuntu module for the running kernel **and** its matching tracking package. The tracker keeps modules aligned with later kernel updates. Where the signed pair is unavailable, a local DKMS build requires matching headers, a confirmed disabled Secure Boot state and no detected signature enforcement. GPU Doctor never changes Secure Boot. For enabled or unknown status, update Ubuntu, boot its current supported kernel and look for a package with matching prebuilt modules.
4. The tool simulates the exact APT operation. A switch can remove conflicting components of the old NVIDIA driver, including modules for older kernels. Review these lines carefully. Unexpected package changes, affected holds, downgrades and broken dependencies block the plan. The installer rechecks the inventory and simulation before executing. Use a maintenance window with no concurrent package updates.
5. APT installs the selected driver and required dependencies without optional recommendations. Extra 32-bit gaming libraries, PRIME helpers and settings apps may need separate review on systems that depend on them. Once APT finishes, the installer checks dpkg, the pinned packages and the kernel module on disk. A signer name alone cannot prove that firmware will accept a module.
6. Reboot normally when requested. A repeated `resume` on the same boot returns **awaiting-reboot** without repeating APT. A driver already installed at the requested version with no pending changes is checked immediately.

## Reading results

```sh
sudo ./gpu-doctor status
sudo ./gpu-doctor status --json
```

Each job has a private directory named by a random ID under `/var/lib/nvidia-gpu-doctor/`. The status command prints the latest directory. Keep a copy of its path if you start another job.

| File | Contents |
| --- | --- |
| `results.json` | Queue, package versions, plans, job phase, per-driver results and per-GPU observations. |
| `00-before.json` | Private diagnostic snapshot including original driver versions. Numbers start at zero and follow queue order. |
| `00-apt.json`, `00-audit.json`, `00-disk.json` | APT result, post-install dpkg check and verification evidence where available. |
| `00-after.json` | Diagnostic snapshot from the new boot. A no-op uses the original observation. |

For a diagnostic comparison, replace the example directory with yours.

```sh
sudo ./gpu-doctor compare /var/lib/nvidia-gpu-doctor/RUN_ID/00-before.json /var/lib/nvidia-gpu-doctor/RUN_ID/00-after.json
```

- **pass** confirms package revision, loaded and on-disk module version and flavor, PCI bindings, NVIDIA Management Library (NVML) visibility and versions per card, with readable current logs and no detected critical GPU events. This is a management check. Graphics, CUDA, throughput and stability still need acceptance testing.
- **fail** records specific evidence such as the wrong loaded module or a failed NVML query. An ordinary failure can advance a cycle. Check every row even if the last driver passed.
- **blocked** means the initial simulation failed. **queued** entries have no result yet. A later plan is regenerated against the preceding driver's actual package state.
- **inconclusive**, **error** or **stopped** requires operator review. Hardware warnings, missing evidence, a changed target or failure during APT can stop a job. Do not assume the machine is unchanged.
- **applying** or **checking** after an interrupted run prevents an automatic retry. Confirm no package operation is running. Inspect `sudo dpkg --audit` and the saved files. Use `sudo ./gpu-doctor cancel` to clear the pending queue only after recovery is safe.

## Recover a display or return to a working driver

Have a tested alternate console or recovery medium before changing the only display adapter. If the GUI fails, try a text console with Ctrl+Alt+F3 or your authorized out-of-band console. A previous kernel may help, although switching driver packages can remove its NVIDIA modules. For an automated lab, [skip the boot service](LAB.md#3-inspect-or-stop) before troubleshooting.

1. Check `sudo ./gpu-doctor status`. Stop an outstanding queue with `sudo ./gpu-doctor cancel`. This preserves evidence and leaves current packages in place.
2. Run `sudo dpkg --audit` and `sudo ./gpu-doctor audit`. Resolve partial package work before any new install. See [troubleshooting](TROUBLESHOOTING.md).
3. Read the original package versions in the first before-report. Use `./gpu-doctor drivers` to find a previously working option that remains compatible. Preview with `sudo ./gpu-doctor install --dry-run`, then install, reboot and verify. If Ubuntu no longer offers the old version, use a tested system backup or your organization's recovery image. An audit is not a disk backup.

## Removal scope

The purge list is built from dpkg's installed and residual-configuration records, including architecture suffixes. It covers recognized driver and headless metapackages, DKMS, prebuilt NVIDIA modules and tracking packages, matching source, firmware, utilities, graphics libraries, Xorg components, NVIDIA settings and PRIME packages. See the [exact package rules](../gpu_doctor/transactions.py).

If removing these packages would remove an unrelated application, the preview stops. A CUDA toolkit or container package can require those libraries. Review that dependency with the system owner. GPU Doctor never runs a wildcard purge or autoremove.

After reboot the check looks for residual package entries, the current kernel's NVIDIA module, an active NVIDIA binding or visible NVML devices. A successful purge does not certify the desktop works with Nouveau or remove every file mentioning NVIDIA. Inspect any manual Xorg or modprobe settings separately. Preserve logs, user data, signing keys and custom policies. For a previous NVIDIA `.run` installation, consult the matching vendor installation instructions before mixing package systems.
