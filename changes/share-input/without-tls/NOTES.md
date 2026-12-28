# Computers whose Deskflow has TLS turned off

`without-tls.patch` is against the 1.28.0 source in `virtmenu/wip/next-source.tar.gz`. The helper does not change.

- A computer in a home network without TLS no longer gets turned away. It waits on the page like the others, which says what it means, with
  its own button "Allow without encryption". Nothing else changes for those with TLS. Outside home networks, TLS stays a must.
- It is known by address and name ("other:plain:ADDRESS:NAME"), so with a new address it asks again. When it comes back with TLS or another
  address and is allowed, it takes the old entry's place in the grid. An entry with TLS never lets one without TLS in.
- The port is a setting ("port" in share.json, 24800 without it). `share-port on|off` takes it as an optional second word, checked as root.
- Whoever asks to join now stands at the top of the page, above the grid.

Tested with the real Deskflow 1.26 and Barrier 2.4 on Linux, over a network that counts as outside: TLS off on 24800 and TLS on on another
port. Both waited, got nothing until allowed, then got mouse and keys and stayed connected. The firewall commands for another port were
not run. Two real computers and Windows clients were not tried.
