{
  config,
  inputs,
  lib,
  osConfig,
  pkgs,
  pkgs-unstable,
  ...
}:
let
  claude-code-unwrapped = inputs.claude-code-nix.packages.${pkgs.stdenv.hostPlatform.system}.default;
  claude-code = pkgs.callPackage ./package.nix {
    inherit claude-code-unwrapped;
    spellcheckLanguage = config.nix-meridian.language.code;
  };
  claude-code-statusline = pkgs.callPackage ./statusline/package.nix { };
  # Panel indicator for the subscription limits. Polls the usage endpoint itself; see package.nix.
  claude-usage-tray = pkgs.callPackage ./usage-tray/package.nix { };
  integrations = import ../mcp.nix { inherit lib pkgs pkgs-unstable; };
  # `cc remote`: phone pairing over Tailscale; see remote/package.nix.
  cc-remote = pkgs.callPackage ./remote/package.nix {
    tailscale = osConfig.services.tailscale.package;
    firstLoginCommand = "tailscale up ${lib.concatStringsSep " " osConfig.services.tailscale.extraSetFlags}";
  };
  # Bubblewrap isolation wrapper that cc launches through; also profile-installed so it is runnable directly by name.
  claude-bubble = pkgs.callPackage ./bubble/package.nix {
    inherit claude-code;
    # Super+T's command (home/gnome-shell/keybindings.nix), for a notification's Window button.
    terminalLauncher = "${pkgs.callPackage ../ghostty/launch/package.nix { name = "Ghostty"; }}";
    # Keyring variable names each integration needs; the bubble's secrets module resolves them host-side and injects them.
    keyringVariables = lib.unique (
      lib.concatMap (integration: integration.claude.secrets or [ ]) (lib.attrValues integrations)
    );
    # GNOME's interface settings for windows started in the bubble, serialized as Home Manager's dconf module does.
    # Their window buttons add maximize to GNOME's close-only default (Plannotator's review window draws them).
    dconfKeyfile =
      lib.generators.toINI
        { mkKeyValue = key: value: "${key}=${toString (lib.hm.gvariant.mkValue value)}"; }
        {
          "org/gnome/desktop/interface" = config.dconf.settings."org/gnome/desktop/interface" or { };
          "org/gnome/desktop/wm/preferences".button-layout = "appmenu:maximize,close";
        };
    subcommands = [
      {
        name = "remote";
        handler = lib.getExe cc-remote;
        description = "Reach cc sessions from the phone over Tailscale (setup)";
      }
      {
        name = "inbox";
        handler = lib.getExe cc-inbox;
        description = "Poll an inbox routine now or resume the session of an item (run, resume)";
      }
    ];
    # Each profile's OAuth client metadata document lives on this repository's gh-pages branch; `make switch` publishes them.
    profilesOAuthClientsBaseUrl = "https://meridian.angeloff.name";
  };
  # `cc inbox`: claude-inbox's commands (inbox/main.py), such as `cc inbox run github-reviews`.
  # claude-inbox comes from the profile: it is built with the bubble's notification, so the bubble cannot name its path.
  cc-inbox = pkgs.writeShellApplication {
    name = "cc-inbox";
    text = ''exec claude-inbox "$@"'';
  };
  # The bubble's PreToolUse arbiter; see arbiter/claude-arbiter.sh.
  claude-arbiter = pkgs.callPackage ./arbiter/package.nix { };
  # /away's PermissionRequest command hook (./notifications.nix); the away mod beside it is built with the others in ./mods.
  claude-away = pkgs.callPackage ./mods/away/hook.nix { };
  # The Claude Code version the account-profile proofs last passed on; see bubble/modules/profiles/verified-version.nix.
  profilesVerifiedVersion = import ./bubble/modules/profiles/verified-version.nix;
  # High-precedence --settings layer for bubbled sessions: the inner Bash sandbox off, no bypass-mode dialog, the arbiter.
  bubbleSettings = import ./bubble/bubble-settings.json.nix { inherit lib pkgs claude-arbiter; };
  # cc and _cc pass it as --model; bare `claude` reads it from settings.json, where every switch also resets what /model saved.
  baseModel = "claude-opus-5-5[1m]";
  # Claude Code sessions by name: what a name with a + stands for in cc, and what the inbox looks for.
  claude-sessions = pkgs.callPackage ./sessions/package.nix { };
  # The command every bubbled session starts through. See cc/package.nix.
  claude-cc = pkgs.callPackage ./cc/package.nix {
    inherit
      claude-bubble
      claude-sessions
      bubbleSettings
      baseModel
      ;
  };
in
{
  imports = [
    (import ./aliases.nix {
      inherit
        lib
        claude-code
        claude-cc
        ;
    })
    ./keybindings.nix
    ./themes.nix
    ./mods
    (import ./settings.nix {
      inherit
        claude-code-statusline
        baseModel
        ;
    })
    ./mcp.nix
    (import ./notifications.nix { inherit claude-away; })
    (import ./inbox { inherit claude-bubble claude-sessions; }) # scheduled sessions and pull requests, offered in the tmux inbox
    (import ./remote { inherit claude-cc; }) # phone remote access
    ./skills
  ];

  home.packages = [
    claude-code
    claude-bubble
    claude-bubble.notify
    claude-bubble.notificationDesktopItem
    claude-cc
    claude-usage-tray
    (pkgs.plannotator.override {
      installSkills = true;
      spellcheckLanguage = config.nix-meridian.language.tag;
      browserCommand = lib.getExe claude-bubble.wwwBrowser;
    })
  ];

  # Short slash commands for the Plannotator skills; see skills/default.nix.
  # `review` takes over the bundled /code-review's alias, so that one is typed in full.
  claude-code.skills.aliases = {
    annotate = "plannotator-annotate";
    last = "plannotator-last";
    review = "plannotator-review";
  };

  systemd.user.services.claude-usage-tray = {
    Unit = {
      Description = "Claude subscription usage in the GNOME panel";
      PartOf = [ "graphical-session.target" ];
      After = [ "graphical-session.target" ];
    };
    Service = {
      ExecStart = lib.getExe claude-usage-tray;
      Restart = "on-failure";
      RestartSec = 5;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };

  # Fails the switch when the profile layout has regressed; see bubble/modules/profiles/profiles.sh (check).
  # A Claude Code version the profile proofs have not passed on yet gets a note first, because they rest on its internals.
  home.activation.checkClaudeCodeProfiles = lib.hm.dag.entryBefore [ "writeBoundary" ] (
    lib.optionalString (claude-code-unwrapped.version != profilesVerifiedVersion) ''
      echo "Claude Code ${claude-code-unwrapped.version} is not yet verified for account profiles (last verified: ${profilesVerifiedVersion}): run cc profiles verify"
    ''
    + ''
      ${claude-bubble.subcommandHandlers.profiles} check
    ''
  );

  home.sessionVariables.CLAUDE_BUBBLE_TMUX = "1";

  programs.git.ignores = [
    ".claude/settings.local.json"
  ];

  # --without-clipboard keeps the bubble headless, so wl-copy/wl-paste cannot reach the compositor. OSC52 remains the fallback for that stricter mode.
  programs.nixvim.extraConfigLua = ''
    if vim.env.CLAUDE_BUBBLE then
      vim.g.clipboard = vim.env.CLAUDE_BUBBLE_CLIPBOARD and "wl-copy" or "osc52"
    end
  '';
}
