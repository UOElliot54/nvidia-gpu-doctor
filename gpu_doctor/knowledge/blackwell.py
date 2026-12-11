"""Verified IDs from NVIDIA's versioned supported-chip lists."""

# A deliberately small seed set; unknown device IDs remain unknown.
IDS = {"2d04": "GeForce RTX 5060 Ti", "2bb1": "RTX PRO 6000 Blackwell"}


def identity(device_id="", expected=None):
    model = IDS.get((device_id or "").removeprefix("0x").lower())
    text = (expected or "").lower()
    if model or "blackwell" in text or text.startswith(("rtx 50", "geforce rtx 50")):
        return {"architecture": "Blackwell", "model": model or expected, "requires_open_module": True,
                "source": "pci_id" if model else "operator"}
    return {"architecture": None, "model": expected, "requires_open_module": None, "source": None}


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
