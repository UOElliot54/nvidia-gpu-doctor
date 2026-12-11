# Troubleshooting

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
