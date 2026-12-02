{
  fetchFromGitHub,
  runCommand,
  yq-go,
}:
let
  pname = "tmux-nerd-font-window-name";
  version = "0-unstable-2026-09-21";

  # The repository has no licence, so nothing of it is copied into this one: Nix fetches it at build time.
  src = fetchFromGitHub {
    owner = "joshmedeski";
    repo = "tmux-nerd-font-window-name";
    rev = "c4a8baf3dc35707aa568eb2a69e270fc16728b71";
    hash = "sha256-9bLwV3Z3RYFqqlwy6WpKbyYs52bw4IFtmynkp7Hmzlo=";
  };
in
# Only its table of Nerd Font icons by program name, as JSON, for the tmux navigator (home/apps/tmux/navigator/draw.py).
runCommand "${pname}-icons-${version}" { nativeBuildInputs = [ yq-go ]; } ''
  mkdir -p $out/share/${pname}
  yq --output-format=json '.icons' ${src}/bin/defaults.yml > $out/share/${pname}/icons.json
''
