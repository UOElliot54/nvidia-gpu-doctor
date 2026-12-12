"""Plan narrowly scoped Ubuntu driver transactions. Never execute them here."""

import re

from gpu_doctor.platforms import apt
from gpu_doctor.recovery.plan import supported

# Match binary package *names*, never feed a pattern to APT. In particular,
# nvidia-container-*, CUDA, the kernel images and linux-firmware are out of scope.
FLAVOR = r"[0-9]+(?:-server)?(?:-open)?"
DRIVER = re.compile(r"nvidia-driver-(" + FLAVOR + r")")
VERSION = re.compile(r"[0-9][A-Za-z0-9.+:~\-]*")
STACK = re.compile(
    r"(?:nvidia-(?:driver|headless(?:-no-dkms)?|dkms|kernel-source)-" + FLAVOR +
    r"|nvidia-(?:compute-utils|utils|kernel-common)-[0-9]+(?:-server)?"
    r"|nvidia-firmware-[0-9]+(?:-server)?-[0-9.]+"
    r"|libnvidia-(?:cfg1|common|compute|decode|encode|extra|fbc1|gl|ifr1)-[0-9]+(?:-server)?"
    r"|xserver-xorg-video-nvidia-[0-9]+(?:-server)?"
    r"|linux-(?:modules|objects)-nvidia-" + FLAVOR + r"-[a-z0-9][a-z0-9.+-]*"
    r"|linux-signatures-nvidia-[0-9.]+-[0-9]+-[a-z0-9.+-]+"
    r"|nvidia-settings|nvidia-prime|libnvidia-egl-(?:wayland|gbm|xcb|xlib)1)"
)
# Additional *new* dependencies on Ubuntu Desktop, including the DKMS toolchain.
# Leave package upgrades outside the driver stack for system maintenance.
DEPENDENCY = re.compile(
    r"(?:lib(?!nvidia|cuda|cublas|cudnn)[a-z0-9.+-]+"
    r"|(?:binutils|gcc|g\+\+|cpp|perl|xserver-xorg)(?:-[a-z0-9.+-]+)?"
    r"|linux-headers-[0-9.]+-[0-9]+|linux-(?:hwe-)?[0-9.]+-headers-[0-9.]+-[0-9]+"
    r"|dkms|make|patch|build-essential|dpkg-dev|lto-disabled-list|bzip2|xz-utils|kmod|zstd"
    r"|xserver-common|x11-common|x11-xkb-utils|xkb-data|mesa-libgallium|ocl-icd-libopencl1)"
)
DPKG = ["dpkg-query", "-W", "-f=${binary:Package}\\t${db:Status-Status}\\t${Version}\\n"]
APT = [*apt.APT, "-y", "--no-install-recommends", "-o", "APT::Output-Version=20",
       "-o", "APT::Get::AutomaticRemove=false",
       "-o", "APT::Get::allow-downgrades=false", "-o", "APT::Get::allow-change-held-packages=false",
       "-o", "APT::Get::AllowUnauthenticated=false"]


def driver_packages(installed):
    """Include dpkg's residual config-files entries and each installed architecture."""
    return sorted(name for name, row in installed.items()
                  if row["status"] in ("installed", "config-files")
                  and apt.PACKAGE.fullmatch(name) and STACK.fullmatch(name.split(":")[0]))


def _usable(result):
    return result.ok and not result.truncated


def _preflight(probe, report):
    if not supported(report):
        raise ValueError("Driver changes require bare-metal Ubuntu 24.04 or 26.04.")
    packages = report["packages"]
    installed = packages["installed"]
    if not (packages["inventory_complete"] and installed and packages["held"] is not None
            and packages["dependencies_ok"] and not packages["apt_interrupted"]):
        raise ValueError("Package status is incomplete or broken. Review dpkg --audit and apt-get -s check.")
    audit = probe.run("driver_dpkg_audit", ["dpkg", "--audit"], "Look for incomplete package operations", 30)
    if not _usable(audit) or audit.stdout.strip():
        raise ValueError("dpkg --audit did not return a clean result. Resolve pending package work first.")
    if any(probe.path(path).exists() for path in ("/usr/bin/nvidia-uninstall", "/usr/bin/nvidia-installer",
                                                  "/usr/local/bin/nvidia-uninstall")):
        raise ValueError("NVIDIA .run installer detected. Resolve the non-APT installation before using Ubuntu packages.")
    if report["kernel"]["module_present"] and not any(
            name.startswith(("nvidia-dkms-", "linux-modules-nvidia-")) and installed[name]["status"] == "installed"
            for name in driver_packages(installed)):
        raise ValueError("An NVIDIA module is present without an Ubuntu module package. Check for a .run install.")


def _prebuilt(probe, report, flavor, version):
    """The ABI package alone does not satisfy the driver's versioned DKMS dependency.

    Ubuntu's tracking package (generic, generic-hwe-24.04, etc.) provides that
    virtual dependency. Only choose a tracker pointing to this exact running ABI.
    """
    packages = report["packages"]
    prefix = f"linux-modules-nvidia-{flavor}-"
    module = prefix + report["system"]["kernel"]
    index = report["commands"].get("apt_module_names", {})
    if index.get("status") != "ok" or index.get("truncated"):
        raise ValueError("The Ubuntu module index is unavailable. Refresh the APT indexes and retry.")
    if module not in packages["precompiled_candidates"]:
        return {}
    trackers = [name for name in index["stdout"].splitlines() if name.startswith(prefix)
                and re.fullmatch(r"[a-z][a-z0-9.+-]*", name[len(prefix):])]
    if not trackers:
        return {}
    result = probe.run("driver_prebuilt", ["apt-cache", "show", "--no-all-versions", module, *trackers],
                       "Check Ubuntu prebuilt module providers for this kernel", 30)
    if not _usable(result):
        raise ValueError("Could not verify the Ubuntu kernel module metadata. Refresh the APT indexes.")
    records = {row.get("Package"): row for row in apt.parse_deb822(result.stdout)
               if row.get("Origin") == "Ubuntu" and VERSION.fullmatch(row.get("Version", ""))}
    abi = packages["policy"][module]["candidate"]
    if records.get(module, {}).get("Version") != abi:
        return {}
    required = f"nvidia-dkms-{flavor} (= {version})"
    for name in sorted(trackers, key=lambda item: (item not in packages["installed"], len(item), item)):
        row = records.get(name, {})
        if (required in row.get("Provides", "").split(", ")
                and f"{module} (= {abi})" in row.get("Depends", "").split(", ")):
            return {module: abi, name: row["Version"]}
    return {}


def _targets(probe, report, option, warnings):
    packages = report["packages"]
    kernel = report["system"]["kernel"]
    name, version = option["package"], option["version"]
    match = DRIVER.fullmatch(name)
    if (option.get("blocked") or not match or not VERSION.fullmatch(version)
            or packages["policy"].get(name, {}).get("candidate") != version):
        raise ValueError("The selected Ubuntu driver is blocked or no longer matches the APT candidate.")
    flavor = match[1]
    if not re.fullmatch(r"[0-9][a-z0-9.+-]*", kernel):
        raise ValueError("The running kernel release is not a safe Ubuntu package suffix.")
    targets = {name: version}
    prebuilt = _prebuilt(probe, report, flavor, version)
    if prebuilt:
        targets.update(prebuilt)
        return targets

    host = report["system"]
    if (host["secure_boot"] != "disabled" or host.get("module_sig_enforce") in ("Y", "1")
            or re.search(r"\[(?:integrity|confidentiality)\]", host.get("lockdown") or "")):
        raise ValueError(f"No matching Ubuntu prebuilt modules for {name} on {kernel}. "
                         "DKMS needs a verified signing path when Secure Boot is enabled or unknown. "
                         "Check mokutil --sb-state, apply normal Ubuntu updates and boot the updated kernel. "
                         "Keep Secure Boot enabled.")
    dkms = "nvidia-dkms-" + flavor
    info = packages["driver_candidates"].get(dkms, {})
    if (info.get("origin") != "Ubuntu" or info.get("transitional") is not False or info.get("candidate") != version):
        raise ValueError(f"No exact Ubuntu {dkms} candidate for {version}. Refresh APT or choose another driver.")
    targets[dkms] = version
    if not report["kernel"]["headers"]:
        headers = "linux-headers-" + kernel
        candidate = packages["policy"].get(headers, {}).get("candidate")
        if not candidate or not VERSION.fullmatch(candidate) or (
                packages["installed"].get(headers, {}).get("status") == "installed"):
            raise ValueError(f"No usable {headers}. Check Ubuntu updates and boot a kernel with matching headers.")
        targets[headers] = candidate
    warnings.append(f"No matching Ubuntu prebuilt module pair for {kernel}. DKMS will build the driver locally.")
    return targets


def _review_install(probe, name, version, old, targets):
    """Allow new dependencies, but keep unrelated installed packages unchanged."""
    base = name.split(":")[0]
    if not (STACK.fullmatch(base) or base in targets or DEPENDENCY.fullmatch(base)):
        raise ValueError(f"APT would change an unexpected package ({name}). Review Ubuntu updates separately.")
    if base.startswith(("nvidia-driver-", "nvidia-dkms-", "nvidia-headless-", "linux-modules-")) and base not in targets:
        raise ValueError(f"APT proposed an unexpected NVIDIA driver or module ({name}).")
    if old and old["status"] == "installed":
        if not STACK.fullmatch(base) and base not in targets:
            raise ValueError(f"APT would change unrelated installed package {name}. Review Ubuntu updates first.")
        if old["version"] != version:
            result = probe.run("driver_compare_" + name, ["dpkg", "--compare-versions", version, "ge", old["version"]],
                               "Check for package downgrades")
            if not _usable(result):
                raise ValueError(f"Cannot rule out a downgrade of {name}.")


def _review(probe, result, report, targets):
    """Check every simulated operation and reconcile it against apt-get's totals."""
    if not _usable(result):
        reason = (result.stderr or result.stdout or result.status).strip()[-700:]
        raise ValueError(f"APT simulation failed. Check apt-get -s check and your package indexes. {reason}")
    if re.search(r"will be DOWNGRADED|held packages will be changed", result.stdout, re.I):
        raise ValueError("APT proposes a downgrade or held package change.")
    packages = report["packages"]
    held = {name.split(":")[0] for name in packages["held"]}
    # apt-get omits the native suffix which dpkg-query reports on Multi-Arch: same.
    native = {"x86_64": "amd64", "aarch64": "arm64"}.get(report["system"]["architecture"])
    installed = {name.removesuffix(f":{native}"): record for name, record in packages["installed"].items()}
    allowed = set(driver_packages(installed))
    added, configured, removed = {}, {}, set()
    operations = []
    for line in result.stdout.splitlines():
        op, _, details = line.partition(" ")
        if op not in ("Remv", "Purg", "Inst", "Conf"):
            continue
        name, _, fields = details.partition(" ")
        name = name.removesuffix(f":{native}")
        if not apt.PACKAGE.fullmatch(name) or name.split(":")[0] in held:
            raise ValueError(f"APT proposed an invalid or held package change ({name}).")
        old = installed.get(name)
        if op in ("Remv", "Purg"):
            if name not in allowed or name in removed or (op == "Purg") != (not targets):
                raise ValueError(f"Unsafe removal of {name}. Only the selected NVIDIA stack can be removed.")
            version = old["version"]
            removed.add(name)
        else:
            if not targets:
                raise ValueError(f"Purging the driver would install or configure {name}. Review dependencies first.")
            match = re.search(r"\((\S+) Ubuntu[: ]", fields)
            if not match or not VERSION.fullmatch(match[1]):
                raise ValueError(f"Cannot verify an Ubuntu version for {name}. Check package origins.")
            version = match[1]
            if op == "Inst":
                _review_install(probe, name, version, old, targets)
                added[name] = version
            else:
                configured[name] = version
        operations.append([op, name, version])
    totals = re.findall(r"^(\d+) upgraded, (\d+) newly installed, (\d+) to remove\b", result.stdout, re.M)
    if len(totals) != 1:
        raise ValueError("APT omitted a recognized transaction summary.")
    upgraded, new, deleted = map(int, totals[0])
    if (upgraded + new != len(added) or deleted != len(removed) or added != configured
            or len(operations) != 2 * len(added) + len(removed) or removed.intersection(added)):
        raise ValueError("APT simulation is incomplete or contains conflicting operations.")
    if not targets and removed != allowed:
        raise ValueError("APT did not plan a complete purge of the selected NVIDIA packages.")
    for name, version in targets.items():
        old = installed.get(name, {})
        if name in removed or added.get(name, old.get("version") if old.get("status") == "installed" else None) != version:
            raise ValueError(f"APT did not select the requested {name}={version}.")
    return operations


def prepare(probe, report, option):
    """Return a pinned, simulated plan. None means purge the installed Ubuntu driver stack."""
    _preflight(probe, report)
    warnings = []
    targets = {}
    installed = report["packages"]["installed"]
    stack = driver_packages(installed)
    if any(name.split(":")[0].endswith(("-", "+")) for name in stack):
        raise ValueError("An installed package name contains an ambiguous APT action suffix.")
    if option is None:
        warnings.append("Purge removes Ubuntu NVIDIA driver packages and their package-managed settings. "
                        "User files, CUDA toolkits, manual configuration, logs and unrelated packages stay in place.")
        argv = [*APT, "purge", *stack] if stack else []
    else:
        targets = _targets(probe, report, option, warnings)
        # A previous DKMS build can override a matching prebuilt module after reboot.
        obsolete = [name + "-" for name in stack if installed[name]["status"] == "installed"
                    and name.startswith("nvidia-dkms-") and name not in targets]
        argv = [*APT, "install", *(f"{key}={value}" for key, value in targets.items()), *obsolete]
    operations = []
    if argv:
        operations = _review(probe, apt.simulate(probe, argv), report, targets)
        if targets and any(op == "Remv" for op, _, _ in operations):
            warnings.append("Switching drivers removes conflicting NVIDIA packages. Older kernels may lose NVIDIA support.")
        elif targets and operations:
            argv.insert(1, "--no-remove")
            if _review(probe, apt.simulate(probe, argv), report, targets) != operations:
                raise ValueError("Adding the APT removal guard changed the proposed transaction.")
    return {"argv": argv if operations else [], "operations": operations, "warnings": warnings, "targets": targets}


def recheck(probe, report, option, plan):
    """Run immediately before applying, while holding the host recovery lock."""
    current = probe.run("driver_dpkg", DPKG, "Refresh installed packages", 30)
    holds = probe.run("driver_holds", ["apt-mark", "showhold"], "Refresh package holds", 20)
    if (not _usable(current) or not _usable(holds)
            or apt.parse_installed(current.stdout) != report["packages"]["installed"]
            or holds.stdout.splitlines() != report["packages"]["held"]):
        raise ValueError("Package inventory or holds changed after review. Start with a fresh plan.")
    if prepare(probe, report, option) != plan:
        raise ValueError("APT changed the proposed transaction after review. Start with a fresh plan.")
