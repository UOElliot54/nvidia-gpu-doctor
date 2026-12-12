# Automatic driver trials on a dedicated lab machine

For a first test, use the [guided install](../README.md) and reboot by hand. A regular `cycle` also waits for you to reboot and run `sudo ./gpu-doctor resume` after each change.

Use `--auto-reboot` only on a reserved test host with a working recovery console. Save all work, back up the host, turn off automatic login, drain jobs and keep other users off it. Keep a known-good kernel and recovery media available. A driver change can leave the display blank or prevent a normal boot. A reboot may require a disk unlock or key enrollment. The service cannot recover a machine that fails to boot.

## 1. Install a trusted copy once

From a reviewed Git checkout, verify `git log -1` shows the commit you intend to run as root. These Bash commands install just the committed launcher, package and service into a **new** directory. If the directory already exists, stop and check the existing installation. Keep that copy unchanged throughout the trial.

```bash
(
  set -eo pipefail
  unit=nvidia-gpu-doctor-resume.service
  sudo mkdir -m 0755 /opt/nvidia-gpu-doctor
  git -c tar.umask=0022 archive HEAD gpu-doctor gpu_doctor "deploy/$unit" |
    sudo tar --extract --no-same-owner --no-same-permissions --directory /opt/nvidia-gpu-doctor
  sudo install -m 0644 "/opt/nvidia-gpu-doctor/deploy/$unit" "/etc/systemd/system/$unit"
  sudo systemctl daemon-reload
  sudo systemctl enable "$unit"
)
```

The [unit](../deploy/nvidia-gpu-doctor-resume.service) runs the root-owned copy under `/opt`. It waits for a job marker in `/var/lib/nvidia-gpu-doctor/auto.json`. Enabling it alone does not start a trial.

## 2. Review the queue and start

```sh
cd /opt/nvidia-gpu-doctor
sudo ./gpu-doctor drivers
sudo ./gpu-doctor cycle --all --dry-run
sudo ./gpu-doctor cycle --all --auto-reboot
```

For a smaller run, replace `--all` in both commands with space-separated package names from `drivers`. Read the proposed changes and confirm the requested scope. **Reboot the first time yourself** when GPU Doctor requests it. Stay logged out during the run.

On each new boot the service checks the previous driver. If another approved change is needed, it checks for logins, applies at most one transaction, and requests a normal reboot with shutdown inhibitors respected. It leaves the last tested driver installed. The six-hour window starts when the job begins. A changed machine, unsafe transaction, expired window, hardware warning or blocked reboot can stop the run. The service has no automatic restart policy.

## 3. Inspect or stop

After the last boot, or when the cycle stops advancing, check the results and the unit log.

```sh
cd /opt/nvidia-gpu-doctor
sudo ./gpu-doctor status
sudo journalctl -u nvidia-gpu-doctor-resume.service --no-pager
```

- To skip the service for a recovery boot, append `gpu_doctor.disable` to the kernel command line for **that boot only** in the bootloader. A recovery console is useful if the display has failed.
- After any running APT transaction has finished, use `sudo ./gpu-doctor cancel` to disarm a pending job. Cancellation preserves installed packages and results. Never interrupt dpkg or power off during installation.
- To take over a waiting job after a manual reboot, run `sudo ./gpu-doctor resume` from the installed directory. Further reboots are manual. If the job has stopped, review the recorded reason before starting a fresh cycle.
- When finished, disable future boot runs with `sudo systemctl disable nvidia-gpu-doctor-resume.service`. This leaves the installed copy and local records in place.

Login checks cannot detect every background workload. Keep the lab isolated throughout the run. Do not deploy this service by default on customer systems or include a job marker in a provisioned image.
