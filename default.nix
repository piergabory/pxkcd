{ pkgs ? import <nixpkgs> {} }:

pkgs.python3Packages.buildPythonApplication {
  pname = "pxkcd";
  version = "0.1.0";
  pyproject = true;
  src = ./.;

  build-system = [ pkgs.python3Packages.setuptools ];
  dependencies = with pkgs.python3Packages; [ pillow qrcode ];
  nativeCheckInputs = [ pkgs.python3Packages.unittestCheckHook ];
  unittestFlags = [ "-s" "tests" ];
  pythonImportsCheck = [ "pxkcd" ];
}
