#!/usr/bin/env bash
# Is this Strix Halo ready for a local model? Changes nothing. The exit code is the number of lines that are not ok.
bad=0
is() { if eval "$2" >/dev/null 2>&1; then echo "  ok  $1"; else echo "  NO  $1"; bad=$((bad + 1)); fi; }
# 0x1586 is the GPU of Strix Halo; an external card has the same files.
gpu=$(dirname "$(grep -lx 0x1586 /sys/class/drm/card*/device/device 2>/dev/null | head -1)")
want=$(( ($(awk '/^MemTotal:/ {print $2}' /proc/meminfo) / 1048576 - 4) * 1073741824 ))

echo "$(cat /sys/class/dmi/id/product_name), BIOS $(cat /sys/class/dmi/id/bios_version), Linux $(uname -r)"
is "Linux 6.18.4 or newer"                    'printf "6.18.4\n%s\n" "$(uname -r | cut -d- -f1)" | sort -VC'
is "the GPU may take $((want >> 30)) GiB"     '[ "$(cat "$gpu/mem_info_gtt_total")" -ge "$want" ]'
is "512 MB set aside in the BIOS"             '[ "$(cat "$gpu/mem_info_vram_total")" -eq 536870912 ]'
is "GPU firmware (MEC 0x24 or newer)"         '[ $(( $(cat "$gpu/fw_version/mec_fw_version") )) -ge 36 ]'
is "/dev/kfd and /dev/dri are there"          '[ -e /dev/kfd ] && ls /dev/dri/renderD*'
is "you are in the groups video and render"   'id -nG | grep -qw video && id -nG | grep -qw render'
is "locked memory is unlimited"               '[ "$(ulimit -H -l)" = unlimited ]'
is "docker answers without sudo"              'docker info'
echo
echo "for the .env of a model:  VIDEO_GID=$(getent group video | cut -d: -f3)  RENDER_GID=$(getent group render | cut -d: -f3)"
exit "$bad"
