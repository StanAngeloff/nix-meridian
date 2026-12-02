# The github-reviews routine: pull requests waiting on Stan's review,
# found every five minutes by a GitHub search (./github_reviews.py),
# each offered in the inbox behind its confirmation screen (./github_reviews_screen.py).
# Every file in ./entries declares one watched repository under nix-meridian.claude.github-reviews, named owner--name.nix for it.
{ claude-inbox }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  reviews = config.nix-meridian.claude.github-reviews;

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
          # Ends in a +, a stage after it or not, so every request starts a session of its own (claude-sessions' names.py).
          type = types.strMatching ".*[{][{]number[}][}].*[+]([A-Za-z][A-Za-z0-9_-]*)?";
          example = "x-review-pr-{{number}}+";
          description = "The session's name, {{number}} standing for the pull request's, ending in a +: each request starts a new session, x-review-pr-123, then x-review-pr-123#2 for a request to review it again.";
        };
        prompt = mkOption {
          type = types.nonEmptyStr;
          example = "/review-pr {{repository}}#{{number}}";
          description = "The prompt the session starts with, {{repository}} and {{number}} standing for the pull request's.";
        };
        profile = mkOption {
          type = types.nullOr types.str;
          default = null;
          description = "The account profile the confirmation screen starts on (cc -P); Tab picks another. null starts on the default profile.";
        };
      };
    }
  );

  # The watched repositories as the routine reads them, by owner/name.
  reviewsFile = pkgs.writeText "claude-inbox-github-reviews.json" (
    builtins.toJSON {
      repositories = lib.mapAttrs' (
        _: review: lib.nameValuePair review.repository (removeAttrs review [ "repository" ])
      ) reviews;
    }
  );
in
{
  options.nix-meridian.claude.github-reviews = mkOption {
    type = types.attrsOf reviewType;
    default = { };
    description = "Repositories whose review requests open in the tmux inbox, by name.";
  };

  config = {
    nix-meridian.claude.github-reviews =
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
          message = "nix-meridian.claude.github-reviews: a repository is watched twice: ${toString repositories}";
        }
      ];

    nix-meridian.claude.inbox.routines = lib.mkIf (reviews != { }) {
      github-reviews = {
        description = "review requests on GitHub";
        command = [
          (lib.getExe claude-inbox)
          "routine"
          "github-reviews"
          "${reviewsFile}"
        ];
        timer.OnCalendar = "*:0/5";
      };
    };
  };
}
