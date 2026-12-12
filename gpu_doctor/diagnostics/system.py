"""Host, kernel, module and boot evidence."""

import os
import re
import socket


def system(probe):
    os_release = probe.read("/etc/os-release") or ""
    distro = {key: value.strip('"\'') for key, value in re.findall(r"^(\w+)=(.*)$", os_release, re.M)}
    cpu = probe.read("/proc/cpuinfo") or ""
    memory = probe.read("/proc/meminfo") or ""
    cmdline = probe.read("/proc/cmdline")
    kernel = probe.read("/proc/sys/kernel/osrelease") or os.uname().release
    secure = probe.run("secure_boot", ["mokutil", "--sb-state"], "Check UEFI Secure Boot")
    secure_state = None
    if secure.ok:
        answer = secure.stdout.lower()
        secure_state = "enabled" if "secureboot enabled" in answer else (
            "disabled" if "secureboot disabled" in answer else None
        )
    virtualization = probe.run("virtualization", ["systemd-detect-virt"], "Identify VM or container")
    virt = virtualization.stdout.strip() if virtualization.ok else None
    if virtualization.code == 1 and virtualization.stdout.strip() == "none":
        virt = "none"
    return {
        "distro": distro, "kernel": kernel, "hostname": socket.gethostname(),
        "architecture": os.uname().machine,
        "installed_kernels": sorted({name[8:] for name in probe.list("/boot", "vmlinuz-*") or []}),
        "cpu": next(iter(re.findall(r"(?:model name|Hardware)\s*:\s*(.*)", cpu)), None),
        "memory": dict(re.findall(r"^(MemTotal|MemAvailable):\s*(.*)", memory, re.M)),
        "dmi": {key: probe.read("/sys/class/dmi/id/" + key) for key in
                ("board_vendor", "board_name", "board_version", "sys_vendor", "product_name",
                 "bios_vendor", "bios_version", "bios_date")},
        "boot_mode": "UEFI" if probe.path("/sys/firmware/efi").is_dir() else None,
        "secure_boot": secure_state, "platform_setup_mode": "setup mode" in secure.stdout.lower() if secure.ok else None,
        "lockdown": probe.read("/sys/kernel/security/lockdown"),
        "module_sig_enforce": probe.read("/sys/module/module/parameters/sig_enforce"),
        "cmdline": cmdline, "virtualization": virt, "remote_ssh": bool(os.environ.get("SSH_CONNECTION")
                                                                       or os.environ.get("SSH_TTY")),
    }


def module_fields(info):
    fields = {}
    for line in info.stdout.splitlines():
        key, sep, value = line.partition(":")
        if sep and key in {"version", "license", "vermagic", "signer", "filename", "depends", "firmware"}:
            fields.setdefault(key, []).append(value.strip())
    return fields


def modules(probe, host):
    release = host["kernel"]
    # The release comes from the Linux kernel. Do not use it in a path unless it is a single safe component.
    if not re.fullmatch(r"[A-Za-z0-9._+-]+", release) or release in (".", ".."):
        raise ValueError("Unexpected kernel release")
    dkms = probe.run("dkms", ["dkms", "status"], "Check DKMS build and installation state", 20)
    info = probe.run("modinfo", ["modinfo", "-k", release, "nvidia"], "Inspect the running kernel's NVIDIA module")
    config = probe.run("modprobe_config", ["modprobe", "--showconfig"], "Read effective module configuration")
    preview = None
    if info.ok:
        preview = probe.run("modprobe_preview", ["modprobe", "--dry-run", "--verbose", "nvidia"],
                            "Preview NVIDIA module insertion and install hooks")
    initrd = f"/boot/initrd.img-{release}"
    if probe.path(initrd).is_file():
        probe.run("initramfs", ["lsinitramfs", initrd], "List the current initramfs contents", 35)
    loaded = probe.read("/proc/modules")
    build = f"/lib/modules/{release}/build"
    fields = module_fields(info)
    return {
        "headers": (any(probe.path(build + "/" + name).is_file() for name in
                        ("Makefile", "include/generated/utsrelease.h"))
                    if probe.path("/lib/modules").is_dir() else None),
        "info": fields, "modinfo_status": info.status, "module_present": (
            True if info.ok else False if info.status == "failed" and "not found" in info.stderr.lower() else None),
        "loaded": sorted(line.split()[0] for line in loaded.splitlines() if line.split()) if loaded is not None else None,
        "loaded_version": probe.read("/sys/module/nvidia/version"),
        "loaded_driver_description": probe.read("/proc/driver/nvidia/version"),
        "boot_config": installed_boot_config(probe, release),
        "taint": probe.read("/proc/sys/kernel/tainted"),
        "dkms": dkms.stdout if dkms.ok else None,
        "dkms_log_tails": {path: (probe.read(path, 400000) or "")[-8000:] for path in
                          probe.glob("/var/lib/dkms/nvidia*/**/make.log")[:8]},
        "initramfs_files": [line for line in probe.results.get("initramfs", {}).get("stdout", "").splitlines()
                            if re.search(r"nvidia|nouveau|modprobe\.d", line)],
        "modprobe_config": [line for line in config.stdout.splitlines()
                            if re.search(r"^(?:blacklist|install|options|softdep)\s+(?:nvidia|nouveau)\b", line)],
        "driver_overrides": [line for line in config.stdout.splitlines()
                             if re.search(r"^install\s+(?:nvidia(?:[_-]\w+)?|nouveau)\s", line)],
        "load_preview_safe": bool(preview and preview.ok and not preview.truncated and
                                  not re.search(r"^\s*install\s", preview.stdout, re.M)),
    }


def installed_boot_config(probe, release):
    files = ["/etc/initramfs-tools/modules", "/etc/initramfs-tools/initramfs.conf", "/etc/default/grub"]
    files += probe.glob("/etc/modprobe.d/*.conf")
    return {"kernel_config": {key: value for key, value in re.findall(
        r"^(CONFIG_(?:MODULE_SIG(?:_FORCE)?|LOCK_DOWN_KERNEL_FORCE_[A-Z]+|PCI_(?:MSI|QUIRKS)|PCIE(?:AER|ASPM)))=(.+)$",
        probe.read(f"/boot/config-{release}") or "", re.M)},
        "files": {path: content for path in files if (content := probe.read(path)) is not None}}


def logs(probe):
    current = probe.run("kernel_current", ["journalctl", "--no-pager", "-k", "-b", "0", "-n", "5000",
                                            "-o", "short-monotonic", "-q"], "Read this boot's kernel journal", 20)
    previous = probe.run("kernel_previous", ["journalctl", "--no-pager", "-k", "-b", "-1", "-n", "5000",
                                             "-o", "short-monotonic", "-q"], "Read the previous boot's kernel journal", 20)
    alt = None
    if not current.ok or not current.stdout.strip():
        alt = probe.run("dmesg", ["dmesg", "--color=never"], "Try the kernel ring buffer")
    return {
        "current": current.stdout if current.ok and current.stdout.strip() else
        (alt.stdout if alt and alt.ok and alt.stdout.strip() else None),
        "previous": previous.stdout if previous.ok and previous.stdout.strip() else None,
    }
