{
  description = "Dev shell for chezmoi dotfiles: formatters and linters used by make fmt/lint";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs =
    {
      self,
      nixpkgs,
      flake-utils,
    }:
    flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = import nixpkgs { inherit system; };
        sshconfig-lint = pkgs.rustPlatform.buildRustPackage rec {
          pname = "sshconfig-lint";
          version = "0.4.0";
          src = pkgs.fetchCrate {
            inherit pname version;
            hash = "sha256-jk7UO0EXAlznDkrUbsMHJfz+4/0pVp6bn/KB6upV6sI=";
          };
          cargoHash = "sha256-AlNrND4Dejud0PuqV2RvyNHbjun/Fq2lkg6ud17GwoY=";
          meta = with pkgs.lib; {
            description = "Linter for OpenSSH client config files";
            homepage = "https://github.com/Noah4ever/sshconfig-lint";
            license = licenses.mit;
            mainProgram = "sshconfig-lint";
          };
        };
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            # Every entry point into this repository is `nix develop --command
            # make`, so the shell has to carry make itself.
            gnumake
            chezmoi
            stylua
            shfmt
            shellcheck
            # For scripts/installer: ruff formats and lints it, mypy checks its
            # types, and python3 runs mypy's target and `make test-py` where
            # the machine has no /usr/bin/python3.
            ruff
            mypy
            python3
            lua54Packages.luacheck
            actionlint
            taplo
            typos
            checkmake
            sshconfig-lint
            yamllint
            markdownlint-cli2
            # 8.30.1 in nixpkgs-unstable, the same version GITLEAKS_VERSION
            # pins for the install scripts, so a local run and a CI run read
            # the same rule set.
            gitleaks
            # scripts/lint-templates.sh reads a rendered template with each of
            # these: jq parses the rendered settings JSON; git parses the
            # rendered gitconfig. Both resolved from the ambient PATH before,
            # so the check ran against whatever the machine happened to have.
            # fish --no-execute and fish_indent read the rendered fish config.
            fish
            jq
            git
            # tmux source-file -n parses the rendered tmux.conf.
            tmux
          ] ++ lib.optionals stdenv.isLinux [
            # These validators are packaged only for Linux; macOS uses its
            # installed Ghostty and skips systemd verification.
            systemd
            ghostty
          ];
          # Nix's Python setup hook exports PYTHONNOUSERSITE=1 and a PYTHONPATH
          # of 3.13 site-packages, which hides every `pip install --user`
          # package from the system python3 its ~/.local/bin scripts run on.
          # The mypy above is a wrapped binary and needs neither.
          shellHook = ''
            unset PYTHONNOUSERSITE PYTHONPATH
          '';
        };
      }
    );
}
