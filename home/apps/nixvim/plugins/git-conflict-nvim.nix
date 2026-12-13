{ pkgs, ... }:
{
  programs.nixvim.plugins.git-conflict = {
    enable = true;
    package = pkgs.vimPlugins.git-conflict-nvim;
  };
}
