#!/usr/bin/env bash
# Opens the embedded controller (EC) of the board to the fan service, now and after every reboot.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run it with sudo" >&2; exit 1; }
board=$(cat /sys/class/dmi/id/board_name)
[ "$board" = AXB35-02 ] || { echo "this board is $board, not AXB35-02; nothing is changed" >&2; exit 1; }

echo "options ec_sys write_support=1" > /etc/modprobe.d/ec_sys.conf
echo ec_sys > /etc/modules-load.d/ec_sys.conf

writable() { [ "$(cat /sys/module/ec_sys/parameters/write_support 2>/dev/null)" = Y ]; }
if ! writable; then
  # Loading the module again takes the file away from a running service, and its fans would stand where they are.
  if [ -n "$(docker ps -q --filter name='^strix-fan$' 2>/dev/null)" ]; then
    echo "stop the fan service first: docker compose down" >&2; exit 1
  fi
  modprobe -r ec_sys 2>/dev/null || true
  modprobe ec_sys || { echo "ec_sys did not load; is Secure Boot off?" >&2; exit 1; }
  writable || { echo "ec_sys is loaded without writing; reboot and run this again" >&2; exit 1; }
fi
[ -e /sys/kernel/debug/ec/ec0/io ] || { echo "the EC did not open; is Secure Boot off?" >&2; exit 1; }
echo "ok: $board, BIOS $(cat /sys/class/dmi/id/bios_version), EC $(cat /sys/class/dmi/id/ec_firmware_release)"
