# claude-reviews: the review requests poller and the picker an inbox window runs for one; see main.py.
{
  lib,
  stdenv,
  python3,
  makeWrapper,
  writeText,
  coreutils,
  direnv,
  ripgrep,
  systemd,
  tmux,
  # The tmux navigator (../../tmux/navigator/package.nix): its painter draws the picker, its links.json links sc- stories.
  navigator,
  # Shows a notification and acts on its click (../bubble/modules/notifications/notification.sh).
  notification,
  # The watched repositories by owner/name, each with its checkout, session, prompt and profile (./default.nix).
  repositories,
}:
let
  pythonPath = [
    "${navigator}/share/tmux-navigator"
    (python3.pkgs.makePythonPath [ python3.pkgs.rich ])
  ];
  config = writeText "claude-reviews-config.json" (
    builtins.toJSON {
      inherit repositories;
      # The command is this package's own, known once it is installed.
      command = "@out@/bin/claude-reviews";
      tools = {
        rg = lib.getExe ripgrep;
        tmux = lib.getExe tmux;
        direnv = lib.getExe direnv;
        systemd-run = "${systemd}/bin/systemd-run";
        notification = lib.getExe notification;
      };
      pythonPath = lib.concatMap (lib.splitString ":") pythonPath;
    }
  );
in
stdenv.mkDerivation {
  pname = "claude-reviews";
  version = "0";

  # Listed explicitly so a stray __pycache__ from running the tests by hand cannot change the hash.
  # new_session.py is the phone hub's new-session screen, whose profile list and key reading the picker shares.
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ./github.py
      ./main.py
      ./picker.py
      ./poll.py
      ./sessions.py
      ./test_github.py
      ./test_picker.py
      ./test_poll.py
      ./test_sessions.py
      ../remote/new_session.py
    ];
  };

  nativeBuildInputs = [ makeWrapper ];
  nativeCheckInputs = [ ripgrep ];

  dontBuild = true;

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    cd reviews
    PYTHONPATH=${
      lib.concatStringsSep ":" (pythonPath ++ [ "../remote" ])
    } ${python3}/bin/python3 -m unittest discover -p 'test_*.py'
    cd ..
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    install -Dm644 -t $out/share/claude-reviews reviews/github.py reviews/main.py reviews/picker.py reviews/poll.py reviews/sessions.py remote/new_session.py
    substitute ${config} $out/share/claude-reviews/config.json --replace-fail @out@ $out
    makeWrapper ${python3}/bin/python3 $out/bin/claude-reviews --add-flags $out/share/claude-reviews/main.py
    runHook postInstall
  '';

  meta.mainProgram = "claude-reviews";
}
