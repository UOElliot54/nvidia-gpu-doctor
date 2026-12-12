"""Guided driver management and a scriptable interface to the same safety checks."""

import argparse
import contextlib
import json
import os
import sys

from gpu_doctor import catalog, verification
from gpu_doctor.diagnostics import collect
from gpu_doctor.diagnostics.pci import recovered_bars
from gpu_doctor.journal import Journal
from gpu_doctor.recovery.execute import recovery_lock
from gpu_doctor.workflows import Workflow, devices, outcome, preview

MODES = {
    "drivers": "list Ubuntu NVIDIA choices for the detected GPUs",
    "install": "choose one driver and review its installation",
    "cycle": "test a selection of drivers across boots",
    "uninstall": "review and purge the NVIDIA driver packages",
    "resume": "verify after reboot and advance an approved job",
    "status": "show the most recent driver job and results",
    "cancel": "stop future steps of the current job, keeping all evidence",
}


def add_modes(modes):
    for mode, description in MODES.items():
        sub = modes.add_parser(mode, help=description, description=description, allow_abbrev=False)
        sub.add_argument("--json", default=argparse.SUPPRESS, action="store_true", help="Machine-readable result")
        sub.add_argument("--quiet", default=argparse.SUPPRESS, action="store_true", help="Suppress APT progress")
        if mode == "drivers":
            sub.add_argument("--show-blocked", action="store_true", help="Explain every excluded package")
        if mode in ("install", "cycle", "uninstall", "drivers"):
            sub.add_argument("--expected-gpu", default=argparse.SUPPRESS, metavar="MODEL",
                             help='Require an observed model such as "RTX 5060 Ti" for changes')
        if mode in ("install", "cycle", "uninstall"):
            sub.add_argument("--dry-run", action="store_true", help="Simulate only, without writing job state")
            sub.add_argument("--yes", action="store_true", help="Approve this plan without prompting")
            sub.add_argument("--ack-disruption", action="store_true",
                             help="Required with --yes. Acknowledge possible loss of display or access")
        if mode == "install":
            sub.add_argument("package", nargs="?", help="Exact driver package or recommended. Omit for the menu")
        if mode == "cycle":
            sub.add_argument("packages", nargs="*", metavar="PACKAGE",
                             help="Exact packages in trial order. Omit for the menu")
            sub.add_argument("--all", action="store_true", help="Try all eligible driver packages")
            sub.add_argument("--auto-reboot", action="store_true",
                             help="Lab only. Allow the installed service to continue and reboot after the first restart")
        if mode == "resume":
            sub.add_argument("--service", action="store_true", help=argparse.SUPPRESS)


def inventory(report, options):
    host, nv = report["system"], report["nvidia"]
    gpus = [{"address": bdf, "device": device, "model": nv["gpu_models"][bdf]["model"],
             "requires_open": nv["gpu_models"][bdf]["requires_open_module"],
             "nvml_version": nv["visible_gpus"].get(bdf, {}).get("driver_version") if nv["smi_status"] == "ok" else None,
             "binding": report["pci"]["gpus"][bdf].get("driver")} for bdf, device in devices(report).items()]
    vendors = {"0x8086": "Intel", "0x1002": "AMD"}
    other = [{"address": bdf, "vendor": vendors.get(gpu.get("vendor"), gpu.get("vendor")),
              "device": gpu.get("device"), "binding": gpu.get("driver")}
             for bdf, gpu in report["pci"]["gpus"].items() if gpu.get("vendor") != "0x10de"]
    return {"other_graphics": other, "system": host["distro"].get("PRETTY_NAME", host["distro"].get("ID")),
            "kernel": host["kernel"], "secure_boot": host["secure_boot"],
            "loaded_version": report["kernel"]["loaded_version"], "gpus": gpus,
            "recovered_vf_bars": [{"address": addr, "bar": bar} for addr, bar in recovered_bars(report["events"])],
            "hardware_warnings": verification.hazards(report),
            "options": options, "finding": report["findings"][0]["code"]}


def menu(data, tell, show_blocked=False):
    tell(f"{data['system']}  ·  kernel {data['kernel']}  ·  Secure Boot {data['secure_boot'] or 'unknown'}")
    for gpu in data["gpus"]:
        name = gpu["model"] or "NVIDIA GPU"
        note = " · needs open modules" if gpu["requires_open"] else ""
        if gpu["nvml_version"]:
            note += f" · nvidia-smi {gpu['nvml_version']}"
        tell(f"{gpu['address']}  {name} [{gpu['device']}] · {gpu['binding'] or 'unbound'}{note}")
    for gpu in data["other_graphics"]:
        tell(f"{gpu['address']}  {gpu['vendor']} [{gpu['device']}] · {gpu['binding'] or 'unbound'} · unmanaged")
    if any(gpu["binding"] == "nouveau" for gpu in data["gpus"]):
        tell("Nouveau is the Linux community driver. The NVIDIA open module is a separate driver.")
    if not data["gpus"]:
        tell("No NVIDIA GPU detected. Run ./gpu-doctor audit and check PCIe detection before installing.")
        return
    if data["loaded_version"]:
        tell("Loaded NVIDIA module " + data["loaded_version"])
    for entry in data["recovered_vf_bars"]:
        tell(f"Recovered · {entry['address']} VF BAR {entry['bar']} was assigned after a retry this boot.")
    options = data["options"]
    allowed = [o for o in options if not o["blocked"]]
    if allowed:
        tell("\nUbuntu drivers matching all NVIDIA GPUs")
        for i, item in enumerate(allowed, 1):
            tags = (" · Ubuntu recommends" if item["recommended"] else "") + (
                " · installed" if item.get("installed") else "")
            tell(f" {i}. {item['package']}  {item['version']}{tags}\n    {item['explanation']}")
        tell("\nThe number in each package name is its release branch. For Desktop, start with Ubuntu’s recommendation.")
        if not any(o["recommended"] for o in allowed):
            tell("No eligible Ubuntu recommendation. Check ubuntu-drivers devices before choosing.")
    else:
        tell("No compatible Ubuntu driver confirmed. Check restricted, sudo apt update and ubuntu-drivers devices.")
    excluded = [o for o in options if o["blocked"]]
    if show_blocked or not allowed:
        for item in excluded:
            tell(f"  Excluded {item['package']} · {item['blocked']}")
    elif excluded:
        tell(f"{len(excluded)} excluded. Run ./gpu-doctor drivers --show-blocked for details.")


def show_warnings(report, warnings, tell, mode):
    # Raw messages are for the local console. Keep them out of the JSON driver summary.
    lines = [event["message"] for event in report["events"] if event["boot"] == "current"
             and event["associated_addresses"] and {"pci_link", "pci_resource"}.intersection(event["kinds"])]
    if lines:
        tell("\nMatching kernel messages from this boot")
        for line in lines[-6:]:
            tell("  " + line[:400])
    message = "Stop and investigate before changing drivers. " + " ".join(warnings)
    if mode != "drivers":
        raise ValueError(message)
    tell(message)


def requested(args, options, tell, interactive):
    if args.mode == "uninstall":
        return [None]
    if args.mode == "cycle":
        if args.all and args.packages:
            raise ValueError("Choose either --all or a list of packages.")
        names = ["all"] if args.all else args.packages
    else:
        names = [args.package] if args.package else []
        if names == ["all"]:
            raise ValueError("Install takes one driver. Use cycle --all for multiple trials.")
    if not names:
        if not interactive or args.yes:
            raise ValueError("Specify a driver package or recommended for noninteractive use.")
        allowed = [item["package"] for item in options if not item["blocked"]]
        if not allowed:
            raise ValueError("No eligible drivers. Run ./gpu-doctor drivers --show-blocked.")
        tell("Enter numbers in test order (e.g. 2,1), or all. Enter alone cancels."
             if args.mode == "cycle" else "Enter one driver number, or press Enter to cancel.")
        answer = input().strip()
        if not answer:
            raise ValueError("Cancelled before making changes.")
        if answer == "all" and args.mode == "cycle":
            names = ["all"]
        else:
            tokens = answer.replace(",", " ").split()
            if (not tokens or any(not t.isdecimal() or not 1 <= int(t) <= len(allowed) for t in tokens)
                    or (args.mode == "install" and len(tokens) != 1)):
                raise ValueError("Choose the displayed number for each driver.")
            names = [allowed[int(token) - 1] for token in tokens]
    return catalog.select(options, names)


def label(item):
    option = item["option"]
    return f"{option['package']}={option['version']}" if option else "Remove Ubuntu NVIDIA driver packages"


def show_plan(item, tell):
    tell("\n" + label(item))
    if "plan" not in item:
        tell("  Blocked · " + " ".join(item["reasons"]))
        return
    plan = item["plan"]
    for warning in plan["warnings"]:
        tell("  " + warning)
    if plan["operations"]:
        actions = {"Inst": "Install/update", "Remv": "Remove", "Purg": "Purge"}
        for op, package, version in plan["operations"]:
            if op in actions:
                tell(f"  {actions[op]:14} {package} {version or ''}")
    else:
        tell("  No package changes needed. The current state will be verified.")


def summary(job, tell):
    tell(f"\nDriver job · {job['phase']}\nResults · {job['directory']}/results.json")
    for trial in job["trials"]:
        tell(f"  {trial['status']:16} {label(trial)}")
        for gpu in trial.get("gpus", []):
            tell(f"    {gpu['address']} · {gpu['driver'] or 'unbound'} · NVML {gpu['driver_version'] or 'unavailable'}")
        for reason in trial.get("reasons", []):
            tell("    " + reason)
    if job.get("reason"):
        if not any(job["reason"] in trial.get("reasons", []) for trial in job["trials"]):
            tell(job["reason"])
    if job["phase"] == "awaiting-reboot":
        if job["automatic"]:
            tell("Reboot manually after starting the job. The lab service handles subsequent boots.")
        else:
            tell("Save your work, reboot when safe, then run sudo ./gpu-doctor resume from this directory.")
    if job["phase"] == "finished" and job["mode"] == "cycle":
        tell("The last installed driver remains in place. Use install to return to a passing driver.")


def approve(args, tell, interactive):
    automatic = getattr(args, "auto_reboot", False)
    if args.yes and args.ack_disruption:
        return
    if not interactive or args.yes or args.ack_disruption:
        raise ValueError("Approval needs an interactive console or both --yes and --ack-disruption.")
    tell("\nThis can interrupt display, compute or remote access. Save work and have a recovery console ready.")
    if args.mode == "cycle":
        tell("Approval covers the entire queue. Dependencies and driver removals are recalculated after each boot.")
        tell("The last tested package stays installed, even if validation fails.")
    if args.mode == "uninstall":
        tell("Purge removes the listed driver packages and their package configuration. Keep a working fallback display.")
    if automatic:
        tell("Dedicated lab only. After your first reboot the service may change drivers and reboot for up to six hours.")
    phrase = "CYCLE AND REBOOT" if automatic else args.mode.upper()
    tell(f"Type {phrase} to approve, or press Enter to stop.")
    if input().strip() != phrase:
        raise ValueError("Cancelled before making changes.")


def run(args, probe, detail):
    as_json = getattr(args, "json", False)
    interactive = not as_json and sys.stdin.isatty()
    tell = (lambda _: None) if as_json else detail
    mode = args.mode
    change = mode not in ("drivers", "status") and not getattr(args, "dry_run", False)
    if (change or mode == "status") and os.geteuid() != 0:
        raise ValueError(f"Run sudo ./gpu-doctor {mode} for this operation. Use drivers to inspect without sudo.")
    journal = Journal()
    progress = (lambda _: None) if getattr(args, "quiet", False) else detail
    flow = Workflow(probe, journal, lambda trial: show_plan(trial, tell), progress)

    def output(data, code):
        if as_json:
            print(json.dumps(data, ensure_ascii=True))
        return code

    with recovery_lock() if change else contextlib.nullcontext():
        if mode in ("status", "cancel", "resume"):
            job = journal.read()
            if not job:
                raise ValueError("No saved driver job.")
            if mode == "resume":
                tell("Checking the boot and the previous driver before continuing…")
                job = flow.resume(job, args.service)
            if mode == "cancel":
                job = flow.cancel(job)
                tell("Future steps cancelled. Installed packages and reports are unchanged.")
            summary(job, tell)
            return output(job, outcome(job) if mode == "resume" else 0)

        if change:
            journal.require_idle()
        tell("Checking PCI devices, loaded modules and local Ubuntu packages…")
        report = collect(probe, getattr(args, "expected_gpu", None), candidates=mode != "uninstall")
        options = [] if mode == "uninstall" else catalog.discover(probe, report)
        data = inventory(report, options)
        if mode == "uninstall":
            tell(f"This affects the entire Ubuntu NVIDIA stack across {len(data['gpus'])} detected NVIDIA GPU(s).")
        else:
            menu(data, tell, getattr(args, "show_blocked", False))
        if data["hardware_warnings"]:
            show_warnings(report, data["hardware_warnings"], tell, mode)
        if mode == "drivers":
            if not data["hardware_warnings"] and any(not item["blocked"] for item in options):
                tell("Preview one with sudo ./gpu-doctor install --dry-run")
            return output(data, int(not any(not item["blocked"] for item in options)))
        if mode in ("install", "cycle") and not data["gpus"]:
            raise ValueError("No NVIDIA GPU is visible. Check PCIe detection before installing.")
        choices = requested(args, options, tell, interactive)
        if mode == "cycle":
            tell("\nEach preview uses today's package inventory. Blocked choices will be skipped.")
        trials = preview(probe, report, choices, mode)
        for trial in trials:
            show_plan(trial, tell)
        eligible = any(trial["status"] == "queued" for trial in trials)
        if args.dry_run or not eligible:
            tell("Simulation only. No changes made.")
            return output({"mode": mode, "dry_run": args.dry_run, "trials": trials}, 0 if eligible else 2)
        approve(args, tell, interactive)
        job = flow.start(report, mode, trials, getattr(args, "auto_reboot", False))
        summary(job, tell)
        return output(job, outcome(job))
