# Project status

## Experimental 0.1.0

The CLI, evidence engine, package discovery, controlled recovery, report comparison and public export are implemented. Unit tests and GitHub Actions configuration are included. The sanitized RTX 5060 Ti case classifies PCI enumeration as missing with unresolved cause. It keeps chipset-port errors unattributed without a verified slot mapping.

Physical validation remains outstanding. Container smoke tests exercise Ubuntu userlands with mocked GPU/DKMS evidence. Reports depend on package indexes, available command-line tools, permissions and firmware-exposed topology. The PCI ID table is intentionally small. CUDA workloads, automatic firmware/GRUB changes, forced live unbinding, and APT transactions with removals are outside the initial release.
