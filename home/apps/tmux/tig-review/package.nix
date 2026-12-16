{
  lib,
  stdenv,
  python3,
  tmux,
  makeWrapper,
}:
stdenv.mkDerivation {
  pname = "tmux-tig-review";
  version = "0";

  # Listed explicitly so a stray __pycache__ from running the tests by hand cannot change the hash.
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./tig_review.py
      ./test_tig_review.py
    ];
  };

  nativeBuildInputs = [ makeWrapper ];

  dontBuild = true;

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ${python3}/bin/python3 -m unittest discover -p 'test_*.py'
    runHook postCheck
  '';

  # tig itself comes from the pane's shell, as for prefix C-g.
  installPhase = ''
    runHook preInstall
    install -Dm644 -t $out/share/tmux-tig-review tig_review.py
    makeWrapper ${python3}/bin/python3 $out/bin/tmux-tig-review \
      --add-flags $out/share/tmux-tig-review/tig_review.py \
      --prefix PATH : ${lib.makeBinPath [ tmux ]}
    runHook postInstall
  '';

  meta.mainProgram = "tmux-tig-review";
}
