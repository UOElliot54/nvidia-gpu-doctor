# Troubleshooting

## GPU missing from PCIe

Run `lspci -nnk -d 10de:` and `sudo ./gpu-doctor audit`. Look for a display, 3D or compute device. A separate NVIDIA audio function alone is insufficient. If no GPU is present, **stop driver changes**. Check firmware inventory and compare with a known-good installed kernel, changing only one thing at a time. Use `./gpu-doctor system` for the exact motherboard and BIOS reference. Confirm the slot mapping using that board's manual. If a physical check is needed, follow the manufacturer's power-down and service procedures or escalate to a qualified technician.

The earlier [5060 Ti fixture](../tests/fixtures/rtx5060ti-missing.json) had no NVIDIA PCI function even though DKMS reported installed builds. The reported port errors did not establish the GPU's location. That finding cannot diagnose a different workstation.

## Driver menu or install blocked

| Message | Next step |
| --- | --- |
| No eligible drivers | Confirm the correct GPU, refresh Ubuntu package indexes, check the restricted repository and run `./gpu-doctor drivers --show-blocked`. |
| No recommendation | Check `ubuntu-drivers devices`. If the recommendation is ambiguous or excluded, review a named option directly. |
| No matching prebuilt modules | Finish normal Ubuntu updates and boot into the updated kernel. Check `uname -r` and `mokutil --sb-state`. Keep Secure Boot enabled. |
| Unexpected package change | Review holds with `apt-mark showhold` and resolve unrelated OS maintenance first. Avoid force flags and wildcard purges. |
| Previous driver job pending | Inspect `sudo ./gpu-doctor status`. Use `resume` after reboot, or `cancel` to end future steps once APT is idle. |
| Display unavailable after reboot | Follow [console recovery](DRIVERS.md#recover-a-display-or-return-to-a-working-driver). |

## PCIe resource allocation messages

Run `sudo ./gpu-doctor drivers` for current-boot evidence and check the installed driver with `nvidia-smi --query-gpu=pci.bus_id,name,driver_version --format=csv`.

- **Recovered** means Linux initially failed to reserve memory for a virtual function (VF), then assigned the same base address register (BAR) later in this boot. GPU Doctor matches the PCI address, VF BAR number, memory size and flags. It records both messages in the private audit and allows the remaining checks to proceed.
- **No matching recovery was confirmed** means the captured log lacks a matching assignment. Stop before changing packages. Keep the current driver in place, save an audit and review the matching kernel messages. A working `nvidia-smi` query alone cannot rule out a PCIe issue.
- A reported PCIe bandwidth limit is separate from a link failure. Physical BAR issues, link failures, uncorrected PCIe errors and GPU bus loss still block changes. Avoid changing firmware settings just because a retry was logged.

## Diagnostic findings

| Observation | Next check |
| --- | --- |
| No NVIDIA PCI function, regardless of installed module | Use the PCI topology and compare a cold boot or alternative installed kernel. Refer to the exact board's slot map. |
| A different NVIDIA GPU is healthy | Identify the expected card and its slot. Avoid changing the healthy GPU's driver stack for a missing card. |
| AER or retraining on an empty downstream port | Verify the port maps to the intended slot before treating the message as evidence. |
| Module present, tainted and load reports ENODEV | Review PCI inventory and actual rejection messages. Taint can accompany a permitted load attempt. |
| Secure Boot rejects the module | Use Canonical's compatible signed modules or follow the distribution's trusted-key enrollment process. Keep Secure Boot policy under operator control. |
| NVML driver/library mismatch | Compare loaded and installed versions. If the on-disk module was upgraded while the old one is resident, use a planned reboot and validate afterwards. |
| NVIDIA bound, GPU invisible in NVML | Review address-scoped GSP, Xid and resource evidence. Verify that firmware and userspace match the NVIDIA stack. |
| Candidate or tool missing | A read-only audit continues with the available evidence. Confirm the Ubuntu release, package indexes and source policy with the local administrator. |
| dpkg interrupted | Run `sudo dpkg --audit` for read-only findings. To resume an approved interrupted configuration from the console, `sudo dpkg --configure -a` configures all unpacked packages and runs maintainer scripts. Exit zero indicates configuration succeeded. Resolve any reported package errors before another repair. |

For a manual PCI cross-check, `lspci -nnk -d 10de:` uses names/IDs and driver data, filtering by NVIDIA's vendor ID. Empty successful output means no matching PCI function was listed. A missing utility or permission error is inconclusive. This is read-only. Use `ubuntu-drivers devices` to inspect distribution-recommended packages for visible devices. It lists matching drivers if its package and metadata are present. Use Ubuntu's driver guide for a reviewed manual transition when APT requires removals. [Ubuntu server NVIDIA guide](https://documentation.ubuntu.com/server/how-to/graphics/install-nvidia-drivers/)
