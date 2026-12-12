# PXE and first-boot provisioning

Use PXE or Ubuntu Autoinstall to install the OS and stage a reviewed, pinned revision of GPU Doctor and its prerequisites. Run GPU Doctor **after booting the installed OS on the target**. The installer environment, a chroot and a VM can expose a different kernel or PCI tree. No network boot server is included.

## Integration sequence

1. In the image, include Python 3, `ubuntu-drivers-common`, `pciutils`, `mokutil`, `kmod` and the normal Ubuntu APT and systemd tools. Use a trusted Ubuntu mirror with restricted packages and matching kernel modules. Keep the checkout root-owned under `/opt/nvidia-gpu-doctor`. Do not clone a live job directory, boot marker or machine ID into the image.
2. After first boot, finish OS updates and required reboots. Ensure the machine is idle and has persistent storage. Record the release, driver package and local APT snapshot as part of your deployment policy.
3. Run discovery and preview. Pass the expected model to guard against configuring a different NVIDIA GPU. Validate `options`, the candidate `version`, any `blocked` reason and the simulated operations against your fleet policy.

```sh
cd /opt/nvidia-gpu-doctor
sudo ./gpu-doctor drivers --expected-gpu "RTX PRO 5000" --json
sudo ./gpu-doctor install recommended --expected-gpu "RTX PRO 5000" --dry-run --json
```

4. For a fully approved deployment, the following invocation applies changes without a prompt. Replace `recommended` with an approved exact **package name** to select a specific branch. Use a frozen mirror if a specific revision is required. The recommendation is resolved again at launch.

```sh
sudo ./gpu-doctor install recommended --expected-gpu "RTX PRO 5000" --yes --ack-disruption --json
```

5. On exit **10**, schedule one normal reboot through your orchestrator. On the next boot, run `sudo ./gpu-doctor resume --json`. Collect `sudo ./gpu-doctor status --json` and evaluate all trial results before handing off to application tests. The external controller owns reboot timing. Keep the optional lab service disabled on production images.

## Controller contract

Use the process exit status and parse stdout as JSON. Progress goes to stderr. Invalid command syntax prints argparse usage to stderr. Store records securely. A controller should inspect a pending job before starting a new one, and never retry a failed apply blindly.

| Exit | Meaning |
| --- | --- |
| `0` | Discovery found choices, a preview found a usable plan, verification passed, or a status/cancel request succeeded. Read the returned object for details. |
| `1` | No eligible discovery result, or a completed job has a failed or blocked trial. |
| `2` | Usage issue, missing authorization, unsafe plan, unavailable evidence or stopped job. Quarantine for review. |
| `10` | A job is waiting for a **different** boot. Check `phase` and reboot once when safe. |
| `130` | Interrupted. Check the current job and dpkg before proceeding. |

Job schema 1 includes `run`, `mode`, `phase`, `host`, `directory` and `trials`. Each trial has `option` (null on removal), `status`, optional `plan`, and verification fields such as `reasons` and `gpus`. Use `status` to observe a job without advancing it. A successful status lookup alone says nothing about the driver's health.

Driver testing can use `cycle PACKAGE_A PACKAGE_B` or `cycle --all` on a dedicated lab host. A controller can invoke `resume` on each new boot, or use the [lab service](LAB.md). Choose a single owner for continuation and reboot policy.
