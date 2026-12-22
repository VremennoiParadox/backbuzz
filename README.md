# BackBuzz

BackBuzz runs [Revolution Macro](https://revolutionmacro.com/) and Roblox ([Sober](https://vinegarhq.org/Sober/)) on a hidden desktop, so Bee Swarm Simulator keeps macroing while you use your Linux PC. The macro has no access to your mouse, keyboard, screen or speakers.

It's a GTK window plus a systemd user service, packaged as a Nix flake with a home-manager module.

What it does:

- Start runs everything: it opens the hidden desktop, starts Revolution there and presses Revolution's Start key.
- A live view shows the hidden game or Revolution's window. Take control lets you click and type into it, and Ctrl+Alt+Esc gives control back.
- Play myself pauses the macro and opens Roblox on your own desktop. Give back, or closing Roblox, hands the game back to the macro.
- It restarts Roblox or Revolution if they crash or freeze, waiting longer after each failure.
- It can start at login or follow a weekly schedule.
- Preferences set the game's frame rate, Sober's graphics preset, and whether Revolution's AI runs on the graphics card.

## Requirements

- x86_64 Linux with Nix flakes. Tested only on NixOS 26.11 with Hyprland. The hidden desktop runs its own compositor, so it doesn't matter which desktop you use.
- A graphics card with Vulkan. BackBuzz prefers an NVIDIA card and otherwise uses the first one it finds. Tested only on NVIDIA (RTX 5070, driver 610.57.04).
- Flatpak, with [Sober](https://flathub.org/apps/org.vinegarhq.Sober) installed from Flathub and signed in to your Roblox account.
- Revolution Macro's Linux build. It's a `.flatpak` beta from Revolution's Discord, so BackBuzz can't download it for you. Tested with v0.9d-hotfix3-prerelease5.

## Install

Add the flake to your inputs:

```nix
backbuzz.url = "github:VremennoiParadox/backbuzz";
backbuzz.inputs.nixpkgs.follows = "nixpkgs";
```

Then enable the module in your home-manager configuration (this assumes `inputs` is passed to it through `extraSpecialArgs`):

```nix
imports = [ inputs.backbuzz.homeManagerModules.default ];
programs.backbuzz.enable = true;
```

Rebuild. BackBuzz appears in your app launcher, and the `backbuzz` user service starts with your graphical session. The service only starts macroing at login if you turn on Start at login.

Without home-manager, install the package with `nix profile install github:VremennoiParadox/backbuzz`. Then run `backbuzz-daemon` in your session (a systemd user service works) and open `backbuzz`.

## First run

1. Open BackBuzz. On the setup page, click Add build… and pick Revolution's `.flatpak`. BackBuzz installs it for your user.
2. Click Open Revolution, switch the live view to Revolution and click Take control. Sign in and set Revolution up the way you would on Windows. Ctrl+Alt+Esc gives control back.
3. Click Start. Later runs only need this step.

## How it works

```
 your desktop                             hidden desktop (headless sway, on the GPU)
 ┌───────────────────────┐                ┌─────────────────────────────────────────┐
 │ BackBuzz window       │  live frames   │ HEADLESS-1  1920×1080   Roblox (Sober)  │
 │  · live view ◄────────┼────────────────┤ HEADLESS-2  1024×640    Revolution      │
 │  · Take control ──────┼──► inputd ────►│ virtual keyboard + mouse (Wayland only) │
 └──────────┬────────────┘                │ own D-Bus bus, own XDG_RUNTIME_DIR      │
            │ unix socket                 └─────────────────────────────────────────┘
 ┌──────────▼────────────┐                              ▲
 │ backbuzz-daemon       │──── starts / watches ────────┘
 │ (systemd user service)│     restarts on crash, schedule, "Play myself"
 └───────────────────────┘
```

The hidden desktop is `sway` with its headless backend, rendering with Vulkan on the graphics card. It has no real input devices, and it gets its own `XDG_RUNTIME_DIR` and session bus. Apps started there can't open windows on your desktop, and they have no audio unless you turn on Hear the game.

`backbuzz-inputd` keeps a virtual keyboard and mouse plugged into the hidden desktop. Roblox never subscribes to input without them. BackBuzz uses them to press Revolution's Start key, and Take control goes through them too.

Revolution runs with `--nodevice=all --device=dri --nofilesystem=xdg-run/hypr`, which is stricter than the Flatpak asks for. It can't open `/dev/uinput`, a kernel-level fake keyboard that would type into your real desktop, and it can't talk to Hyprland.

With uinput blocked, Revolution sends input through a RemoteDesktop portal session that must also share the Roblox window. No packaged portal does both on sway, so BackBuzz has its own, `backbuzz-portal` (`portal.py`), which runs only on the hidden desktop's private bus. The window stream comes from `xdg-desktop-portal-wlr`, whose chooser script always picks Roblox, so no dialog appears, and Revolution's `Notify*` input calls become inputd requests.

Revolution starts Sober itself with `flatpak-spawn --host --clear-env`, which forwards Revolution's `WAYLAND_DISPLAY` but uses your real runtime folder. BackBuzz publishes the hidden display as `wayland-backbuzz` in both runtime folders, a name nothing else uses, so Roblox can only open there. Sober started this way would still reach your sound server, so a temporary Flatpak override (`!pulseaudio`) mutes it while the macro runs. Your previous override comes back on Stop. PipeWire is linked into the hidden runtime folder so screen sharing can stream.

The daemon starts and stops everything, follows the schedule and handles Play myself. When Roblox disconnects, Revolution rejoins on its own, including when Sober shows its "could not reach its servers" dialog. BackBuzz steps in only if Roblox stays gone for 3 minutes, and it always closes the old Revolution before starting a new one.

## Performance

These are in Preferences → Performance.

- Game frame rate (60 to 240). BackBuzz writes it into Revolution's "Roblox FPS" setting, which sets Roblox's frame-rate cap and times Revolution's movements, and uses it as the hidden screen's refresh rate. It applies the next time you start the macro. Measured: 60 gives 60 FPS, 120 gives 119 FPS.
- Graphics: Sober's preset (performance, balanced or quality) while the macro runs. Your own setting comes back on Stop.
- Revolution's AI on the graphics card. Once Revolution believes the GPU crashed it, it runs its AI on the CPU at about 120 ms a frame (around 8 frames a second). It writes `gpu/ep-inflight.json` when it opens its first CUDA session and doesn't remove it unless it exits cleanly, so the next start reads that leftover as a crash. Before each start, BackBuzz removes the stale marker and any crashed verdict, and it stops Revolution gracefully. On the GPU, the AI takes about 4 to 8 ms a frame and gathers at about 19 frames a second. Turn this off if Revolution ever really crashes on your GPU.
- Live view: 6, 15 or 30 FPS. This only affects BackBuzz's preview.

## Known limits

- Sober allows one instance, so Play myself pauses the macro. Revolution attaches to any running Sober, so Start refuses while Roblox is open on your screen.
- Revolution's Start (F1), Pause (F2) and Stop (F3) keys only work while its window has focus. BackBuzz presses Start for you; use Take control for the others.
- Roblox ignores the keyboard until its window has been clicked once. BackBuzz clicks into the game after launching it.
- The game screen is fixed at 1920×1080 at 100% scale, which is what Revolution expects.
- The virtual mouse drops a press of a button that's already held, as a real mouse would. wlroots 0.20 counts a second press, doesn't pass it on, and then holds back releases until the count gets back to zero. Revolution presses the left button again every second while it gathers, so without this Roblox never saw the release and ignored every later click. In Revolution's log, that shows up as repeated "Inventory did not open".

## Files

- Settings: `~/.config/backbuzz/config.toml`
- Activity log: `~/.local/state/backbuzz/events.jsonl`
- Logs from the hidden desktop, inputd, the portal and Revolution: `~/.local/state/backbuzz/logs/`

## Develop

```sh
nix develop
PYTHONPATH=src python -m backbuzz.daemon     # the service
PYTHONPATH=src python -m backbuzz.app.main   # the window
python -m pytest -q
```

`spike/` holds the throwaway scripts used to prove the design and debug live runs. The daemon and app don't use them. [`docs/research.md`](docs/research.md) is the research behind the design, including the approaches it was compared with: gamescope, a standalone X server, a Windows VM and Wine.

## License

MIT. See [LICENSE](LICENSE).

BackBuzz isn't affiliated with Revolution Macro, Vinegar HQ (Sober), Roblox or Onett (Bee Swarm Simulator). Check the game's rules on macros before you use it.
