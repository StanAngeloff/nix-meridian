{ inputs, system }:
final: prev: {
  # nixfmt: off
  curlconverter = final.callPackage ./curlconverter/package.nix { };
  infonotary-ca = final.callPackage ./infonotary-ca/package.nix { };
  infonotary-idprime = final.callPackage ./infonotary-idprime/package.nix { };
  infonotary-client-software = final.callPackage ./infonotary-client-software/package.nix { };
  heidisql = final.qt6Packages.callPackage ./heidisql/package.nix { };
  ibm-plex = final.callPackage ./ibm-plex/overlay.nix { ibm-plex = prev.ibm-plex; };
  ghostty = final.callPackage ./ghostty/overlay.nix { ghostty = prev.ghostty; };
  git-lines = final.callPackage ./git-lines/package.nix { };
  gnome-shell = final.callPackage ./gnome-shell/overlay.nix { gnome-shell = prev.gnome-shell; };
  harper = final.callPackage ./harper/overlay.nix { harper = prev.harper; };
  slopsift = final.callPackage ./slopsift/package.nix { };
  cc-safety-net = final.callPackage ./cc-safety-net/package.nix { };
  plannotator = final.callPackage ./plannotator/package.nix { };
  academic-forge = final.callPackage ./academic-forge/package.nix { };
  bootvine = final.callPackage ./bootvine/package.nix { };
  ponytail = final.callPackage ./ponytail/package.nix { };
  cursor-plugins = final.callPackage ./cursor-plugins/package.nix { };
  mcp-server-trello = final.callPackage ./mcp-server-trello/package.nix { };
  mcporter = final.callPackage ./mcporter/package.nix { };
  n8n-cli = final.callPackage ./n8n-cli/package.nix { };
  penguin-mail = final.callPackage ./penguin-mail/package.nix { };
  slack-mcp-server = final.callPackage ./slack-mcp-server/package.nix { };
  stampit-local-services = final.callPackage ./stampit-local-services/package.nix { };
  tesseract5 = final.callPackage ./tesseract/overlay.nix { tesseract = prev.tesseract5; };
  tesseract = final.tesseract5;
  tig = final.callPackage ./tig/overlay.nix { tig = prev.tig; };
  tmux-nerd-font-window-name = final.callPackage ./tmux-nerd-font-window-name/package.nix { };
  voxize = final.callPackage ./voxize/package.nix { };
  xsel = final.callPackage ./xsel/overlay.nix { xsel = prev.xsel; };
  yt-dlp = prev.yt-dlp.override { jsRuntime = final.bun; };
  # nixfmt: on, as: statements
}
