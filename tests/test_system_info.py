import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from gpu_doctor.cli import main
from gpu_doctor.diagnostics import collect
from gpu_doctor.recovery.execute import fingerprint
from gpu_doctor.recovery.plan import proposed
from gpu_doctor.reporting import compare, render

from .support import Machine


class SystemInfo(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.machine = Machine(Path(directory))
        self.machine.original_case()
        self.machine.put("/sys/class/dmi/id/board_version", "1.0")
        self.machine.put("/sys/class/dmi/id/sys_vendor", "Example OEM")
        self.machine.put("/sys/class/dmi/id/bios_vendor", "American Megatrends International, LLC.")
        self.machine.put("/sys/class/dmi/id/bios_date", "08/01/2026")
        self.machine.put("/sys/firmware/efi/fw_platform_size", "64")

    def run_system(self, *args):
        stdout = io.StringIO()
        with patch("gpu_doctor.cli.Probe", return_value=self.machine), redirect_stdout(stdout):
            self.assertEqual(main(["system", *args]), 0)
        return stdout.getvalue()

    def test_text_reports_model_and_bios_lookup_with_system_probes_only(self):
        stdout = self.run_system()
        self.assertIn("ASRock B850M-C", stdout)
        self.assertIn("AMD Ryzen 5 7500X3D", stdout)
        self.assertIn("7.0.0-30-generic", stdout)
        self.assertIn('"ASRock" "B850M-C" BIOS "4.10" PCIe link speed Gen4', stdout)
        self.assertEqual(set(self.machine.results), {"secure_boot", "virtualization"})

    def test_json_omits_unique_identifiers_and_raw_host_data(self):
        self.machine.put("/sys/class/dmi/id/product_serial", "private-serial")
        self.machine.put("/proc/cmdline", "BOOT_IMAGE=/private/path")
        with patch("gpu_doctor.diagnostics.system.socket.gethostname", return_value="private-host"):
            raw = self.run_system("--json")
        data = json.loads(raw)
        self.assertEqual(data["board_revision"], "1.0")
        self.assertEqual(data["system_model"], "Example OEM example")
        self.assertEqual(data["boot_mode"], "UEFI")
        self.assertEqual(data["bios_date"], "08/01/2026")
        self.assertNotIn("private-", raw)
        self.assertNotIn("/private/path", raw)

    def test_unavailable_board_uses_oem_model_then_omits_unusable_queries(self):
        self.machine.put("/sys/class/dmi/id/board_name", "To Be Filled By O.E.M.")
        fallback = json.loads(self.run_system("--json"))
        self.assertIsNone(fallback["motherboard"])
        self.assertTrue(fallback["bios_searches"][0].startswith('"Example OEM" "example"'))
        self.machine.put("/sys/class/dmi/id/product_name", "Default string")
        self.assertIn("BIOS menu searches unavailable", self.run_system())

    def test_report_renders_reference_and_compares_older_dmi_fields(self):
        report = collect(self.machine)
        self.assertIn("System and firmware", render(report))
        self.assertIn('"ASRock" "B850M-C" BIOS "4.10" PCIe link speed Gen4', render(report))
        old_report = deepcopy(report)
        for field in ("board_version", "sys_vendor"):
            del old_report["system"]["dmi"][field]
        self.assertEqual(compare(old_report, report)["system_changes"], {})
        action = proposed(report)[0][0]
        self.assertEqual(fingerprint(action, old_report, None), fingerprint(action, report, None))
        old_report["system"]["dmi"]["bios_version"] = "4.00"
        self.assertIn("dmi", compare(old_report, report)["system_changes"])
