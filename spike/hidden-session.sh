#!/usr/bin/env bash
# Spike: start a hidden, GPU-rendered headless sway session that is fully
# separate from the user's Hyprland desktop. Throwaway — the real version lives
# in the daemon. Run inside `nix shell` with sway/wtype/grim on PATH.
set -euo pipefail

RT="/run/user/$(id -u)/backbuzz-spike"   # own runtime dir: own sockets, own doc portal, no pulse socket
mkdir -p -m 700 "$RT"
STATE="$RT/state"
CONF="$RT/sway.conf"
rm -f "$STATE"

cat > "$CONF" <<EOF
output HEADLESS-1 mode --custom 1920x1080@60Hz scale 1 position 0 0
output HEADLESS-2 mode --custom 1280x800@30Hz scale 1 position 1920 0
workspace 1 output HEADLESS-1
workspace 2 output HEADLESS-2
xwayland disable
default_border none
focus_follows_mouse no
# Private bus only: never pass --systemd, that would leak into the real session.
exec dbus-update-activation-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE XDG_RUNTIME_DIR
exec sh -c 'printf "WAYLAND_DISPLAY=%s\nSWAYSOCK=%s\nDBUS_SESSION_BUS_ADDRESS=%s\n" "\$WAYLAND_DISPLAY" "\$SWAYSOCK" "\$DBUS_SESSION_BUS_ADDRESS" > $STATE'
EOF

exec env -i \
  HOME="$HOME" USER="$USER" LOGNAME="$USER" PATH="$PATH" LANG="${LANG:-C.UTF-8}" \
  LOCALE_ARCHIVE="${LOCALE_ARCHIVE:-}" \
  XDG_DATA_DIRS="$XDG_DATA_DIRS" XDG_CONFIG_DIRS="${XDG_CONFIG_DIRS:-}" \
  XDG_RUNTIME_DIR="$RT" XDG_CURRENT_DESKTOP=sway XDG_SESSION_TYPE=wayland \
  WLR_BACKENDS=headless WLR_HEADLESS_OUTPUTS=2 WLR_LIBINPUT_NO_DEVICES=1 \
  WLR_RENDER_DRM_DEVICE=/dev/dri/renderD128 \
  dbus-run-session -- sway --unsupported-gpu -c "$CONF"
