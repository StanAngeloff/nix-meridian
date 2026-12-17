# The inbox: what wants Stan's attention arrives as windows under the tmux inbox's header,
# each opening a Claude Code session there, at once or after a confirmation screen (main.py, core.py).
# Routines find what is due, each on its own timer:
# sessions at fixed times (routines/schedule), the review requests on GitHub (routines/github-reviews),
# and the reviews of Stan's own pull requests there (routines/github-feedback).
# Each routine adds itself to nix-meridian.claude.inbox.routines, and the core runs it.
{
  claude-bubble,
  claude-sessions,
  claude-cc,
}:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  routines = config.nix-meridian.claude.inbox.routines;

  claude-inbox = pkgs.callPackage ./package.nix {
    # Built as home/apps/tmux/default.nix builds it, so it is the same package.
    navigator = pkgs.callPackage ../../tmux/navigator/package.nix {
      links = import ../footer-links.nix;
    };
    inherit (claude-bubble) notification;
    inherit claude-sessions claude-cc;
  };

  routineType = types.submodule {
    options = {
      description = mkOption {
        type = types.str;
        description = "What the routine looks for, for its systemd units.";
      };
      command = mkOption {
        type = types.nonEmptyListOf types.str;
        description = "The command that prints the routine's items, one JSON object per line (items.py).";
      };
      timer = mkOption {
        type = types.attrsOf types.anything;
        example = {
          OnCalendar = "*:0/5";
        };
        description = "The [Timer] section of the routine's timer, which says when it polls.";
      };
    };
  };
in
{
  imports = [
    (import ./routines/schedule { inherit claude-inbox; })
    (import ./routines/github-reviews { inherit claude-inbox; })
    (import ./routines/github-feedback { inherit claude-inbox; })
  ];

  options.nix-meridian.claude.inbox.routines = mkOption {
    type = types.attrsOf routineType;
    default = { };
    internal = true;
    description = "The routines the inbox runs, by name, which also names their units and their folder of offers. Each routine's module adds its own.";
  };

  config = lib.mkIf (routines != { }) {
    # On PATH as well, for `cc inbox`, which runs it from there.
    home.packages = [ claude-inbox ];

    systemd.user.services = lib.mapAttrs' (
      name: routine:
      lib.nameValuePair "claude-inbox-${name}" {
        Unit.Description = "Inbox: ${routine.description}";
        Service = {
          Type = "oneshot";
          ExecStart = lib.escapeShellArgs (
            [
              (lib.getExe claude-inbox)
              "poll"
              name
            ]
            ++ routine.command
          );
          # gh, tmux-inbox and claude-cc come from the profile. A tmux server tmux-inbox has to start takes this environment,
          # and every pane inherits it, so PATH names the profile rather than whatever the user manager inherited.
          # The tmux socket lies where the shell profile's TMUX_TMPDIR puts it, which a unit does not read.
          Environment = [
            "PATH=/run/wrappers/bin:${config.home.profileDirectory}/bin:/run/current-system/sw/bin"
          ]
          ++ lib.optional config.programs.tmux.secureSocket "TMUX_TMPDIR=%t";
        };
      }
    ) routines;

    systemd.user.timers = lib.mapAttrs' (
      name: routine:
      lib.nameValuePair "claude-inbox-${name}" {
        Unit.Description = "Inbox timer: ${routine.description}";
        Timer = routine.timer;
        Install.WantedBy = [ "timers.target" ];
      }
    ) routines;
  };
}
