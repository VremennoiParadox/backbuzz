self:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.programs.backbuzz;
in
{
  options.programs.backbuzz = {
    enable = lib.mkEnableOption "BackBuzz, Revolution Macro on a hidden desktop";
    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      description = "The BackBuzz package.";
    };
  };

  config = lib.mkIf cfg.enable {
    home.packages = [ cfg.package ];

    # The daemon owns the hidden desktop. It runs with the graphical session
    # (so it starts at login and stops at logout); closing the window doesn't
    # stop it. Whether it starts *macroing* at login is the "Start at login"
    # setting in the app.
    systemd.user.services.backbuzz = {
      Unit = {
        Description = "BackBuzz: Revolution Macro on a hidden desktop";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        ExecStart = "${cfg.package}/bin/backbuzz-daemon";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
  };
}
