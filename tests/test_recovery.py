import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gpu_doctor.cli import authorization, main
from gpu_doctor.diagnostics import collect
from gpu_doctor.platforms import apt
from gpu_doctor.probe import Probe, Result
from gpu_doctor.recovery.execute import run_action
from gpu_doctor.recovery.plan import proposed
from gpu_doctor.reporting import Store, public

from .support import GPU, Machine


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.machine = Machine(self.root / "machine")

    def store(self):
        return Store(self.root / "reports", include_html=True)

    def scan(self, *args, **kwargs):
        self.machine.results.clear()
        return collect(self.machine, *args, **kwargs)

    def test_successful_rescan_compares_and_journals_results(self):
        before = self.scan()
        store = self.store()
        action = proposed(before)[0][0]
        self.assertEqual(action.id, "pci-rescan")
        self.machine.reply("repair_0")

        def recovered(probe, expected, port, candidates):
            self.machine.gpu()
            return self.scan(expected, port, candidates=candidates)

        report = run_action(action, before, store, lambda *_: True, runner=lambda: self.machine, collector=recovered)
        self.assertEqual(report["comparison"]["nvidia_gpu_added"], [GPU])
        self.assertTrue(report["recovery"]["improved"])
        self.assertEqual(json.loads((store.path / "action.json").read_text())["status"], "finished")
        self.assertTrue((store.path / "before.json").exists())
        self.assertTrue((store.path / "after.json").exists())

    def test_failed_recovery_suppresses_same_state_and_records_enodev(self):
        before = self.scan()
        action = proposed(before)[0][0]
        self.machine.reply("repair_0", code=1, stderr="No such device")
        report = run_action(action, before, self.store(), lambda *_: True, runner=lambda: self.machine,
                            collector=lambda _, *args, **kwargs: self.scan(*args, **kwargs))
        self.assertFalse(report["recovery"]["improved"])
        self.assertEqual(report["recovery"]["last_command"]["stderr"], "No such device")
        previous = run_action(action, self.scan(), self.store(), lambda *_: self.fail("Repeated action offered"),
                              runner=lambda: self.machine)
        self.assertIn("already ran", previous["recovery"]["outcome"])

    def test_confirmation_before_any_mutation(self):
        before = self.scan()
        action = proposed(before)[0][0]
        report = run_action(action, before, self.store(), lambda *_: False, runner=lambda: self.machine)
        self.assertEqual(report["recovery"]["status"], "withheld")
        self.assertNotIn("repair_0", self.machine.results)

    def test_interrupt_journals_partial_apt_and_attempts_post_check(self):
        self.machine.gpu(visible=False)
        self.machine.reply("apt_check", code=100, stderr="E: Unmet dependencies")
        before = self.scan()
        action = next(action for action in proposed(before)[0] if action.id == "fix-dependencies")
        self.machine.reply("repair_holds")
        self.machine.reply("repair_dpkg", self.machine.replies["dpkg"][2])
        self.machine.reply("repair_apt_simulation",
                           "Inst nvidia-utils-580 (580.196.07-0ubuntu1 Ubuntu:26.04 [amd64])\n"
                           "Conf nvidia-utils-580 (580.196.07-0ubuntu1 Ubuntu:26.04 [amd64])\n")
        self.machine.reply("repair_0", code=-15, status="interrupted")
        store = self.store()
        report = run_action(action, before, store, lambda *_: True, runner=lambda: self.machine,
                            collector=lambda _, *args, **kwargs: self.scan(*args, **kwargs))
        self.assertEqual(report["recovery"]["command_status"], "interrupted")
        self.assertIn("repair_dpkg_audit", report["commands"])
        self.assertFalse(report["recovery"]["improved"])

    def test_unsafe_apt_never_requests_authorization_or_executes(self):
        self.machine.gpu(visible=False)
        self.machine.reply("apt_check", code=100, stderr="E: Unmet dependencies")
        before = self.scan()
        action = next(action for action in proposed(before)[0] if action.id == "fix-dependencies")
        self.machine.reply("repair_holds")
        self.machine.reply("repair_dpkg", self.machine.replies["dpkg"][2])
        self.machine.reply("repair_apt_simulation", "Remv linux-image-generic [7.0.0]\n")
        report = run_action(action, before, self.store(), lambda *_: self.fail("Unsafe action offered"),
                            runner=lambda: self.machine)
        self.assertIn("removal", report["recovery"]["outcome"])
        self.assertNotIn("repair_0", self.machine.results)

    def test_package_simulation_change_blocks_action(self):
        self.machine.gpu(visible=False)
        self.machine.reply("apt_check", code=100, stderr="E: Unmet dependencies")
        before = self.scan()
        action = next(action for action in proposed(before)[0] if action.id == "fix-dependencies")
        self.machine.reply("repair_holds")
        self.machine.reply("repair_dpkg", self.machine.replies["dpkg"][2])
        self.machine.reply("repair_apt_simulation", "Inst nvidia-utils-580 (580.196.07-0ubuntu1 Ubuntu:26.04 [amd64])")

        def changed(*_):
            self.machine.reply("repair_apt_simulation", "Inst nvidia-utils-580 (580.196.07-0ubuntu2 Ubuntu:26.04 [amd64])")
            return True

        report = run_action(action, before, self.store(), changed, runner=lambda: self.machine)
        self.assertIn("changed after approval", report["recovery"]["outcome"])

    def test_interrupted_package_state_withholds_apt_actions(self):
        self.machine.gpu(visible=False)
        self.machine.reply("apt_check", code=100, stderr="E: dpkg was interrupted, run 'sudo dpkg --configure -a'.")
        report = self.scan()
        self.assertTrue(report["packages"]["apt_interrupted"])
        self.assertNotIn("fix-dependencies", {action.id for action in proposed(report)[0]})

    def test_disruption_requires_separate_noninteractive_opt_in_and_auto_is_low_only(self):
        report = self.scan()
        action = proposed(report)[0][0]
        args = SimpleNamespace(auto=False, authorize=action.id, ack_disruption=False)
        state = {"commands": action.commands}
        with redirect_stderr(io.StringIO()):
            self.assertFalse(authorization(args, report["system"])(action, state))
            args.ack_disruption = True
            self.assertTrue(authorization(args, report["system"])(action, state))
            args.auto = True
            self.assertFalse(authorization(args, report["system"])(action, state))

    def test_dry_run_no_mutation_with_expected_gpu_argument(self):
        payload = io.StringIO()
        with patch("gpu_doctor.cli.Probe", return_value=self.machine), redirect_stdout(payload), redirect_stderr(io.StringIO()):
            status = main(["repair", "--dry-run", "--expected-gpu", "RTX 5060 Ti 16GB", "--json",
                           "--report-dir", str(self.root / "cli")])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(payload.getvalue())["plan"][0]["id"], "pci-rescan")
        self.assertNotIn("repair_0", self.machine.results)

    def test_redacted_export_has_no_serial_hostname_uuid_addresses_or_paths(self):
        self.machine.gpu()
        secret = "SERIAL-XX host-private alice /home/alice 192.0.2.4 2001:db8:7::4 02:00:00:00:00:11"
        self.machine.reply("kernel_current", "NVRM: Xid (PCI:0000:01:00): 8, " + secret)
        report = self.scan()
        report["system"]["hostname"] = "host-private"
        report["system"]["dmi"]["board_serial"] = "SERIAL-XX"
        report["expected_gpu"] = secret
        payload = json.dumps(public(report))
        for fragment in [*secret.split(), "GPU-12345678", "commands"]:
            self.assertNotIn(fragment, payload)
        self.assertIn("GPU_RUNTIME_FAILURE", payload)
        self.assertIn(GPU, public(report)["nvidia"]["visible"])


class CommandAndPackage(unittest.TestCase):
    def test_runner_timeout_and_live_output(self):
        messages = []
        probe = Probe(messages.append)
        duration = 0.15
        result = probe.run("timeout", ["sh", "-c", "printf ready; sleep 5"], "test shell", duration, live=True)
        self.assertEqual(result.status, "timeout")
        self.assertEqual(result.stdout, "ready")
        self.assertIn("ready", messages)

    def test_missing_command(self):
        result = Probe().run("missing", ["nvidia-gpu-doctor-test-command-missing"], "test missing executable")
        self.assertEqual(result.status, "missing")

    def test_transitional_chain_resolves_to_actual_branch(self):
        fields = {
            "nvidia-driver-590-open": {"Description": "Transitional package", "Depends": "nvidia-driver-595-open"},
            "nvidia-driver-595-open": {"Description": "Transitional package", "Depends": "nvidia-driver-610-open"},
            "nvidia-driver-610-open": {"Description": "Driver metapackage", "Depends": "nvidia-dkms-610-open (= 610.10)"},
        }
        self.assertEqual(apt.resolve("nvidia-driver-590-open", fields), ({"nvidia-driver-610-open"}, True))
        self.assertEqual(apt.resolve("nvidia-driver-590-open", {"nvidia-driver-590-open": fields["nvidia-driver-590-open"]}),
                         (set(), True))

    def test_package_modalias_matches_exact_gpu_id(self):
        fields = {"Modaliases": "nvidia(pci:v000010DEd00002D04sv*sd*bc03sc*i*)"}
        self.assertEqual(apt.device_matches(fields, {GPU: "pci:v000010DEd00002D04sv0010sd00bc03sc00i00",
                                                   "other": "pci:v000010DEd00002BB1sv0010sd00bc03sc00i00"}), [GPU])

    def test_apt_rejects_held_packages_and_broad_removals(self):
        result = Result(["apt-get"], "ok", 0, "Conf nvidia-utils-580 (580.196.07 Ubuntu:26.04 [amd64])\n")
        self.assertIsNone(apt.transaction(result, {}, ["nvidia-utils-580"])[0])
        result.stdout = "The following packages will be REMOVED:\n  openssh-server\n"
        self.assertIsNone(apt.transaction(result, {}, [])[0])

    def test_apt_parses_realistic_multiarch_operations(self):
        result = Result(["apt-get"], "ok", 0, "Inst libnvidia-compute-580:i386 [580.1] (580.2 Ubuntu [i386])\n"
                                             "Conf libnvidia-compute-580:i386 (580.2 Ubuntu [i386])\n")
        transaction, issue = apt.transaction(result, {"libnvidia-compute-580:i386": {"version": "580.1"}}, [])
        self.assertIsNone(issue)
        self.assertEqual(transaction["install"][0]["old_version"], "580.1")
        self.assertEqual(transaction["operations"][0], ("Inst", "libnvidia-compute-580:i386", "580.2"))
