# tmux-inbox, the windows that want attention under the default session's "-- Inbox --" header; see inbox.sh.
{
  lib,
  pkgs,
  writeShellApplication,
  coreutils,
  tmux,
  util-linux,
  # The command a navigator column runs in a window out of sight (navigator/package.nix).
  navigatorPlaceholder,
}:
let
  tmuxDefaultSession = import ../../../../modules/lib/tmux-default-session.nix { inherit pkgs; };
  replacements = {
    "@flock@" = "${util-linux}/bin/flock";
    "@navigatorPlaceholder@" = navigatorPlaceholder;
    "@realpath@" = "${coreutils}/bin/realpath";
    "@tmux@" = lib.getExe tmux;
    "@tmuxDefaultSession@" = lib.getExe tmuxDefaultSession;
  };
in
writeShellApplication {
  name = "tmux-inbox";
  text =
    builtins.replaceStrings (builtins.attrNames replacements) (builtins.attrValues replacements)
      (builtins.readFile ./inbox.sh);
}
