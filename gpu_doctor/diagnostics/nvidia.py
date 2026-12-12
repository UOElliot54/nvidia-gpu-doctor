"""NVML visibility, device nodes and runtime evidence."""

import csv
import re

from gpu_doctor.diagnostics.pci import BDF, normalize
from gpu_doctor.knowledge.blackwell import identity, module_flavor

QUERY = "index,pci.bus_id,name,driver_version,memory.total,uuid"


def _model_key(text):
    match = re.search(r"\brtx\s*(?:pro\s*)?[0-9]{4}(?:\s*ti)?(?:\s*super)?\b", text or "", re.I)
    return re.sub(r"\s+", "", match[0]).lower() if match else None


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
    # Keep operator hints separate from observed names, including on single-GPU systems.
    targets = {}
    for address, device in pci["gpus"].items():
        if device.get("vendor") != "0x10de":
            continue
        name = rows.get(address, {}).get("name") if smi.ok and not smi.truncated else None
        targets[address] = identity(device.get("device"), name or device.get("name"),
                                    source="nvidia_smi" if name else "lspci")
    expected_model = _model_key(expected)
    observed_models = [_model_key(model["model"]) for model in targets.values()]
    expected_presence = None
    if expected_model and expected_model in observed_models:
        expected_presence = True
    elif expected_model and pci["complete"] and all(observed_models):
        expected_presence = False
    return {
        "smi_status": smi.status, "smi_diagnostic": (smi.stdout + "\n" + smi.stderr).strip() if not rows else smi.stderr,
        "visible_gpus": rows, "device_nodes": sorted(probe.glob("/dev/nvidia*")),
        "nvml_libraries": [line.strip() for line in ldconfig.stdout.splitlines() if "libnvidia-ml.so" in line],
        "gsp_versions": re.findall(r"GSP Firmware Version\s*:\s*(.+)", details.stdout) if details else [],
        "module_flavor": module_flavor(modules["info"], modules.get("loaded_driver_description")),
        "gpu_models": targets, "expected": identity(expected=expected), "expected_presence": expected_presence,
        "version_mismatch": "driver/library version mismatch" in (smi.stdout + smi.stderr).lower(),
    }
