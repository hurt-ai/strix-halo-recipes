#!/bin/sh
# Holds the GPU's fabric clock at its top step; on SIGTERM gives it back to the driver.
SYS=${SYS:-/host/sys}
# 0x1586 is the GPU of Strix Halo; an external AMD card has a clock file too.
gpu() { for d in "$SYS"/class/drm/card*/device; do [ "$(cat "$d/device" 2>/dev/null)" = 0x1586 ] && [ -e "$d/pp_dpm_fclk" ] && { echo "$d"; return 0; }; done; return 1; }
held() { [ "$(cat "$1/power_dpm_force_performance_level")" = manual ] && tail -n 1 "$1/pp_dpm_fclk" | grep -q '\*'; }
D=$(gpu) || { echo "no Strix Halo GPU with pp_dpm_fclk under $SYS"; exit 1; }
[ "$1" = check ] && { held "$D"; exit $?; }
trap 'echo auto > "$D/power_dpm_force_performance_level"; echo "fabric clock given back to the driver"; exit 0' TERM INT
held "$D" && echo "fabric clock held already: $(tail -n 1 "$D/pp_dpm_fclk")"
while :; do
  if ! held "$D"; then
    top=$(tail -n 1 "$D/pp_dpm_fclk" | cut -d: -f1)
    echo manual > "$D/power_dpm_force_performance_level" && echo "$top" > "$D/pp_dpm_fclk"
    sleep 5
    held "$D" && echo "fabric clock held: $(tail -n 1 "$D/pp_dpm_fclk")" || echo "fabric clock is NOT held: $(tr '\n' ' ' < "$D/pp_dpm_fclk")"
  fi
  sleep 60 & wait $!
done
