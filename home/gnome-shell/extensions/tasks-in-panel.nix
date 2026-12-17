{ pkgs, ... }:
{
  programs.gnome-shell.extensions = with pkgs.gnomeExtensions; [
    { package = tasks-in-panel; }
  ];

  dconf.settings."org/gnome/shell/extensions/tasks-in-panel" = {
    animate-on-close = false;
    button-width = -1;
    desaturate-icon = true;
    hover-raise-window = false;
    move-date = false;
    multi-monitor = false;
    show-activities = true;
    show-favorites-menu = false;
    show-focused-window = true;
    show-plus-minus = false;
    show-recent-apps-menu = false;
    show-show-desktop = false;
    show-user-id = false;
    show-window-app = false;
    show-workspaces-bar = false;
    yaru-panel = false;
  };
}
