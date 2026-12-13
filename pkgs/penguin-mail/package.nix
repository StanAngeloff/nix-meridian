{
  lib,
  stdenv,
  fetchurl,
  autoPatchelfHook,
  wrapGAppsHook4,
  gtk4,
  libadwaita,
  webkitgtk_6_0,
  glib-networking,
  gsettings-desktop-schemas,
  # The same programs upstream's own Nix package puts on the app's PATH: GnuPG for OpenPGP, bubblewrap for skill scripts.
  gnupg,
  bubblewrap,
  cacert,
  # Hunspell dictionary packages (share/hunspell/<locale>.aff and .dic) for the composer's spell checking,
  # which looks in $DICPATH ahead of /usr/share/hunspell; none leaves spell checking off.
  dictionaries ? [ ],
}:
# The project's release tarball rather than a build from source: a source build compiles for ten minutes on every
# nixpkgs update, and only the release has the project's Google and Microsoft sign-in compiled in.
# UPDATING.md says how to check a new release back to its GitHub Actions run and source commit before bumping.
stdenv.mkDerivation (finalAttrs: {
  pname = "penguin-mail";
  version = "1.1.1";

  src = fetchurl {
    url = "https://github.com/c9dev/penguin-mail/releases/download/v${finalAttrs.version}/penguin-mail-${finalAttrs.version}-x86_64.tar.gz";
    hash = "sha256-+XrJvxvA4zSwVTBF9k+QTx1M6BJubupbuX7DACLjFCk=";
  };

  nativeBuildInputs = [
    autoPatchelfHook
    wrapGAppsHook4
  ];

  buildInputs = [
    gtk4
    libadwaita
    webkitgtk_6_0
    glib-networking
    gsettings-desktop-schemas
    # libgcc_s.so.1
    stdenv.cc.cc.lib
  ];

  dontConfigure = true;
  dontBuild = true;
  # Keep the binaries as released, apart from the interpreter and RPATH autoPatchelfHook sets.
  dontStrip = true;

  installPhase = ''
    runHook preInstall
    mkdir -p $out
    cp -r bin share $out/
    install -Dm644 LICENSE -t $out/share/licenses/penguin-mail
    runHook postInstall
  '';

  # The tarball build updates itself into the folder above its binary, which is read-only in the store, so an
  # offered update fails without installing anything; Preferences → Check for updates turns the offers off.
  preFixup = ''
    gappsWrapperArgs+=(--prefix PATH : ${
      lib.makeBinPath [
        gnupg
        bubblewrap
      ]
    })
    gappsWrapperArgs+=(--set-default SSL_CERT_FILE ${cacert}/etc/ssl/certs/ca-bundle.crt)
  ''
  + lib.optionalString (dictionaries != [ ]) ''
    gappsWrapperArgs+=(--prefix DICPATH : ${lib.makeSearchPath "share/hunspell" dictionaries})
  '';

  meta = {
    description = "Mail and calendar for Linux";
    homepage = "https://github.com/c9dev/penguin-mail";
    license = lib.licenses.gpl3Plus;
    sourceProvenance = with lib.sourceTypes; [ binaryNativeCode ];
    platforms = [ "x86_64-linux" ];
    mainProgram = "penguin-mail";
  };
})
