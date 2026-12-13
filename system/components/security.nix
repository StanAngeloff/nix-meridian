{ lib, pkgs, ... }:
{
  security.sudo = {
    extraConfig = ''
      # Prompt for a password on every escalation.
      Defaults	timestamp_timeout=0
    '';

    extraRules = [
      {
        users = [ "stan" ];
        runAs = "ALL:ALL";
        commands = [
          # nixfmt: off
          # Allow `nh switch` to activate a new configuration without a password.
          { command = "/run/current-system/sw/bin/env * ${pkgs.nh}/bin/nh __privileged *"; options = [ "NOPASSWD" ]; }
          # nixfmt: on
        ];
      }
    ];
  };

  # Learn more at https://discourse.nixos.org/t/ssl-cert-file-and-connection-issues-in-nix-shells/7856
  environment.sessionVariables.SSL_CERT_FILE = "${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt";

  services.fprintd = {
    enable = lib.mkDefault false;
  };
}
