# The schedule routine: each entry is a Claude Code prompt that starts in a directory whenever one of its triggers fires,
# as an interactive session in a window of the inbox, at once, with no confirmation screen (./schedule.py).
# Each entry is a routine of its own, schedule-<entry>, polled by its own timer at the entry's times.
# Every file in ./entries declares one entry under nix-meridian.claude.schedule, named for the file.
{ claude-inbox }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  schedule = config.nix-meridian.claude.schedule;

  scheduleTrigger = types.submodule {
    options = {
      at = mkOption {
        type = types.coercedTo types.str lib.singleton (types.nonEmptyListOf types.str);
        example = "Mon..Fri 10:00";
        description = "The systemd OnCalendar expressions the entry runs at, one or a list. The build fails on one systemd-analyze cannot parse.";
      };
      maximum-drift = mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "50min";
        description = "How late a missed slot may still run, as a systemd time span. A slot missed while the machine slept or was off runs once the machine is back, unless the slot lies further back than this. null runs every missed slot.";
      };
    };
  };

  entryType = types.submodule {
    options = {
      name = mkOption {
        type = types.nullOr (types.strMatching "[^]\n]+");
        default = null;
        example = "Daily standup";
        description = "The entry's name in words, in brackets after the session in the tmux window's name, repository@session[name], so the navigator lists the window by it, with the session under it.";
      };
      triggers.schedule = mkOption {
        type = types.nullOr scheduleTrigger;
        default = null;
        description = "Runs the entry at fixed times, through a systemd timer.";
      };
      prompt = mkOption {
        type = types.nonEmptyStr;
        example = "/prepare-report Write the finished report to {{output}}";
        description = "The prompt the session starts with. A slash command runs that command or skill. {{output}} stands for the run's output file.";
      };
      output = mkOption {
        type = types.nullOr (types.strMatching "/.*");
        default = null;
        example = "/srv/reports/{{run}}.md";
        description = "A file the prompt names as {{output}}, with {{run}} standing for the run's stamp, opened when the session's notification is clicked. Its directory is made before the session starts. It must lie where the session's bubble can write.";
      };
      session = {
        cwd = mkOption {
          type = types.strMatching "/.*";
          description = "The directory the session starts in, which decides its plugins, its .mcp.json servers and the .envrc it loads.";
        };
        profile = mkOption {
          type = types.nullOr types.str;
          default = null;
          description = "The account profile the session runs as (cc -P). null runs as whichever profile is active when the session starts.";
        };
        prefix = mkOption {
          type = types.str;
          default = "x-";
          description = "The start of the session name, which reads <prefix><entry>-<run>. An .envrc can require session names to match a pattern.";
        };
      };
    };
  };

  # The entry as the routine reads it. The build fails on an OnCalendar expression or a time span systemd-analyze rejects.
  entryFile =
    name: entry:
    pkgs.runCommand "claude-inbox-schedule-${name}.json"
      {
        nativeBuildInputs = [
          pkgs.jq
          pkgs.systemd
        ];
        entry = builtins.toJSON {
          inherit name;
          title = entry.name;
          inherit (entry) prompt output;
          triggers.schedule = lib.mapNullable (schedule: {
            inherit (schedule) at maximum-drift;
          }) entry.triggers.schedule;
          session = {
            inherit (entry.session)
              cwd
              profile
              prefix
              ;
          };
        };
        passAsFile = [ "entry" ];
      }
      ''
        fail() {
          echo "nix-meridian.claude.schedule.${name}: $*" >&2
          exit 1
        }

        # Prints a systemd time span in whole seconds.
        seconds() {
          local spans
          spans=$(systemd-analyze timespan "$1") || fail "'$1' is not a systemd time span"
          echo $(($(awk '$2 ~ /^[0-9]+$/ { print $2 }' <<<"$spans") / 1000000))
        }

        mapfile -t expressions < <(jq -r '.triggers.schedule.at[]?' "$entryPath")
        for expression in "''${expressions[@]}"; do
          systemd-analyze calendar "$expression" >/dev/null || fail "systemd-analyze cannot parse '$expression'"
        done

        drift=$(jq -r '.triggers.schedule["maximum-drift"] // empty' "$entryPath")
        if [ -n "$drift" ]; then
          drift=$(seconds "$drift") || exit 1
          jq --argjson drift "$drift" '.triggers.schedule["maximum-drift-seconds"] = $drift' "$entryPath" >"$out"
        else
          cp "$entryPath" "$out"
        fi
      '';
in
{
  options.nix-meridian.claude.schedule = mkOption {
    type = types.attrsOf entryType;
    default = { };
    description = "Claude Code sessions that start on their own in the tmux inbox, by entry name. `cc inbox run schedule-<entry>` starts one by hand. `cc inbox resume schedule-<entry>` reopens its latest run.";
  };

  config = {
    nix-meridian.claude.schedule =
      lib.mapAttrs'
        (file: _: lib.nameValuePair (lib.removeSuffix ".nix" file) (import (./entries + "/${file}")))
        (
          lib.filterAttrs (file: kind: kind == "regular" && lib.hasSuffix ".nix" file) (
            builtins.readDir ./entries
          )
        );

    assertions = lib.mapAttrsToList (name: entry: {
      assertion = entry.triggers.schedule != null;
      message = "nix-meridian.claude.schedule.${name}: set a trigger, such as triggers.schedule";
    }) schedule;

    nix-meridian.claude.inbox.routines = lib.mapAttrs' (
      name: entry:
      lib.nameValuePair "schedule-${name}" {
        description = "the ${name} session, on its schedule";
        command = [
          (lib.getExe claude-inbox)
          "routine"
          "schedule"
          "${entryFile name entry}"
        ];
        timer = {
          OnCalendar = entry.triggers.schedule.at;
          # A slot missed while the machine slept or was off runs once the machine is back.
          # The routine skips a slot further back than the entry's maximum drift.
          Persistent = true;
        };
      }
    ) (lib.filterAttrs (_: entry: entry.triggers.schedule != null) schedule);
  };
}
