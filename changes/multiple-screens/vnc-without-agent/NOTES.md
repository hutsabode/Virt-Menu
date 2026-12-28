# VNC's main screen for a VM without a guest agent (UNFINISHED)

vnc.patch applies on top of setup-reason/setup.patch. Helper 2.6.1 for Windows and Linux.

win11-AMDGPU has no guest agent, and main_screen.connect() asks through that. This asks over the private network instead: the helper's stills part calls port 47900 + number all the time, gets "VMVNC..1" and a token of 48 digits, and leaves the usual request for the vnc part. That one calls the same address and port, which this computer's firewall rule already covers.

Tested: unit tests with a stand-in for the helper only. Under Wine the helper never answered in my one try (guest.answers() gave None); I did not look into why. So the helper side is unproven.
