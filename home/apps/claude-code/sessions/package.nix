# claude-sessions: Claude Code sessions by name, for cc's names with a + (main.py) and for the inbox, which imports them.
{
  lib,
  stdenv,
  python3,
  makeWrapper,
  writeText,
  ripgrep,
}:
let
  config = writeText "claude-sessions-config.json" (
    builtins.toJSON { tools.rg = lib.getExe ripgrep; }
  );
in
stdenv.mkDerivation {
  pname = "claude-sessions";
  version = "0";

  # Listed explicitly so a stray __pycache__ from running the tests by hand cannot change the hash.
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./main.py
      ./names.py
      ./sessions.py
      ./test_names.py
      ./test_sessions.py
    ];
  };

  nativeBuildInputs = [ makeWrapper ];
  nativeCheckInputs = [ ripgrep ];

  dontBuild = true;

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ${python3}/bin/python3 -m unittest discover -p 'test_*.py'
    runHook postCheck
  '';

  # The modules lie in share/claude-sessions, where the inbox finds them too.
  installPhase = ''
    runHook preInstall
    install -Dm644 -t $out/share/claude-sessions main.py names.py sessions.py
    install -Dm644 ${config} $out/share/claude-sessions/config.json
    makeWrapper ${python3}/bin/python3 $out/bin/claude-sessions --add-flags $out/share/claude-sessions/main.py
    runHook postInstall
  '';

  meta.mainProgram = "claude-sessions";
}
