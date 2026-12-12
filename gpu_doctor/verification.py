"""Judge an exact driver trial using a fresh audit, without loading or exercising the GPU."""

import re

from gpu_doctor.knowledge.blackwell import module_flavor


def hazards(report):
    """Stop a trial on current GPU or upstream PCIe faults. Omit raw log text."""
    reasons = set()
    details = report["commands"].get("nvidia_details", {}).get("stdout", "")
    if re.search(r"^\s*(?:(?:SW|HW) Thermal|HW Power Brake) Slowdown\s*:\s*Active\s*$", details, re.M):
        reasons.add("NVIDIA reports active thermal or power brake throttling. Check cooling and power first.")
    for event in report["events"]:
        if event["boot"] != "current":
            continue
        kinds = set(event["kinds"])
        path = ", ".join(event["associated_addresses"])
        # Missing firmware can be the reason for installing a driver in the first place.
        stalled = "gsp" in kinds and re.search(r"timed? out|timeout|watchdog", event["message"], re.I)
        # A lost device may already be absent from the current PCI inventory.
        if "gpu_lost" in kinds or event["xid"] == 79:
            reasons.add(f"{path or 'NVIDIA GPU'} fell off the PCIe bus (Xid 79 or bus loss).")
        if not path:
            if not event["addresses"] and stalled and "NVRM" in event["message"]:
                reasons.add("NVIDIA reported a GSP firmware timeout without a device address.")
            continue
        if event["xid"] is not None:
            reasons.add(f"{path} reported NVIDIA Xid {event['xid']}.")
        if stalled:
            reasons.add(f"{path} reported a GSP firmware timeout.")
        if "pci_link" in kinds:
            reasons.add(f"{path} reported a PCIe link failure this boot.")
        if "pci_resource" in kinds:
            resource = f"VF BAR {event['vf_bar']}" if "vf_bar" in event else "PCI resource"
            reasons.add(f"{path} reported a {resource} allocation failure this boot. "
                        "No matching recovery was confirmed.")
        # Linux also logs AER initialization and corrected errors on healthy boots.
        if "aer" in kinds and re.search(r"uncorrected|uncorrectable|fatal|containment event", event["message"], re.I):
            reasons.add(f"{path} reported an uncorrected PCIe error.")
    for address, device in report["pci"]["gpus"].items():
        if device["vendor"] == "0x10de" and any(
            re.search(r"\b[1-9]\d*\s*$", device.get(counter) or "", re.M)
            for counter in ("aer_dev_nonfatal", "aer_dev_fatal")
        ):
            reasons.add(f"{address} has nonzero uncorrected PCIe error counters.")
    return sorted(reasons)


def _status(failures, unknown):
    # Incomplete evidence must stop automation, even if a separate check failed.
    if unknown:
        return "inconclusive"
    return "fail" if failures else "pass"


def _gpu_checks(report, devices, version, failures, unknown):
    pci, nv = report["pci"], report["nvidia"]
    current = {bdf: dev for bdf, dev in pci["gpus"].items() if dev["vendor"] == "0x10de"}
    visible = nv["visible_gpus"]
    query = report["commands"]["nvidia_smi"]
    status = nv["smi_status"]
    if not devices or not pci["complete"] or not all(re.fullmatch(r"0x[0-9a-f]{4}", value or "")
                                                       for value in devices.values()):
        unknown.append("The original or current PCI inventory is incomplete.")
    if status != "ok":
        (failures if status == "failed" else unknown).append(f"nvidia-smi query status was {status}.")
    elif query["truncated"] or sum(bool(line.strip()) for line in query["stdout"].splitlines()) != len(visible):
        unknown.append("nvidia-smi returned truncated, duplicate or unrecognized rows.")
    if nv["version_mismatch"]:
        failures.append("NVML reported a driver/library mismatch.")

    rows = []
    for address in sorted(set(devices) | set(current) | set(visible)):
        dev = current.get(address, {})
        value = visible.get(address, {}).get("driver_version")
        runtime = value if re.fullmatch(r"\d+(?:\.\d+)+", value or "") else None
        errors = []
        if devices and address not in devices:
            errors.append("Unexpected NVIDIA GPU address.")
        if not dev and pci["complete"]:
            errors.append("NVIDIA GPU missing from PCI.")
        if dev and address in devices and dev.get("device") != devices[address]:
            errors.append("PCI device ID changed.")
        if dev and dev.get("driver") != "nvidia":
            errors.append("The GPU is not bound to nvidia.")
        if status == "ok" and not query["truncated"]:
            if address not in visible:
                errors.append("NVML did not list this GPU.")
            elif runtime != version:
                errors.append(f"NVML did not report driver {version}.")
        failures.extend(f"{address} — {error}" for error in errors)
        rows.append({"address": address, "device": dev.get("device"), "driver": dev.get("driver"),
                     "nvml": address in visible, "driver_version": runtime,
                     "status": _status(errors or status == "failed", unknown)})
    return rows


def check(report, option, devices):
    """Verify the exact installed package, loaded module and NVML result for every original BDF."""
    name, candidate = option["package"], option["version"]
    package = re.fullmatch(r"nvidia-driver-(\d+)(?:-server)?(-open)?", name)
    upstream = re.fullmatch(r"(?:\d+:)?(\d+(?:\.\d+)+)(?:-[\w.+~-]+)?", candidate)
    if not package or not upstream or package[1] != upstream[1].split(".")[0]:
        raise ValueError("The requested NVIDIA package and driver version must identify the same branch.")
    version = upstream[1]
    expected = "open" if package[2] else "proprietary"
    kernel, apt = report["kernel"], report["packages"]
    failures, unknown = hazards(report), []
    rows = _gpu_checks(report, devices, version, failures, unknown)

    if not apt["inventory_complete"]:
        unknown.append("Cannot verify the installed package inventory.")
    else:
        installed = apt["installed"].get(name, {})
        if installed.get("status") != "installed" or installed.get("version") != candidate:
            failures.append(f"{name}={candidate} is not fully installed.")
    if apt["dependencies_ok"] is False or apt["apt_interrupted"]:
        failures.append("APT has unresolved dependencies or an interrupted transaction.")
    elif apt["dependencies_ok"] is None:
        unknown.append("APT dependency health is unknown.")

    # modinfo describes a file on disk. A stale module may still be loaded.
    flavor = module_flavor({}, kernel["loaded_driver_description"])
    loaded = kernel["loaded_version"]
    if kernel["loaded"] is not None and "nvidia" not in kernel["loaded"]:
        failures.append("The nvidia kernel module is not loaded.")
    elif not loaded or not flavor:
        unknown.append("Cannot identify the loaded NVIDIA module version and flavor.")
    elif loaded != version or flavor != expected:
        failures.append(f"Expected the {expected} module {version}, found {flavor} {loaded}.")
    if kernel["module_present"] is False:
        failures.append("The NVIDIA module is missing on disk for this kernel.")
    elif kernel["module_present"] is None:
        unknown.append("Cannot inspect the NVIDIA module on disk.")
    elif kernel["info"].get("version") != [version] or module_flavor(kernel["info"]) != expected:
        failures.append(f"The module on disk does not match the {expected} driver {version}.")
    if expected != "open" and any(model["requires_open_module"] for model in report["nvidia"]["gpu_models"].values()):
        failures.append("At least one detected GPU requires the open kernel module.")

    commands = report["commands"]
    if not report["logs"]["current"] or any(commands.get(key, {}).get("truncated") for key in ("kernel_current", "dmesg")):
        unknown.append("Current kernel logs are unavailable or truncated.")
    return {"status": _status(failures, unknown), "reasons": failures + unknown, "gpus": rows,
            "loaded_version": loaded, "module_flavor": flavor, "kernel": report["system"]["kernel"],
            "timestamp": report["timestamp"]}
