"""Verified IDs from NVIDIA's versioned supported-chip lists."""

import re

# https://download.nvidia.com/XFree86/Linux-x86_64/620.73.04/README/supportedchips.html
# Do not infer the architecture from ranges, or VRAM from the device ID.
# 2bb3 is shared by the regular (204d) and 72 GB (227a) workstation versions.
IDS = {
    "2bb1": "RTX PRO 6000 Blackwell", "2bb3": "RTX PRO 5000 Blackwell",
    "2c38": "RTX PRO 5000 Blackwell Generation Laptop GPU",
    "2c77": "RTX PRO 5000 Blackwell Embedded GPU", "2d04": "GeForce RTX 5060 Ti",
}
OTHER_BLACKWELL = {
    "2b85", "2b87", "2b8c", "2bb4", "2bb5", "2bbd", "2c02", "2c05", "2c09", "2c18",
    "2c19", "2c31", "2c33", "2c34", "2c39", "2c3a", "2c58", "2c59", "2c79", "2d05",
    "2d18", "2d19", "2d30", "2d39", "2d58", "2d59", "2d79", "2d83", "2d98", "2db8",
    "2db9", "2dd8", "2df9", "2e03", "2e06", "2e13", "2f04", "2f06", "2f18", "2f38", "2f58",
}

# Supported-chip lists for early releases, e.g.
# https://download.nvidia.com/XFree86/Linux-x86_64/570.153.02/README/supportedchips.html
# https://download.nvidia.com/XFree86/Linux-x86_64/575.57.08/README/supportedchips.html
EARLY_RELEASES = {
    "0x2d04": {570: (570, 153, 2), 575: (575, 51, 2)},
    "0x2bb3": {570: (570, 153, 2), 575: (575, 57, 8)},
    "0x2c38": {570: (570, 169), 575: (575, 64)},
}


def identity(device_id="", expected=None, *, source="operator"):
    device = (device_id or "").lower().removeprefix("0x")
    model = IDS.get(device)
    known = bool(model) or device in OTHER_BLACKWELL
    text = (expected or "").lower()
    # "RTX 5000 Ada" and "Quadro RTX 5000" are different products.
    if known or "blackwell" in text or re.search(r"\brtx\s*(?:50[5-9]0(?:ti)?|pro\s*5000)\b", text):
        return {"architecture": "Blackwell", "model": model or expected, "requires_open_module": True,
                "source": "pci_id" if known else source}
    return {"architecture": None, "model": expected, "requires_open_module": None, "source": source if expected else None}


def release_issue(gpu, release):
    """Check early support gaps in addition to the distro's per-chip hardware aliases."""
    device = (gpu.get("device") or "").lower()
    # Ubuntu aliases may wildcard the subsystem ID. Check 72 GB boards separately.
    # https://download.nvidia.com/XFree86/Linux-x86_64/580.119.02/README/supportedchips.html
    # https://download.nvidia.com/XFree86/Linux-x86_64/590.48.01/README/supportedchips.html
    if device == "0x2bb3" and (gpu.get("subsystem_device") or "").lower() == "0x227a":
        required = (580, 119, 2) if release[0] < 590 else (590, 48, 1)
    elif device == "0x2c77":
        required = (580, 105, 8)
    else:
        required = EARLY_RELEASES.get(device, {}).get(release[0], (570,))
    if release < required:
        return "This release predates verified support for this Blackwell GPU."
    return None


def module_flavor(fields, loaded_description=None):
    if loaded_description:
        if "Open Kernel Module" in loaded_description:
            return "open"
        if "NVIDIA UNIX" in loaded_description:
            return "proprietary"
    license_value = next(iter(fields.get("license", [])), "")
    if "GPL" in license_value:
        return "open"
    if license_value == "NVIDIA":
        return "proprietary"
    return None
