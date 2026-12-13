{
  programs.nixvim = {
    plugins = {
      vim-dadbod = {
        enable = true;
      };

      vim-dadbod-ui = {
        enable = true;
      };

      vim-dadbod-completion = {
        enable = true;
      };
    };

    extraConfigLua = ''
      vim.g.db_ui_disable_mappings_sql = 1
      vim.g.db_ui_disable_mappings_javascript = 1
    '';
  };
}
