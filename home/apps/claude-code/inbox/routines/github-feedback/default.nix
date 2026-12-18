# The github-feedback routine: reviews of Stan's own pull requests,
# found every five minutes by a GitHub search (./github_feedback.py),
# each round offered in the inbox behind its confirmation screen (./github_feedback_screen.py),
# or, without a journal and without prompts.withoutJournal, as a notification.
# Every file in ./entries declares one watched repository under nix-meridian.claude.github-feedback, named owner--name.nix for it.
{ claude-inbox }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  feedback = config.nix-meridian.claude.github-feedback;

  feedbackType = types.submodule (
    { name, ... }:
    {
      options = {
        repository = mkOption {
          type = types.strMatching "[^/[:space:]]+/[^/[:space:]]+";
          default = builtins.replaceStrings [ "--" ] [ "/" ] name;
          defaultText = "the entry's name with -- as /, so owner--name.nix watches owner/name";
          description = "The GitHub repository whose reviews of Stan's pull requests are offered, as owner/name.";
        };
        checkout = mkOption {
          type = types.strMatching "/.*";
          description = "The checkout the session starts in, which decides its plugins, its .mcp.json servers and the .envrc it loads.";
        };
        journals = mkOption {
          type = types.strMatching "/.*";
          description = "The folder of the stories' journals, one folder each, such as sc-4242-faster-export or pr-123-fix.";
        };
        session = mkOption {
          # Ends in a +, a stage after it or not, so every round starts a session of its own (claude-sessions' names.py).
          type = types.strMatching ".*[{][{](story|number)[}][}].*[+]([A-Za-z][A-Za-z0-9_-]*)?";
          example = "{{story}}+finish";
          description = "The session's name, {{story}} standing for the journal's sc-<id>, else x- and its folder's name, or x-pr-<number> without a journal, and {{number}} for the pull request's, ending in a + and a stage or not: each round starts a new session, sc-4242/finish, then sc-4242/finish#2 and on.";
        };
        prompts = mkOption {
          description = "The prompts the session starts with, by whether the pull request's journal was found, {{journal}} standing for the journal's folder name, {{verdict}} for the round in words, and {{repository}}, {{number}} and {{story}} as in the name.";
          type = types.submodule {
            options = {
              withJournal = mkOption {
                type = types.nonEmptyStr;
                example = "/finish-story {{journal}} #{{number}} has received {{verdict}}";
                description = "The prompt for a pull request whose journal was found.";
              };
              withoutJournal = mkOption {
                type = types.nullOr types.nonEmptyStr;
                default = null;
                example = "/finish-story {{repository}}#{{number}} has received {{verdict}}. This work doesn't have a dedicated journal. Look for ongoing work that mentions it.";
                description = "The prompt for a pull request no journal is found for, so its round is still offered and its session looks for the work itself; null sends a notification instead.";
              };
            };
          };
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
  feedbackFile = pkgs.writeText "claude-inbox-github-feedback.json" (
    builtins.toJSON {
      repositories = lib.mapAttrs' (
        _: entry: lib.nameValuePair entry.repository (removeAttrs entry [ "repository" ])
      ) feedback;
    }
  );
in
{
  options.nix-meridian.claude.github-feedback = mkOption {
    type = types.attrsOf feedbackType;
    default = { };
    description = "Repositories whose reviews of Stan's pull requests open in the tmux inbox, by name.";
  };

  config = {
    nix-meridian.claude.github-feedback =
      lib.mapAttrs'
        (file: _: lib.nameValuePair (lib.removeSuffix ".nix" file) (import (./entries + "/${file}")))
        (
          lib.filterAttrs (file: kind: kind == "regular" && lib.hasSuffix ".nix" file) (
            builtins.readDir ./entries
          )
        );

    assertions =
      let
        repositories = map (entry: entry.repository) (lib.attrValues feedback);
      in
      [
        {
          assertion = lib.allUnique repositories;
          message = "nix-meridian.claude.github-feedback: a repository is watched twice: ${toString repositories}";
        }
      ];

    nix-meridian.claude.inbox.routines = lib.mkIf (feedback != { }) {
      github-feedback = {
        description = "reviews of your own pull requests on GitHub";
        command = [
          (lib.getExe claude-inbox)
          "routine"
          "github-feedback"
          "${feedbackFile}"
        ];
        timer.OnCalendar = "*:0/5";
      };
    };
  };
}
