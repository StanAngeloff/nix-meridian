{ pkgs, ... }:
{
  programs.gnome-shell.extensions = with pkgs.gnomeExtensions; [
    {
      # extensions.gnome.org still serves version 21, which stops at GNOME 50 (ickyicky/window-calls#63);
      # upstream added 51 in this commit, so build it until a release reaches nixpkgs.
      package = window-calls.overrideAttrs {
        version = "21-unstable-2026-11-18";
        src = pkgs.fetchFromGitHub {
          owner = "ickyicky";
          repo = "window-calls";
          rev = "0e0629b297c3c375c7548999ea42778fd29c0e0c";
          hash = "sha256-td91wpdtNqejR1GYN4Ngs8/SXKsdBBMjgpbNzNzsBHk=";
        };
      };
    }
  ];
}
