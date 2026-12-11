"""Readable, allowlisted hardware and firmware information for BIOS lookup."""

import re


FIELDS = (
    ("Motherboard", "motherboard"), ("Board revision", "board_revision"),
    ("System model", "system_model"), ("BIOS vendor", "bios_vendor"),
    ("BIOS version", "bios_version"), ("BIOS date", "bios_date"),
    ("Boot mode", "boot_mode"), ("Secure Boot", "secure_boot"),
    ("CPU", "cpu"), ("Architecture", "architecture"), ("System memory", "memory_total"),
    ("Operating system", "os"), ("Running kernel", "running_kernel"),
    ("Installed kernels", "installed_kernels"), ("Environment", "environment"),
)

PLACEHOLDERS = {
    "default string", "n/a", "none", "not applicable", "not specified", "system manufacturer",
    "system product name", "system version", "to be filled by o.e.m.", "unknown",
}


def meaningful(value):
    if value:
        value = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", value).split())
        if value and value.casefold() not in PLACEHOLDERS:
            return value
    return None


def product(vendor, model):
    if model and vendor and not model.casefold().startswith(vendor.casefold() + " "):
        return f"{vendor} {model}"
    return model


def bios_searches(vendor, model, version):
    if not model:
        return []

    def quoted(value):
        return '"' + value.replace('"', "") + '"'

    # Quote exact product strings and versions for search engines.
    identity = " ".join(quoted(value) for value in (vendor, model) if value)
    bios_version = " " + quoted(version) if version else ""
    return [f"{identity} BIOS{bios_version} PCIe link speed Gen4", f"{identity} UEFI setup guide PCIe"]


def system_reference(host):
    dmi = {key: meaningful(value) for key, value in host["dmi"].items()}
    distro = host["distro"]
    os_name = distro.get("NAME") or distro.get("ID")
    os_version = distro.get("VERSION") or distro.get("VERSION_ID")
    system_mfg, system_model = dmi.get("sys_vendor"), dmi.get("product_name")
    board_mfg, board_model = dmi.get("board_vendor"), dmi.get("board_name")
    return {
        "motherboard": product(board_mfg, board_model), "board_revision": dmi.get("board_version"),
        "system_model": product(system_mfg, system_model), "bios_vendor": dmi.get("bios_vendor"),
        "bios_version": dmi.get("bios_version"), "bios_date": dmi.get("bios_date"),
        "boot_mode": host.get("boot_mode"), "secure_boot": host.get("secure_boot"),
        "cpu": host.get("cpu"), "architecture": host.get("architecture"),
        "memory_total": host.get("memory", {}).get("MemTotal"),
        "os": distro.get("PRETTY_NAME") or " ".join(filter(None, (os_name, os_version))) or None,
        "running_kernel": host.get("kernel"), "installed_kernels": host.get("installed_kernels", []),
        "environment": "Bare metal" if host.get("virtualization") == "none" else host.get("virtualization"),
        "bios_searches": bios_searches(board_mfg, board_model, dmi.get("bios_version")) if board_model
        else bios_searches(system_mfg, system_model, dmi.get("bios_version")),
    }


def reference_rows(reference):
    for label, key in FIELDS:
        value = reference[key]
        if key == "installed_kernels":
            value = ", ".join(value)
        yield label, meaningful(value) or "Unavailable"
