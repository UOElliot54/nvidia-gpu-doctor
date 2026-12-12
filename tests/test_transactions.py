"""All commands, including dpkg and apt-get -s, use fixture responses."""

import json
import tempfile
import unittest
from pathlib import Path

from gpu_doctor import transactions
from gpu_doctor.diagnostics import collect
from tests.support import Machine

DRIVER = "nvidia-driver-580-open"
DKMS = "nvidia-dkms-580-open"
VERSION = "580.196.07-0ubuntu0.24.04.1"
OPTION = {"package": DRIVER, "version": VERSION}
TRACKER = "linux-modules-nvidia-580-open-generic-hwe-24.04"
ABI = "7.0.0-48.48~24.04.1"
BASE = "linux-image-generic\tinstalled\t7.0.0\n"


def simulation(install=None, remove=(), purge=()):
    install = install or {}
    return (f"0 upgraded, {len(install)} newly installed, {len(remove) + len(purge)} to remove and 0 not upgraded.\n"
            + "".join(f"Remv {name} [1.0]\n" for name in remove)
            + "".join(f"Purg {name}\n" for name in purge)
            + "".join(f"{op} {name} ({version} Ubuntu:24.04/noble-updates [amd64])\n"
                      for op in ("Inst", "Conf") for name, version in install.items()))


class Transactions(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.machine = Machine(Path(root), version="24.04")
        self.machine.gpu(driver="nouveau", visible=False)
        self.machine.reply("modinfo", code=1, stderr="Module nvidia not found")
        self.machine.reply("dpkg", BASE)
        self.machine.reply("driver_dpkg", BASE)
        self.machine.reply("driver_holds")
        self.machine.reply("driver_dpkg_audit")
        self.module = "linux-modules-nvidia-580-open-" + self.machine.release
        self.targets = {DRIVER: VERSION, self.module: ABI, TRACKER: ABI}
        self.machine.reply("apt_module_names", self.module + "\n" + TRACKER)
        self.machine.reply("driver_prebuilt",
                           f"Package: {self.module}\nVersion: {ABI}\nOrigin: Ubuntu\n\n"
                           f"Package: {TRACKER}\nVersion: {ABI}\nOrigin: Ubuntu\n"
                           f"Provides: {DKMS} (= {VERSION}), nvidia-prebuilt-kernel\n"
                           f"Depends: {self.module} (= {ABI}), nvidia-kernel-common-580 (>= 580.196.07)\n")
        self.machine.reply("repair_apt_simulation", simulation(self.targets))
        self.report = collect(self.machine)
        self.report["system"].update(secure_boot="enabled", architecture="x86_64")
        self.packages = self.report["packages"]
        self.packages.update(precompiled_candidates=[self.module], policy={
            DRIVER: {"candidate": VERSION}, self.module: {"candidate": ABI},
            self.packages["header_package"]: {"candidate": ABI},
        })
        self.packages["driver_candidates"][DKMS] = {
            "transitional": False, "origin": "Ubuntu", "candidate": VERSION,
        }

    def plan(self, option=OPTION):
        return transactions.prepare(self.machine, self.report, option)

    def add(self, name, version="1.0", status="installed"):
        self.packages["installed"][name] = {"status": status, "version": version}

    def test_prebuilt_abi_and_virtual_dkms_provider_are_both_pinned(self):
        plan = self.plan()
        self.assertEqual(plan["targets"], self.targets)
        self.assertIn("--no-remove", plan["argv"])
        for name, version in self.targets.items():
            self.assertIn(f"{name}={version}", plan["argv"])
        self.assertNotIn(f"{DKMS}={VERSION}", plan["argv"])
        self.assertEqual(self.machine.results["repair_apt_simulation"]["argv"], ["apt-get", "-s", *plan["argv"][1:]])
        transactions.recheck(self.machine, self.report, OPTION, json.loads(json.dumps(plan)))
        for result in self.machine.results.values():
            if result["argv"][0] == "apt-get":
                self.assertIn("-s", result["argv"])

    def test_outdated_kernel_or_different_provided_version_cannot_trigger_dkms_under_secure_boot(self):
        original = self.machine.replies["driver_prebuilt"][2]
        for old, new in ((f"Depends: {self.module}", "Depends: linux-modules-nvidia-580-open-6.8.0-110-generic"),
                         (VERSION, "580.159.03-0ubuntu1"), ("Origin: Ubuntu", "Origin: ThirdParty")):
            with self.subTest(mismatch=old):
                self.machine.reply("driver_prebuilt", original.replace(old, new))
                with self.assertRaisesRegex(ValueError, "boot the updated kernel"):
                    self.plan()
                self.assertNotIn("repair_apt_simulation", self.machine.results)

    def test_unknown_secure_boot_or_signature_enforcement_blocks_dkms(self):
        self.packages["precompiled_candidates"] = []
        for secure, enforce, lockdown in ((None, None, None), ("disabled", "Y", None),
                                          ("disabled", "N", "none [integrity] confidentiality")):
            with self.subTest(secure=secure, enforce=enforce):
                self.report["system"].update(secure_boot=secure, module_sig_enforce=enforce, lockdown=lockdown)
                with self.assertRaisesRegex(ValueError, "signing"):
                    self.plan()

    def test_dkms_requires_exact_header_and_ubuntu_version(self):
        self.report["system"]["secure_boot"] = "disabled"
        self.report["kernel"]["headers"] = False
        self.packages["precompiled_candidates"] = []
        headers = self.packages["header_package"]
        targets = {DRIVER: VERSION, DKMS: VERSION, headers: ABI}
        self.machine.reply("repair_apt_simulation", simulation(targets))
        self.assertEqual(self.plan()["targets"], targets)
        self.packages["policy"][headers]["candidate"] = None
        with self.assertRaisesRegex(ValueError, "headers"):
            self.plan()
        self.packages["driver_candidates"][DKMS]["transitional"] = True
        with self.assertRaisesRegex(ValueError, "nvidia-dkms"):
            self.plan()

    def test_switch_allows_removing_only_installed_driver_components(self):
        old = ("nvidia-driver-570-open", "nvidia-dkms-570-open", "libnvidia-gl-570:i386")
        for name in old:
            self.add(name)
        self.machine.reply("repair_apt_simulation", simulation(self.targets, remove=old))
        plan = self.plan()
        self.assertIn("nvidia-dkms-570-open-", plan["argv"])
        self.assertNotIn("--no-remove", plan["argv"])
        self.assertIn("Switching", plan["warnings"][-1])
        for unexpected in ("openssh-server", "cuda-toolkit-12-6", "linux-image-generic", "nvidia-utils-535"):
            with self.subTest(package=unexpected):
                self.machine.reply("repair_apt_simulation", simulation(self.targets, remove=[unexpected]))
                with self.assertRaisesRegex(ValueError, "Unsafe removal"):
                    self.plan()

    def test_uninstall_scopes_multiarch_and_residual_settings(self):
        self.add("nvidia-driver-580-open", VERSION)
        self.add("libnvidia-gl-580:amd64")
        self.add("libnvidia-gl-580:i386")
        self.add("nvidia-kernel-common-570", status="config-files")
        self.add("linux-signatures-nvidia-6.8.0-155-generic")
        self.add("nvidia-firmware-580-server-580.196.07")
        for keep in ("cuda-drivers", "libnvidia-container1", "nvidia-cuda-toolkit", "linux-firmware",
                     "linux-modules-7.0.0-48-generic", "nvidia-container-toolkit", "nvidia-driver-580-local"):
            self.add(keep)
        purge = ["nvidia-driver-580-open", "libnvidia-gl-580", "libnvidia-gl-580:i386", "nvidia-kernel-common-570",
                 "linux-signatures-nvidia-6.8.0-155-generic", "nvidia-firmware-580-server-580.196.07"]
        self.machine.reply("repair_apt_simulation", simulation(purge=purge))
        plan = self.plan(None)
        purge[1] += ":amd64"
        self.assertEqual(plan["argv"][plan["argv"].index("purge") + 1:], sorted(purge))
        self.assertNotIn("autoremove", plan["argv"])
        self.assertTrue(all(op == "Purg" for op, _, _ in plan["operations"]))

    def test_uninstall_refuses_extra_changes_and_incomplete_removal(self):
        self.add(DRIVER)
        for output in (simulation(), simulation(purge=[DRIVER, "ubuntu-desktop"]),
                       simulation({"nvidia-dkms-595": "595.1"}, purge=[DRIVER]), simulation(remove=[DRIVER])):
            with self.subTest(output=output):
                self.machine.reply("repair_apt_simulation", output)
                with self.assertRaises(ValueError):
                    self.plan(None)

    def test_uninstall_without_driver_is_a_noop(self):
        self.assertEqual(self.plan(None)["argv"], [])
        self.assertNotIn("repair_apt_simulation", self.machine.results)

    def test_unsupported_runfile_install_does_not_reach_apt(self):
        self.machine.put("/usr/bin/nvidia-uninstall", "")
        with self.assertRaisesRegex(ValueError, "run installer"):
            self.plan(None)
        self.assertNotIn("repair_apt_simulation", self.machine.results)

    def test_incomplete_or_broken_package_state(self):
        for key, value in (("held", None), ("dependencies_ok", False), ("inventory_complete", False),
                           ("apt_interrupted", True)):
            with self.subTest(key=key):
                previous = self.packages[key]
                self.packages[key] = value
                with self.assertRaises(ValueError):
                    self.plan()
                self.packages[key] = previous
        self.machine.reply("driver_dpkg_audit", "Partially configured package")
        with self.assertRaisesRegex(ValueError, "dpkg"):
            self.plan()

    def test_simulation_must_be_complete_use_ubuntu_and_deliver_exact_targets(self):
        output = simulation(self.targets)
        for unsafe in (output.replace("Ubuntu:", "PPA:"), output.replace("3 newly", "4 newly"),
                       output.replace("Conf ", "??? "), output.replace(VERSION, "580.1"), simulation(),
                       simulation({**self.targets, DKMS: VERSION}), simulation({**self.targets, "cuda-toolkit": "1"}),
                       simulation({**self.targets, "linux-image-7.0.0-51-generic": "1.0"})):
            with self.subTest(unsafe=unsafe):
                self.machine.reply("repair_apt_simulation", unsafe)
                with self.assertRaises(ValueError):
                    self.plan()

    def test_held_package_and_downgrades_stop_before_apply(self):
        self.packages["held"] = [DRIVER + ":amd64"]
        with self.assertRaisesRegex(ValueError, "held"):
            self.plan()
        self.packages["held"] = []
        self.add(DRIVER, "580.999")
        self.machine.reply("driver_compare_" + DRIVER, code=1)
        with self.assertRaisesRegex(ValueError, "downgrade"):
            self.plan()

    def test_recheck_detects_inventory_holds_and_solver_drift(self):
        plan = self.plan()
        for key, contents in (("driver_dpkg", BASE + "nvidia-prime\tinstalled\t0.1\n"),
                              ("driver_holds", "libnvidia-compute-580\n"),
                              ("repair_apt_simulation", simulation({**self.targets, "libunwind8": "2.12"}))):
            with self.subTest(key=key):
                prior = self.machine.replies[key]
                self.machine.reply(key, contents)
                with self.assertRaisesRegex(ValueError, "changed"):
                    transactions.recheck(self.machine, self.report, OPTION, plan)
                self.machine.replies[key] = prior
