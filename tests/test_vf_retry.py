"""Anonymized RTX 5060 Ti boot sequence, with unsafe near-matches as controls."""

import json
import tempfile
import unittest
from pathlib import Path

from gpu_doctor.diagnostics import collect
from gpu_doctor.diagnostics.pci import recovered_bars
from gpu_doctor.reporting import public, render
from gpu_doctor.verification import hazards
from gpu_doctor.workflows import preflight

from .support import GPU, PORT, Machine

RETRY = (Path(__file__).parent / "fixtures/rtx5060ti-vf-retry.txt").read_text()
FAIL = f"pci {GPU}: VF BAR 2 [mem size 0x10000000 64bit pref]: failed to assign"
SUCCESS = f"pci {GPU}: VF BAR 2 [mem 0x1110000000-0x111fffffff 64bit pref]: assigned"


class VFMemory(unittest.TestCase):
    def setUp(self):
        self.machine = Machine(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.machine.gpu()

    def report(self, current, previous=""):
        self.machine.reply("kernel_current", current)
        self.machine.reply("kernel_previous", previous)
        return collect(self.machine, "RTX 5060 Ti")

    def test_recovered_allocations_keep_evidence_without_blocking(self):
        report = self.report(RETRY)
        self.assertEqual(hazards(report), [])
        self.assertEqual(report["findings"][0]["code"], "HEALTHY")
        self.assertEqual(recovered_bars(report["events"]), [(GPU, 2), (GPU, 4)])
        self.assertEqual(len(report["events"]), 4)
        for event in report["events"]:
            self.assertIn("mem size", event["message"])
            self.assertIn(f"VF BAR {event['vf_bar']} ", event["resolved_by"])
            self.assertTrue(event["resolved_by"].endswith(": assigned"))
        self.assertEqual(render(report).count("assigned after a retry"), 2)
        self.assertNotIn("mem size", json.dumps(public(report)))
        self.assertNotIn("resolved_by", json.dumps(public(report)))
        for mode in ("install", "cycle", "uninstall"):
            preflight(report, mode)

    def test_must_match_exact_vf_request_in_order_and_in_this_boot(self):
        for message in (SUCCESS.replace(GPU, PORT), SUCCESS.replace("VF BAR", "BAR"),
                        SUCCESS.replace("BAR 2", "BAR 4"), SUCCESS.replace("64bit pref", "64bit"),
                        SUCCESS.replace("0x111fffffff", "0x111ffffffe"),
                        SUCCESS.replace("0x1110000000-0x111fffffff", "0x00000000-0x0fffffff"),
                        SUCCESS.replace(": assigned", ""), SUCCESS + " (failed)", ""):
            with self.subTest(message=message):
                report = self.report(f"{SUCCESS}\n{FAIL}\n{message}", previous=SUCCESS)
                self.assertTrue(hazards(report))
                self.assertIn("PCI_RESOURCE_ALLOCATION_FAILURE", [f["code"] for f in report["findings"]])
                self.assertFalse(recovered_bars(report["events"]))

    def test_recovery_cannot_hide_later_failure_or_other_hazards(self):
        for fault in (FAIL, FAIL.replace("VF BAR", "BAR"), f"pcieport {PORT}: retraining failed",
                      f"pcieport {PORT}: bridge window [mem]: failed to assign",
                      f"pcieport {PORT}: PCIe Bus Error: severity=Uncorrected (Non-Fatal)",
                      "NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the bus"):
            with self.subTest(fault=fault):
                report = self.report(RETRY + fault)
                with self.assertRaisesRegex(ValueError, "Stop and investigate"):
                    preflight(report, "cycle")

    def test_a_new_failure_on_the_same_bar_overrides_the_recovered_label(self):
        report = self.report(RETRY + FAIL)
        self.assertEqual(recovered_bars(report["events"]), [(GPU, 4)])
        self.assertIn("VF BAR 2", " ".join(hazards(report)))

    def test_vf_success_does_not_resolve_a_physical_bar(self):
        report = self.report(FAIL.replace("VF BAR", "BAR") + "\n" + SUCCESS)
        self.assertTrue(hazards(report))
        self.assertFalse(recovered_bars(report["events"]))
