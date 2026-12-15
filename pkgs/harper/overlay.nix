{
  lib,
  harper,
  runCommand,
  util-linux,
}:
# Harper without a network: every program it ships (harper-cli, harper-ls) runs in its own network namespace,
# so telemetry, update checks or a remote download added in a later release cannot open a socket.
# Upstream describes Harper as offline; this enforces it rather than trusting it, the same way pkgs/slopsift does.
# It wraps the cached nixpkgs build instead of overriding it, which would compile the Rust workspace after every bump.
runCommand "harper-${harper.version}"
  {
    pname = "harper";
    inherit (harper) version meta;
    passthru.unwrapped = harper;
  }
  ''
    mkdir -p $out/bin
    for program in ${harper}/bin/*; do
      cat > $out/bin/$(basename $program) <<EOF
    #!/bin/sh
    exec ${lib.getExe' util-linux "unshare"} --user --net -- $program "\$@"
    EOF
      chmod +x $out/bin/$(basename $program)
    done
  ''
