# claude-inbox: the inbox's core and the routines that feed it; see main.py.
{
  lib,
  stdenv,
  python3,
  makeWrapper,
  writeText,
  direnv,
  systemd,
  tmux,
  # The tmux navigator (../../tmux/navigator/package.nix): its painter draws the confirmation screens, its links.json links sc- stories.
  navigator,
  # Shows a notification and acts on its click (../bubble/modules/notifications/notification.sh).
  notification,
  # Claude Code sessions by name (../sessions), whose modules the core imports.
  claude-sessions,
  # cc's launcher (../cc), asked which effort a session would start with.
  claude-cc,
}:
let
  pythonPath = [
    "${navigator}/share/tmux-navigator"
    "${claude-sessions}/share/claude-sessions"
    (python3.pkgs.makePythonPath [ python3.pkgs.rich ])
  ];
  config = writeText "claude-inbox-config.json" (
    builtins.toJSON {
      # The command is this package's own, known once it is installed.
      command = "@out@/bin/claude-inbox";
      tools = {
        tmux = lib.getExe tmux;
        direnv = lib.getExe direnv;
        systemd-run = "${systemd}/bin/systemd-run";
        systemd-analyze = "${systemd}/bin/systemd-analyze";
        systemctl = "${systemd}/bin/systemctl";
        notification = lib.getExe notification;
        claude-cc = lib.getExe claude-cc;
      };
      pythonPath = lib.concatMap (lib.splitString ":") pythonPath;
    }
  );
  # The core and every routine's code, installed side by side.
  modules = [
    "inbox/core.py"
    "inbox/items.py"
    "inbox/main.py"
    "inbox/offers.py"
    "inbox/screen.py"
    "inbox/routines/schedule/schedule.py"
    "inbox/routines/github-reviews/github_reviews.py"
    "inbox/routines/github-reviews/github_reviews_screen.py"
    "inbox/routines/github-feedback/github_feedback.py"
    "inbox/routines/github-feedback/github_feedback_screen.py"
    "remote/new_session.py"
  ];
in
stdenv.mkDerivation {
  pname = "claude-inbox";
  version = "0";

  # Listed explicitly so a stray __pycache__ from running the tests by hand cannot change the hash.
  # new_session.py is the phone hub's new-session screen, whose profile list and key reading the screens share.
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ./core.py
      ./items.py
      ./main.py
      ./offers.py
      ./screen.py
      ./test_core.py
      ./test_items.py
      ./test_offers.py
      ./test_screen.py
      ./routines/schedule/schedule.py
      ./routines/schedule/test_schedule.py
      ./routines/github-reviews/github_reviews.py
      ./routines/github-reviews/github_reviews_screen.py
      ./routines/github-reviews/test_github_reviews.py
      ./routines/github-feedback/github_feedback.py
      ./routines/github-feedback/github_feedback_screen.py
      ./routines/github-feedback/test_github_feedback.py
      ../remote/new_session.py
    ];
  };

  nativeBuildInputs = [ makeWrapper ];
  nativeCheckInputs = [ systemd ];

  dontBuild = true;

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    export PYTHONPATH=${lib.concatStringsSep ":" pythonPath}:$PWD/inbox:$PWD/inbox/routines/schedule:$PWD/inbox/routines/github-reviews:$PWD/inbox/routines/github-feedback:$PWD/remote
    for tests in inbox inbox/routines/schedule inbox/routines/github-reviews inbox/routines/github-feedback; do
      (cd $tests && ${python3}/bin/python3 -m unittest discover -p 'test_*.py')
    done
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    install -Dm644 -t $out/share/claude-inbox ${lib.concatStringsSep " " modules}
    substitute ${config} $out/share/claude-inbox/config.json --replace-fail @out@ $out
    makeWrapper ${python3}/bin/python3 $out/bin/claude-inbox --add-flags $out/share/claude-inbox/main.py
    runHook postInstall
  '';

  meta.mainProgram = "claude-inbox";
}
