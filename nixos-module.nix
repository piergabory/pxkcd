self:
{ config, lib, pkgs, utils, ... }:

let
  cfg = config.services.pxkcd;
in
{
  options.services.pxkcd = {
    enable = lib.mkEnableOption "the pxkcd comic watcher";

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalExpression "inputs.pxkcd.packages.\${pkgs.stdenv.hostPlatform.system}.default";
      description = "The pxkcd package to run.";
    };

    device = lib.mkOption {
      type = lib.types.str;
      default = "/dev/usb/lp0";
      description = "ESC/POS printer device.";
    };

    printerGroup = lib.mkOption {
      type = lib.types.str;
      default = "lp";
      description = "Group with write access to the printer device.";
    };

    interval = lib.mkOption {
      type = lib.types.ints.positive;
      default = 3600;
      description = "Time in seconds between checks for new comics.";
    };

    extraArgs = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "--paper-width" "58" "--upright" ];
      description = "Additional pxkcd layout or rendering arguments.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.services.pxkcd = {
      description = "Print new xkcd comics";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      path = [ pkgs.fontconfig ];
      serviceConfig = {
        DynamicUser = true;
        SupplementaryGroups = [ cfg.printerGroup ];
        StateDirectory = "pxkcd";
        ExecStart = utils.escapeSystemdExecArgs ([
          "${lib.getExe' cfg.package "pxkcd"}"
          "--watch"
          "--verbose"
          "--state-file" "/var/lib/pxkcd/last-issue"
          "--device" cfg.device
          "--interval" (toString cfg.interval)
        ] ++ cfg.extraArgs);
        Restart = "no";
      };
    };
  };
}
