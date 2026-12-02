{
  description = "Tiny USB/IP client (GTK4 GUI + CLI)";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f:
        nixpkgs.lib.genAttrs systems
          (system: f (import nixpkgs { inherit system; }));
      mkPkg = pkgs: pkgs.callPackage ./packaging/nix/package.nix { src = self; };
    in {
      packages = forAllSystems (pkgs: rec {
        usbipmgr = mkPkg pkgs;
        default = usbipmgr;
      });

      overlays.default = final: prev: {
        usbipmgr = mkPkg final;
      };

      # NixOS module: adds the program and loads the vhci-hcd kernel module.
      nixosModules.default = { pkgs, ... }: {
        environment.systemPackages = [ self.packages.${pkgs.system}.default ];
        boot.kernelModules = [ "vhci-hcd" ];
      };
      nixosModules.usbipmgr = self.nixosModules.default;
    };
}
