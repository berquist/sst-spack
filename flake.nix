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
        };
      }
    );
}
