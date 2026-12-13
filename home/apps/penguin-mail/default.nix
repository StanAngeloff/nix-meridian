{ config, pkgs, ... }:
let
  # The large word list where nixpkgs has one (en_GB has no plain list); see modules/options/language.nix.
  dictionary =
    pkgs.hunspellDicts."${config.nix-meridian.language.locale}-large"
      or pkgs.hunspellDicts.${config.nix-meridian.language.locale}
        or (throw "penguin-mail: nixpkgs has no hunspell dictionary for ${config.nix-meridian.language.locale}");

  # The project's release build, Google sign-in included; see pkgs/penguin-mail/UPDATING.md before bumping it.
  penguin-mail = pkgs.penguin-mail.override { dictionaries = [ dictionary ]; };
in
{
  home.packages = [ penguin-mail ];
}
