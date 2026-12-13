{ pkgs, ... }:
{
  programs.gnome-shell.extensions = with pkgs.gnomeExtensions; [
    {
      # nixos-26.11 packages version 9, which stops at GNOME 50; version 10 adds 51.
      # Drop the override once NixOS/nixpkgs#597284 reaches release-26.11.
      package = do-not-disturb-while-screen-sharing-or-recording.overrideAttrs {
        version = "10";
        src = pkgs.fetchzip {
          url = "https://extensions.gnome.org/extension-data/do-not-disturb-while-screen-sharing-or-recordingmarcinjahn.com.v10.shell-extension.zip";
          sha256 = "0k7wy19glybrxckqc5bcgxfbqq124mzmbc3s4kgahs5y4xiq43kn";
          stripRoot = false;
        };
      };
    }
  ];
}
