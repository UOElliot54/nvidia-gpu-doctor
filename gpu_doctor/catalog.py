"""Match NVIDIA Ubuntu driver metapackages to all enumerated chips.

Discovery is local. ubuntu-drivers supplies recommendations. A package must also
match every card's PCI modalias in the exact candidate selected by APT.
"""

import re

from gpu_doctor.diagnostics.pci import BDF, normalize
from gpu_doctor.knowledge.blackwell import release_issue

DRIVER = re.compile(r"nvidia-driver-([1-9][0-9]{2})(-server)?(-open)?")
VERSION = re.compile(r"(?:[0-9]+:)?([0-9]{3}(?:\.[0-9]{1,8}){1,3})(?:-[A-Za-z0-9.+~\-]+)?")
SUPPORT = {"LTSB": "long-term support", "PB": "production", "NFB": "new features", "Legacy": "legacy"}


def _ubuntu_flags(result, targets):
    """Ignore unrelated devices, built-in drivers and incomplete command output."""
    flags = {}
    if not result.ok or result.truncated:
        return flags
    current = None
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("=="):
            header = re.fullmatch(r"==\s+(.+?)\s+==", line)
            last = header[1].rstrip("/").rsplit("/", 1)[-1] if header else ""
            current = normalize(last) if BDF.fullmatch(last) else None
        elif current in targets:
            driver = re.fullmatch(r"driver\s*:\s*(\S+)\s+-\s+(.+)", line)
            if driver and DRIVER.fullmatch(driver[1]):
                flags.setdefault(driver[1], set()).update(driver[2].split())
    return flags


def _explanation(branch, flavor, server, support):
    track = SUPPORT.get(support)
    label = f"R{branch}" + (f" ({track})" if track else "")
    use = "Server packages for compute workloads" if server else "Desktop packages for displays and graphics"
    module = "an open" if flavor == "open" else "a proprietary"
    return f"{label}. {use}, with {module} NVIDIA kernel module."


def _blocked(report, name, metadata, flags, branch, flavor):
    packages, pci, nv = report["packages"], report["pci"], report["nvidia"]
    if not pci["complete"] or (report.get("expected_gpu") and nv.get("expected_presence") is not True):
        return "Verify the PCI inventory and expected GPU before changing drivers."
    if not packages["catalog_complete"]:
        return "APT driver metadata is incomplete. Refresh package indexes and retry."
    if not metadata:
        return "No matching APT candidate metadata."
    if metadata["transitional"] or metadata["resolved_packages"] != [name]:
        redirects = ", ".join(metadata["resolved_packages"])
        return "Transitional package. " + (f"See {redirects}." if redirects else "Target unavailable.")
    version = VERSION.fullmatch(metadata["candidate"] or "")
    if not version or version[1].split(".")[0] != branch:
        return "APT candidate version does not match the driver branch."
    if "third-party" in flags or metadata["origin"] not in (None, "Ubuntu") or (
            metadata["origin"] is None and "distro" not in flags):
        return "An Ubuntu distribution package could not be confirmed."
    for bdf, model in nv["gpu_models"].items():
        if model["requires_open_module"]:
            if flavor != "open":
                return "Blackwell requires the open NVIDIA kernel module."
            issue = release_issue(pci["gpus"][bdf], tuple(map(int, version[1].split("."))))
            if issue:
                return issue
        if bdf not in metadata["matching_pci_devices"]:
            return f"No matching PCI hardware alias for {bdf}."
    return None


def discover(probe, report):
    """List direct, blocked and redirected packages, with eligible choices first."""
    packages, targets = report["packages"], report["nvidia"]["gpu_models"]
    if not targets:
        return []
    result = probe.run("ubuntu_drivers", ["ubuntu-drivers", "devices"],
                       "Check Ubuntu's driver recommendation for the detected GPUs", 60)
    flags = _ubuntu_flags(result, targets)
    options = []
    for name in packages["driver_candidates"].keys() | flags.keys():
        match = DRIVER.fullmatch(name)
        if not match:
            continue
        branch, server, opened = match.groups()
        flavor = "open" if opened else "proprietary"
        metadata = packages["driver_candidates"].get(name, {})
        tags = flags.get(name, set())
        blocked = _blocked(report, name, metadata, tags, branch, flavor)
        support = metadata.get("support")
        options.append({
            "package": name, "branch": branch, "version": metadata.get("candidate"),
            "server": bool(server), "flavor": flavor, "support": support,
            "installed": packages["installed"].get(name, {}).get("status") == "installed",
            "recommended": not blocked and "recommended" in tags,
            "explanation": _explanation(branch, flavor, bool(server), support),
            "blocked": blocked,
        })
    return sorted(options, key=lambda opt: (
        bool(opt["blocked"]), not opt["recommended"], opt["server"], -int(opt["branch"]), opt["package"]
    ))


def select(options, names):
    """Resolve an explicit ordered list, 'all', or a single Ubuntu recommendation."""
    allowed = [opt for opt in options if not opt["blocked"]]
    if names == ["recommended"]:
        chosen = [opt for opt in allowed if opt["recommended"]]
        if len(chosen) != 1:
            raise ValueError("No single eligible Ubuntu recommendation. Check ubuntu-drivers-common and choose a package.")
        return chosen
    if names == ["all"]:
        if not allowed:
            raise ValueError("No eligible drivers. Check PCI detection and Ubuntu's restricted package index.")
        return allowed
    if not names or len(names) != len(set(names)):
        raise ValueError("Choose one or more distinct driver package names.")
    by_name = {opt["package"]: opt for opt in options}
    for name in names:
        if name not in by_name or not DRIVER.fullmatch(name):
            raise ValueError(f"Unknown NVIDIA driver package {name!r}.")
        if by_name[name]["blocked"]:
            raise ValueError(f"{name} is blocked. {by_name[name]['blocked']}")
    return [by_name[name] for name in names]
