"""Classify positive findings and expose uncertainty for untested layers."""

import re


def assess(report):
    pci, kernel, nv, apt = (report[key] for key in ("pci", "kernel", "nvidia", "packages"))
    gpu = {bdf: pci["gpus"][bdf] for bdf in nv["gpu_models"]}
    visible = nv["visible_gpus"]
    current = [event for event in report["events"] if event["boot"] == "current"]
    findings = []

    def add(code, evidence, action, repairable, confidence="high", *, contradictory=(), uncertainty=(), addresses=()):
        findings.append({"code": code, "evidence": list(evidence), "next_action": action,
                         "software_repairable": repairable, "confidence": confidence,
                         "contradictory_evidence": list(contradictory), "uncertainties": list(uncertainty),
                         "addresses": list(addresses)})

    def matches(kind, associated=False):
        return [item["message"] for item in current if kind in item["kinds"]
                and (not associated or item["associated_addresses"])]

    if not gpu:
        if pci["complete"]:
            found = pci["nvidia_functions"]
            evidence = ["PCI inventory contains no NVIDIA GPU function." if found else
                        "PCI inventory contains no NVIDIA vendor 10de function."]
            evidence.extend(matches("no_gpu")[:4])
            if kernel["module_present"] is True:
                evidence.append("The NVIDIA module exists for the running kernel.")
            add("PCI_ENUMERATION_MISSING", evidence,
                "Compare a documented slot and a known-good installed kernel. Check firmware slot settings and link evidence.",
                None, confidence="medium" if visible else "high",
                contradictory=(["NVIDIA non-GPU functions: " + ", ".join(found)] if found else [])
                + (["NVML returned GPU addresses: " + ", ".join(visible)] if visible else []),
                uncertainty=["The primary slot mapping and electrical link may be unknown.",
                             "Firmware, kernel behavior, slot, seating and auxiliary power remain possible."])
        else:
            add("INCONCLUSIVE", ["PCI discovery did not provide a usable inventory."],
                "Collect readable PCI sysfs or install pciutils and repeat the audit.", None, "low")

    if gpu and nv.get("expected_presence") is False:
        add("EXPECTED_GPU_NOT_OBSERVED", ["The observed NVIDIA GPU models do not match the requested model."],
            "Check the missing card's PCIe path while preserving the other GPUs.", None,
            uncertainty=["Confirm device names and slot mapping before changing GPU drivers."])

    if matches("pci_link", True):
        add("PCI_LINK_FAILURE_SUSPECTED", matches("pci_link", True)[:6],
            "Check the associated slot and compare cold-boot snapshots across a single kernel or BIOS change.", None, "medium",
            uncertainty=["The address identifies a port or endpoint, and the physical cause remains unknown."])
    if matches("pci_resource", True):
        add("PCI_RESOURCE_ALLOCATION_FAILURE", matches("pci_resource", True)[:6],
            "Review firmware resource windows, Above 4G Decoding and BAR allocation for the associated path.", True,
            uncertainty=["The message may refer to one BAR or bridge window only."])
    if matches("pci_link") and not matches("pci_link", True) and findings:
        findings[0]["uncertainties"].append("Link errors on other or unmapped addresses do not establish a GPU link fault.")
    lost = [event["message"] for event in current if ("gpu_lost" in event["kinds"] or event["xid"] == 79)
            and set(event["addresses"]) - set(gpu)]
    if lost:
        add("GPU_DISAPPEARED", lost[:6],
            "Compare the boot log address with a prior snapshot and check whether the device is absent now.", None, "medium",
            uncertainty=["The event can also describe a device still enumerated at a different address."])

    hidden = sorted(set(gpu) - set(visible))
    alternate = {bdf: gpu[bdf].get("driver") for bdf in hidden if gpu[bdf].get("driver") not in ("nvidia", None)}
    if any(driver == "nouveau" for driver in alternate.values()):
        add("NOUVEAU_DRIVER_CONFLICT", ["Nouveau holds the PCI function."],
            "Decide whether to migrate from Nouveau in a maintenance window with console access.", True,
            addresses=[bdf for bdf, driver in alternate.items() if driver == "nouveau"])
    for bdf, driver in alternate.items():
        if driver != "nouveau":
            add("UNEXPECTED_DRIVER_BINDING", [f"{bdf} is bound to {driver}."],
                "Check whether passthrough or another binding is intentional.", None, addresses=[bdf])
    unbound = [bdf for bdf in hidden if not gpu[bdf].get("driver")]
    if unbound:
        add("GPU_UNBOUND", ["PCI inventory contains an NVIDIA GPU with no kernel driver binding."],
            "Check module availability, signing, or configuration before attempting a module load.", True, addresses=unbound)
    if hidden and nv["module_flavor"] == "proprietary" and any(
        nv["gpu_models"][bdf]["requires_open_module"] for bdf in hidden
    ):
        add("BLACKWELL_REQUIRES_OPEN_MODULE", ["The GPU is Blackwell and the NVIDIA module is proprietary."],
            "Select an Ubuntu open-module package that supports all installed GPUs.", True, addresses=hidden)
    installed_driver = any(re.match(r"(nvidia-(?:driver|headless|dkms)|linux-modules-nvidia)-", name) and
                           data["status"] == "installed" for name, data in apt["installed"].items())
    dkms_lines = (kernel["dkms"] or "").splitlines()
    has_dkms = any(line.lower().startswith("nvidia") for line in dkms_lines) or any(
        name.startswith(("nvidia-dkms-", "nvidia-headless-")) and not name.startswith("nvidia-headless-no-dkms-")
        and data["status"] == "installed" for name, data in apt["installed"].items()
    )
    if hidden and kernel["module_present"] is False:
        add("MODULE_NOT_FOUND", ["modinfo could not find nvidia for the running kernel."],
            "Check matching signed precompiled modules or a DKMS installation for this kernel.", True)
        if apt["inventory_complete"] and not installed_driver and not has_dkms:
            add("DRIVER_NOT_INSTALLED", ["No installed Ubuntu NVIDIA driver/module package and no module file were found."],
                "Choose a compatible Ubuntu package and review an installation simulation.", True)
    if has_dkms and kernel["headers"] is False:
        add("KERNEL_HEADERS_MISSING", ["DKMS is in use and the running kernel build link lacks its header tree."],
            "Check APT for matching headers if a DKMS build is needed.", True,
            contradictory=["The running-kernel module already exists."] if kernel["module_present"] else [])
    build_errors = [path for path, log in kernel["dkms_log_tails"].items() if re.search(
        r"(?:fatal error:|make(?:\[\d+\])?: \*\*\*|Error! Bad return status)", log, re.I
    )]
    dkms_present = any(report["system"]["kernel"] in line and re.search(r":\s+installed\b", line)
                       for line in dkms_lines if line.lower().startswith("nvidia"))
    if has_dkms and build_errors and not dkms_present and kernel["module_present"] is not True:
        add("DKMS_BUILD_FAILED", ["Compilation errors appear in " + path for path in build_errors],
            "Check the log's kernel and branch, then repair headers or use compatible precompiled modules.", True, "medium",
            uncertainty=["Retained build logs may be from a different kernel or an earlier attempt."])
    vermagic = next(iter(kernel["info"].get("vermagic", [])), "").split()
    if hidden and ((vermagic and vermagic[0] != report["system"]["kernel"]) or matches("vermagic")):
        add("MODULE_KERNEL_MISMATCH", matches("vermagic") or [f"Module vermagic reports {vermagic[0]}."],
            "Reinstall or rebuild modules for the running kernel.", True)
    rejection = [message for message in matches("signature_reject") if "nvidia" in message.lower() or
                 "unsigned module" in message.lower()]
    if hidden and rejection and "nvidia" not in (kernel["loaded"] or []):
        add("MODULE_SIGNATURE_REJECTED", rejection,
            "Verify enforcement and use signed Ubuntu modules or an enrolled DKMS signing key.", True, "medium",
            uncertainty=["Generic kernel rejection messages may refer to another module."])
    if matches("signature_warning") and (hidden or not gpu):
        add("MODULE_SIGNATURE_WARNING", matches("signature_warning")[:4],
            "Check signing enforcement and look for an actual rejection.", None,
            contradictory=["A taint message alone does not demonstrate rejection."])
    if gpu and (nv["version_mismatch"] or (hidden and matches("mismatch"))):
        add("DRIVER_LIBRARY_MISMATCH", matches("mismatch")[:4] or [nv["smi_diagnostic"]],
            "Compare the loaded and on-disk module versions with NVIDIA userspace packages.", True)
    if hidden:
        gsp = [event["message"] for event in current if ("gsp" in event["kinds"] or event["xid"] in (119, 120))
               and (event["associated_addresses"] or (len(gpu) == 1 and not event["addresses"]))]
        if gsp:
            add("GSP_FIRMWARE_FAILURE", gsp[:6],
                "Identify the precise firmware error and verify matching driver and firmware versions.", True, "medium",
                uncertainty=["A firmware timeout does not establish that a package is missing."], addresses=hidden)
        initialization = [bdf for bdf in hidden if gpu[bdf].get("driver") == "nvidia"]
        if initialization and (nv["smi_status"] not in ("missing", "permission", "timeout", "interrupted") or matches("init")):
            add("GPU_INITIALIZATION_FAILED", matches("init")[:6] or
                ["A GPU is bound to nvidia and missing from the NVML device list."],
                "Check address-scoped kernel messages, GSP and userspace compatibility.", None, "medium",
                addresses=initialization)
        if kernel["module_present"] and kernel["loaded"] is not None and "nvidia" not in kernel["loaded"]:
            load_errors = [msg for msg in matches("init") if "nvidia" in msg.lower() or "nvrm" in msg.lower()]
            if load_errors:
                add("MODULE_LOAD_FAILED", load_errors[:6], "Check the module initialization error before retrying.", True,
                    "medium")
    if gpu and nv["smi_status"] == "missing":
        add("NVIDIA_SMI_MISSING", ["nvidia-smi is unavailable."],
            "Install NVIDIA utilities matching the driver branch.", True)
    runtime_errors = [event["message"] for event in current if event["associated_addresses"] and event["xid"]]
    if runtime_errors:
        add("GPU_RUNTIME_FAILURE", runtime_errors[:8],
            "Look up each Xid and correlate its timestamp with the workload and affected GPU.", None, "medium",
            contradictory=["NVML currently lists " + ", ".join(visible)] if visible else [],
            uncertainty=["A previous error in this boot can persist in logs after the GPU recovers."])
    if apt["dependencies_ok"] is False:
        add("PACKAGE_DEPENDENCIES_BROKEN", ["APT detected unmet dependencies or an interrupted dpkg operation."],
            "Review the package audit and simulate any repair before applying it.", True)
    if not findings and gpu and report["expected_gpu"] and nv.get("expected_presence") is None:
        add("INCONCLUSIVE", ["The requested GPU model could not be matched to a known PCI or NVML identity."],
            "Verify the device ID against NVIDIA's supported-chip list and identify the target slot.", None, "low")
    if not findings and gpu and not hidden and nv["smi_status"] == "ok" and set(visible) == set(gpu) and all(
        device.get("driver") == "nvidia" for device in gpu.values()
    ):
        add("HEALTHY", ["Every enumerated NVIDIA GPU is bound to NVIDIA and visible through NVML."],
            "Use your normal workload to verify compute if required.", False,
            uncertainty=["Management validation does not exercise CUDA, graphics, or sustained load."])
    if not findings:
        add("INCONCLUSIVE", ["The evidence does not establish why a GPU could not be validated."],
            "Review unavailable commands, permissions and kernel logs.", None, "low")
    return findings


def checks(report):
    nv, pci, packages = (report[key] for key in ("nvidia", "pci", "packages"))
    expected = set(nv["gpu_models"])
    missing = expected - set(nv["visible_gpus"])
    runtime_status = (
        "NOT TESTED" if not expected or nv["smi_status"] in ("missing", "permission", "timeout", "interrupted")
        else "FAIL" if missing or nv["smi_status"] != "ok"
        or any(pci["gpus"][bdf].get("driver") != "nvidia" for bdf in expected) else "PASS"
    )
    package_status = {True: "PASS", False: "FAIL", None: "NOT TESTED"}[packages["dependencies_ok"]]
    return [
        {"check": "NVIDIA PCIe discovery", "status": "PASS" if expected else "FAIL" if pci["complete"] else "INCONCLUSIVE"},
        {"check": "NVIDIA management per GPU", "status": runtime_status, "missing_addresses": sorted(missing)},
        {"check": "Expected GPU model", "status": {True: "PASS", False: "FAIL", None: "NOT TESTED"}[
            nv.get("expected_presence")]},
        {"check": "APT dependencies", "status": package_status},
        {"check": "Current kernel logs", "status": "PASS" if report["logs"]["current"] else "NOT TESTED"},
        {"check": "Previous boot logs", "status": "PASS" if report["logs"]["previous"] else "NOT TESTED"},
        {"check": "CUDA workload and stress validation", "status": "NOT TESTED"},
    ]
