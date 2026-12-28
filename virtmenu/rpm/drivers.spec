# The Windows drivers for Fedora and openSUSE: the very disc of the DEB, in an RPM. build-rpm.sh calls this.
%global debug_package %{nil}
%global __os_install_post %{nil}

Name:           virtmenu-drivers
Version:        %{version}
Release:        1
Summary:        Windows drivers and guest programs for Virt Menu, on one CD image
License:        LicenseRef-virtio-win
BuildArch:      noarch
AutoReqProv:    no
Enhances:       virtmenu

%description
A CD image with the VirtIO drivers and the guest programs of Fedora's
virtio-win disc, and with Virt Menu's helper. Virt Menu puts it into the
CD drive of a Windows VM.

%install
cp -a %{staged}/. %{buildroot}/

%files
/var/lib/virtmenu/virtmenu-drivers.iso
/var/lib/virtmenu/virtmenu-drivers.version
/usr/share/doc/virtmenu-drivers
