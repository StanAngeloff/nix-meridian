{ config, pkgs, ... }:
let
  # Fails the build when mise, given __MISE_REQUIRE_EXPLICIT_TRUST, still asks whether to trust a project config.
  # The variable is undocumented (mise sets it for the processes its MCP server starts), so an update can rename it,
  # and the Yes/No prompt would come back with No preselected, which ignores the config for good.
  trustRefusalCheck =
    pkgs.runCommand "mise-trust-refusal-check"
      {
        nativeBuildInputs = [
          config.programs.mise.package
          pkgs.util-linux
        ];
      }
      ''
        export HOME="$TMPDIR/home"
        export MISE_GLOBAL_CONFIG_FILE=${
          (pkgs.formats.toml { }).generate "config.toml" config.programs.mise.globalConfig
        }
        mkdir -p "$HOME" project
        printf '[tools]\npnpm = "12.26.0"\n' > project/mise.toml
        cd project
        # Runs `mise ls` in a terminal, since mise without one refuses whether or not the variable is set.
        mise_ls_in_terminal() {
          timeout 5 env "$@" script -qec 'mise ls' /dev/null </dev/null 2>&1 || true
        }
        output=$(mise_ls_in_terminal)
        if ! grep -q 'Trust them?' <<<"$output"; then
          echo "mise did not prompt in a terminal without the variable, so the check below would prove nothing:" >&2
          echo "$output" >&2
          exit 1
        fi
        output=$(mise_ls_in_terminal __MISE_REQUIRE_EXPLICIT_TRUST=1)
        if ! grep -q 'Trust them with `mise trust`' <<<"$output"; then
          echo "mise ${config.programs.mise.package.version} no longer refuses untrusted config under __MISE_REQUIRE_EXPLICIT_TRUST:" >&2
          echo "$output" >&2
          exit 1
        fi
        touch "$out"
      '';
in
{
  programs.mise = {
    enable = true;
    enableZshIntegration = true;

    package = pkgs.mise;

    # See https://mise.jdx.dev/configuration.html#global-config-config-mise-config-toml
    globalConfig = {
      settings = {
        idiomatic_version_file_enable_tools = [ "node" ];

        node = {
          # Disable compiling Node.js from source when installing versions, `programs.nix-ld.enable` must be true.
          compile = false;
        };

        paranoid = [ "config" ];

        # No community plugins: every tool installs through a backend built into mise.
        disable_backends = [
          "asdf"
          "vfox"
        ];
      };

      tool_alias = {
        node = "core:node";
        pnpm = "aqua:pnpm/pnpm";
        nx = "npm:nx";
      };
    };
  };

  # Untrusted project config fails with "Trust them with `mise trust`" instead of prompting; see trustRefusalCheck.
  home.sessionVariables.__MISE_REQUIRE_EXPLICIT_TRUST = "1";

  home.checks = [ trustRefusalCheck ];
}
