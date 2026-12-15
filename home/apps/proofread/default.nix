{
  config,
  lib,
  pkgs,
  ...
}:
let
  locale = config.nix-meridian.language.locale;
  proofread = pkgs.callPackage ./package.nix {
    dialect =
      if lib.hasPrefix "en_" locale then
        locale
      else
        throw "proofread: Harper checks English only, and nix-meridian.language.locale is ${locale}";
  };
in
{
  home.packages = [ proofread ];
}
