"""Evidence-gated, explicit recovery proposals."""

import re
from dataclasses import asdict, dataclass

from gpu_doctor.platforms.apt import APT, REQUEST


@dataclass(frozen=True)
class Action:
    id: str
    reason: str
    side_effects: str
    commands: list[list[str]]
    risk: str = "confirm"
    apt: bool = False
    stdin: str | None = None

    def record(self):
        return asdict(self)


def supported(report):
    distro = report["system"]["distro"]
    return distro.get("ID") == "ubuntu" and distro.get("VERSION_ID") in ("24.04", "26.04") and (
        report["system"]["virtualization"] == "none"
    )


def apt_action(action_id, reason, packages, fix=False, reinstall=False):
    command = [*APT, "--no-remove", "-y"]
    if fix:
        command.append("--fix-broken")
    if reinstall:
        command.append("--reinstall")
    command.extend(["install", *packages])
    return Action(action_id, reason, "APT can install, upgrade or configure packages and run maintainer scripts. "
                  "Display/compute availability may change. A later reboot may be necessary.",
                  [command], "disruptive", apt=True)


def exact_package(apt, package):
    candidate = apt["policy"].get(package, {}).get("candidate")
    if not REQUEST.fullmatch(package) or not candidate or not re.fullmatch(r"[0-9][A-Za-z0-9.+:~\-]*", candidate):
        raise ValueError(f"No usable candidate for package {package!r} in the local APT cache.")
    return f"{package}={candidate}"


def proposed(report, requested=(), rebuild_initramfs=False, rescan_tried=False):
    actions = []
    notes = []
    codes = {item["code"] for item in report["findings"]}
    pci, nv, mod, apt = (report[key] for key in ("pci", "nvidia", "kernel", "packages"))
    host = report["system"]
    target = nv["gpu_models"]
    if not supported(report):
        return actions, ["Automatic changes require verified bare-metal Ubuntu 24.04 or 26.04."]

    if not target:
        if nv["visible_gpus"]:
            return actions, ["PCI and NVML inventories disagree. Repeat the audit before changing the system."]
        if "PCI_ENUMERATION_MISSING" in codes:
            if rescan_tried:
                notes.append("A global rescan already failed. Compare a known-good installed kernel or one BIOS setting.")
            else:
                notes.append("Use a verified primary-slot root port if known. Rescanning cannot bring up an electrically inactive link.")
                port = report["operator_port"]
                if port and port not in pci["bridges"]:
                    notes.append("The supplied PCIe port is not an enumerated bridge. Rescan is withheld.")
                else:
                    path = f"/sys/bus/pci/devices/{port}/rescan" if port else "/sys/bus/pci/rescan"
                    description = ("Rescan the verified bridge's upstream bus and its children."
                                   if port else "Ask Linux to discover PCI functions on all buses.")
                    actions.append(Action("pci-rescan", description,
                                          "New PCI functions may bind automatically and affect connected devices.",
                                          [["tee", path]], "disruptive", stdin="1\n"))
            notes.append("NVIDIA package and module changes are gated on an enumerated NVIDIA GPU.")
        else:
            notes.append("PCI inventory is inconclusive. Restore visibility before attempting a repair.")
        return actions, notes

    if report.get("expected_gpu") and nv.get("expected_presence") is not True:
        return actions, ["Verify the expected GPU and its PCI slot before system-wide driver changes."]

    blocked = codes & {"MODULE_SIGNATURE_REJECTED", "MODULE_KERNEL_MISMATCH", "BLACKWELL_REQUIRES_OPEN_MODULE",
                       "PCI_RESOURCE_ALLOCATION_FAILURE"}
    loaded = mod["loaded"]
    unbound = [bdf for bdf in target if pci["gpus"][bdf].get("driver") is None]
    displayed = any(pci["gpus"][bdf].get("boot_vga") != "0" for bdf in unbound)
    idle_headless = not displayed and not host["remote_ssh"] and len(target) == 1
    if (unbound and mod["module_present"] and loaded is not None and "nvidia" not in loaded
            and not blocked and not mod["driver_overrides"] and mod["load_preview_safe"]
            and not any(pci["gpus"][bdf].get("driver_override") not in (None, "", "(null)") for bdf in unbound)):
        actions.append(Action("load-module", "An enumerated GPU is unbound and the NVIDIA module exists.",
                              "The NVIDIA module may claim display devices or initialize hardware.",
                              [["modprobe", "nvidia"]], "low" if idle_headless else "disruptive"))
    elif unbound and mod["module_present"] and (mod["driver_overrides"] or not mod["load_preview_safe"]):
        notes.append("The module insertion preview failed or showed an install hook. Inspect it manually.")
    if apt["apt_interrupted"]:
        notes.append("dpkg reports an interrupted transaction. Review dpkg --audit and finish configuring it from a console.")
    elif "PACKAGE_DEPENDENCIES_BROKEN" in codes and apt["inventory_complete"]:
        actions.append(apt_action("fix-dependencies", "APT found broken dependencies.", [], fix=True))
    if "KERNEL_HEADERS_MISSING" in codes and mod["module_present"] is not True:
        package = apt["header_package"]
        if apt["policy"].get(package, {}).get("candidate"):
            actions.append(apt_action("install-headers", "DKMS needs matching headers.", [exact_package(apt, package)]))
        else:
            notes.append("Matching running-kernel headers are absent from the local APT cache.")

    if (codes & {"DKMS_BUILD_FAILED", "MODULE_NOT_FOUND", "MODULE_KERNEL_MISMATCH"} and mod["headers"]
            and mod["dkms"] is not None and re.search(r"^nvidia[/,]", mod["dkms"], re.M)
            and (loaded is not None and "nvidia" not in loaded)):
        release = host["kernel"]
        # An already-installed but stale module is replaced through a reviewed package transaction.
        if not re.search(rf"^nvidia[/,].*,\s*{re.escape(release)}\s*,.*:\s*installed", mod["dkms"], re.M):
            modules = sorted(set(re.findall(r"^nvidia(?:/|,\s*)([0-9]+(?:\.[0-9]+)+)(?=[:,\s])",
                                            mod["dkms"], re.M)))
            for version in modules if len(modules) == 1 else ():
                actions.append(Action("rebuild-dkms", "NVIDIA DKMS is registered and matching headers are present.",
                                      "Compiles and installs the selected running-kernel module and may run DKMS hooks.",
                                      [["dkms", "install", "-m", "nvidia", "-v", version, "-k", release],
                                       ["depmod", "-a", release]], "disruptive"))
    field_version = next(iter(mod["info"].get("version", [])), "")
    if not requested and ("DRIVER_LIBRARY_MISMATCH" in codes or "NVIDIA_SMI_MISSING" in codes):
        if mod["loaded_version"] and field_version and mod["loaded_version"] != field_version:
            notes.append("The loaded module differs from the on-disk version. Validate after a planned reboot.")
        elif re.fullmatch(r"\d+\.\d+(?:\.\d+)*", field_version):
            branch = field_version.split(".")[0]
            utilities = [name for name in (f"nvidia-utils-{branch}", f"nvidia-utils-{branch}-server")
                         if apt["driver_candidates"].get(name, {}).get("resolved_packages") == [name]
                         and apt["policy"][name]["candidate"].split(":")[-1].split("-", 1)[0] == field_version]
            installed_utils = [name for name in utilities if apt["installed"].get(name, {}).get("status") == "installed"]
            choices = installed_utils or utilities
            if len(choices) == 1:
                actions.append(apt_action("match-userspace", "A utilities candidate matches the installed module version.",
                                          [exact_package(apt, choices[0])],
                                          reinstall="DRIVER_LIBRARY_MISMATCH" in codes and bool(installed_utils)))

    if requested:
        if apt["apt_interrupted"] or not apt["inventory_complete"]:
            raise ValueError("Package state must be readable and free of an interrupted dpkg operation.")
        blackwell = any(model["requires_open_module"] for model in target.values())
        for name in requested:
            if not REQUEST.fullmatch(name):
                raise ValueError(f"Package {name!r} is outside the supported recovery package set.")
            if blackwell and name.startswith(("nvidia-driver-", "nvidia-headless-", "nvidia-dkms-",
                                              "linux-modules-nvidia-")) and "-open" not in name:
                raise ValueError("Select open NVIDIA kernel modules for Blackwell.")
            if name.startswith(("nvidia-driver-", "nvidia-headless-", "nvidia-dkms-", "linux-modules-nvidia-")):
                raise ValueError("Use gpu-doctor install for a complete, hardware-matched driver installation.")
            status = apt["driver_candidates"].get(name)
            if status and status["has_modaliases"] and not set(target) <= set(status["matching_pci_devices"]):
                raise ValueError(f"APT hardware aliases for {name!r} do not match every NVIDIA PCI device.")
            if status and (status["transitional"] or len(status["actual_branches"]) != 1):
                raise ValueError(f"Select a resolved non-transitional package for {name!r}.")
        actions.append(apt_action("install-packages",
                                  "Operator selected compatible NVIDIA packages or matching kernel headers.",
                                  [exact_package(apt, name) for name in requested]))

    if rebuild_initramfs:
        initrd = f"/boot/initrd.img-{host['kernel']}"
        if ("NOUVEAU_DRIVER_CONFLICT" not in codes or
                "blacklist nouveau" not in mod["modprobe_config"] or "initramfs" not in report["commands"]):
            raise ValueError("Initramfs rebuild needs Nouveau binding, an existing blacklist, and initramfs evidence.")
        actions.append(Action("rebuild-initramfs",
                              "Operator verified an existing Nouveau blacklist needs to be applied to the initramfs.",
                              "Rewrites the running kernel's initramfs after preserving a copy. Affects a later boot.",
                              [["cp", "--preserve=mode,ownership,timestamps", "--", initrd, "@backup"],
                               ["update-initramfs", "-u", "-k", host["kernel"]]], "disruptive"))
    if "NOUVEAU_DRIVER_CONFLICT" in codes:
        notes.append("Review the active boot policy from a console. This utility does not unload or unbind Nouveau.")
    if "GSP_FIRMWARE_FAILURE" in codes:
        notes.append("Check exact firmware files and driver version before using --package to select a firmware package.")
    notes.append("Use one action at a time, then generate a fresh plan from the resulting state.")
    return actions, notes
