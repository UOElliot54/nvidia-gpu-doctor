# Project status

## Experimental 0.2.1

GPU Doctor supports guided NVIDIA driver selection, Ubuntu APT install and switch, verified driver removal, and an ordered queue across boots. It retains read-only diagnostics, targeted recovery and report export. Command-line JSON and documented [exit codes](docs/PXE.md) support integration after provisioning. An optional [systemd service](docs/LAB.md) is intended for dedicated lab machines.

The [software tests](docs/TESTING.md) cover simulated RTX 5060 Ti and RTX PRO 5000 Blackwell hardware. The earlier sanitized case still classifies the missing PCI function independently of any driver installation. Hardware, Secure Boot acceptance, graphics, CUDA, real reboots and production PXE deployments are unverified.

GPU Doctor targets bare-metal Ubuntu 24.04 and 26.04 LTS with local Ubuntu package indexes. It cannot repair a physically missing GPU, guarantee every Ubuntu driver is suitable, or roll back an unbootable machine by itself. Use the [first physical test procedure](docs/TESTING.md#first-physical-validation) before deployment.
