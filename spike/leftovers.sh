#!/usr/bin/env bash
# Spike: list our processes still tied to the hidden desktop, and its mounts.
RT="/run/user/$(id -u)/backbuzz"
n=0
for p in /proc/[0-9]*; do
  [ "$(stat -c %u "$p" 2>/dev/null)" = "$(id -u)" ] || continue
  if tr '\0' '\n' < "$p/environ" 2>/dev/null | grep -qx "XDG_RUNTIME_DIR=$RT"; then
    echo "  ${p#/proc/} $(cat "$p/comm" 2>/dev/null)"; n=$((n+1))
  fi
done
echo "processes: $n, mounts: $(grep -c "$RT" /proc/mounts)"
