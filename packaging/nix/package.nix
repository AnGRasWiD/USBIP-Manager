{ lib
, python3
, gtk4
, gobject-introspection
, wrapGAppsHook4
, linuxPackages
, src
}:

let
  usbip = linuxPackages.usbip;
in
python3.pkgs.buildPythonApplication {
  pname = "usbipmgr";
  version = "1.0.0";
  pyproject = true;
  inherit src;

  nativeBuildInputs = [
    gobject-introspection
    wrapGAppsHook4
    python3.pkgs.setuptools
  ];

  buildInputs = [ gtk4 ];

  propagatedBuildInputs = [ python3.pkgs.pygobject3 ];

  # The `usbip` program must be available in PATH at runtime.
  makeWrapperArgs = [
    "--prefix" "PATH" ":" (lib.makeBinPath [ usbip ])
  ];

  postInstall = ''
    install -Dm644 ${src}/data/usbipmgr.desktop \
      $out/share/applications/usbipmgr.desktop
    install -Dm644 ${src}/data/icons/usbipmgr.svg \
      $out/share/icons/hicolor/scalable/apps/usbipmgr.svg
    install -Dm644 ${src}/data/icons/usbipmgr-symbolic.svg \
      $out/share/icons/hicolor/scalable/apps/usbipmgr-symbolic.svg
  '';

  meta = with lib; {
    description = "Tiny USB/IP client (GTK4 GUI + CLI)";
    homepage = "https://github.com/AnGRasWiD/USBIP-Manager";
    license = licenses.wtfpl;
    platforms = platforms.linux;
    mainProgram = "usbipmgr-gui";
  };
}
