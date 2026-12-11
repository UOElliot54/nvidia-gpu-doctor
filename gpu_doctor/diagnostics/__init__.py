"""Assemble one point-in-time diagnostic report."""

from datetime import datetime, timezone

from gpu_doctor import __version__
from gpu_doctor.diagnostics import classify, nvidia, pci, system
from gpu_doctor.platforms import apt


def collect(probe, expected=None, port=None, candidates=True):
    host = system.system(probe)
    devices = pci.inventory(probe)
    modules = system.modules(probe, host)
    boot_logs = system.logs(probe)
    driver = nvidia.runtime(probe, devices, expected, modules)
    packages = apt.collect(probe, host, candidates, {
        bdf: devices["gpus"][bdf].get("modalias") for bdf in driver["gpu_models"]
    })
    report = {
        "schema_version": 1, "tool_version": __version__,
        "timestamp": datetime.now(timezone.utc).isoformat(), "system": host,
        "pci": devices, "kernel": modules, "logs": boot_logs, "nvidia": driver, "packages": packages,
        "expected_gpu": expected, "operator_port": port,
        "events": pci.events(boot_logs, devices, port), "commands": dict(probe.results),
    }
    report["findings"] = classify.assess(report)
    report["checks"] = classify.checks(report)
    return report
