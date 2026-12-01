# Pull requests waiting on Stan's review, offered in the tmux inbox.
# Every five minutes a poll looks for review requests in the watched repositories,
# and opens an inbox window for each one nothing has answered yet, with a notification.
# The window shows the pull request and starts its review session on Enter (picker.py); see poll.py for what answers one.
# Every file in ./entries declares one watched repository under nix-meridian.claude.reviews, named owner--name.nix for it.
{ claude-bubble }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  reviews = config.nix-meridian.claude.reviews;

  reviewType = types.submodule (
    { name, ... }:
    {
      options = {
        repository = mkOption {
          type = types.strMatching "[^/[:space:]]+/[^/[:space:]]+";
          default = builtins.replaceStrings [ "--" ] [ "/" ] name;
          defaultText = "the entry's name with -- as /, so owner--name.nix watches owner/name";
          description = "The GitHub repository whose review requests are offered, as owner/name.";
        };
        checkout = mkOption {
          type = types.strMatching "/.*";
          description = "The checkout the review session starts in, which decides its plugins, its .mcp.json servers and the .envrc it loads.";
        };
        session = mkOption {
          type = types.strMatching ".*[{][{]number[}][}].*";
          example = "x-review-pr-{{number}}";
          description = "The session's name, {{number}} standing for the pull request's. A session by this name, running or past, counts as the review taken up.";
        };
        prompt = mkOption {
          type = types.nonEmptyStr;
          example = "/review-pr {{repository}}#{{number}}";
          description = "The prompt the session starts with, {{repository}} and {{number}} standing for the pull request's.";
        };
        profile = mkOption {
          type = types.nullOr types.str;
          default = null;
          description = "The account profile the picker starts on (cc -P); Tab picks another. null starts on the default profile.";
        };
      };
    }
  );

  claude-reviews = pkgs.callPackage ./package.nix {
    # Built as home/apps/tmux/default.nix builds it, so it is the same package.
    navigator = pkgs.callPackage ../../tmux/navigator/package.nix {
      links = import ../footer-links.nix;
    };
    inherit (claude-bubble) notification;
    repositories = lib.mapAttrs' (
      _: review: lib.nameValuePair review.repository (removeAttrs review [ "repository" ])
    ) reviews;
  };
in
{
  options.nix-meridian.claude.reviews = mkOption {
    type = types.attrsOf reviewType;
    default = { };
    description = "Repositories whose review requests open in the tmux inbox, by name. `claude-reviews pick owner/name#number` opens one by hand.";
  };

  config = lib.mkMerge [
    {
      nix-meridian.claude.reviews =
        lib.mapAttrs'
          (file: _: lib.nameValuePair (lib.removeSuffix ".nix" file) (import (./entries + "/${file}")))
          (
            lib.filterAttrs (file: kind: kind == "regular" && lib.hasSuffix ".nix" file) (
              builtins.readDir ./entries
            )
          );

      assertions =
        let
          repositories = map (review: review.repository) (lib.attrValues reviews);
        in
        [
          {
            assertion = lib.allUnique repositories;
            message = "nix-meridian.claude.reviews: a repository is watched twice: ${toString repositories}";
          }
        ];
    }

    (lib.mkIf (reviews != { }) {
      # On PATH as well, so `claude-reviews pick owner/name#number` opens the picker by hand.
      home.packages = [ claude-reviews ];

      systemd.user.services.claude-reviews = {
        Unit.Description = "Look for review requests and offer them in the tmux inbox";
        Service = {
          Type = "oneshot";
          ExecStart = "${lib.getExe claude-reviews} poll";
          # gh and tmux-inbox come from the profile. A tmux server tmux-inbox has to start takes this environment,
          # and every pane inherits it, so PATH names the profile rather than whatever the user manager inherited.
          # The tmux socket lies where the shell profile's TMUX_TMPDIR puts it, which a unit does not read.
          Environment = [
            "PATH=/run/wrappers/bin:${config.home.profileDirectory}/bin:/run/current-system/sw/bin"
          ]
          ++ lib.optional config.programs.tmux.secureSocket "TMUX_TMPDIR=%t";
        };
      };

      systemd.user.timers.claude-reviews = {
        Unit.Description = "Look for review requests every five minutes";
        Timer.OnCalendar = "*:0/5";
        Install.WantedBy = [ "timers.target" ];
      };
    })
  ];
}
