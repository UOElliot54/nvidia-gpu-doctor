# Testing

```sh
python3 -m unittest discover -v
ruff check .
```

`python3 -m unittest discover -v` discovers the standard-library test suite and names tests. `ruff check .` runs development lint from the repository root. Command exit zero means the check passed. These commands do not touch host package or GPU state. CI runs lint and tests, and checks package inspection against Ubuntu 24.04 and 26.04 userlands. Docker is used only for tests.

Fixtures use synthetic sysfs, simulated journals and mock commands. They cover healthy Blackwell, missing devices, successful DKMS with ENODEV, signature warning and rejection, missing headers, failed builds, mismatched modules or NVML, transitional packages, Nouveau, unrelated links, resource and GSP errors, multiple cards, disappeared GPUs, missing logs, unavailable commands, permission and timeout outcomes, interrupted and failed repairs, approved success, APT safeguards and export redaction. Container tests verify APT interfaces, Python compatibility and read-only operation. They cannot validate physical recovery.

## First physical validation

Use the RTX 5060 Ti server and keep motherboard display or other out-of-band console available. Follow the installation steps in the README.

1. Run the read-only baseline, then record the path printed next to **Report**.

   ```sh
   sudo ./gpu-doctor audit --expected-gpu "RTX 5060 Ti 16GB" --html
   sudo ./gpu-doctor plan --expected-gpu "RTX 5060 Ti 16GB" --rescan-already-tried
   ```

   `--html` adds a standalone report and `--rescan-already-tried` records the unsuccessful rescan on the current configuration. With no PCI `10de` function, expect `PCI_ENUMERATION_MISSING`. Check the tree and logs for a verified primary bridge. The `03:00.0` and `03:01.0` errors in the fixture are unattributed.

2. From the console, select the already-installed `7.0.0-30-generic` entry for a single test boot. Keep BIOS and package settings fixed. Run the same audit on that kernel. Compare the two full reports, replacing the example arguments with your report paths.

   ```sh
   sudo ./gpu-doctor compare gpu-doctor-reports/report-BEFORE gpu-doctor-reports/report-AFTER
   ```

   This reads both reports and prints the kernel, PCI device, link and driver/NVML changes. Exit zero means the reports were read and compared. If `10de` appears only on one kernel, reproduce with the original kernel and a controlled cold boot before attributing a regression.

3. If the device appears, run `sudo ./gpu-doctor validate --expected-gpu "RTX 5060 Ti 16GB"` for per-GPU management checks. When that check fails, run a fresh `plan`, then `sudo ./gpu-doctor repair --dry-run --expected-gpu "RTX 5060 Ti 16GB"`. A supported action can then be chosen with `sudo ./gpu-doctor repair --expected-gpu "RTX 5060 Ti 16GB"`. Inspect commands and side effects before approving. Compare `before.json` and `after.json` to verify actual improvement. A successful modprobe can still leave an NVML problem.
4. If both kernels show absence, verify the GPU is in the board's PCIE1 slot. Check firmware settings for the exact slot and independently map any reported port. If firmware exposes link generation for that slot, test one documented lower generation, such as Gen4, with console access and save a fresh audit. Compare with the unchanged BIOS baseline. Keep the current BIOS and settings record for the manufacturer. Compare Above 4G Decoding and Resizable BAR only when platform guidance or associated resource failures support it.
5. If software and documented firmware checks still leave both kernels with no NVIDIA PCI function, use the motherboard manual to power down and disconnect power before inspecting auxiliary power and seating. A known-good card in PCIE1 and the 5060 Ti in a known-good system or diagnostic slot distinguish GPU, slot and platform factors. Record one change at a time and audit after each boot. [ASRock B850M-C manual](https://download.asrock.com/Manual/B850M-C.pdf)
6. Export the private report to a new file. Substitute the directory printed by the audit.

   ```sh
   sudo ./gpu-doctor export gpu-doctor-reports/report-AFTER --output share.json
   sudo less share.json
   ```

   Export copies structural observations into a new JSON file and prints its path. `less` opens the file read-only. Press `q` to exit. Share the reviewed `share.json`, keeping private reports and raw logs local.
