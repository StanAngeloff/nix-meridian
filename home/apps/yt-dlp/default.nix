{
  programs.yt-dlp = {
    enable = true;

    settings = {
      # NOTE: YouTube's JavaScript challenges need a runtime and yt-dlp only enables Deno by default.
      #       nixpkgs builds yt-dlp with Deno's path compiled in, so pkgs/overlays.nix rebuilds it with Bun's.
      js-runtimes = "bun";
    };
  };
}
