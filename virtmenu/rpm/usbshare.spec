# usbshare for Windows, for Fedora and openSUSE: the very file of the DEB, in an RPM. build-rpm.sh calls this.
%global debug_package %{nil}
%global __os_install_post %{nil}

Name:           virtmenu-usbshare
Version:        %{version}
Release:        1
Summary:        usbshare for Windows, for the CD of Virt Menu's helper
License:        MIT AND GPL-3.0-only AND LGPL-2.1-or-later
BuildArch:      noarch
AutoReqProv:    no
Enhances:       virtmenu

%description
The installer of USB Device Share (usbshare) for Windows 10 and 11. Virt Menu
puts it onto the CD with its helper, so that one installation sets up a
Windows VM or a real Windows PC to share USB devices over the network.

%install
cp -a %{staged}/. %{buildroot}/

%files
/var/lib/virtmenu/virtmenu-usbshare.msi
/usr/share/doc/virtmenu-usbshare
