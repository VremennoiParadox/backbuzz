#!/usr/bin/env bash
# Spike: a throwaway headless sway to screenshot the BackBuzz window without
# touching the real desktop. Prints its WAYLAND_DISPLAY path.
set -euo pipefail
RT="/run/user/$(id -u)/bb-uitest"
mkdir -p -m 700 "$RT"
cat > "$RT/sway.conf" <<EOF
output HEADLESS-1 mode --custom ${1:-1100x820}@30Hz scale 1
default_border none
exec sh -c 'echo "\$WAYLAND_DISPLAY \$SWAYSOCK" > $RT/state'
EOF
rm -f "$RT/state"
exec env -i HOME="$HOME" USER="$USER" PATH="$PATH" LANG="${LANG:-C.UTF-8}" \
  XDG_DATA_DIRS="$XDG_DATA_DIRS" XDG_RUNTIME_DIR="$RT" \
  WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDER_DRM_DEVICE=/dev/dri/renderD129 \
  sway --unsupported-gpu -c "$RT/sway.conf"
