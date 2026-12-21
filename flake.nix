{
  description = "Spack environments for SST development";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    systems.url = "github:nix-systems/default";
    flake-utils = {
      url = "github:numtide/flake-utils";
      inputs.systems.follows = "systems";
    };
  };

  outputs =
    {
      nixpkgs,
      flake-utils,
      ...
    }:
    flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        # Spack itself needs only python3.  utils.py imports yaml.
        python = pkgs.python3.withPackages (ps: [ ps.pyyaml ]);
      in
      {
        # Spack must take its compiler from ~/.spack/packages.yaml,
        # not from this shell.
        devShells.default = pkgs.mkShellNoCC {
          # Same tools as .github/workflows/install_os_deps.sh, plus what
          # Spack expects to find on a normal distribution.
          packages = [
            python
            # run.sh runs "env bash".  The stdenv bash has no "complete"
            # builtin, and spack-completion.bash fails without it.
            pkgs.bashInteractive
          ]
          ++ (with pkgs; [
            binutils-unwrapped
            bzip2
            ccache
            curl
            file
            git
            gnumake
            gnupg
            gnutar
            graphviz
            gzip
            patch
            patchelf
            unzip
            which
            xz
            zstd
            # pre-commit
            prek
            uv
          ]);

          # Spack adds its own flags through its compiler wrappers.  The Nix
          # hardening flags (fortify, stack protector, ...) only get in the
          # way of debug builds and of old SST versions.
          hardeningDisable = [ "all" ];

          shellHook = ''
            # Install the prek git hook, and install it again when the prek in this shell
            # changes.  prek writes its own store path into the hook: in .git/config when
            # git supports config-based hooks, else in .git/hooks/pre-commit.  That path
            # goes away when garbage collection removes an old prek, and then every commit
            # outside this shell fails.  A hook file from another tool stays as it is, and
            # a failure must not stop the shell.
            (
                git rev-parse --git-dir > /dev/null 2>&1 || exit 0
                prek_path="$(command -v prek)" || exit 0
                hook_file="$(git rev-parse --git-path hooks/pre-commit)"
                registered="$(git config --get-regexp '^hook\..*\.command$' || true)"
                if [[ -f "''${hook_file}" ]]; then
                    registered+=$'\n'"$(< "''${hook_file}")"
                    # A hook file that prek did not write.
                    [[ "''${registered}" == *prek* ]] || exit 0
                fi
                [[ "''${registered}" == *"''${prek_path}"* ]] && exit 0
                prek install || echo "prek install failed; run it by hand" >&2
            )
          '';
        };
      }
    );
}
