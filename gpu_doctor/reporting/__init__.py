"""Local private reports, change comparisons and a public export."""

import html
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from gpu_doctor.diagnostics.pci import recovered_bars
from gpu_doctor.reporting.system_info import reference_rows, system_reference


def write_json(path, data, exclusive=False):
    # Atomic replacement keeps existing reports readable on interruption.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(data, file, indent=2, ensure_ascii=True, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            if exclusive:
                os.link(temporary, path)
            else:
                temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read_report(path):
    path = Path(path)
    if path.is_dir():
        path /= "report.json"
    with path.open(encoding="utf-8") as stream:
        report = json.load(stream)
    if not isinstance(report, dict) or report.get("schema_version") != 1 or "pci" not in report:
        raise ValueError("Unsupported diagnostic report schema.")
    return report


def compare(before, after):
    old, new = before["pci"]["devices"], after["pci"]["devices"]
    old_pci, new_pci = before["pci"], after["pci"]

    def gpu_set(report):
        return set(report["nvidia"]["gpu_models"])

    def available(report):
        return set(report["nvidia"]["visible_gpus"])

    def snapshot(report):
        return {key: report["system"].get(key) for key in ("kernel", "secure_boot", "cmdline")}

    old_system, new_system = snapshot(before), snapshot(after)
    old_dmi, new_dmi = before["system"]["dmi"], after["system"]["dmi"]
    # A newer report can collect fields this installation's older reports did not record.
    common_fields = sorted(old_dmi.keys() & new_dmi.keys())
    old_system["dmi"] = {key: old_dmi[key] for key in common_fields}
    new_system["dmi"] = {key: new_dmi[key] for key in common_fields}

    changes = {}
    for address in sorted(old.keys() & new.keys()):
        delta = {}
        for key in ("vendor", "device", "class", "subsystem_device", "driver", "ancestors", "resource",
                    "current_link_speed", "current_link_width", "max_link_speed", "max_link_width"):
            if old[address].get(key) != new[address].get(key):
                delta[key] = [old[address].get(key), new[address].get(key)]
        if delta:
            changes[address] = delta
    complete = old_pci["complete"] and new_pci["complete"]
    return {
        "before": before["timestamp"], "after": after["timestamp"], "pci_comparable": complete,
        "pci_added": sorted(new.keys() - old.keys()) if complete else None,
        "pci_removed": sorted(old.keys() - new.keys()) if complete else None,
        "pci_changed": changes, "nvidia_gpu_added": sorted(gpu_set(after) - gpu_set(before)) if complete else None,
        "nvidia_gpu_removed": sorted(gpu_set(before) - gpu_set(after)) if complete else None,
        "nvidia_management_new": sorted(available(after) - available(before)),
        "nvidia_management_no_longer_observed": sorted(available(before) - available(after)),
        "management_status": [before["nvidia"]["smi_status"], after["nvidia"]["smi_status"]],
        "module_versions": [before["kernel"].get("loaded_version"), after["kernel"].get("loaded_version")],
        "system_changes": {key: [oldval, new_system[key]] for key, oldval in old_system.items()
                           if oldval != new_system[key]},
        "findings": [[entry["code"] for entry in report["findings"]] for report in (before, after)],
    }


def render(report):
    import shlex

    summary = report["findings"][0]["code"]
    reference = system_reference(report["system"])
    lines = ["# NVIDIA GPU Doctor", "", f"Collected {report['timestamp']}", "", "## Executive summary", "",
             f"**{summary}**", "", f"NVIDIA module {report['nvidia'].get('module_flavor') or 'unknown'}", "",
             "## System and firmware", ""]
    lines += [f"- {label} · {value}" for label, value in reference_rows(reference)]
    if reference["bios_searches"]:
        lines += ["", "### BIOS menu searches", "", *[f"- {query}" for query in reference["bios_searches"]]]
    lines.append("")
    lines += ["## Checks", "", *[f"- **{check['status']}** {check['check']}" for check in report["checks"]], ""]
    lines += ["## GPU inventory", ""]
    visible = report["nvidia"]["visible_gpus"]
    for address, info in sorted(report["pci"]["gpus"].items()):
        model = visible.get(address, {}).get("name") or report["nvidia"]["gpu_models"].get(address, {}).get("model")
        lines.append(f"- `{address}` {info.get('vendor')}:{info.get('device')} {model or ''} "
                     f"binding {info.get('driver') or 'none observed'}, NVML {'visible' if address in visible else 'unseen'}")
    for address, bar in recovered_bars(report["events"]):
        lines.append(f"- `{address}` VF BAR {bar} was assigned after a retry this boot.")
    if not report["pci"]["gpus"]:
        lines.append("- No PCI GPU entries observed.")
    lines += ["", "## Findings and next steps", ""]
    for entry in report["findings"]:
        lines += [f"### {entry['code']}", "", f"Confidence {entry['confidence']}. {entry['next_action']}", ""]
        for label, key in (("Evidence", "evidence"), ("Contradiction", "contradictory_evidence"), ("Unknown", "uncertainties")):
            lines.extend(f"- {label} — {item}" for item in entry[key])
        lines.append("")
    if report.get("plan") is not None:
        lines += ["## Recovery plan", ""]
        lines.extend(f"- {message}" for message in report.get("plan_notes", []))
        for entry in report["plan"]:
            lines.extend(("", f"### {entry['id']}", "", entry["reason"], "", entry["side_effects"], ""))
            for argv in entry["commands"]:
                command = shlex.join(argv)
                if entry.get("stdin"):
                    command = "printf '1\\n' | " + command
                lines.append(f"    {command}")
    if report.get("recovery") is not None:
        lines += ["", "## Recovery outcome", "", str(report["recovery"].get("outcome") or report["recovery"]["status"]), ""]
        delta = report.get("comparison")
        if delta:
            lines += [f"- Newly enumerated NVIDIA GPUs {delta['nvidia_gpu_added']}",
                      f"- Newly observed in NVML {delta['nvidia_management_new']}",
                      "- The structured report contains the complete before-and-after comparison.", ""]
    lines += ["## Command records", "", "Raw stdout, stderr, exit status and structured inventory are in report.json.", ""]
    lines.extend(f"- `{shlex.join(result['argv'])}` · {result['status']}" for result in report["commands"].values())
    return "\n".join(lines) + "\n"


def render_html(markdown):
    body = []
    for line in markdown.splitlines():
        header = re.fullmatch(r"(#{1,3})\s+(.+)", line)
        if header:
            tag = "h" + str(len(header[1]))
            body.append(f"<{tag}>{html.escape(header[2])}</{tag}>")
        elif line.startswith("    "):
            body.append(f"<pre>{html.escape(line.strip())}</pre>")
        elif line.startswith("- "):
            body.append(f"<p class=item>• {html.escape(line[2:])}</p>")
        elif line.strip():
            value = line.strip().removeprefix("**").removesuffix("**")
            body.append(f"<p>{html.escape(value)}</p>")
    return ("<!doctype html><html lang=en><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>NVIDIA GPU Doctor</title><style>"
            "body{max-width:80ch;margin:2rem auto;padding:0 1rem;font:16px/1.5 system-ui}"
            "h2{margin-top:1.8rem;border-bottom:1px solid #bbb}p{margin:.35rem 0}"
            ".item{margin-left:1rem}pre{background:#eee;color:#222;padding:.5rem;white-space:pre-wrap}"
            "</style><main>" + "\n".join(body) + "</main></html>")


class Store:
    def __init__(self, base, include_html=False):
        self.base = Path(base).expanduser().absolute()
        self.base.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.path = Path(tempfile.mkdtemp(prefix=f"report-{stamp}-", dir=self.base))
        self.include_html = include_html

    def write(self, report):
        write_json(self.path / "report.json", report)
        markdown = render(report)
        self._text("report.md", markdown)
        if self.include_html:
            self._text("report.html", render_html(markdown))

    def _text(self, name, contents):
        fd = os.open(self.path / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(contents)


def tokens(values, pattern):
    return [value for value in values if isinstance(value, str) and re.fullmatch(pattern, value)]


def public(report):
    # Export structural evidence only. Arbitrary command output and operator text can contain secrets in any format.
    pci = report["pci"]
    addr = r"(?:[0-9a-f]{4,8}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]"
    hex_id = r"0x[0-9a-f]{4,6}"
    nvidia = report["nvidia"]
    devices = {}
    for bdf in tokens(pci["devices"], addr):
        item = pci["devices"][bdf]
        devices[bdf] = {key: next(iter(tokens([item.get(key)], hex_id)), None)
                        for key in ("class", "vendor", "device", "subsystem_vendor", "subsystem_device")}
        devices[bdf]["ancestors"] = tokens(item.get("ancestors", []), addr)
        if item.get("driver") in ("nvidia", "nouveau", "amdgpu", "vfio-pci", "i915", "xe", "pcieport"):
            devices[bdf]["driver"] = item["driver"]
        for key in ("current_link_speed", "max_link_speed", "current_link_width", "max_link_width"):
            devices[bdf][key] = next(iter(tokens([item.get(key)], r"\d+(?:\.\d+)?(?: GT/s PCIe)?")), None)
    host = report["system"]
    kernel = report["kernel"]
    results = {
        "schema_version": 1, "redacted": True, "timestamp": report["timestamp"][:10],
        "system": {"kernel": next(iter(tokens([host["kernel"]],
                    r"\d+(?:\.\d+)+(?:-\d+)?(?:-generic|-lowlatency)?")), None),
                   "secure_boot": host["secure_boot"] if host["secure_boot"] in ("enabled", "disabled") else None,
                   "ubuntu_release": host["distro"].get("VERSION_ID")
                   if host["distro"].get("VERSION_ID") in ("24.04", "26.04") else None},
        "pci": {"complete": pci["complete"], "devices": devices},
        "nvidia": {"enumerated": tokens(nvidia["gpu_models"], addr), "visible": tokens(nvidia["visible_gpus"], addr),
                   "module_flavor": nvidia["module_flavor"] if nvidia["module_flavor"] in ("open", "proprietary") else None,
                   "module_version": next(iter(tokens(kernel.get("info", {}).get("version", []), r"\d+(?:\.\d+)+")), None)},
        "findings": [{"code": entry["code"], "confidence": entry["confidence"], "addresses": tokens(entry["addresses"], addr)}
                     for entry in report["findings"]],
        "checks": [{"check": item["check"], "status": item["status"]} for item in report["checks"]],
        "events": [{"boot": item["boot"], "kinds": item["kinds"], "addresses": tokens(item["addresses"], addr),
                    "associated_addresses": tokens(item["associated_addresses"], addr), "xid": item["xid"]}
                   for item in report["events"]],
    }
    if report.get("recovery"):
        state = report["recovery"]
        results["recovery"] = {key: state.get(key) for key in ("action", "status", "improved")}
    return results
