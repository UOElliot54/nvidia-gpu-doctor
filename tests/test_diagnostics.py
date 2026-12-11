import shutil
import tempfile
import unittest
from pathlib import Path

from gpu_doctor.diagnostics import collect
from gpu_doctor.recovery.plan import proposed
from gpu_doctor.reporting import compare

from .support import GPU, PORT, Machine


class Diagnostics(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.machine = Machine(Path(temp))

    def report(self, expected=None, port=None):
        self.machine.results.clear()
        return collect(self.machine, expected, port)

    def codes(self):
        return {finding["code"] for finding in self.report()["findings"]}

    def test_healthy_blackwell_with_nvml_guid_and_pci_domain(self):
        self.machine.gpu()
        report = self.report("RTX 5060 Ti 16GB")
        self.assertEqual(report["findings"][0]["code"], "HEALTHY")
        self.assertTrue(report["nvidia"]["expected_presence"])
        self.assertEqual(report["pci"]["bridges"][PORT]["downstream_devices"], [GPU])
        self.assertEqual(report["nvidia"]["gpu_models"][GPU]["architecture"], "Blackwell")
        self.assertEqual(report["checks"][-1]["status"], "NOT TESTED")

    def test_original_case_stays_pci_missing_even_after_successful_dkms_and_enodev(self):
        fixture = self.machine.original_case()
        report = self.report(fixture["expected_gpu"])
        self.assertEqual(report["findings"][0]["code"], "PCI_ENUMERATION_MISSING")
        self.assertTrue(report["kernel"]["module_present"])
        self.assertIn(fixture["alternative_kernel"], report["system"]["installed_kernels"])
        self.assertNotIn("MODULE_SIGNATURE_REJECTED", self.codes())
        self.assertNotIn("DRIVER_NOT_INSTALLED", self.codes())
        linked = [event for event in report["events"] if "pci_link" in event["kinds"]]
        self.assertEqual(len(linked), 2)
        self.assertTrue(all(not event["associated_addresses"] for event in linked))
        self.assertNotIn("PCI_LINK_FAILURE_SUSPECTED", self.codes())
        self.assertIn("No such device", fixture["modprobe_stderr"])
        actions, notes = proposed(report, rescan_tried=True)
        self.assertEqual(actions, [])
        self.assertIn("rescan already failed", notes[0])

    def test_module_signing_warning_does_not_mean_rejection(self):
        self.machine.gpu(driver=None, visible=False)
        self.machine.reply("kernel_current", "nvidia: module verification failed: required key missing - tainting kernel")
        self.assertIn("MODULE_SIGNATURE_WARNING", self.codes())
        self.assertNotIn("MODULE_SIGNATURE_REJECTED", self.codes())

    def test_secure_boot_module_rejection(self):
        self.machine.gpu(driver=None, visible=False)
        self.machine.reply("secure_boot", "SecureBoot enabled")
        self.machine.reply("kernel_current", "nvidia: Loading of unsigned module is rejected")
        self.assertIn("MODULE_SIGNATURE_REJECTED", self.codes())
        self.assertNotIn("load-module", {action.id for action in proposed(self.report())[0]})

    def test_missing_headers_without_module_with_dkms_build_error(self):
        self.machine.gpu(driver=None, visible=False)
        self.machine.path(f"/lib/modules/{self.machine.release}/build/Makefile").unlink()
        self.machine.reply("dkms", "nvidia/580.196.07: added")
        self.machine.reply("modinfo", code=1, stderr="Module nvidia not found")
        self.machine.put("/var/lib/dkms/nvidia/580.196.07/build/make.log", "fatal error: missing.h: No such file")
        self.assertTrue({"KERNEL_HEADERS_MISSING", "DKMS_BUILD_FAILED", "MODULE_NOT_FOUND"} <= self.codes())

    def test_vermagic_mismatch(self):
        self.machine.gpu(driver=None, visible=False)
        self.machine.reply("modinfo", "vermagic: 7.0.0-30-generic SMP\n")
        self.assertIn("MODULE_KERNEL_MISMATCH", self.codes())

    def test_runtime_library_mismatch(self):
        self.machine.gpu(visible=False)
        self.machine.reply("nvidia_smi", code=18, stderr="Failed to initialize NVML: Driver/library version mismatch")
        self.assertIn("DRIVER_LIBRARY_MISMATCH", self.codes())

    def test_proprietary_blackwell(self):
        self.machine.gpu(driver=None, visible=False)
        self.machine.reply("modinfo", "license: NVIDIA\n")
        self.assertIn("BLACKWELL_REQUIRES_OPEN_MODULE", self.codes())
        with self.assertRaisesRegex(ValueError, "open NVIDIA"):
            proposed(self.report(), requested=["nvidia-driver-580"])

    def test_module_preview_blocks_effective_dependency_install_hook(self):
        self.machine.gpu(driver=None, visible=False)
        report = self.report()
        self.assertIn("load-module", {action.id for action in proposed(report)[0]})
        self.machine.reply("modprobe_preview", "install /usr/local/bin/example-hook\n")
        self.assertNotIn("load-module", {action.id for action in proposed(self.report())[0]})

    def test_nouveau_binding(self):
        self.machine.gpu(driver="nouveau", visible=False)
        self.assertIn("NOUVEAU_DRIVER_CONFLICT", self.codes())
        self.assertNotIn("load-module", {action.id for action in proposed(self.report())[0]})

    def test_resource_and_gsp_events_are_scoped(self):
        self.machine.gpu(visible=False)
        self.machine.reply("kernel_current", "pci 0000:01:00.0: BAR 0: no space for [mem]\n"
                           "NVRM: Xid (PCI:0000:01:00): 119, GSP RPC Timeout\n")
        self.assertTrue({"PCI_RESOURCE_ALLOCATION_FAILURE", "GSP_FIRMWARE_FAILURE"} <= self.codes())
        self.machine.reply("kernel_current", "pci 0000:0d:00.0: BAR 0: no space for [mem]\n"
                           "NVRM: Xid (PCI:0000:0d:00): 119, GSP RPC Timeout\n")
        self.assertFalse({"PCI_RESOURCE_ALLOCATION_FAILURE", "GSP_FIRMWARE_FAILURE"} & self.codes())

    def test_explicit_mapping_correlates_bridge_but_no_implicit_slot_assumption(self):
        self.machine.reply("kernel_current", f"pcieport {PORT}: retraining failed\n")
        self.assertNotIn("PCI_LINK_FAILURE_SUSPECTED", self.codes())
        report = self.report(port=PORT)
        self.assertIn("PCI_LINK_FAILURE_SUSPECTED", {entry["code"] for entry in report["findings"]})
        self.assertEqual(proposed(report)[0][0].commands[0][1], f"/sys/bus/pci/devices/{PORT}/rescan")

    def test_multiple_gpus_with_partial_nvml_visibility(self):
        self.machine.gpu()
        self.machine.gpu(visible=False, address="0000:02:00.0", device="0x2bb1")
        report = self.report()
        self.assertEqual(report["checks"][1]["missing_addresses"], ["0000:02:00.0"])
        self.assertEqual(report["checks"][1]["status"], "FAIL")
        self.assertIn("GPU_INITIALIZATION_FAILED", self.codes())
        self.assertIsNone(report["logs"]["previous"])

    def test_missing_expected_gpu_while_another_is_healthy(self):
        self.machine.gpu(device="0x2bb1", name="NVIDIA RTX PRO 6000 Blackwell")
        report = self.report("RTX 5060 Ti 16GB")
        self.assertFalse(report["nvidia"]["expected_presence"])
        self.assertEqual(report["findings"][0]["code"], "EXPECTED_GPU_NOT_OBSERVED")
        self.assertEqual(proposed(report)[0], [])

    def test_comparison_captures_disappearance_and_lost_bus_event(self):
        self.machine.gpu()
        before = self.report()
        self.machine.path(f"/sys/bus/pci/devices/{GPU}").unlink()
        self.machine.reply("nvidia_smi", code=1)
        self.machine.reply("kernel_current", "NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the bus")
        after = self.report()
        self.assertIn("GPU_DISAPPEARED", self.codes())
        self.assertEqual(compare(before, after)["nvidia_gpu_removed"], [GPU])

    def test_incomplete_pci_and_missing_commands(self):
        shutil.rmtree(self.machine.path("/sys/bus/pci/devices"))
        self.machine.reply("kernel_current", code=1, status="permission", stderr="Permission denied")
        report = self.report()
        self.assertEqual(report["findings"][0]["code"], "INCONCLUSIVE")
        self.assertEqual(report["commands"]["kernel_current"]["status"], "permission")
        self.assertIsNone(report["logs"]["current"])
        self.assertEqual(proposed(report)[0], [])

    def test_lspci_fallback_on_ubuntu_24(self):
        shutil.rmtree(self.machine.path("/sys/bus/pci/devices"))
        self.machine.put("/etc/os-release", "ID=ubuntu\nVERSION_ID=24.04\n")
        self.machine.reply("lspci", "0000:01:00.0 VGA compatible controller [0300]: NVIDIA Corporation "
                           "GeForce RTX 5060 Ti [10de:2d04] (rev a1)\n\tKernel driver in use: nouveau\n")
        report = self.report()
        self.assertEqual(report["pci"]["source"], "lspci")
        self.assertEqual(report["system"]["distro"]["VERSION_ID"], "24.04")
        self.assertIn("NOUVEAU_DRIVER_CONFLICT", self.codes())
