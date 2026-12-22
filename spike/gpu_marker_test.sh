#!/usr/bin/env bash
# Spike: start the macro with Revolution's leftover CUDA marker in place and
# report whether Revolution's AI ends up on the GPU. Usage: gpu_marker_test.sh LABEL
set -u
G=~/.var/app/com.revolutionmacro.RevolutionMacro/.local/state/RevolutionMacro
cd "$(dirname "$0")/.."
boot=$(cat /proc/sys/kernel/random/boot_id)
echo "{\"pid\":25,\"boot_id\":\"$boot\",\"key\":\"054ef41fc94ee777\",\"backend\":\"ort-cuda\",\"model\":\"bss_ocr\",\"at\":$(date +%s)}" > $G/gpu/ep-inflight.json
before=$(ls -t $G/logs/*.log | head -1)
nix develop -c python spike/bbctl.py Start 2>&1 | grep -v dirty
for _ in $(seq 60); do
  now=$(ls -t $G/logs/*.log | head -1)
  if [ "$now" != "$before" ] && grep -qE 'GPU not used|GPU inference ready' "$now"; then break; fi
  sleep 2
done
echo "== $1: $(basename "$now")"
grep -E 'GPU not used|GPU inference ready|ONNX Runtime: using' "$now" | head -2 | cut -c1-140
echo "verdict: $(cat $G/gpu/probe-verdict.json)"
nix develop -c python spike/bbctl.py Stop 2>&1 | grep -v dirty
for _ in $(seq 40); do ps -eo comm | grep -q '^revolution-macr' || break; sleep 1; done
echo "marker after stop: $(cat $G/gpu/ep-inflight.json 2>/dev/null || echo none)"
