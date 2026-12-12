# Testing

## Software checks

Run from a checkout with Python 3.12 or newer for the test suite. The CLI itself uses the standard library. Ruff is only needed for development lint.

```sh
python3 -m unittest discover -v
ruff check .
```

Unit tests use synthetic PCI sysfs, package metadata, command output and boot IDs. They cover both target GPUs, no GPU, multiple cards, driver exclusions, DKMS and precompiled modules, guarded APT transactions, installation, selective purge, guided choice, cancellation, interrupted or stale state, post-boot results and automatic reboot controls. These tests never install a driver, reboot or run a GPU workload. CI also exercises read-only diagnostics in Ubuntu containers.

The [5060 Ti retry fixture](../tests/fixtures/rtx5060ti-vf-retry.txt) reproduces the sequence of a real Ubuntu 26.04.1 boot using anonymized timings and memory addresses. Run `python3 -m unittest tests.test_vf_retry -v` to check that a later VF BAR assignment resolves only its matching allocation failure.

### Offline package simulations

During development, 64 plans and their rechecks passed with Ubuntu main, restricted and universe amd64 package indexes, including updates. APT 3.0.3 ran `apt-get -s` in isolated directories with synthetic Ubuntu Desktop package state, PCI data and `ubuntu-drivers` recommendations. Each row includes simulated RTX 5060 Ti and RTX PRO 5000 Blackwell systems.

| Ubuntu snapshot | Kernel | Fresh installs | Switches from 580-open | Purges |
| --- | --- | ---: | ---: | ---: |
| 24.04 GA | 6.8.0-155-generic | 10 | 8 | 2 |
| 24.04 HWE | 7.0.0-44-generic | 10 | 8 | 2 |
| 26.04 GA | 7.0.0-48-generic | 12 | 10 | 2 |

This was a separate package-resolution check on a Debian host. The tests did not download or authenticate driver binaries, execute maintainer scripts, load real modules, verify firmware acceptance, or boot Ubuntu. The number of available branches changes with the archive. Record the current output of `drivers --json` on each test host.

## First physical validation

Use a lab machine, start with the 5060 Ti and test the workstation separately. Confirm recovery access, backups and the ability to boot without the target GPU's display output. Finish OS updates and boot the desired kernel. Follow [the README](../README.md) for prerequisites.

1. Save the baseline and identify the card. Replace the model on the workstation.

   ```sh
   ./gpu-doctor system
   sudo ./gpu-doctor audit --expected-gpu "RTX 5060 Ti" --html
   ./gpu-doctor drivers --show-blocked
   ```

2. If the card is missing, stop the driver test. For the original 5060 Ti case see [PCI enumeration](TROUBLESHOOTING.md#gpu-missing-from-pcie). If the GPU is present, record its PCI address, ID, kernel, Secure Boot state, bound driver and recommended package.
3. Preview and approve **one** eligible open desktop driver. Save the package plan. Confirm the tool reaches **awaiting-reboot** after a change. An already installed matching driver can verify immediately. Do not reboot while APT is active.
4. After a normal reboot run `sudo ./gpu-doctor resume`, `sudo ./gpu-doctor status` and `nvidia-smi`. Record the observed version, result for each GPU, login/display behavior and the outcome of a normal approved application. Investigate any warning before further changes.
5. Only after a successful single-driver test, use a two-driver `cycle` in manual mode. Check that a second `resume` during the same boot repeats no changes. Confirm the results include both drivers. Keep a known-good driver available.
6. On a disposable test image with a fallback console, preview `uninstall`. Check the exact package list, apply, reboot and verify removal. Confirm unrelated software and files are intact. Restore the known-good driver. Test [lab automation](LAB.md) separately before any unattended deployment.

The public exporter takes an audit path. Substitute the actual path before running these commands.

```sh
sudo ./gpu-doctor export gpu-doctor-reports/report-AFTER --output share.json
sudo less share.json
```

Check the contents before sharing. Preserve raw evidence privately.
