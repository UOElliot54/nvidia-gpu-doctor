import json
import tempfile
import unittest
from pathlib import Path

from gpu_doctor.diagnostics import collect
from gpu_doctor.verification import check, hazards

from .support import GPU, PORT, Machine

SECOND = "0000:02:00.0"
OPTION = {"package": "nvidia-driver-580-open", "version": "580.196.07-0ubuntu0.24.04.1"}
ORIGINAL = {GPU: "0x2d04"}


class Verification(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.machine = Machine(Path(temp.name), version="24.04")
        self.machine.put("/proc/driver/nvidia/version", "NVRM version: NVIDIA UNIX Open Kernel Module 580.196.07")
        self.install(OPTION)

    def install(self, option):
        self.machine.reply("dpkg", f"{option['package']}\tinstalled\t{option['version']}\n")

    def verify(self, option=OPTION, devices=ORIGINAL):
        return check(collect(self.machine), option, devices)

    def test_exact_driver_with_integrated_gpu_and_no_raw_identifiers(self):
        self.machine.gpu()
        self.machine.device(SECOND, "0x1002", "0x1234", "0x030000", "amdgpu")
        result = self.verify()
        self.assertEqual(result["status"], "pass")
        self.assertFalse(result["reasons"])
        self.assertEqual(result["gpus"], [{"address": GPU, "device": "0x2d04", "driver": "nvidia",
                                           "nvml": True, "driver_version": "580.196.07", "status": "pass"}])
        self.assertNotIn("GPU-12345678", json.dumps(result))

    def test_pro_5000_server_open_and_debian_epoch(self):
        self.machine.gpu(device="0x2bb3", name="NVIDIA RTX PRO 5000 Blackwell")
        option = {"package": "nvidia-driver-580-server-open", "version": "1:" + OPTION["version"]}
        self.install(option)
        self.assertEqual(self.verify(option, {GPU: "0x2bb3"})["status"], "pass")
        self.assertEqual(self.verify(OPTION, {GPU: "0x2bb3"})["status"], "fail")

    def test_proprietary_driver_on_older_gpu(self):
        self.machine.gpu(device="0x2204", name="NVIDIA GeForce RTX 3090")
        option = dict(OPTION, package="nvidia-driver-580")
        self.install(option)
        self.machine.put("/proc/driver/nvidia/version", "NVIDIA UNIX x86_64 Kernel Module 580.196.07")
        self.machine.reply("modinfo", "license: NVIDIA\nversion: 580.196.07\n")
        self.assertEqual(self.verify(option, {GPU: "0x2204"})["status"], "pass")
        self.machine.gpu(address=SECOND)
        result = self.verify(option, {GPU: "0x2204", SECOND: "0x2d04"})
        self.assertEqual(result["status"], "fail")
        self.assertIn("requires the open", " ".join(result["reasons"]))

    def test_wrong_branch_or_patch_never_passes(self):
        self.machine.gpu()
        with self.assertRaisesRegex(ValueError, "branch"):
            self.verify(dict(OPTION, package="nvidia-driver-535-open"))
        self.assertEqual(self.verify(dict(OPTION, version="580.196.07-0ubuntu2"))["status"], "fail")
        self.machine.put("/sys/module/nvidia/version", "580.95.05")
        self.assertEqual(self.verify()["status"], "fail")
        self.machine.put("/sys/module/nvidia/version", "580.196.07")
        self.machine.reply("modinfo", "license: Dual MIT/GPL\nversion: 580.95.05\n")
        self.assertEqual(self.verify()["status"], "fail")

    def test_on_disk_flavor_does_not_prove_loaded_flavor(self):
        self.machine.gpu()
        self.machine.put("/proc/driver/nvidia/version", "")
        self.assertEqual(self.verify()["status"], "inconclusive")
        self.machine.put("/proc/driver/nvidia/version", "NVIDIA UNIX x86_64 Kernel Module 580.196.07")
        self.assertEqual(self.verify()["status"], "fail")

    def test_missing_or_unconfigured_package(self):
        self.machine.gpu()
        self.machine.reply("dpkg", code=1, status="permission")
        self.assertEqual(self.verify()["status"], "inconclusive")
        self.machine.reply("dpkg", f"{OPTION['package']}\tunpacked\t{OPTION['version']}\n")
        self.assertEqual(self.verify()["status"], "fail")
        self.install(OPTION)
        self.machine.reply("apt_check", code=1, stderr="dpkg was interrupted")
        self.assertEqual(self.verify()["status"], "fail")

    def test_incomplete_and_changed_gpu_set(self):
        self.machine.gpu()
        self.assertEqual(self.verify(devices={})["status"], "inconclusive")
        self.assertEqual(self.verify(devices={GPU: "0x2bb1"})["status"], "fail")
        self.assertEqual(self.verify(devices={**ORIGINAL, SECOND: "0x2bb1"})["status"], "fail")
        report = collect(self.machine)
        report["pci"]["complete"] = False
        self.assertEqual(check(report, OPTION, ORIGINAL)["status"], "inconclusive")
        self.machine.gpu(address=SECOND)
        self.assertEqual(self.verify()["status"], "fail")

    def test_every_gpu_must_be_bound_visible_and_report_matching_driver(self):
        self.machine.gpu()
        self.machine.gpu(address=SECOND, visible=False)
        devices = {**ORIGINAL, SECOND: "0x2d04"}
        result = self.verify(devices=devices)
        self.assertEqual(result["status"], "fail")
        self.assertEqual([row["status"] for row in result["gpus"]], ["pass", "fail"])
        row = self.machine.replies["nvidia_smi"][2]
        self.machine.reply("nvidia_smi", row + "\n" + row.replace("01:00", "02:00").replace("580.196.07", "580.95.05"))
        self.assertEqual(self.verify(devices=devices)["status"], "fail")
        self.machine.reply("nvidia_smi", row + "\n" + row.replace("01:00", "02:00"))
        self.assertEqual(self.verify(devices=devices)["status"], "pass")
        report = collect(self.machine)
        report["pci"]["gpus"][SECOND]["driver"] = "nouveau"
        self.assertEqual(check(report, OPTION, devices)["status"], "fail")

    def test_unavailable_incomplete_and_failed_nvml(self):
        self.machine.gpu()
        report = collect(self.machine)
        report["commands"]["nvidia_smi"]["truncated"] = True
        self.assertEqual(check(report, OPTION, ORIGINAL)["status"], "inconclusive")
        row = self.machine.replies["nvidia_smi"][2]
        self.machine.reply("nvidia_smi", row + "\n" + row)
        self.assertEqual(self.verify()["status"], "inconclusive")
        self.machine.reply("nvidia_smi", code=1, status="timeout")
        self.assertEqual(self.verify()["status"], "inconclusive")
        self.machine.put("/proc/modules", "")
        self.assertEqual(self.verify()["status"], "inconclusive")
        self.machine.reply("nvidia_smi", code=1, stderr="Driver/library version mismatch")
        self.assertEqual(self.verify()["status"], "fail")

    def test_no_current_kernel_log(self):
        self.machine.gpu()
        self.machine.reply("kernel_current", code=1, status="permission")
        self.assertEqual(self.verify()["status"], "inconclusive")

    def test_current_gpu_and_bridge_faults_halt_even_with_healthy_nvml(self):
        self.machine.gpu()
        for message in ("NVRM: Xid (PCI:0000:01:00): 119, secret details",
                        f"pci {GPU}: BAR 3: no space for [mem]", f"pcieport {PORT}: retraining failed",
                        f"pcieport {PORT}: PCIe Bus Error: severity=Uncorrected (Non-Fatal)",
                        f"pcieport {PORT}: DPC: containment event", f"NVRM: {GPU} GSP watchdog failure"):
            with self.subTest(message=message):
                self.machine.reply("kernel_current", message)
                result = self.verify()
                self.assertEqual(result["status"], "fail")
                self.assertTrue(hazards(collect(self.machine)))
                self.assertNotIn("secret details", json.dumps(result))

    def test_gpu_disappeared(self):
        self.machine.reply("kernel_current", "NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the bus.")
        self.assertTrue(hazards(collect(self.machine)))
        self.assertEqual(self.verify()["status"], "fail")

    def test_gsp_timeout_differs_from_missing_firmware(self):
        self.machine.gpu()
        self.machine.reply("kernel_current", f"nouveau {GPU}: gsp: firmware failed to load")
        self.assertFalse(hazards(collect(self.machine)))
        self.machine.reply("kernel_current", "NVRM: GSP watchdog timeout")
        self.assertTrue(hazards(collect(self.machine)))

    def test_ignore_unrelated_events_corrected_errors_and_old_logs(self):
        self.machine.gpu()
        self.machine.reply("kernel_previous", "NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the bus.")
        self.machine.reply("kernel_current", "NVRM: Xid (PCI:0000:0d:00): 119, GSP timeout\n"
                           "pci 0000:0d:00.0: BAR 0: no space for [mem]\n"
                           f"pcieport {PORT}: AER: enabled with IRQ 33\n"
                           f"pcieport {PORT}: PCIe Bus Error: severity=Corrected\n")
        self.machine.put(f"/sys/bus/pci/devices/{GPU}/aer_dev_fatal", "BadTLP 0\nTOTAL_ERR_FATAL 0")
        self.assertEqual(hazards(collect(self.machine)), [])
        self.assertEqual(self.verify()["status"], "pass")
        self.machine.put(f"/sys/bus/pci/devices/{GPU}/aer_dev_fatal", "BadTLP 1\nTOTAL_ERR_FATAL 1")
        self.assertTrue(hazards(collect(self.machine)))
