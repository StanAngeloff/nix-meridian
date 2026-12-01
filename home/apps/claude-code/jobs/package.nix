{
  writeShellApplication,
  coreutils,
  direnv,
  gnused,
  jq,
  systemd,
  util-linux,
}:
let
  # Same message formatting as the launcher and `cc profiles`, which take their own copy of the library too.
  logHelpers = builtins.readFile ../bubble/utilities/log.sh;
in
writeShellApplication {
  name = "claude-jobs";
  runtimeInputs = [
    coreutils
    direnv
    gnused
    jq
    systemd
    util-linux
  ];
  text = logHelpers + builtins.readFile ./jobs.sh;
}
