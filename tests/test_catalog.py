"""Synthetic Ubuntu package profiles. No network, hardware or live APT required."""

import tempfile
import unittest
from pathlib import Path

from gpu_doctor.catalog import discover, select
from gpu_doctor.diagnostics import collect
from gpu_doctor.knowledge.blackwell import identity
from gpu_doctor.platforms import apt
from gpu_doctor.probe import Result

from .support import GPU, Machine

DESKTOP = "nvidia-driver-580-open"
SERVER = "nvidia-driver-580-server-open"
OTHER = "0000:02:00.0"
VERSION = "580.196.07-0ubuntu0.24.04.1"


def metadata(package, ids=("2D04", "2BB3"), version=VERSION, depends="", origin="Ubuntu"):
    aliases = ", ".join(f"pci:v000010DEd0000{chip}sv*sd*bc03sc*i*" for chip in ids)
    return (f"Package: {package}\nVersion: {version}\nDescription: NVIDIA driver metapackage\n"
            f"Depends: {depends}\nModaliases: nvidia({aliases})\nSupport: LTSB\nOrigin: {origin}\n")


class Catalog(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.machine = Machine(Path(self.temp.name), "24.04")
        self.machine.reply("apt_module_names", "linux-modules-nvidia-580-open-" + self.machine.release)
        self.machine.reply("ubuntu_drivers", (
            f"== /sys/devices/pci0000:00/{GPU} ==\n"
            f"driver   : {DESKTOP} - distro non-free recommended\n"
            f"driver   : {SERVER} - distro non-free\n"
            "driver   : xserver-xorg-video-nouveau - distro free builtin\n"
            f"== /sys/devices/pci0000:00/{OTHER} ==\n"
            f"driver   : {SERVER} - distro non-free recommended\n"
        ))

    def card(self, chip, address=GPU):
        self.machine.gpu(address=address, device="0x" + chip.lower(), driver="nouveau", visible=False)
        path = f"/sys/bus/pci/devices/{address}/"
        self.machine.put(path + "modalias", f"pci:v000010DEd0000{chip.upper()}sv000010DEsd0000204Dbc03sc00i00")
        self.machine.put(path + "subsystem_device", "0x204d")

    def scan(self, *records, expected=None):
        descriptions = "\n".join(records)
        fields = list(apt.parse_deb822(descriptions)) if descriptions else []
        self.machine.reply("apt_names", "\n".join(item["Package"] for item in fields))
        self.machine.reply("apt_policy_0", "".join(f"{record['Package']}:\n  Installed: (none)\n"
                                                   f"  Candidate: {record['Version']}\n" for record in fields))
        self.machine.reply("apt_show_0", descriptions)
        return discover(self.machine, collect(self.machine, expected))

    def test_expected_models_and_non_blackwell_names(self):
        for chip in ("0x2bb3", "2C38", "0X2C77"):
            model = identity(chip)
            self.assertIn("RTX PRO 5000", model["model"])
            self.assertTrue(model["requires_open_module"])
        self.assertTrue(identity("2d04")["requires_open_module"])
        self.assertTrue(identity(expected="NVIDIA RTX PRO 5000")["requires_open_module"])
        for model in ("Quadro RTX 5000", "RTX 5000 Ada", "RTX 4070"):
            self.assertIsNone(identity(expected=model)["requires_open_module"])

    def test_clean_workstation_recommendation_order_labels_and_redirect(self):
        self.card("2BB3")
        alias = "nvidia-driver-570-open"
        opts = self.scan(metadata(SERVER), metadata(DESKTOP), metadata("nvidia-driver-580"),
                         metadata(alias, ids=(), version="570.211.01-0ubuntu1", depends=DESKTOP),
                         metadata("nvidia-headless-580-open"), expected="RTX PRO 5000")
        self.assertEqual([opt["package"] for opt in select(opts, ["all"])], [DESKTOP, SERVER])
        self.assertEqual(select(opts, ["recommended"]), [opts[0]])
        self.assertIn("long-term support", opts[0]["explanation"])
        self.assertIn("Desktop", opts[0]["explanation"])
        self.assertIn("compute", opts[1]["explanation"])
        self.assertEqual(opts[0]["version"], VERSION)
        self.assertEqual(len(opts), 4)
        with self.assertRaisesRegex(ValueError, "Blackwell"):
            select(opts, ["nvidia-driver-580"])
        with self.assertRaisesRegex(ValueError, DESKTOP):
            select(opts, [alias])
        self.assertEqual(self.machine.results["apt_names"]["argv"], ["apt-cache", "pkgnames", "nvidia-"])
        self.assertEqual(self.machine.results["apt_module_names"]["argv"][-1], "linux-modules-nvidia-")

    def test_all_chips_must_match_even_if_ubuntu_recommends_package(self):
        self.card("2D04")
        self.card("2BB3", OTHER)
        opts = self.scan(metadata(DESKTOP, ids=("2D04",)), metadata(SERVER))
        self.assertEqual([opt["package"] for opt in select(opts, ["all"])], [SERVER])
        with self.assertRaisesRegex(ValueError, OTHER):
            select(opts, [DESKTOP])
        both = self.scan(metadata(DESKTOP), metadata(SERVER))
        with self.assertRaisesRegex(ValueError, "single"):
            select(both, ["recommended"])

    def test_no_driver_is_selected_by_name_hint_alone(self):
        self.assertEqual(self.scan(metadata(DESKTOP), expected="RTX 5060 Ti"), [])
        self.card("2D04")
        opts = self.scan(metadata(DESKTOP), expected="RTX PRO 5000")
        self.assertTrue(opts[0]["blocked"])
        self.assertFalse(self.scan(metadata(DESKTOP), expected="RTX 5060Ti")[0]["blocked"])
        self.assertTrue(self.scan(metadata(DESKTOP), expected="RTX 5060")[0]["blocked"])
        self.machine.path(f"/sys/bus/pci/devices/{GPU}/modalias").unlink()
        self.assertTrue(self.scan(metadata(DESKTOP))[0]["blocked"])

    def test_unverified_name_is_never_echoed_as_evidence(self):
        self.card("2484")
        expected = "RTX PRO 5000"
        report = collect(self.machine, expected)
        self.assertIsNone(report["nvidia"]["gpu_models"][GPU]["model"])
        self.assertIsNone(report["nvidia"]["expected_presence"])
        opts = self.scan(metadata(DESKTOP, ids=("2484",)), expected=expected)
        self.assertTrue(opts[0]["blocked"])
        self.machine.reply("lspci", f"{GPU} VGA compatible controller [0300]: NVIDIA Corporation "
                           "GA104 [GeForce RTX 3070] [10de:2484] (rev a1)")
        matched = collect(self.machine, "RTX3070")["nvidia"]
        self.assertTrue(matched["expected_presence"])
        self.assertEqual(matched["gpu_models"][GPU]["source"], "lspci")

    def test_generic_alias_or_unknown_origin_or_mismatched_version_is_blocked(self):
        self.card("2D04")
        for record in (metadata(DESKTOP, ids=("*",)), metadata(DESKTOP, ids=()),
                       metadata(DESKTOP, origin="Third party"), metadata(DESKTOP, version="590.1-1")):
            self.assertTrue(self.scan(record)[0]["blocked"])
        self.machine.reply("ubuntu_drivers", f"== /sys/devices/{GPU} ==\ndriver : {DESKTOP} - third-party recommended")
        self.assertTrue(self.scan(metadata(DESKTOP))[0]["blocked"])

    def test_early_releases_and_72gb_subdevice_need_actual_chip_support(self):
        self.card("2BB3")
        self.machine.reply("ubuntu_drivers", status="missing")
        older = "nvidia-driver-570-open"
        self.assertIn("predates", self.scan(metadata(older, version="570.144-0ubuntu1"))[0]["blocked"])
        self.machine.put(f"/sys/bus/pci/devices/{GPU}/subsystem_device", "0x227a")
        self.assertIn("predates", self.scan(metadata(DESKTOP, version="580.95.05-0ubuntu1"))[0]["blocked"])
        self.assertFalse(self.scan(metadata(DESKTOP))[0]["blocked"])

    def test_explicit_choices_preserve_order_without_ubuntu_drivers(self):
        self.card("2D04")
        self.machine.reply("ubuntu_drivers", status="missing")
        opts = self.scan(metadata(DESKTOP), metadata(SERVER))
        self.assertEqual(select(opts, [SERVER, DESKTOP]), [opts[1], opts[0]])
        for names in (["recommended"], ["all", DESKTOP], [DESKTOP, DESKTOP], [], ["-o"], ["nvidia-driver-*"]):
            with self.assertRaises(ValueError):
                select(opts, names)

    def test_non_blackwell_card_can_offer_verified_proprietary_driver(self):
        self.card("2484")
        package = "nvidia-driver-580"
        opts = self.scan(metadata(package, ids=("2484",)))
        self.assertEqual(select(opts, ["all"])[0]["flavor"], "proprietary")

    def test_truncated_index_or_metadata_cannot_authorize_selection(self):
        self.card("2D04")
        original = self.machine.run
        for key in ("apt_names", "apt_policy_0", "apt_show_0"):
            def truncate(name, *args):
                if name == key:
                    return Result([], "ok", stdout=self.machine.replies[name][2], truncated=True)
                return original(name, *args)
            self.machine.run = truncate
            with self.assertRaisesRegex(ValueError, "incomplete"):
                select(self.scan(metadata(DESKTOP)), [DESKTOP])
