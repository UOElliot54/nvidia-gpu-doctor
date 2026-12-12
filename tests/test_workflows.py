"""Drive the public CLI through fake installs and reboots. Never run host commands."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpu_doctor.cli import main
from gpu_doctor.journal import Journal
from gpu_doctor.probe import Probe

from .support import GPU, Machine

FIRST = "nvidia-driver-580-open"
SECOND = "nvidia-driver-595-open"
VERSIONS = {FIRST: "580.196.07-0ubuntu1", SECOND: "595.112.07-0ubuntu1"}
APPROVE = ["--yes", "--ack-disruption"]


class Host(Machine):
    def __init__(self, root):
        super().__init__(root, "24.04")
        self.put("/etc/machine-id", "a" * 32)
        self.put("/proc/cmdline", "quiet splash")
        self.gpu("nouveau", visible=False)
        self.put(f"/sys/bus/pci/devices/{GPU}/modalias", "pci:v000010DEd00002D04sv000010DEsd00001234bc03sc00i00")
        self.reply("ubuntu_drivers", f"== /sys/devices/{GPU} ==\ndriver : {FIRST} - distro non-free recommended")
        self.reply("apt_module_names")
        self.reply("driver_dpkg_audit")
        self.reply("driver_holds")
        self.reply("driver_audit")
        self.reply("driver_apply")
        self.reply("chroot", code=1)
        self.missing_module = False
        self.applied = []
        self.versions = VERSIONS.copy()
        self.boot(1)

    def boot(self, number, name=None, working=True):
        self.put("/proc/sys/kernel/random/boot_id", f"00000000-0000-0000-0000-{number:012d}")
        self.installed = {}
        self.reply("nvidia_smi", code=1, stderr="No devices were found")
        self.reply("modinfo", code=1, stderr="Module nvidia not found.")
        self.put("/proc/modules", "")
        self.put("/sys/module/nvidia/version", "")
        self.put("/proc/driver/nvidia/version", "")
        binding = self.path(f"/sys/bus/pci/devices/{GPU}/driver")
        binding.unlink(missing_ok=True)
        if name:
            version = self.versions[name]
            upstream = version.split("-")[0]
            self.installed = {name: version, name.replace("driver", "dkms"): version}
            self.reply("modinfo", f"license: Dual MIT/GPL\nversion: {upstream}\n")
            if working:
                binding.symlink_to(self.path("/sys/bus/pci/drivers/nvidia"))
                self.put("/proc/modules", "nvidia 18000 0 - Live 0x0\n")
                self.put("/sys/module/nvidia/version", upstream)
                self.put("/proc/driver/nvidia/version", f"NVRM version: NVIDIA UNIX Open Kernel Module {upstream}")
                self.reply("nvidia_smi", f"0, {GPU}, GeForce RTX 5060 Ti, {upstream}, 16384, GPU-secret")
        else:
            binding.symlink_to(self.path("/sys/bus/pci/drivers/nouveau"))
        packages = "base-files\tinstalled\t13\n" + "".join(
            f"{pkg}\tinstalled\t{version}\n" for pkg, version in self.installed.items())
        self.reply("dpkg", packages)
        self.reply("driver_dpkg", packages)
        candidates = {**self.versions, **{key.replace("driver", "dkms"): v for key, v in self.versions.items()}}
        self.reply("apt_names", "\n".join(candidates))
        self.reply("apt_policy_0", "".join(f"{pkg}:\n  Candidate: {v}\n" for pkg, v in candidates.items()))
        self.reply("apt_show_0", "\n".join(
            f"Package: {pkg}\nVersion: {v}\nOrigin: Ubuntu\nModaliases: nvidia(pci:v000010DEd00002D04sv*sd*bc03sc*i*)\n"
            for pkg, v in candidates.items()))

    def run(self, key, argv, description, timeout=12, live=False, stdin=None):
        if key == "driver_apply":
            self.applied.append(argv)
            names = dict(x.split("=", 1) for x in argv if x.startswith("nvidia-") and "=" in x)
            self.reply("driver_installed", "base-files\tinstalled\t13\n" + "".join(
                f"{pkg}\tinstalled\t{v}\n" for pkg, v in names.items()))
            if names and not self.missing_module:
                version = next(iter(names.values())).split("-")[0]
                self.reply("driver_module",
                           f"license: Dual MIT/GPL\nversion: {version}\nvermagic: {self.release} SMP\n")
        if key == "repair_apt_simulation":
            purge = "purge" in argv
            install = {} if purge else dict(x.split("=", 1) for x in argv if x.startswith("nvidia-") and "=" in x)
            remove = self.installed.keys() - install.keys()
            add = install.keys() - self.installed.keys()
            lines = [f"0 upgraded, {len(add)} newly installed, {len(remove)} to remove and 0 not upgraded."]
            lines += [f"{'Purg' if purge else 'Remv'} {pkg} [{self.installed[pkg]}]" for pkg in sorted(remove)]
            lines += [f"{op} {pkg} ({install[pkg]} Ubuntu:24.04/noble [amd64])"
                      for op in ("Inst", "Conf") for pkg in sorted(add)]
            self.reply(key, "\n".join(lines))
        return super().run(key, argv, description, timeout, live, stdin)


class DriverWorkflows(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host = Host(root / "computer")
        self.state = root / "jobs"
        self.enterContext(patch("gpu_doctor.journal.ROOT", self.state))
        self.enterContext(patch("gpu_doctor.cli.Probe", return_value=self.host))
        self.enterContext(patch("gpu_doctor.driver_cli.recovery_lock", contextlib.nullcontext))
        self.uid = self.enterContext(patch("gpu_doctor.driver_cli.os"))
        self.uid.geteuid.return_value = 0

    def invoke(self, args, expected=0, typed=None):
        out, err = io.StringIO(), io.StringIO()
        self.host.results.clear()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), (
            patch("sys.stdin.isatty", return_value=typed is not None)
        ), patch("builtins.input", side_effect=typed or []):
            code = main(args if typed is not None else [*args, "--json"])
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        return err.getvalue() if typed is not None else json.loads(out.getvalue())

    def test_nonroot_list_and_simulate_write_nothing(self):
        self.uid.geteuid.return_value = 1000
        self.assertTrue(self.invoke(["drivers"])["options"][0]["recommended"])
        trials = self.invoke(["cycle", "--all", "--dry-run"])["trials"]
        self.assertEqual(len(trials), 2)
        self.assertTrue(all(t["plan"]["operations"] for t in trials))
        self.invoke(["install", FIRST, *APPROVE], 2)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.host.applied, [])

    def test_guided_preview_handles_vf_retries_and_explains_unresolved_faults(self):
        self.host.boot(1, FIRST)
        log = (Path(__file__).parent / "fixtures/rtx5060ti-vf-retry.txt").read_text()
        self.host.reply("kernel_current", log)
        discovered = self.invoke(["drivers"])
        self.assertEqual(discovered["hardware_warnings"], [])
        self.assertEqual([entry["bar"] for entry in discovered["recovered_vf_bars"]], [2, 4])
        args = ["install", "--expected-gpu", "RTX 5060 Ti", "--dry-run"]
        preview = self.invoke(args, typed=["2"])
        self.assertIn("VF BAR 4 was assigned after a retry", preview)
        self.assertIn("nvidia-smi 580.196.07", preview)
        self.assertIn("Simulation only", preview)
        self.assertIn("repair_apt_simulation", self.host.results)
        self.host.reply("kernel_current", "\n".join(line for line in log.splitlines()
                        if not ("VF BAR 4" in line and line.endswith(": assigned"))))
        blocked = self.invoke(args, 2, typed=[])
        self.assertIn("VF BAR 4 allocation failure", blocked)
        self.assertIn("failed to assign", blocked)
        self.assertNotIn("Enter one driver", blocked)
        self.assertNotIn("repair_apt_simulation", self.host.results)
        self.assertFalse(self.host.applied)
        self.assertFalse(self.state.exists())

    def test_guided_choice_and_scope(self):
        self.invoke(["install"], 2, [""])
        self.invoke(["install"], 2, ["3"])
        self.invoke(["install"], 2, ["1", "no"])
        self.invoke(["install", FIRST, "--yes"], 2)
        self.invoke(["install", "--expected-gpu", "RTX PRO 5000", FIRST, *APPROVE], 2)
        self.assertEqual(self.host.applied, [])
        self.assertFalse(self.state.exists())
        text = self.invoke(["install"], 10, ["1", "INSTALL"])
        self.assertIn("Ubuntu recommends", text)
        self.assertIn("resume", text)
        self.assertIn(FIRST + "=" + VERSIONS[FIRST], self.host.applied[0])
        self.assertNotIn("GPU-secret", json.dumps(self.invoke(["status"])))

    def test_cycle_waits_for_each_boot_and_reports_mixed_results(self):
        started = self.invoke(["cycle", SECOND, FIRST, *APPROVE], 10)
        self.assertEqual(started["phase"], "awaiting-reboot")
        self.assertEqual(self.invoke(["resume"], 10), started)
        self.invoke(["install", "recommended", *APPROVE], 2)
        self.assertEqual(len(self.host.applied), 1)
        self.host.boot(2, SECOND, working=False)
        job = self.invoke(["resume"], 10)
        self.assertEqual(job["trials"][0]["status"], "fail")
        self.assertTrue(job["trials"][0]["reasons"])
        self.assertEqual(len(self.host.applied), 2)
        self.host.boot(3, FIRST)
        job = self.invoke(["resume"], 1)
        self.assertEqual([t["status"] for t in job["trials"]], ["fail", "pass"])
        self.assertEqual(job["phase"], "finished")
        self.assertEqual(job["trials"][1]["gpus"][0]["address"], GPU)
        directory = Path(job["directory"])
        self.assertEqual(json.loads((directory / "results.json").read_text()), job)
        self.assertTrue((directory / "00-before.json").exists())
        self.assertTrue((directory / "01-after.json").exists())
        self.assertEqual(directory.stat().st_mode & 0o077, 0)
        self.invoke(["resume"], 2)
        self.assertEqual(len(self.host.applied), 2)

    def test_already_installed_noop_is_verified_and_guided_queue_orders_choices(self):
        self.host.boot(2, FIRST)
        self.assertEqual(self.invoke(["install", FIRST, *APPROVE])["trials"][0]["status"], "pass")
        self.assertFalse(self.host.applied)
        self.invoke(["cycle"], 10, ["1,2", "CYCLE"])
        self.assertEqual(len(self.host.applied), 1)
        self.assertIn(SECOND + "=" + VERSIONS[SECOND], self.host.applied[0])

    def test_uninstall_rechecks_and_reports_remaining_module(self):
        self.host.boot(2, FIRST)
        self.invoke(["uninstall", *APPROVE], 10)
        self.assertIn("purge", self.host.applied[0])
        self.host.boot(3)
        self.host.put("/proc/modules", "nvidia 18000 0 - Live 0x0\n")
        result = self.invoke(["resume"], 1)
        self.assertIn("still detected", str(result["trials"][0]["reasons"]))
        self.host.boot(4)
        self.assertEqual(self.invoke(["uninstall", *APPROVE])["trials"][0]["status"], "pass")

    def test_hazards_and_changed_kernel_stop_automation(self):
        self.invoke(["cycle", "--all", *APPROVE], 10)
        self.host.boot(2, FIRST)
        self.host.reply("kernel_current", "NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the bus")
        self.assertIn("bus", self.invoke(["resume"], 2)["reason"])
        self.invoke(["install", FIRST, *APPROVE], 2)
        self.host.reply("kernel_current", "Linux version\n")
        self.invoke(["cycle", SECOND, FIRST, *APPROVE], 10)
        self.host.boot(3, SECOND)
        self.host.put("/proc/sys/kernel/osrelease", "6.8.0-999-generic")
        self.assertIn("kernel", self.invoke(["resume"], 2)["reason"])
        self.assertEqual(len(self.host.applied), 2)

    def test_changed_package_version_or_missing_evidence_stops_next_transaction(self):
        self.invoke(["cycle", "--all", *APPROVE], 10)
        self.host.versions[SECOND] = "595.113.07-0ubuntu1"
        self.host.boot(2, FIRST)
        self.assertIn("version changed", self.invoke(["resume"], 2)["reason"])
        self.invoke(["cycle", SECOND, FIRST, *APPROVE], 10)
        self.host.boot(3, SECOND)
        self.host.reply("nvidia_smi", status="timeout")
        self.assertEqual(self.invoke(["resume"], 2)["trials"][0]["status"], "inconclusive")
        self.assertEqual(len(self.host.applied), 2)

    def test_display_of_other_graphics_and_nouveau(self):
        self.host.device("0000:02:00.0", "0x1002", "0x1234", "0x030000", "amdgpu")
        listing = self.invoke(["drivers"], typed=[])
        self.assertIn("AMD", listing)
        self.assertIn("amdgpu", listing)
        self.assertIn("Nouveau", listing)

    def test_detected_compute_work_or_throttling_blocks_driver_changes(self):
        self.host.boot(2, FIRST)
        for field in ("HW Power Brake Slowdown : Active", "SW Thermal Slowdown : Active", "Type : C+G"):
            self.host.reply("nvidia_details", field)
            self.invoke(["install", SECOND, *APPROVE], 2)
        self.assertFalse(self.host.applied)
        self.host.reply("nvidia_details", "HW Thermal Slowdown : Not Active\nType : G")
        self.invoke(["install", SECOND, *APPROVE], 10)

    def test_chroot_cannot_change_the_target(self):
        self.host.reply("chroot", code=0)
        self.assertIn("chroot", self.invoke(["install", FIRST, *APPROVE], 2)["error"])
        self.assertFalse(self.host.applied)

    def test_missing_module_disarms_before_first_reboot(self):
        self.host.missing_module = True
        with patch("gpu_doctor.workflows.lab.ready"), patch("gpu_doctor.workflows.lab.reboot") as reboot:
            result = self.invoke(["cycle", "--all", "--auto-reboot", *APPROVE], 2)
            self.assertIn("on disk", result["reason"])
            self.assertFalse(Journal().marker.exists())
            reboot.assert_not_called()

    def test_dpkg_failure_no_reboot_or_replay(self):
        self.host.reply("driver_apply", code=100)
        self.assertEqual(self.invoke(["cycle", "--all", *APPROVE], 2)["phase"], "stopped")
        self.invoke(["resume"], 2)
        self.assertEqual(len(self.host.applied), 1)
        self.assertFalse(Journal().marker.exists())

    def test_manual_resume_disarms_job_and_cancel_prevents_replay(self):
        with patch("gpu_doctor.workflows.lab.ready"), patch("gpu_doctor.workflows.lab.reboot") as reboot:
            self.invoke(["cycle", "--all", "--auto-reboot", *APPROVE], 10)
            self.assertTrue(Journal().marker.exists())
            self.host.boot(2, FIRST)
            self.assertFalse(self.invoke(["resume"], 10)["automatic"])
            self.assertFalse(Journal().marker.exists())
            self.assertEqual(self.invoke(["cancel"])["phase"], "cancelled")
            self.host.boot(3, SECOND)
            self.invoke(["resume"], 2)
            reboot.assert_not_called()

    def test_lab_service_advances_once_and_disarms_at_end(self):
        with patch("gpu_doctor.workflows.lab.ready"), patch("gpu_doctor.workflows.lab.reboot") as reboot:
            self.invoke(["cycle", "--all", "--auto-reboot", *APPROVE], 10)
            self.invoke(["resume", "--service"], 10)
            reboot.assert_not_called()
            self.host.boot(2, FIRST)
            self.invoke(["resume", "--service"], 10)
            reboot.assert_called_once()
            self.host.boot(3, SECOND)
            self.assertEqual(self.invoke(["resume", "--service"])["phase"], "finished")
            self.assertFalse(Journal().marker.exists())
            reboot.assert_called_once()

    def test_automatic_expiry_does_not_apply_next_choice(self):
        with patch("gpu_doctor.workflows.lab.ready"), patch("gpu_doctor.workflows.lab.reboot") as reboot:
            self.invoke(["cycle", "--all", "--auto-reboot", *APPROVE], 10)
            self.host.boot(2, FIRST)
            with patch("gpu_doctor.workflows.time.time", return_value=10**10):
                self.assertIn("expired", self.invoke(["resume", "--service"], 2)["reason"])
            self.assertFalse(Journal().marker.exists())
            self.assertEqual(len(self.host.applied), 1)
            reboot.assert_not_called()

    def test_apt_mode_allows_completion_without_a_timeout(self):
        result = Probe().run("simulated", ["printf", "test"], "Run an innocuous command", timeout=None)
        self.assertEqual(result.stdout, "test")
