"""One approved driver job at a time, and at most one transaction per boot."""

import hashlib
import re
import time

from gpu_doctor import catalog, lab, transactions, verification
from gpu_doctor.diagnostics import collect
from gpu_doctor.diagnostics.system import module_fields
from gpu_doctor.knowledge.blackwell import module_flavor
from gpu_doctor.platforms.apt import parse_installed
from gpu_doctor.journal import PENDING, now
from gpu_doctor.recovery.plan import supported

REBOOT = 10
LAB_WINDOW = 6 * 3600


def devices(report):
    return {bdf: card.get("device") for bdf, card in report["pci"]["gpus"].items()
            if card.get("vendor") == "0x10de"}


def preflight(report, mode):
    if not supported(report) or "boot=casper" in (report["system"]["cmdline"] or ""):
        raise ValueError("Driver changes require installed, bare-metal Ubuntu 24.04 or 26.04. "
                         "Run on the target after first boot. Use audit for diagnostics elsewhere.")
    cards = devices(report)
    if not cards or not report["pci"]["complete"]:
        raise ValueError("No complete NVIDIA GPU inventory. Run ./gpu-doctor audit and check PCIe detection first.")
    if report["expected_gpu"] and report["nvidia"]["expected_presence"] is not True:
        raise ValueError("Could not confirm the requested GPU. Check ./gpu-doctor drivers and the PCI ID.")
    for bdf in cards:
        gpu = report["pci"]["gpus"][bdf]
        if gpu.get("driver") not in (None, "nouveau", "nvidia") or (
                gpu.get("driver_override") not in (None, "", "(null)")):
            raise ValueError(f"{bdf} has a different binding or override. Check passthrough settings.")
    if set(report["nvidia"]["visible_gpus"]) - set(cards):
        raise ValueError("NVML and PCI inventories disagree. Check the target system.")
    if mode == "cycle" and (not report["logs"]["current"] or any(
            report["commands"].get(key, {}).get("truncated") for key in ("kernel_current", "dmesg"))):
        raise ValueError("Driver trials need readable current kernel logs. Try sudo ./gpu-doctor audit.")
    details = report["commands"].get("nvidia_details", {}).get("stdout", "")
    if re.search(r"^\s*Type\s*:\s*(?:C|C\+G|M)\s*$", details, re.M):
        raise ValueError("A GPU compute process was observed. Drain workloads before changing drivers.")
    warnings = verification.hazards(report)
    if warnings:
        raise ValueError("Stop and investigate before changing drivers. " + " ".join(warnings))


def identity(probe, report):
    machine = probe.read("/etc/machine-id") or ""
    boot = probe.read("/proc/sys/kernel/random/boot_id") or ""
    if not re.fullmatch(r"[0-9a-f]{32}", machine) or not re.fullmatch(
            r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot):
        raise ValueError("Need a persistent machine ID and a Linux boot ID to verify driver changes.")
    host = report["system"]
    return boot, {"machine": hashlib.sha256(machine.encode()).hexdigest(), "kernel": host["kernel"],
                  "release": host["distro"].get("VERSION_ID"), "secure_boot": host["secure_boot"],
                  "devices": devices(report)}


def preview(probe, report, choices, mode):
    """Evaluate each choice against the current host. Re-plan between boots."""
    preflight(report, mode)
    trials = []
    for option in choices:
        item = {"option": option, "status": "queued"}
        try:
            item["plan"] = transactions.prepare(probe, report, option)
        except ValueError as error:
            item.update(status="blocked", reasons=[str(error)])
        trials.append(item)
    return trials


def installed_system(probe):
    check = probe.run("chroot", ["systemd-detect-virt", "--chroot"], "Verify the installed host environment")
    if check.code != 1 or check.status != "failed" or check.stderr.strip() or check.truncated:
        raise ValueError("Cannot confirm the installed root filesystem. Run after first boot, outside any chroot.")


def verify_disk(probe, host, trial):
    """dpkg can finish despite skipping a DKMS build. Check the files before risking a reboot."""
    packages = probe.run("driver_installed", transactions.DPKG, "Verify the resulting package inventory", 30)
    installed = parse_installed(packages.stdout)
    if not packages.ok or packages.truncated or not installed:
        raise ValueError("Cannot read the resulting package inventory. Inspect APT before rebooting.")
    if not trial["option"]:
        if transactions.driver_packages(installed):
            raise ValueError("Driver packages or residual settings remain. Check the APT log before rebooting.")
        return
    for name, version in trial["plan"]["targets"].items():
        if installed.get(name) != {"status": "installed", "version": version}:
            raise ValueError(f"Missing or different package {name} after APT. Inspect before rebooting.")
    kernel = host["kernel"]
    info = probe.run("driver_module", ["modinfo", "-k", kernel, "nvidia"], "Verify NVIDIA module on disk")
    fields = module_fields(info)
    option = trial["option"]
    version = catalog.VERSION.fullmatch(option["version"])[1]
    vermagic = next(iter(fields.get("vermagic", [])), "").split()
    if (not info.ok or info.truncated or fields.get("version") != [version] or
            module_flavor(fields) != option["flavor"] or not vermagic or vermagic[0] != kernel or
            (host["secure_boot"] != "disabled" and not any(fields.get("signer", [])))):
        raise ValueError(f"Cannot verify {option['flavor']} module {version} for {kernel} on disk. "
                         "Inspect modinfo nvidia, signing and DKMS logs before rebooting.")


def verify_purge(report):
    remaining = transactions.driver_packages(report["packages"]["installed"])
    reasons = []
    if not report["packages"]["inventory_complete"] or report["packages"]["dependencies_ok"] is not True:
        return {"status": "inconclusive", "reasons": ["Cannot verify the package inventory or dependencies."]}
    if remaining:
        reasons.append("Driver packages or configuration remain: " + ", ".join(remaining))
    if ("nvidia" in (report["kernel"]["loaded"] or []) or report["kernel"]["loaded_version"]
            or report["kernel"]["module_present"] or
            report["nvidia"]["visible_gpus"] or any(
                report["pci"]["gpus"][bdf].get("driver") == "nvidia" for bdf in devices(report))):
        reasons.append("NVIDIA module or NVML devices still detected. Check for a separate driver installation.")
    if not reasons and (report["kernel"]["module_present"] is None or report["kernel"]["loaded"] is None):
        return {"status": "inconclusive", "reasons": ["The kernel module inventory is unavailable."]}
    return {"status": "fail" if reasons else "pass", "reasons": reasons}


def outcome(job):
    if job["phase"] == "awaiting-reboot":
        return REBOOT
    if job["phase"] == "finished":
        return int(any(item["status"] != "pass" for item in job["trials"]))
    return 2


class Workflow:
    def __init__(self, probe, journal, show, progress):
        self.probe = probe
        self.journal = journal
        self.show = show
        self.progress = progress

    def start(self, report, mode, trials, automatic=False):
        installed_system(self.probe)
        boot, host = identity(self.probe, report)
        if automatic:
            lab.ready(self.probe)
        if not any(t["status"] == "queued" for t in trials):
            raise ValueError("No safe transaction. Review the blocked choices.")
        job = {"mode": mode, "phase": "checking", "host": host, "boot": boot, "trials": trials,
               "expected_gpu": report["expected_gpu"], "automatic": automatic,
               "deadline": time.time() + LAB_WINDOW if automatic else None}
        self.journal.begin(job)
        return self._advance(job, report, initial=True)

    def resume(self, job, service=False):
        if job["phase"] != "awaiting-reboot":
            raise ValueError("No trial is waiting for a reboot. Check status before starting another job.")
        if service and not job["automatic"]:
            raise ValueError("This job has no automatic reboot approval.")
        installed_system(self.probe)
        if self.probe.read("/proc/sys/kernel/random/boot_id") == job["boot"]:
            return job  # A second invocation must never reapply or evaluate the old kernel.
        if service:
            try:
                self.journal.consume(job)
                lab.ready(self.probe, unattended=True)
            except (ValueError, OSError) as exc:
                return self._stop(job, exc)
        else:
            self.journal.disarm()
            job["automatic"] = False  # A manual takeover also disables future automatic reboots.
        job["phase"] = "checking"
        self.journal.save(job)
        try:
            report = collect(self.probe, job["expected_gpu"])
            self.journal.record(f"{job['index']:02}-after.json", report)
            boot, host = identity(self.probe, report)
            if host != job["host"] or not report["pci"]["complete"]:
                raise ValueError("Machine, kernel, Secure Boot, OS or GPU inventory changed. Compare the reports.")
            job["boot"] = boot
            self._check(job, report)
            preflight(report, job["mode"])
            return self._advance(job, report, initial=False)
        except (OSError, ValueError) as exc:
            return self._stop(job, exc)

    def _check(self, job, report):
        item = job["trials"][job["index"]]
        result = (verification.check(report, item["option"], job["host"]["devices"])
                  if item["option"] else verify_purge(report))
        item.update(result, checked=now())
        self.journal.save(job)
        if result["status"] == "inconclusive":
            raise ValueError("Evidence incomplete. Check the latest report before another trial.")
        if item["option"]:
            option = item["option"]
            installed = report["packages"]["installed"].get(option["package"], {})
            if installed.get("status") != "installed" or installed.get("version") != option["version"]:
                raise ValueError("Installed package differs from the approved target. Review the package history.")

    def _advance(self, job, report, initial):
        try:
            for index, trial in enumerate(job["trials"]):
                if trial["status"] != "queued":
                    continue
                job["index"] = index
                self.journal.record(f"{index:02}-before.json", report)
                option = trial["option"]
                if not initial:
                    candidates = catalog.discover(self.probe, report)
                    fresh, = catalog.select(candidates, [option["package"]])
                    if fresh["version"] != option["version"]:
                        raise ValueError("APT candidate version changed. Start a new reviewed cycle.")
                    trial["plan"] = transactions.prepare(self.probe, report, fresh)
                    self.show(trial)
                plan = trial["plan"]
                if not plan["operations"]:
                    self._check(job, report)
                    continue
                if job["automatic"]:
                    self._within_window(job)
                    lab.ready(self.probe, unattended=not initial)
                transactions.recheck(self.probe, report, option, plan)
                # Never replay a transaction after interruption, even if APT exited successfully.
                job["phase"] = trial["status"] = "applying"
                trial["started"] = now()
                self.journal.save(job)
                self.probe.progress = self.progress
                try:
                    result = self.probe.run("driver_apply", plan["argv"], "Applying the reviewed APT transaction",
                                            timeout=None, live=True)
                finally:
                    self.probe.progress = lambda _: None
                self.journal.record(f"{index:02}-apt.json", result.record())
                audit = self.probe.run("driver_audit", ["dpkg", "--audit"], "Check for incomplete packages", 30)
                self.journal.record(f"{index:02}-audit.json", audit.record())
                if not result.ok or not audit.ok or audit.stdout.strip() or audit.truncated:
                    raise ValueError(f"APT {result.status} (exit {result.code}). Review dpkg --audit and the APT log. "
                                     "No automatic retry or reboot.")
                try:
                    verify_disk(self.probe, job["host"], trial)
                finally:
                    self.journal.record(f"{index:02}-disk.json", {key: self.probe.results[key] for key in
                                        ("driver_installed", "driver_module") if key in self.probe.results})
                job["phase"] = trial["status"] = "awaiting-reboot"
                self.journal.save(job)
                if job["automatic"]:
                    self._within_window(job)
                    self.journal.arm(job)
                    if not initial:
                        lab.reboot(self.probe)
                return job
            job["phase"] = "finished"
            self.journal.save(job)
            return job
        except (OSError, ValueError) as exc:
            return self._stop(job, exc)

    @staticmethod
    def _within_window(job):
        if not 0 < job["deadline"] - time.time() <= LAB_WINDOW:
            raise ValueError("Automatic maintenance window expired or clock changed. Review status.")

    def _stop(self, job, exc):
        self.journal.disarm()
        job.update(phase="stopped", reason=str(exc))
        current = job["trials"][job["index"]]
        if current["status"] in {"queued", "applying", "awaiting-reboot"}:
            current.update(status="error", reasons=[str(exc)])
        self.journal.save(job)
        return job

    def cancel(self, job):
        if job["phase"] not in PENDING:
            raise ValueError("No pending job.")
        self.journal.disarm()
        job.update(phase="cancelled", automatic=False)
        self.journal.save(job)
        return job
