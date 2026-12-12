"""PCI discovery and address-scoped event attribution."""

import re

BDF = re.compile(r"(?<![0-9a-f:])(?:[0-9a-f]{4,8}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-7](?![0-9a-f])", re.I)
XID = re.compile(r"Xid\s+\(PCI:([0-9a-f:]+)(?:\.[0-7])?\):\s*(\d+)", re.I)
# Linux may retry an SR-IOV virtual function memory allocation during enumeration.
# Physical BARs use a different namespace, even on the same device.
VF_MEMORY = re.compile(
    r"\bpci (?P<address>\S+): VF BAR (?P<bar>[0-5]) \[mem "
    r"(?:size (?P<size>0x[0-9a-f]+)|(?P<start>0x[0-9a-f]+)-(?P<end>0x[0-9a-f]+))"
    r"(?P<flags>(?: 64bit)?(?: pref)?)\]: (?P<result>can't assign; no space|failed to assign|assigned)\s*$",
    re.I,
)
ATTRS = ("vendor", "device", "class", "subsystem_vendor", "subsystem_device", "boot_vga",
         "current_link_speed", "current_link_width", "max_link_speed", "max_link_width",
         "physical_slot", "modalias", "driver_override", "numa_node", "power/control", "power/runtime_status",
         "aer_dev_correctable", "aer_dev_nonfatal", "aer_dev_fatal", "aer_rootport_total_err_cor",
         "aer_rootport_total_err_nonfatal", "aer_rootport_total_err_fatal")


def normalize(value):
    if value.count(":") == 1:
        value = "0000:" + value
    domain, address = value.lower().split(":", 1)
    return f"{int(domain, 16):04x}:{address}"


def inventory(probe):
    scan = probe.run("lspci", ["lspci", "-Dnnk"], "List PCI IDs and kernel driver bindings")
    probe.run("pci_tree", ["lspci", "-D", "-t"], "Show the PCI bridge topology")
    base = "/sys/bus/pci/devices"
    entries = probe.list(base)
    devices = {}
    incomplete = False
    parsed_lspci = 0
    if entries is not None:
        for entry in entries:
            if not BDF.fullmatch(entry):
                continue
            path = f"{base}/{entry}"
            values = {key: probe.read(f"{path}/{key}") for key in ATTRS}
            incomplete |= not all(values[key] for key in ("vendor", "device", "class"))
            target = probe.path(path).resolve()
            chain = [normalize(part) for part in target.parts[:-1] if BDF.fullmatch(part)]
            driver = probe.path(f"{path}/driver")
            values.update(driver=driver.resolve().name if driver.is_symlink() else None, ancestors=chain,
                          resource=probe.read(f"{path}/resource"))
            devices[normalize(entry)] = values
    if scan.ok:
        current = None
        for line in scan.stdout.splitlines():
            match = re.match(r"(\S+)\s+.+?\[([0-9a-f]{4})\]:.*\[([0-9a-f]{4}):([0-9a-f]{4})\]", line, re.I)
            if match and BDF.fullmatch(match[1]):
                parsed_lspci += 1
                current = normalize(match[1])
                values = devices.setdefault(current, {"ancestors": [], "driver": None})
                # Preserve model names inside brackets, e.g. GB206 [GeForce RTX 5060 Ti].
                values["name"] = line[:match.start(3) - 1].split("]:", 1)[-1].strip()
                for key, value in (("vendor", match[3]), ("device", match[4]), ("class", match[2] + "00")):
                    values[key] = values.get(key) or "0x" + value.lower()
            elif current and "Kernel driver in use:" in line:
                devices[current]["driver"] = line.split(":", 1)[1].strip()
    complete = bool((entries and not incomplete) or (scan.ok and parsed_lspci and not scan.truncated))
    gpus = {address: device for address, device in devices.items() if is_gpu(device)}
    bridges = {address: device for address, device in devices.items()
               if (device.get("class") or "").startswith("0x0604")}
    for address, values in bridges.items():
        values["downstream_devices"] = sorted(bdf for bdf, dev in devices.items() if address in dev["ancestors"])
    slots = {slot: probe.read(f"/sys/bus/pci/slots/{slot}/address")
             for slot in probe.list("/sys/bus/pci/slots") or []}
    return {"complete": complete, "source": "sysfs" if entries else "lspci" if scan.ok else None,
            "devices": devices, "gpus": gpus, "bridges": bridges, "slots": slots,
            "nvidia_functions": sorted(bdf for bdf, dev in devices.items() if dev.get("vendor") == "0x10de"),
            "aspm_policy": probe.read("/sys/module/pcie_aspm/parameters/policy")}


def is_gpu(device):
    pci_class = device.get("class") or ""
    return pci_class.startswith("0x03") or (device.get("vendor") == "0x10de"
                                           and pci_class.startswith("0x12"))


def signatures(message):
    low = message.lower()
    checks = {
        "pci_link": r"(?:retrain(?:ing)?.*(?:fail|timeout|timed? out)|link (?:is )?down|link.*training.*(?:fail|timeout)|data link layer link active not set)",
        "pci_resource": r"(?:bar \d+.*(?:no space|failed to assign|can't claim|cannot assign)|bridge window.*(?:failed|no space)|no space for \[mem)",
        "aer": r"(?:\baer:|pcie bus error|dpc: containment event)",
        "acpi": r"\bacpi\b.*(?:\b_pci|\b_crs|pci|bios error|firmware bug)",
        "gpu_lost": r"fallen off the bus",
        "gsp": r"(?:gsp.*(?:timed? out|timeout|failed|failure|watchdog)|(?:failed|cannot|unable to).*gsp|firmware: failed to load.*gsp)",
        "init": r"(?:rminitadapter.*failed|gpu.*failed to initialize)",
        "no_gpu": r"(?:no nvidia gpu found|no devices were found)",
        "signature_warning": r"module verification failed.*taint",
        "signature_reject": r"(?:required key not available|key was rejected|loading of unsigned module is rejected)",
        "mismatch": r"(?:driver/library version mismatch|nvrm: api mismatch)",
        "vermagic": r"(?:nvidia.*version magic.*should be|nvidia.*disagrees about version of symbol module_layout)",
    }
    names = [name for name, pattern in checks.items() if re.search(pattern, low)]
    return names + (["xid"] if XID.search(message) else [])


def correlate(message, pci, port):
    addresses = {normalize(match.group()) for match in BDF.finditer(message)}
    xid = XID.search(message)
    if xid:
        slot = normalize(xid[1])
        if slot + ".0" in pci["devices"] or not any(bdf.startswith(slot + ".") for bdf in pci["devices"]):
            addresses.add(slot + ".0")
        else:
            addresses.update(bdf for bdf in pci["devices"] if bdf.startswith(slot + "."))
    targets = {bdf for bdf, dev in pci["gpus"].items() if dev.get("vendor") == "0x10de"}
    upstream = {bridge for gpu in targets for bridge in pci["devices"][gpu]["ancestors"]}
    related = addresses & (targets | upstream | ({port} if port else set()))
    return sorted(addresses), sorted(related)


def _vf_retry(pending, message, event):
    """Resolve only earlier failures for the same VF BAR and requested memory size."""
    match = VF_MEMORY.search(message)
    if not match or not BDF.fullmatch(match["address"]):
        return
    key = (normalize(match["address"]), int(match["bar"]), match["flags"].lower())
    if match["result"].lower() != "assigned":
        if match["size"] and event and "pci_resource" in event["kinds"]:
            event["vf_bar"] = key[1]
            pending.setdefault((*key, int(match["size"], 16)), []).append(event)
        return
    if not match["start"]:
        return
    start, end = int(match["start"], 16), int(match["end"], 16)
    if not start or end < start:
        return
    for failed in pending.pop((*key, end - start + 1), []):
        failed["kinds"].remove("pci_resource")
        failed["kinds"].append("pci_resource_recovered")
        failed["resolved_by"] = message


def recovered_bars(events):
    """Deduplicate the kernel's paired 'no space' and 'failed' lines for display."""
    recovered, unresolved = set(), set()
    for event in events:
        if event["boot"] == "current" and "vf_bar" in event:
            target = recovered if "pci_resource_recovered" in event["kinds"] else unresolved
            target.update((address, event["vf_bar"]) for address in event["associated_addresses"])
    return sorted(recovered - unresolved)


def events(boot_logs, pci, port=None):
    found = []
    for boot, content in boot_logs.items():
        pending = {}  # Never resolve an allocation using a line from another boot.
        for message in (content or "").splitlines():
            event = None
            kinds = signatures(message)
            if kinds:
                addresses, related = correlate(message, pci, port)
                xid = XID.search(message)
                event = {"boot": boot, "message": message, "kinds": kinds, "addresses": addresses,
                         "associated_addresses": related, "xid": int(xid[2]) if xid else None}
                found.append(event)
            if "vf bar" in message.lower():
                _vf_retry(pending, message, event)
    return found
