"""Terminal entry point. Audit is the default."""

import argparse
import contextlib
import json
import os
import re
import shlex
import sys
from pathlib import Path

from gpu_doctor import __version__, driver_cli
from gpu_doctor.diagnostics import collect
from gpu_doctor.diagnostics.pci import BDF, normalize
from gpu_doctor.diagnostics.system import system
from gpu_doctor.journal import Journal
from gpu_doctor.platforms.apt import simulate, transaction
from gpu_doctor.probe import Probe
from gpu_doctor.recovery.execute import recovery_lock, run_action
from gpu_doctor.recovery.plan import proposed
from gpu_doctor.reporting import Store, compare, public, read_report, write_json
from gpu_doctor.reporting.system_info import reference_rows, system_reference


def common(parser):
    parser.add_argument("--expected-gpu", default=argparse.SUPPRESS, metavar="MODEL", help="Expected NVIDIA model")
    parser.add_argument("--pci-port", default=argparse.SUPPRESS, metavar="BDF",
                        help="Bridge address independently mapped to the target slot")
    parser.add_argument("--report-dir", default=argparse.SUPPRESS, metavar="DIR",
                        help="Local report base directory (default ./gpu-doctor-reports)")
    parser.add_argument("--json", default=argparse.SUPPRESS, action="store_true", help="Emit JSON on stdout")
    parser.add_argument("--html", default=argparse.SUPPRESS, action="store_true", help="Also write a standalone HTML report")
    parser.add_argument("--quiet", default=argparse.SUPPRESS, action="store_true", help="Suppress command progress on stderr")


def parser():
    root = argparse.ArgumentParser(allow_abbrev=False,
                                   description="Discover, install and test NVIDIA drivers on Ubuntu. Defaults to audit.")
    root.add_argument("--version", action="version", version=__version__)
    common(root)
    modes = root.add_subparsers(dest="mode")
    driver_cli.add_modes(modes)
    for mode in ("audit", "validate", "plan", "repair"):
        sub = modes.add_parser(mode, help={"audit": "read-only PCI, kernel and driver audit",
                               "validate": "verify PCI, NVIDIA binding and per-GPU NVML",
                               "plan": "preview evidence-supported actions and simulate APT",
                               "repair": "authorize and execute one proposed recovery action"}[mode])
        common(sub)
        if mode in ("plan", "repair"):
            sub.add_argument("--package", action="append", default=[], metavar="NAME",
                             help="Select a utility, firmware or header package (repeatable). Use install for drivers")
            sub.add_argument("--rescan-already-tried", action="store_true", help="Record that a PCI rescan already failed")
            sub.add_argument("--rebuild-initramfs", action="store_true",
                             help="Propose rebuild after independently verifying existing Nouveau blacklist policy")
        if mode == "repair":
            sub.add_argument("--action", metavar="ID", help="Select one action from a new evidence-based plan")
            sub.add_argument("--dry-run", action="store_true", help="Plan only, including APT simulation")
            sub.add_argument("--auto", action="store_true", help="Run at most one applicable low-risk action")
            sub.add_argument("--authorize", metavar="ID", help="Explicitly approve this action in a noninteractive session")
            sub.add_argument("--ack-disruption", action="store_true",
                             help="Separately approve possible connectivity, display or availability impact")
            sub.add_argument("--change-note", metavar="DESCRIPTION",
                             help="Record a real hardware or firmware change that cannot be detected automatically")
    host = modes.add_parser("system", help="show motherboard, BIOS, CPU and kernel details for lookup")
    host.add_argument("--json", default=argparse.SUPPRESS, action="store_true", help="Emit JSON on stdout")
    delta = modes.add_parser("compare", help="compare two local diagnostic reports")
    delta.add_argument("before", type=Path)
    delta.add_argument("after", type=Path)
    delta.add_argument("--json", default=argparse.SUPPRESS, action="store_true")
    export = modes.add_parser("export", help="write a stripped JSON report intended for public sharing")
    export.add_argument("report", type=Path)
    export.add_argument("--output", type=Path)
    return root


def detail(message):
    # Preserve legible output even if a command emits control sequences.
    print(re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", message), file=sys.stderr, flush=True)


def present_plan(actions, notes, stream=detail):
    for note in notes:
        stream(note)
    for action in actions:
        stream(f"\nACTION REQUIRED  {action.id} · {action.risk}\n{action.reason}\n{action.side_effects}")
        for argv in action.commands:
            command = shlex.join(argv)
            if action.stdin:
                command = "printf '1\\n' | " + command
            stream(f"  $ {command}")


def choose(args, actions):
    desired = args.action or args.authorize
    if desired:
        return next((action for action in actions if action.id == desired and
                     (not args.auto or action.risk == "low")), None)
    if args.auto:
        return next((action for action in actions if action.risk == "low"), None)
    if not sys.stdin.isatty() or not actions:
        return None
    detail("Enter an action ID, or press Enter to stop.")
    typed = input().strip()
    return next((action for action in actions if action.id == typed), None)


def authorization(args, host):
    def approve(action, state):
        if state.get("apt_transaction"):
            detail("APT simulation proposes these package operations:")
            for operation, package, version in state["apt_transaction"]["operations"]:
                detail(f"  {operation} {package} {version}")
        for argv in state["commands"]:
            detail(f"  $ {shlex.join(argv)}")
        if args.auto:
            return action.risk == "low"
        if not sys.stdin.isatty() or args.authorize:
            return args.authorize == action.id and (action.risk != "disruptive" or args.ack_disruption)
        detail(f"Type {action.id} to approve this action.")
        if input().strip() != action.id:
            return False
        if action.risk == "disruptive":
            if host["remote_ssh"]:
                detail("SSH detected. This operation can interrupt the session.")
            detail("Type DISRUPTION to approve possible loss of display, connectivity or availability.")
            return input().strip() == "DISRUPTION"
        return True
    return approve


def inspection(args, store):
    quiet = getattr(args, "quiet", False)

    def runner():
        return Probe(None if quiet else detail)

    probe = runner()
    port = getattr(args, "pci_port", None)
    if port and not BDF.fullmatch(port):
        raise ValueError("Use a PCI address such as 0000:00:01.1 for --pci-port.")
    report = collect(probe, getattr(args, "expected_gpu", None), normalize(port) if port else None)
    mode = args.mode or "audit"
    report["mode"] = mode
    if mode in ("plan", "repair"):
        try:
            actions, notes = proposed(report, args.package, args.rebuild_initramfs, args.rescan_already_tried)
        except ValueError as exc:
            report.update(plan=[], plan_notes=[str(exc)])
            store.write(report)
            raise
        report.update(plan=[item.record() for item in actions], plan_notes=notes)
        store.write(report)
        present_plan(actions, notes)
        if mode == "plan" or args.dry_run:
            simulations = {}
            for action in actions:
                if action.apt:
                    raw = simulate(probe, action.commands[0])
                    parsed, problem = transaction(raw, report["packages"]["installed"], report["packages"]["held"])
                    simulations[action.id] = {"transaction": parsed, "blocked": problem, "command": raw.record()}
            report["simulations"] = simulations
        else:
            action = choose(args, actions)
            if action:
                report = run_action(action, report, store, authorization(args, report["system"]),
                                    args.change_note, runner=runner)
            elif args.action or args.authorize:
                report["recovery"] = {"status": "withheld", "action": args.action or args.authorize,
                                      "outcome": "The requested action is not applicable or is ineligible for --auto."}
    store.write(report)
    return report


def main(argv=None):
    args = parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    try:
        if args.mode in driver_cli.MODES:
            return driver_cli.run(args, Probe(), detail)
        if args.mode == "system":
            reference = system_reference(system(Probe()))
            if as_json:
                print(json.dumps(reference, indent=2))
            else:
                for label, value in reference_rows(reference):
                    print(f"{label:20} {value}")
                if reference["bios_searches"]:
                    print("\nBIOS menu searches")
                    for query in reference["bios_searches"]:
                        print(query)
                else:
                    print("\nBIOS menu searches unavailable without a motherboard or system model.")
            return 0
        if args.mode == "compare":
            delta = compare(read_report(args.before), read_report(args.after))
            if as_json:
                print(json.dumps(delta, indent=2))
            else:
                print(f"Before {delta['before']}\nAfter  {delta['after']}")
                for key, value in delta.items():
                    if key not in ("before", "after"):
                        print(key.replace("_", " "), json.dumps(value, ensure_ascii=True))
            return 0
        if args.mode == "export":
            payload = public(read_report(args.report))
            if args.output:
                if args.output.exists() or args.output.is_symlink():
                    raise ValueError("The export destination already exists.")
                write_json(args.output, payload, exclusive=True)
                print(args.output)
            else:
                print(json.dumps(payload, indent=2))
            return 0

        repair = args.mode == "repair" and not args.dry_run
        wants_change = repair and (sys.stdin.isatty() or args.auto or args.action or args.authorize)
        if repair and args.action and args.authorize and args.action != args.authorize:
            raise ValueError("--action and --authorize must name the same action.")
        store = Store(getattr(args, "report_dir", "./gpu-doctor-reports"), getattr(args, "html", False))
        if wants_change and os.geteuid() != 0:
            raise ValueError("Use root to attempt a repair, or add --dry-run to inspect the plan.")
        with recovery_lock() if wants_change else contextlib.nullcontext():
            if wants_change:
                Journal().require_idle()
            report = inspection(args, store)
        if as_json:
            print(json.dumps(report, ensure_ascii=True))
        else:
            for check in report["checks"]:
                print(f"{check['status']:12} {check['check']}")
            print("Finding      " + report["findings"][0]["code"])
            print(report["findings"][0]["next_action"])
            if report.get("recovery"):
                print(report["recovery"].get("outcome", report["recovery"]["status"]))
            print(f"Report       {store.path}")
        if args.mode == "validate":
            return int(report["checks"][1]["status"] != "PASS" or
                       (bool(report["expected_gpu"]) and report["nvidia"]["expected_presence"] is not True))
        if report.get("recovery"):
            state = report["recovery"]
            return int(state.get("command_status") != "ok" or not state.get("improved"))
        return 0
    except BlockingIOError:
        error = "Another recovery is in progress. Run an audit or wait for it to finish."
    except (OSError, ValueError, EOFError, KeyError, TypeError) as exc:
        error = str(exc)
    except KeyboardInterrupt:
        detail("GPU Doctor stopped. Review the latest report directory before retrying.")
        return 130
    if as_json and args.mode in driver_cli.MODES:
        print(json.dumps({"error": error}))
    else:
        detail(f"GPU Doctor: {error}")
    return 2
