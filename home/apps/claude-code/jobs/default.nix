# A job is a Claude Code prompt that starts in a directory whenever one of its triggers fires,
# as an interactive session in a window of the tmux inbox (home/apps/tmux/inbox).
# Each job gets a systemd user service that opens one run through claude-jobs (./jobs.sh), plus one unit per trigger.
# Every file in ./entries declares one job under nix-meridian.claude.jobs, named for the file.
{ claude-jobs }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  jobs = config.nix-meridian.claude.jobs;
  tmuxDefaultSession = import ../../../../modules/lib/tmux-default-session.nix { inherit pkgs; };

  scheduleTrigger = types.submodule {
    options = {
      at = mkOption {
        type = types.coercedTo types.str lib.singleton (types.nonEmptyListOf types.str);
        example = "Mon..Fri 10:00";
        description = "The systemd OnCalendar expressions the job runs at, one or a list. The build fails on one systemd-analyze cannot parse.";
      };
      maximum-drift = mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "50min";
        description = "How late a missed slot may still run, as a systemd time span. A slot missed while the machine slept or was off runs once the machine is back, unless the slot lies further back than this. null runs every missed slot.";
      };
    };
  };

  jobType = types.submodule {
    options = {
      name = mkOption {
        type = types.nullOr (types.strMatching "[^]\n]+");
        default = null;
        example = "Daily standup";
        description = "The job's name in words. cc puts it in brackets after the session in the tmux window's name, repository@session[name], so the navigator lists the window by it, with the session under it.";
      };
      triggers.schedule = mkOption {
        type = types.nullOr scheduleTrigger;
        default = null;
        description = "Runs the job at fixed times, through a systemd timer.";
      };
      prompt = mkOption {
        type = types.nonEmptyStr;
        example = "/stans-additions:prepare-standup Write the finished sheet to {{output}}";
        description = "The prompt the session starts with. A slash command runs that command or skill. {{output}} stands for the run's output file.";
      };
      output = mkOption {
        type = types.nullOr (types.strMatching "/.*");
        default = null;
        example = "/data/tmp/cosuno/standups/{{run}}.md";
        description = "A file the prompt names as {{output}}, with {{run}} standing for the run's stamp. Its directory is made before the session starts. It must lie where the session's bubble can write.";
      };
      session = {
        cwd = mkOption {
          type = types.strMatching "/.*";
          description = "The directory the session starts in, which decides its plugins, its .mcp.json servers and the .envrc it loads.";
        };
        profile = mkOption {
          type = types.nullOr types.str;
          default = null;
          description = "The account profile the session runs as (cc -P). null runs as whichever profile is active when the job starts.";
        };
        prefix = mkOption {
          type = types.str;
          default = "x-";
          description = "The start of the session name, which reads <prefix><job>-<run>. An .envrc can require session names to match a pattern.";
        };
      };
    };
  };

  # The job as claude-jobs reads it. The build fails on an OnCalendar expression or a time span systemd-analyze rejects.
  jobFile =
    name: job:
    pkgs.runCommand "claude-job-${name}.json"
      {
        nativeBuildInputs = [
          pkgs.jq
          pkgs.systemd
        ];
        job = builtins.toJSON {
          inherit name;
          title = job.name;
          inherit (job) prompt output;
          triggers.schedule = lib.mapNullable (schedule: {
            inherit (schedule) at maximum-drift;
          }) job.triggers.schedule;
          session = {
            inherit (job.session)
              cwd
              profile
              prefix
              ;
          };
        };
        passAsFile = [ "job" ];
      }
      ''
        fail() {
          echo "nix-meridian.claude.jobs.${name}: $*" >&2
          exit 1
        }

        # Prints a systemd time span in whole seconds.
        seconds() {
          local spans
          spans=$(systemd-analyze timespan "$1") || fail "'$1' is not a systemd time span"
          echo $(($(awk '$2 ~ /^[0-9]+$/ { print $2 }' <<<"$spans") / 1000000))
        }

        mapfile -t expressions < <(jq -r '.triggers.schedule.at[]?' "$jobPath")
        for expression in "''${expressions[@]}"; do
          systemd-analyze calendar "$expression" >/dev/null || fail "systemd-analyze cannot parse '$expression'"
        done

        drift=$(jq -r '.triggers.schedule["maximum-drift"] // empty' "$jobPath")
        if [ -n "$drift" ]; then
          drift=$(seconds "$drift") || exit 1
          jq --argjson drift "$drift" '.triggers.schedule["maximum-drift-seconds"] = $drift' "$jobPath" >"$out"
        else
          cp "$jobPath" "$out"
        fi
      '';

  scheduledJobs = lib.filterAttrs (_: job: job.triggers.schedule != null) jobs;
in
{
  options.nix-meridian.claude.jobs = mkOption {
    type = types.attrsOf jobType;
    default = { };
    description = "Claude Code sessions that start on their own in the tmux inbox, by job name. `cc jobs run <job>` starts one by hand. `cc jobs resume <job>` reopens its latest run.";
  };

  config = {
    nix-meridian.claude.jobs =
      lib.mapAttrs'
        (file: _: lib.nameValuePair (lib.removeSuffix ".nix" file) (import (./entries + "/${file}")))
        (
          lib.filterAttrs (file: kind: kind == "regular" && lib.hasSuffix ".nix" file) (
            builtins.readDir ./entries
          )
        );

    assertions = lib.mapAttrsToList (name: job: {
      assertion = job.triggers.schedule != null;
      message = "nix-meridian.claude.jobs.${name}: set a trigger, such as triggers.schedule";
    }) jobs;

    systemd.user.services = lib.mapAttrs' (
      name: job:
      lib.nameValuePair "claude-job-${name}" {
        Unit.Description = "Claude Code job ${name}";
        Service = {
          Type = "oneshot";
          # A tmux server started here takes this unit's environment, which every pane inherits.
          # claude-jobs' own PATH starts with its tools, so the server is started before it runs.
          ExecStartPre = lib.getExe tmuxDefaultSession;
          ExecStart = "${lib.getExe claude-jobs} execute ${jobFile name job}";
          # claude-jobs finds claude-cc and tmux-inbox in the profile, rather than whatever PATH the user manager inherited.
          # The tmux socket lies where the shell profile's TMUX_TMPDIR puts it, which a unit does not read.
          Environment = [
            "PATH=/run/wrappers/bin:${config.home.profileDirectory}/bin:/run/current-system/sw/bin"
          ]
          ++ lib.optional config.programs.tmux.secureSocket "TMUX_TMPDIR=%t";
        };
      }
    ) jobs;

    systemd.user.timers = lib.mapAttrs' (
      name: job:
      lib.nameValuePair "claude-job-${name}" {
        Unit.Description = "Schedule of Claude Code job ${name}";
        Timer = {
          OnCalendar = job.triggers.schedule.at;
          # A slot missed while the machine slept or was off runs once the machine is back.
          # claude-jobs skips a slot further back than the job's maximum drift.
          Persistent = true;
        };
        Install.WantedBy = [ "timers.target" ];
      }
    ) scheduledJobs;
  };
}
