{
  claude-code-statusline,
  baseModel,
}:
{
  config,
  lib,
  pkgs,
  pkgs-unstable,
  ...
}:
let
  inherit (import ./json-utils.nix { inherit lib pkgs; }) mergeIntoLiveFile;
  integrations = import ../mcp.nix { inherit lib pkgs pkgs-unstable; };
  # Marketplaces plugins may come from, and which of their plugins load in every session; see ./marketplaces.nix.
  trustedMarketplaces = import ./marketplaces.nix;
  marketplaces = lib.mapAttrs (_: marketplace: {
    source = {
      source = "github";
      repo = marketplace.repo;
    };
  }) trustedMarketplaces;
  enabledPlugins = lib.listToAttrs (
    lib.concatLists (
      lib.mapAttrsToList (
        name: marketplace: map (plugin: lib.nameValuePair "${plugin}@${name}" true) marketplace.plugins
      ) trustedMarketplaces
    )
  );
  settings = {
    "$schema" = "https://json.schemastore.org/claude-code-settings.json";
    alwaysThinkingEnabled = true;
    model = baseModel;
    effortLevel = "high";
    showThinkingSummaries = true;
    spinnerTipsEnabled = false;
    bashEditDiffEnabled = false;
    # Learn more at https://code.claude.com/docs/en/settings#sandbox-settings
    sandbox = {
      enabled = true;
      failIfUnavailable = true;
      autoAllowBashIfSandboxed = true;
      excludedCommands = [
        # GPG signing needs write access to ~/.gnupg.
        "git commit *"
      ];
      allowUnsandboxedCommands = true;
    };
    # Auto mode routes tool calls through a classifier. cc starts in bypass mode instead,
    # so a session only runs in auto mode when switched to it. We do NOT customize the classifier:
    # its built-in rules are a comprehensive backstop, it already trusts the repo you're working in, and the real checkpoint is permissions.ask below.
    # classifyAllShell is deliberately left OFF — routing every command (even ls/cat) through the classifier was far too slow.
    # Any autoMode.* override would go here, user scope only.
    #
    # Learn more at https://code.claude.com/docs/en/auto-mode-config
    #
    # Skip the one-time auto-mode opt-in dialog.
    skipAutoPermissionPrompt = true;
    # Human checkpoint. ask rules are evaluated BEFORE the classifier and always prompt — in every mode,
    # including auto and --dangerously-skip-permissions — regardless of whether the action was explicitly requested.
    # These rules are the deterministic stop for anything with an external side effect done on our behalf,
    # and for local git discards.
    # Precedence is deny > ask > allow, with specificity ignored. A tool matching both lists prompts anyway.
    #
    # Learn more at https://code.claude.com/docs/en/permissions
    permissions = {
      # Environment dumps are how live credentials reach transcripts: the bubble injects keyring secrets as environment variables,
      # so this output writes them verbatim into the session log, which outlives the process by years.
      # Denied rather than asked because printing the whole environment is never the point —
      # the question is always whether one variable is set, which `[[ -n "$NAME" ]]` answers without disclosing anything.
      #
      # This is a speed bump, not a boundary. Rules match the command prefix, so `bash -c 'echo $NAME'` still gets through,
      # and rules do not apply to commands the user runs with `!` at all.
      #
      # NOTE: `env VAR=value command` is caught as collateral; use the shell's own `VAR=value command` instead.
      deny = [
        "Bash(env)"
        "Bash(env *)"
        "Bash(printenv)"
        "Bash(printenv *)"
        "Bash(export -p)"
        # Claude Code's own OAuth tokens: nothing a session does needs them, and the bubble binds ~/.claude read-write.
        # Bash reads Claude Code can see (`cat`, a `<` redirect) are refused as well; `bash -c` or a script still gets through.
        "Read(~/.claude/.credentials.json)"
        # Since the profile migration each account keeps its tokens in its profile, and the migration backup keeps the
        # older copies; inside a bubble the session's own profile is profiles/active.
        "Read(~/.claude/profiles/*/credentials/.credentials.json)"
        "Read(~/.claude/profiles/.v2-backup/**)"
        # Claude Code's own settings, in user scope (~/.claude) and in any checkout's project and local scope:
        # a session that rewrites them can widen its own permissions or add hooks.
        # Bash writes Claude Code can see (a `>` redirect) are refused as well; a script that writes the file still gets through.
        "Edit(//**/.claude/settings.json)"
        "Edit(//**/.claude/settings.local.json)"
      ];
      ask = lib.concatMap (integration: integration.claude.ask or [ ]) (lib.attrValues integrations);
      # The read-only half of each server, named one tool at a time rather than globbed.
      # A tool listed here resolves before the auto-mode classifier runs, which saves a model round trip on the calls we make most.
      # Claude Code ignores MCP's own readOnlyHint annotation, so a server's safe tools reach the classifier until they are named here.
      allow = lib.concatMap (integration: integration.claude.allow or [ ]) (lib.attrValues integrations);
    };
    # Learn more at https://code.claude.com/docs/en/settings#attribution-settings
    attribution = {
      commit = "";
      pr = "";
    };
    env = {
      # The mods ./mods lists, colon-separated. Set here rather than in the claude wrapper so the away mod comes with the hook
      # it hands its timeout to (./notifications.nix): a session that skips user settings loads none of them.
      CLAUDE_CODE_PLUGIN_DIRS = lib.concatMapStringsSep ":" toString config.claude-code.mods;
    };
    # Declared in ./themes.nix. A pick made in /theme lasts until the next switch puts this back.
    theme = "custom:meridian-dark";
    viewMode = "verbose";
    # Wrap the prose of responses at 120 columns in a wider terminal; tables and code blocks keep the full width.
    # Learn more at https://code.claude.com/docs/en/settings-reference#maxprosewidth
    maxProseWidth = 120;
    # "Cooked for 1m 6s · done 18:05" after each response. Already the default; set so a changed default can't hide it.
    # Learn more at https://code.claude.com/docs/en/settings-reference#showturnduration
    showTurnDuration = true;
    # Stamp each message with its arrival time, to place it when scrolling back. Not in the settings reference, only in the bundled schema.
    showMessageTimestamps = true;
    # Learn more at https://code.claude.com/docs/en/settings-reference#timeformat
    timeFormat = "24-hour";
    statusLine = {
      type = "command";
      command = lib.getExe claude-code-statusline;
      padding = 0;
    };
    # Learn more at https://code.claude.com/docs/en/claude-directory#cleaned-up-automatically
    cleanupPeriodDays = 18250; # 50 years, effectively never
    footerLinksRegexes = import ./footer-links.nix;
    promptSuggestionEnabled = false;
    # No emoji suggestions after ":" in the prompt, and no replacing a typed :shortcode: with its emoji.
    emojiCompletionEnabled = false;
    # Session recap, the one-line summary shown on return after being away; /config's "Session recap" toggle writes this undocumented key.
    awaySummaryEnabled = false;
    # Idle compaction summarizes a 200K+ token conversation left idle for about 54 minutes, before its one-hour prompt cache expires.
    # Keep the conversation whole: compact only when context fills, or by hand.
    idleCompaction = false;
    # Auto-compact only as the context nears the 1M window of the [1m] models.
    # Since 2.1.334 the "auto" window stops near 400K on them, and with telemetry off that already applies here.
    autoCompactWindow = 1000000;
    spellcheck = {
      enabled = true;
      language = config.nix-meridian.language.locale;
    };
    voice = {
      enabled = false; # Don't hijack the <Space> key for voice input.
    };
  };
in
{
  # Guarded against a running session's own writes; see ./json-utils.nix.
  home.activation.updateClaudeCodeSettings =
    lib.hm.dag.entryAfter [ "writeBoundary" ]
      (mergeIntoLiveFile {
        file = "${config.home.homeDirectory}/.claude/settings.json";
        label = "Claude Code settings";
        # extraKnownMarketplaces and enabledPlugins merge per key rather than wholesale, because /plugin writes those same
        # two keys: entries added by hand neither drift nor get clobbered. Everything else here is ours to replace.
        filter = ''
          . + ${builtins.toJSON settings}
          | .extraKnownMarketplaces = ((.extraKnownMarketplaces // { }) + ${builtins.toJSON marketplaces})
          | .enabledPlugins = ((.enabledPlugins // { }) + ${builtins.toJSON enabledPlugins})
          | {"$schema": .["$schema"]} + del(.["$schema"])
        '';
      });
}
