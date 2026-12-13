{ pkgs, ... }:
let
  gh-stack = pkgs.gh-stack;
in
{
  programs.gh = {
    enable = true;

    extensions = [
      gh-stack
    ];

    hosts = {
      "github.com" = {
        git_protocol = "ssh";
        user = "StanAngeloff";
      };
    };
  };

  home.file.".claude/skills/gh-stack".source = "${gh-stack}/share/skills/gh-stack/gh-stack";
}
