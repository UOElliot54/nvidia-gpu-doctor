# Diagnostic commands

These commands inspect the system. Results are recorded in private `report.json`. Exit zero means successful command execution. Evidence can still be absent when the command output is empty.

| Command | Arguments, purpose and interpretation |
| --- | --- |
| `mokutil --sb-state` | Reads UEFI Secure Boot state and possible Setup Mode. Missing variables, non-UEFI boot or permission errors leave state unknown. |
| `systemd-detect-virt` | Identifies a VM or container. Explicit `none` with exit 1 is bare-metal evidence. Unknown status prevents repair. |
| `lspci -Dnnk` | `-D` includes domains, `-nn` names and numeric IDs, `-k` drivers. A usable inventory with no `10de` establishes observed absence. Readable sysfs can cover missing pciutils. |
| `lspci -D -t` | Shows a domain-aware PCI tree. Compare with sysfs ancestry and the board's slot mapping. Unavailable output leaves that view untested. |
| `dkms status` | Lists registered modules, versions, kernel/architecture and lifecycle state. `installed` is scoped to the named kernel. The utility may be absent with precompiled modules. |
| `modinfo -k RELEASE nvidia` | Reads installed metadata for the named kernel. Shows license, version, vermagic, dependencies, signer, path and firmware. A missing module differs from a missing tool. |
| `modprobe --showconfig` | Prints effective module policy including blacklists and install overrides. It does not insert modules. |
| `modprobe --dry-run --verbose nvidia` | Shows the module insertion and dependency commands without executing them. GPU Doctor withholds module loading when an install hook appears or the preview fails. |
| `lsinitramfs /boot/initrd.img-RELEASE` | Lists the current kernel archive. It may identify NVIDIA, Nouveau and modprobe paths. A missing entry alone does not prove which policy is active. |
| `journalctl --no-pager -k -b 0 -n 5000 -o short-monotonic -q` | Reads the most recent 5,000 kernel entries for current boot `0`. The output uses time relative to boot. Paging and routine notices are disabled. Permission or retention can limit evidence. |
| `journalctl --no-pager -k -b -1 -n 5000 -o short-monotonic -q` | Same check for previous boot `-1`. Missing output is recorded independently of the current boot. |
| `dmesg --color=never` | Reads the current ring buffer without ANSI colors when the journal is unavailable or empty. Permission can be restricted and old records can rotate out. |
| `nvidia-smi --query-gpu=index,pci.bus_id,name,driver_version,memory.total,uuid --format=csv,noheader,nounits` | Queries six fields through NVML. Parsed rows match PCI addresses. NVML errors, a mismatch or absent addresses require investigation. UUIDs stay private. |
| `nvidia-smi -q` | Queries detailed per-GPU information including GSP version after successful enumeration. It does not run a workload. |
| `ldconfig -p` | Prints the dynamic loader cache. The utility records `libnvidia-ml.so` entries. A cache entry alone cannot demonstrate compatibility. |
| `dpkg-query -W -f=FORMAT` | Lists package records. The format separates binary name, installation status and full version with tabs. Unpacked and retained-config states are distinguishable. |
| `apt-mark showhold` | Lists held packages. Successful empty output reports no holds. Unavailable results block package changes. |
| `apt-get -o DPkg::Lock::Timeout=0 -o Acquire::Retries=0 -s check` | Simulates dependency checks. The `-o` options avoid waiting on locks or retrying downloads. Missing permissions and unavailable tools leave the result unknown. |
| `ubuntu-drivers devices` | Ubuntu's recommendations for individual devices. Driver discovery also checks candidate metadata and hardware aliases. |
| `apt-cache pkgnames PREFIX` | Lists known package names in local APT indexes. Old or incomplete indexes can omit candidates. |
| `apt-cache policy PKG ...` | Includes installed/candidate versions and known sources. `(none)` means no candidate. |
| `apt-cache show --no-all-versions PKG ...` | Reads candidate dependencies, redirects, conflicts, breaks and modaliases. A missing modalias supplies no compatibility evidence. |

## Files and topology

`./gpu-doctor system` prints the observed board, board revision, whole-system model, BIOS vendor/version/date, CPU, boot mode, OS and kernels. It uses the same local system probes as the full audit and labels unavailable fields. Its BIOS search queries can be copied into a search engine. An OEM board name and the system model may differ, so use the system model as the search starting point for OEM-specific firmware.

The utility reads `/etc/os-release`, DMI board/BIOS identification, CPU and memory info, taint and command line from `/proc`, lockdown and UEFI/module state in `/sys`, and boot image and config files in `/boot`. It checks headers through `/lib/modules/RELEASE/build`, internal DKMS logs under `/var/lib/dkms`, `/dev/nvidia*`, and configuration under `/etc/modprobe.d`, `/etc/initramfs-tools` and `/etc/default/grub`. Failed reads leave missing evidence.

PCI sysfs supplies vendor, device, class, drivers, slot labels, negotiated and maximum link, BAR resources, AER counters and power state where available. An endpoint's ancestor bridges come from its sysfs path. An empty bridge can be unused or inactive. Confirm the physical slot mapping before attributing an empty port's errors to the GPU.
