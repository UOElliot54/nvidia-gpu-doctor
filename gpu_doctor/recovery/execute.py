"""Run a selected recovery action after authorization and a durable snapshot."""

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path

from gpu_doctor.diagnostics import collect
from gpu_doctor.platforms import apt
from gpu_doctor.probe import Probe
from gpu_doctor.reporting import compare, write_json


# Keep journal fingerprints compatible with reports made before the system reference.
FINGERPRINT_DMI = ("board_vendor", "board_name", "product_name", "bios_vendor", "bios_version", "bios_date")


@contextlib.contextmanager
def recovery_lock():
    fd = os.open("/run/nvidia-gpu-doctor.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def fingerprint(action, report, note):
    host = report["system"]
    pci = report["pci"]["devices"]
    real_action = action.record()
    data = {
        "action": real_action, "kernel": host["kernel"],
        "dmi": {key: host["dmi"].get(key) for key in FINGERPRINT_DMI}, "cmdline": host["cmdline"],
        "secure_boot": host["secure_boot"],
        "pci": {key: {part: dev.get(part) for part in ("vendor", "device", "driver", "ancestors",
                "current_link_speed", "current_link_width", "driver_override")} for key, dev in pci.items()},
        "operator_change": note,
    }
    if action.id != "pci-rescan":
        data["packages"] = {key: row for key, row in report["packages"]["installed"].items()
                            if apt.relevant(key.split(":")[0])}
        data["holds"] = report["packages"]["held"]
        data["module"] = report["kernel"]["info"]
        data["module_config"] = report["kernel"]["modprobe_config"]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def previously_attempted(store, key):
    for folder in store.base.glob("report-*"):
        if folder.is_symlink():
            continue
        try:
            journal = folder / "action.json"
            if journal.is_symlink() or journal.stat().st_uid != os.geteuid():
                continue
            data = json.loads(journal.read_text())
            if data.get("fingerprint") == key and data.get("status") in ("started", "finished"):
                return folder
        except (OSError, ValueError):
            continue
    return None


def reviewed_transaction(probe, argv, expected_packages):
    current = probe.run("repair_dpkg", ["dpkg-query", "-W",
                        "-f=${binary:Package}\\t${db:Status-Status}\\t${Version}\\n"],
                        "Refresh the package rollback inventory", 20)
    holds = probe.run("repair_holds", ["apt-mark", "showhold"], "Refresh package hold evidence")
    if not current.ok or current.truncated or not holds.ok or holds.truncated:
        return None, "Could not verify current package state."
    inventory = apt.parse_installed(current.stdout)
    if inventory != expected_packages:
        return None, "Package state changed since the saved audit. Repeat the audit."
    simulated = apt.simulate(probe, argv)
    transaction, reason = apt.transaction(simulated, inventory, holds.stdout.splitlines())
    if transaction is not None:
        for row in transaction["install"]:
            if row["old_version"] and row["old_version"] != row["version"]:
                check = probe.run("compare_deb_version_" + row["package"],
                                  ["dpkg", "--compare-versions", row["version"], "ge", row["old_version"]],
                                  "Verify the proposed package is not a downgrade")
                if not check.ok:
                    return None, "APT proposes a downgrade or package-version comparison failed."
    return transaction, reason


def run_action(action, before, store, authorize, note=None, runner=Probe, collector=collect):
    """Caller holds the host lock. The runner and collector can be replaced in tests."""
    key = fingerprint(action, before, note)
    state = {"action": action.id, "fingerprint": key, "status": "withheld", "change_note": note}
    before["recovery"] = state
    store.write(before)
    earlier = previously_attempted(store, key)
    if earlier:
        state["outcome"] = f"This action already ran or began with matching settings in {earlier.name}."
        store.write(before)
        return before

    commands = [[str(store.path / "initramfs.before") if arg == "@backup" else arg for arg in cmd]
                for cmd in action.commands]
    probe = runner()
    state["commands"] = commands

    def finish(message, status="withheld"):
        state["status"] = status
        state["outcome"] = message
        before["commands"].update(probe.results)
        store.write(before)
        return before

    if action.apt:
        inventory = before["packages"]["installed"]
        if not before["packages"]["inventory_complete"]:
            return finish("The required package inventory is incomplete.")
        transaction, problem = reviewed_transaction(probe, commands[0], inventory)
        if problem:
            return finish(problem)
        state["apt_transaction"] = transaction
        if not transaction["operations"]:
            return finish("APT simulation found no package changes.")
    if not authorize(action, state):
        return finish("Authorization was not granted.")
    if action.apt:
        transaction, problem = reviewed_transaction(probe, commands[0], inventory)
        if problem or transaction != state["apt_transaction"]:
            return finish(problem or "APT simulation changed after approval.")

    before["commands"].update(probe.results)
    write_json(store.path / "before.json", before)
    state["status"] = "started"
    write_json(store.path / "action.json", state)
    store.write(before)
    result = None
    for index, cmd in enumerate(commands):
        result = probe.run(f"repair_{index}", cmd, action.reason, 900 if action.risk == "disruptive" else 45,
                           live=True, stdin=action.stdin)
        before["commands"].update(probe.results)
        state["last_command"] = result.record()
        write_json(store.path / "action.json", state)
        if not result.ok:
            break
    if result and not result.ok and action.id == "rebuild-initramfs" and (store.path / "initramfs.before").is_file():
        # Only restore a completed backup after the update command itself failed.
        backup_result = probe.results.get("repair_0", {})
        if backup_result.get("status") == "ok" and "repair_1" in probe.results:
            initrd = f"/boot/initrd.img-{before['system']['kernel']}"
            staged = initrd + ".gpu-doctor-restore"
            if not Path(staged).exists() and not Path(staged).is_symlink():
                rollback = probe.run("restore_initramfs_copy",
                                     ["cp", "--preserve=mode,ownership,timestamps", "--",
                                      str(store.path / "initramfs.before"), staged], "Stage the original initramfs", 120)
                if rollback.ok:
                    probe.run("restore_initramfs_move", ["mv", "-T", "--", staged, initrd],
                              "Atomically restore the original initramfs", 30)
    if action.apt and result and not result.ok:
        probe.run("repair_dpkg_audit", ["dpkg", "--audit"], "Check for partial package installation", 30)
    state["status"] = "finished"
    state["command_status"] = result.status if result else None
    write_json(store.path / "action.json", state)
    before["commands"].update(probe.results)
    store.write(before)

    after = collector(runner(), before["expected_gpu"], before["operator_port"], candidates=False)
    delta = compare(before, after)
    before["comparison"] = delta
    before["after"] = {"timestamp": after["timestamp"], "findings": after["findings"], "checks": after["checks"]}
    write_json(store.path / "after.json", after)
    changes = delta["nvidia_gpu_added"] or delta["nvidia_management_new"]
    # Some steps remove a prerequisite fault without restoring GPU visibility.
    resolved = set(delta["findings"][0]) - set(delta["findings"][1])
    evidence = bool(changes or resolved & {"KERNEL_HEADERS_MISSING", "DKMS_BUILD_FAILED", "MODULE_NOT_FOUND",
                                           "MODULE_KERNEL_MISMATCH", "DRIVER_LIBRARY_MISMATCH",
                                           "PACKAGE_DEPENDENCIES_BROKEN", "NVIDIA_SMI_MISSING"})
    state["improved"] = evidence
    state["outcome"] = (f"Result {state['command_status']}. " +
                        ("Post-checks show improved evidence. Review the remaining findings."
                         if evidence else "Post-checks show no verified improvement. Use the updated findings before retrying."))
    write_json(store.path / "action.json", state)
    store.write(before)
    return before
