Name:           usbipmgr
Version:        1.0.0
Release:        1%{?dist}
Summary:        Tiny USB/IP client (GTK4 GUI + CLI)
License:        WTFPL
URL:            https://github.com/AnGRasWiD/USBIP-Manager
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3-gobject
Requires:       gtk4
Requires:       usbip

BuildRequires:  python3-devel
BuildRequires:  python3-setuptools
BuildRequires:  pyproject-rpm-macros

%description
A tiny USB/IP client: a graphical manager (GTK4) and a CLI to remember servers,
list devices and attach them with a single command.

%prep
%autosetup

%build
%pyproject_wheel

%install
%pyproject_install
%pyproject_save_files usbipmgr

%files -f %{pyproject_files}
%{_bindir}/usbipmgr
%{_bindir}/usbipmgr-gui
%{_datadir}/applications/usbipmgr.desktop
%{_datadir}/icons/hicolor/scalable/apps/usbipmgr.svg
%{_datadir}/icons/hicolor/scalable/apps/usbipmgr-symbolic.svg
%doc README.md
%license LICENSE

%changelog
* Wed Dec 02 2026 usbipmgr <usbipmgr@example.org> - 1.0.0-1
- Initial release.
