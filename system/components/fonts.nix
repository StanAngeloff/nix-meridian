{
  config,
  lib,
  pkgs,
  ...
}:
let
  segoe-ui-variable = pkgs.callPackage ./fonts/segoe-ui-variable/package.nix { };
in
{
  fonts = {
    enableDefaultPackages = true;

    packages =
      with lib;
      with pkgs;
      let
        optionalPackage = font: optional (font != null && font.package != null) font.package;
      in
      unique (
        [
          corefonts # Microsoft's TrueType core fonts for the Web
          vista-fonts # TrueType fonts from Microsoft Windows Vista (Calibri, Cambria, Candara, Consolas, Constantia, Corbel)
          openmoji-color
          segoe-ui-variable
        ]
        ++ concatMap optionalPackage [
          config.nix-meridian.fonts.sansSerif
          config.nix-meridian.fonts.serif
          config.nix-meridian.fonts.monospace
        ]
      );

    fontconfig = {
      enable = true;

      subpixel.rgba = "rgb";

      # This would ideally be done in Home Manager, however it lacks the option to add extra configuration.
      # A whole document: local.conf is read as a file of its own, and a second root element breaks all of it.
      localConf = ''
        <?xml version="1.0"?>
        <!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
        <fontconfig>
          <alias>
            <family>Segoe UI</family>
            <prefer>
              <family>Segoe UI Variable</family>
            </prefer>
          </alias>
          <!-- fontconfig 2.18 (48-guessfamily.conf) tags "Segoe UI" requests as system-ui, and that tag outranks the alias above. -->
          <match target="pattern">
            <test name="family"><string>Segoe UI</string></test>
            <edit name="genericfamily" mode="delete_all"/>
          </match>
        </fontconfig>
      '';
    };
  };
}
