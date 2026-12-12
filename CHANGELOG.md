# Changelog

## 0.2.1 · Experimental

- Recognize successful retries of virtual function memory allocations during a single boot. This fixes an incorrect PCIe warning observed with an RTX 5060 Ti on Ubuntu 26.04.1.
- Show the per-GPU driver version reported by `nvidia-smi`, recovered VF BARs and the kernel messages behind unresolved PCIe blocks. Check for these warnings before asking for a driver choice.

## 0.2.0 · Experimental

- Added a hardware-matched NVIDIA driver menu, guided installation and Ubuntu driver package purge.
- Added ordered driver trials with persistent state, exact post-boot verification and optional systemd lab continuation.
- Recognized RTX PRO 5000 Blackwell variants, tightened PCI and package matching, and split APT index reads to avoid incomplete discovery.
- Added documented JSON and first-boot integration, safety checks and hardware-free regression tests.
- Moved whole-driver changes from `repair --package` to `install`. Targeted header, firmware and utility repairs remain separate.

## 0.1.1 · Experimental

- Added `gpu-doctor system` for a readable motherboard, firmware, and OS reference.
- Added BIOS search queries based on the reported board and firmware version to the system command and audit reports.

## 0.1.0 · Experimental

- Read-only Linux discovery for PCIe, kernel modules, Ubuntu packages and NVIDIA NVML.
- Address-correlated findings and comparison of saved snapshots.
- Evidence-gated PCI rescan, module loading, APT repair, DKMS and initramfs recovery.
- Local Markdown, JSON, optional HTML and a structural public export.
- Simulated regression tests for RTX 5060 Ti absence, package safety and incomplete evidence.

Physical GPU validation is pending.
