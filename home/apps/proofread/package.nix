{
  lib,
  python3,
  harper,
  slopsift,
  makeWrapper,
  # The English Harper checks against, as a locale (en_GB); harper-cli takes locale names as dialects.
  dialect,
}:
python3.pkgs.buildPythonApplication {
  pname = "proofread";
  version = "0.1.0";
  format = "other";

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./proofread.py
      ./skill
    ];
  };

  nativeBuildInputs = [ makeWrapper ];

  dontBuild = true;

  # Both checkers come without a network from their own packages (pkgs/harper, pkgs/slopsift).
  installPhase = ''
    install -Dm755 proofread.py $out/bin/proofread

    wrapProgram $out/bin/proofread \
      --prefix PATH : ${
        lib.makeBinPath [
          harper
          slopsift
        ]
      } \
      --set PROOFREAD_DIALECT ${dialect}

    # The skill runs the proofreading in a fork, which reads GUIDE.md; the main session reads only SKILL.md.
    install -Dm444 skill/SKILL.md skill/GUIDE.md -t $out/share/claude-code/skills/proofread
  '';

  # home/apps/claude-code/skills/default.nix links the skill into ~/.claude/skills/.
  passthru.claudeCodeSkills = [ "proofread" ];

  meta = {
    description = "Check prose for grammar mistakes (Harper) and AI-writing tells (SlopSift) in one run";
    mainProgram = "proofread";
  };
}
