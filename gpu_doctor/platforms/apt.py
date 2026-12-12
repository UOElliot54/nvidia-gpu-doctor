"""Noninteractive Ubuntu package inventory, candidate resolution and simulation."""

import fnmatch
import re

FLAVOR = r"-(\d+)(?:-server)?(?:-open)?"
DRIVER = re.compile(r"^nvidia-(?:driver|headless(?:-no-dkms)?|dkms|utils|firmware)" + FLAVOR + r"(?:-[\d.]+)?$")
MODULE = re.compile(r"^linux-(?:modules|objects|signatures)-nvidia" + FLAVOR + r"(?:-[\w.+~-]+)?$")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]+(?::[\w-]+)?")
REQUEST = re.compile(r"^(?:nvidia-(?:driver|headless(?:-no-dkms)?|dkms|utils|firmware)-|"
                     r"linux-(?:headers-|modules-nvidia-))[a-z0-9.+-]+$")
APT = ["apt-get", "-o", "DPkg::Lock::Timeout=0", "-o", "Acquire::Retries=0"]


def relevant(name):
    return DRIVER.fullmatch(name) or MODULE.fullmatch(name) or name.startswith(
        ("libnvidia-", "linux-headers-", "linux-image-", "nvidia-kernel-", "nvidia-firmware-", "cuda-drivers"))


def parse_installed(stdout):
    rows = {}
    for line in stdout.splitlines():
        cells = line.split("\t")
        if len(cells) == 3 and all(cells):
            rows[cells[0]] = {"status": cells[1], "version": cells[2]}
    return rows


def parse_policy(stdout):
    result = {}
    current = None
    for line in stdout.splitlines():
        if line and not line[0].isspace() and line.endswith(":"):
            current = result.setdefault(line[:-1], {"installed": None, "candidate": None, "origins": []})
        elif current is not None and (match := re.match(r"\s+(Installed|Candidate):\s+(\S+)", line)):
            current[match[1].lower()] = None if match[2] == "(none)" else match[2]
        elif current is not None and re.match(r"\s+\d+\s+(?:\w+://|/)", line):
            current["origins"].append(line.strip())
    return result


def parse_deb822(stdout):
    for paragraph in stdout.strip().split("\n\n"):
        fields = {}
        last = None
        for line in paragraph.splitlines():
            if line.startswith((" ", "\t")) and last:
                fields[last] += "\n" + line.strip()
            elif ": " in line:
                last, value = line.split(": ", 1)
                fields[last] = value
        yield fields


def dependency_names(fields):
    return [match[0] for dep in fields.get("Depends", "").split(",") for alternative in dep.split("|")
            if (match := PACKAGE.match(alternative.strip()))]


def resolve(name, metadata, trail=()):
    info = metadata.get(name)
    if info is None or name in trail or len(trail) >= 12:
        return set(), False
    description = info.get("Description-en", info.get("Description", ""))
    transitional = bool(re.search(r"transitional|dummy package", description, re.I))
    driver = DRIVER.fullmatch(name)
    targets = [dep for dep in dependency_names(info) if DRIVER.fullmatch(dep) and dep != name]
    redirects = [dep for dep in targets if driver and DRIVER.fullmatch(dep)[1] != driver[1]]
    if not driver:
        return set(), transitional
    peers = [dep for dep in targets if dep[:DRIVER.fullmatch(dep).start(1)] == name[:driver.start(1)]]
    if transitional or redirects or peers:
        choices = peers or redirects
        terminals = {terminal for dep in choices for terminal in resolve(dep, metadata, trail + (name,))[0]}
        return terminals, True
    return {name}, False


def device_matches(fields, devices):
    # A vendor-wide wildcard is insufficient evidence of support for a specific chip.
    aliases = re.findall(r"pci:v000010ded0000[0-9a-f]{4}sv[^,\s)]+", fields.get("Modaliases", ""), re.I)
    return sorted(address for address, alias in devices.items() if alias and any(
        fnmatch.fnmatchcase(alias.lower(), pattern.lower()) for pattern in aliases))


def collect(probe, host, candidates=True, device_aliases=None):
    package = probe.run("dpkg", ["dpkg-query", "-W", "-f=${binary:Package}\\t${db:Status-Status}\\t${Version}\\n"],
                        "Inventory package versions and installation states", 20)
    installed = parse_installed(package.stdout) if package.ok else {}
    held = probe.run("apt_holds", ["apt-mark", "showhold"], "Check package holds", 15)
    broken = probe.run("apt_check", [*APT, "-s", "check"], "Check dependency consistency without changes", 30)
    header = f"linux-headers-{host['kernel']}"
    names = {name.split(":")[0] for name in installed if relevant(name.split(":")[0])} | {header}
    metadata = {}
    policy = {}
    catalog_complete = candidates
    if candidates:
        # The unfiltered Ubuntu index exceeds the command runner's capture limit.
        # pkgnames accepts one prefix, even when given several arguments.
        for key, prefix in (("apt_names", "nvidia-"), ("apt_module_names", "linux-modules-nvidia-")):
            index = probe.run(key, ["apt-cache", "pkgnames", prefix], "Find indexed " + prefix + " packages", 20)
            if index.ok and not index.truncated:
                names.update(name for name in index.stdout.splitlines()
                             if DRIVER.fullmatch(name) or (MODULE.fullmatch(name) and name.endswith("-" + host["kernel"])))
            elif key == "apt_names":
                catalog_complete = False
        filtered = sorted(name for name in names if PACKAGE.fullmatch(name))
        for offset in range(0, len(filtered), 140):
            batch = filtered[offset:offset + 140]
            origins = probe.run(f"apt_policy_{offset}", ["apt-cache", "policy", *batch],
                                "Read package candidates, versions and repository origins", 25)
            if origins.ok and not origins.truncated:
                policy.update(parse_policy(origins.stdout))
            else:
                catalog_complete = False
        available = sorted(name for name, state in policy.items() if state["candidate"] and DRIVER.fullmatch(name))
        for offset in range(0, len(available), 40):
            batch = available[offset:offset + 40]
            descriptions = probe.run(f"apt_show_{offset}", ["apt-cache", "show", "--no-all-versions", *batch],
                                     "Read candidate dependencies, conflicts and transitional metadata", 30)
            if not descriptions.ok or descriptions.truncated:
                catalog_complete = False
                continue
            metadata.update({entry["Package"]: entry for entry in parse_deb822(descriptions.stdout)
                             if "Package" in entry and entry.get("Version") == policy.get(entry["Package"], {}).get("candidate")})
        catalog_complete &= all(name in metadata for name in available if name.startswith("nvidia-driver-"))
    branches = {}
    for name, state in policy.items():
        if name not in metadata:
            continue
        resolved, transitional = resolve(name, metadata)
        branches[name] = {"transitional": transitional, "resolved_packages": sorted(resolved),
                          "actual_branches": sorted({DRIVER.fullmatch(dep)[1] for dep in resolved}),
                          "depends": metadata[name].get("Depends"), "conflicts": metadata[name].get("Conflicts"),
                          "breaks": metadata[name].get("Breaks"), "candidate": state["candidate"],
                          "origin": metadata[name].get("Origin"), "support": metadata[name].get("Support"),
                          "matching_pci_devices": device_matches(metadata[name], device_aliases or {}),
                          "has_modaliases": "Modaliases" in metadata[name]}
    return {"installed": installed, "inventory_complete": package.ok and not package.truncated,
            "policy": policy, "driver_candidates": branches, "catalog_complete": catalog_complete,
            "held": held.stdout.splitlines() if held.ok and not held.truncated else None,
            "dependencies_ok": True if broken.ok else False if broken.status == "failed" and
            re.search(r"unmet dependencies|broken packages|dpkg was interrupted", broken.stderr, re.I) else None,
            "apt_interrupted": "dpkg was interrupted" in broken.stderr.lower(), "header_package": header,
            "precompiled_candidates": sorted(name for name, state in policy.items() if name.startswith(
                "linux-modules-nvidia-") and name.endswith("-" + host["kernel"]) and state["candidate"])}


def simulate(probe, argv):
    return probe.run("repair_apt_simulation", [argv[0], "-s", *argv[1:]],
                     "Simulate the exact APT transaction", 60)


def transaction(result, installed, held):
    """Fail closed when removals, downgrades, holds or unknown operations appear."""
    changes = []
    dialogue = []
    if not result.ok or result.truncated or held is None:
        return None, "APT simulation or package-hold inventory is unavailable."
    if re.search(r"will be (?:REMOVED|DOWNGRADED)|held packages will be changed", result.stdout, re.I):
        return None, "APT proposes a package removal, downgrade, or held package change."
    for line in result.stdout.splitlines():
        operation, _, remainder = line.partition(" ")
        if operation in {"Remv", "Purg"}:
            return None, "APT proposes a package removal."
        if operation not in {"Inst", "Conf"}:
            continue
        name = remainder.split()[0] if remainder.split() else ""
        base = name.split(":")[0]
        if not PACKAGE.fullmatch(name) or base in {item.split(":")[0] for item in held}:
            return None, "APT proposes an unknown or held package change."
        version_match = re.search(r"\((\S+)", remainder)
        version = version_match[1].rstrip(")") if version_match else None
        if not version or not re.fullmatch(r"[0-9][A-Za-z0-9.+:~\-]*", version):
            return None, "APT simulation omitted a valid version for a package change."
        if operation == "Inst":
            changes.append({"package": name, "old_version": installed.get(name, {}).get("version"), "version": version})
        dialogue.append((operation, name, version))
    return {"install": changes, "operations": dialogue}, None
