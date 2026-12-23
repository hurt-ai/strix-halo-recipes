#!/usr/bin/env bash
# GPU firmware of linux-firmware 20261019 for a Strix Halo. Usage: sudo ./gpu-firmware.sh, then reboot.
# The files go to /lib/firmware/updates, which the kernel reads first. CHECK_ONLY=1 downloads and verifies, nothing more.
set -euo pipefail
[ "${CHECK_ONLY:-0}" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run it with sudo" >&2; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT; cd "$tmp"
cat > SUMS <<'S'
0aaca8a01b2237fca1b3c0cd082b5e12a271df334ff368bbf8e2be17f192b785  gc_11_5_1_imu.bin
4c4dd30c22d4f7f2c5d3a19c645f505e30cdac115a91c65791e2651b22932175  gc_11_5_1_me.bin
e49964d5e58686c53e66d98d4e3b9fab70e98fad3b28379c6e60aed03c83ee80  gc_11_5_1_mec.bin
02edbd9fe20ff73977046c5159a92187447dd5e9cb11b0a7be6343e2df40db20  gc_11_5_1_mes1.bin
588c11015b4bfdd81ff814c96d059552d204942f1beb772aeb5d46d006e35945  gc_11_5_1_mes_2.bin
633404d8db1dc03fe997f7d0d0e15ef908069727abaf9de55841be3f3c97348b  gc_11_5_1_pfp.bin
92731ecabbeb77865fb71787b4268dc738a58779f1190bdc2056482cb88a08f6  gc_11_5_1_rlc.bin
S
while read -r _ file; do
  curl -fsSL --retry 3 -o "$file" "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/20261019/amdgpu/$file"
done < SUMS
sha256sum -c SUMS
[ "${CHECK_ONLY:-0}" = 1 ] && exit 0
install -d /lib/firmware/updates/amdgpu
install -m 644 gc_11_5_1_*.bin /lib/firmware/updates/amdgpu/
update-initramfs -u -k all
echo "done; reboot"
