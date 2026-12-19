{
  description = "Print xkcd comics on an ESC/POS thermal printer";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-25.11";

  outputs = { self, nixpkgs, ... }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system:
        f (import nixpkgs { inherit system; }));
    in
    {
      packages = forAllSystems (pkgs: rec {
        pxkcd = import ./default.nix { inherit pkgs; };
        default = pxkcd;
      });

      devShells = forAllSystems (pkgs: {
        default = import ./shell.nix { inherit pkgs; };
      });

      nixosModules.default = import ./nixos-module.nix self;
      nixosModules.pxkcd = self.nixosModules.default;
    };
}
