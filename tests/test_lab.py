"""The service and all commands here use a temporary tree and fake systemd."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpu_doctor import lab

from .support import Machine


class Lab(unittest.TestCase):
    def setUp(self):
        self.host = Machine(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.host.put(lab.UNIT_PATH, "test service")
        self.host.put(lab.INSTALL + "/gpu-doctor", "launcher")
        self.host.put(lab.INSTALL + "/gpu_doctor/lab.py", "module")
        # Independent of the calling user's umask.
        for prefix in ("opt", "etc"):
            for item in self.host.root.glob(prefix + "/**/*"):
                item.chmod(0o755 if item.is_dir() else 0o644)
            self.host.path(prefix).chmod(0o755)
        self.module = self.host.path(lab.INSTALL + "/gpu_doctor/lab.py")
        self.enterContext(patch.object(lab, "ROOT_UID", os.getuid()))
        self.enterContext(patch.object(lab, "__file__", str(self.module)))
        self.unit = ("LoadState=loaded\nUnitFileState=enabled\nNeedDaemonReload=no\n"
                     f"FragmentPath={lab.UNIT_PATH}\nMainPID={os.getpid()}\n")
        self.host.reply("lab_unit", self.unit)
        self.host.reply("lab_sessions")
        self.host.reply("lab_reboot")

    def test_initial_launch_checks_unit_without_requesting_reboot(self):
        self.host.reply("lab_unit", self.unit.replace(f"MainPID={os.getpid()}", "MainPID=0"))
        lab.ready(self.host)
        self.assertNotIn("lab_reboot", self.host.results)
        with self.assertRaisesRegex(ValueError, "boot service"):
            lab.reboot(self.host)
        self.assertNotIn("lab_reboot", self.host.results)

    def test_missing_disabled_changed_or_stale_unit(self):
        for status in ("", self.unit.replace("enabled", "disabled"), self.unit.replace("Reload=no", "Reload=yes"),
                       self.unit.replace("loaded", "masked"), self.unit.replace("/etc/", "/tmp/")):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "enable"):
                self.host.reply("lab_unit", status)
                lab.ready(self.host)
        self.assertNotIn("lab_reboot", self.host.results)

    def test_untrusted_installation(self):
        with patch.object(lab, "__file__", "/home/user/checkout/gpu_doctor/lab.py"):
            with self.assertRaisesRegex(ValueError, "Launch automatic"):
                lab.ready(self.host)
        with patch.object(lab, "ROOT_UID", -1):
            with self.assertRaisesRegex(ValueError, "root-owned"):
                lab.ready(self.host)
        self.module.chmod(0o664)
        with self.assertRaisesRegex(ValueError, "root-owned"):
            lab.ready(self.host)
        self.module.chmod(0o644)
        self.module.with_name("linked").symlink_to(self.module.parent)
        with self.assertRaisesRegex(ValueError, "symlinks"):
            lab.ready(self.host)
        self.assertNotIn("lab_reboot", self.host.results)

    def test_busy_or_unknown_sessions_block_reboot(self):
        self.host.reply("lab_sessions", "3 1000 worker\n")
        self.host.reply("lab_session_3", "user")
        with self.assertRaisesRegex(ValueError, "Another session"):
            lab.reboot(self.host)
        self.host.reply("lab_sessions", "", code=1)
        with self.assertRaisesRegex(ValueError, "logind"):
            lab.reboot(self.host)
        self.host.reply("lab_sessions", "", stderr="Failed to get properties of session 4")
        with self.assertRaisesRegex(ValueError, "logind"):
            lab.reboot(self.host)
        self.assertNotIn("lab_reboot", self.host.results)

    def test_only_normal_inhibitor_checked_reboot(self):
        self.host.reply("lab_sessions", "c1 120 gdm\n2 120 gdm\n")
        self.host.reply("lab_session_c1", "greeter")
        self.host.reply("lab_session_2", "manager")
        lab.reboot(self.host)
        self.assertEqual(self.host.results["lab_reboot"]["argv"],
                         ["systemctl", "--check-inhibitors=yes", "--no-ask-password", "reboot"])
        self.host.reply("lab_reboot", "", code=1, stderr="Operation inhibited")
        with self.assertRaisesRegex(ValueError, "inhibitors"):
            lab.reboot(self.host)

    def test_service_contract(self):
        unit = (Path(__file__).parents[1] / "deploy" / lab.UNIT).read_text().splitlines()
        self.assertIn("ConditionPathExists=/var/lib/nvidia-gpu-doctor/auto.json", unit)
        self.assertIn("ConditionKernelCommandLine=!gpu_doctor.disable", unit)
        self.assertIn(f"ExecStart=/usr/bin/python3 -Es {lab.INSTALL}/gpu-doctor resume --service", unit)
        self.assertIn("SuccessExitStatus=10", unit)
        self.assertIn("Restart=no", unit)
