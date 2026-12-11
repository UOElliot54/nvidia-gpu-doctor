"""NVML visibility, device nodes and runtime evidence."""

import csv
import re

from gpu_doctor.diagnostics.pci import BDF, normalize
from gpu_doctor.knowledge.blackwell import identity, module_flavor

QUERY = "index,pci.bus_id,name,driver_version,memory.total,uuid"


def runtime(probe, pci, expected, modules):
    smi = probe.run("nvidia_smi", ["nvidia-smi", f"--query-gpu={QUERY}", "--format=csv,noheader,nounits"],
                    "Check NVIDIA management access and enumerate each GPU", 15)
    rows = {}
    for cells in csv.reader(smi.stdout.splitlines()):
        if len(cells) == 6 and BDF.fullmatch(cells[1].strip()):
            rows[normalize(cells[1].strip())] = dict(zip(QUERY.split(","), (value.strip() for value in cells)))
    if smi.ok and rows:
        details = probe.run("nvidia_details", ["nvidia-smi", "-q"], "Read per-GPU GSP and runtime details", 15)
    else:
        details = None
    ldconfig = probe.run("nvml", ["ldconfig", "-p"], "Find the NVML library in the dynamic loader cache")
    targets = {address: identity(device.get("device"), rows.get(address, {}).get("name") or device.get("name"))
               for address, device in pci["gpus"].items() if device.get("vendor") == "0x10de"}
    pattern = r"\brtx\s+(?:pro\s+)?\d{4}(?:\s+ti|\s+super)?\b"
    expected_model = re.search(pattern, expected or "", re.I)
    observed_models = [re.search(pattern, model.get("model") or "", re.I) for model in targets.values()]
    expected_presence = None
    if expected_model and any(match and match[0].lower() == expected_model[0].lower() for match in observed_models):
        expected_presence = True
    elif expected_model and pci["complete"] and all(observed_models):
        expected_presence = False
    if len(targets) == 1 and expected and expected_presence is None:
        address = next(iter(targets))
        if not targets[address]["architecture"]:
            targets[address] = identity(expected=expected)
    return {
        "smi_status": smi.status, "smi_diagnostic": (smi.stdout + "\n" + smi.stderr).strip() if not rows else smi.stderr,
        "visible_gpus": rows, "device_nodes": sorted(probe.glob("/dev/nvidia*")),
        "nvml_libraries": [line.strip() for line in ldconfig.stdout.splitlines() if "libnvidia-ml.so" in line],
        "gsp_versions": re.findall(r"GSP Firmware Version\s*:\s*(.+)", details.stdout) if details else [],
        "module_flavor": module_flavor(modules["info"], modules.get("loaded_driver_description")),
        "gpu_models": targets, "expected": identity(expected=expected), "expected_presence": expected_presence,
        "version_mismatch": "driver/library version mismatch" in (smi.stdout + smi.stderr).lower(),
    }
