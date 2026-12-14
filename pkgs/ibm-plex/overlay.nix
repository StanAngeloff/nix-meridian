{ ibm-plex, fetchzip }:
let
  # See "GPOS mark positioning treats U+0060 (spacing grave) as combining mark, gluing it onto preceding uppercase letters" https://github.com/IBM/plex/issues/745
  # Plex Sans 1.3.6 attaches a backtick to the letter before it; 1.1.0 is the last release without the bug.
  sans = ibm-plex.sans.overrideAttrs {
    version = "1.1.0";
    src = fetchzip {
      url = "https://github.com/IBM/plex/releases/download/%40ibm/plex-sans%401.1.0/ibm-plex-sans.zip";
      hash = "sha256-mK+8GGl2ugF2+fS6yd3p5NWPHHcKEJWiShDS3lihOlI=";
    };
  };
in
ibm-plex.overrideAttrs (prev: {
  paths = map (path: if path == "${ibm-plex.sans}" then "${sans}" else path) prev.paths;
  passthru = prev.passthru // {
    inherit sans;
  };
})
