{
  description = "BackBuzz: run Revolution Macro + Sober on a hidden desktop while you use your PC";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      py = pkgs.python3Packages;

      # Tools the daemon starts inside the hidden session. flatpak comes from the
      # system (it owns the Sober/Revolution installs), see the PATH suffix below.
      runtimeTools = with pkgs; [
        sway
        wayvnc
        grim
        dbus
        pulseaudio # pactl, for the optional game-audio sink
        libnotify
      ];

      backbuzz = py.buildPythonApplication {
        pname = "backbuzz";
        version = "0.1.0";
        pyproject = true;
        src = ./.;

        build-system = [ py.setuptools ];
        nativeBuildInputs = with pkgs; [
          wrapGAppsHook4
          gobject-introspection
        ];
        buildInputs = with pkgs; [
          gtk4
          libadwaita
        ];
        dependencies = [
          py.pygobject3
          py.pywayland
          py.xkbcommon
        ];
        nativeCheckInputs = [ py.pytestCheckHook ];

        dontWrapGApps = true;
        preFixup = ''
          makeWrapperArgs+=(
            "''${gappsWrapperArgs[@]}"
            # A desktop-wide LD_LIBRARY_PATH (e.g. pointing at another glib)
            # would load a second libgobject and break every GTK signal.
            --unset LD_LIBRARY_PATH
            # the hidden desktop's screen-share portal (shares sway windows)
            --set BACKBUZZ_XDPW ${pkgs.xdg-desktop-portal-wlr}
            --prefix PATH : ${pkgs.lib.makeBinPath runtimeTools}
            --suffix PATH : /run/current-system/sw/bin
          )
        '';

        postInstall = ''
          install -Dm644 data/dev.backbuzz.BackBuzz.desktop -t $out/share/applications
          install -Dm644 data/dev.backbuzz.BackBuzz.svg -t $out/share/icons/hicolor/scalable/apps
        '';

        meta.mainProgram = "backbuzz";
      };
    in
    {
      packages.${system}.default = backbuzz;

      homeManagerModules.default = import ./nix/home-manager.nix self;

      devShells.${system}.default = pkgs.mkShell {
        shellHook = ''
          unset LD_LIBRARY_PATH
          export BACKBUZZ_XDPW=${pkgs.xdg-desktop-portal-wlr}
        '';
        nativeBuildInputs = with pkgs; [ gobject-introspection ];
        buildInputs = with pkgs; [
          gtk4
          libadwaita
        ];
        packages =
          runtimeTools
          ++ (with pkgs; [
            (python3.withPackages (p: [
              p.pygobject3
              p.pywayland
              p.xkbcommon
              p.pytest
            ]))
            wtype
            wlrctl
            foot
          ]);
      };
    };
}
