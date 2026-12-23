#!/usr/bin/env bash
# Kernel parameters, memory limit and GPU access for a Strix Halo on Ubuntu. Usage: sudo ./setup.sh, then reboot.
# NPU=1 keeps the NPU usable.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run it with sudo" >&2; exit 1; }
grep -q "RYZEN AI MAX" /proc/cpuinfo || { echo "this is not a Strix Halo, nothing is changed" >&2; exit 1; }

# The whole gibibytes the kernel sees, less four for the system: 120 GiB on a machine with 128 GB.
gib=$(( $(awk '/^MemTotal:/ {print $2}' /proc/meminfo) / 1048576 - 4 ))
[ "${NPU:-0}" = 1 ] && iommu="iommu=pt" || iommu="amd_iommu=off"
params="init_on_alloc=0 $iommu amdgpu.gttsize=$(( gib * 1024 )) ttm.pages_limit=$(( gib * 262144 ))"

install -d /etc/default/grub.d
# The file is read by the shell: what stands in /etc/default/grub is kept, and ours comes after it.
printf 'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT %s"\n' "$params" > /etc/default/grub.d/zz-strix-halo.cfg
update-grub

printf '%s\n' '* - memlock unlimited' 'root - memlock unlimited' > /etc/security/limits.d/90-strix-halo.conf

[ -z "${SUDO_USER:-}" ] || usermod -aG video,render "$SUDO_USER"

for carveout in /sys/class/drm/card*/device/uma/carveout; do
  if [ -e "$carveout" ]; then
    echo 0 > "$carveout"      # the first option is the minimum, 512 MB
  else
    echo "set the GPU memory (UMA frame buffer) to its minimum in the BIOS: this kernel cannot do it"
  fi
done

echo "kernel parameters: $params"
echo "done; reboot after gpu-firmware.sh"
