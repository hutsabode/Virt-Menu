# For later: several MeshCentral servers that balance the load

Asked for on 26 December 2026: "something for a corporate server that load balances", "definitely later and with scalability in mind". Not started.

## What it is
- Two or more MeshCentral servers behind one web address. MeshCentral calls this peering.
- A load balancer in front that spreads computers and people over them. nginx can do that.
- If one server fails, its computers connect again through the others.

## What MeshCentral 1.3.3 needs for it (read in its code, not tried)
- MongoDB as a replica set, so that it has change streams. With any other database, a server with peers stops at the start: "Multi-server support requires use of MongoDB with ReplicaSet and ChangeStream enabled"
  (`meshcentral.js`, where `multiServer` is made). So neither MySQL, MariaDB nor the built-in database can do it.
- The same `sessionKey` in the settings of every server, or it stops as well.
- The servers are listed under `peers` > `servers` in config.json.
- The coordinator's note says the servers also share the same keys (the `meshcentral-data` certificates). To be checked before building.

## What this means for the setup in Virt Menu (`virtmenu/mesh_setup.py`)
- `database_in()` recognizes MongoDB already, and `accounts()` asks MeshCentral itself, so both work with any database.
- `SQL` and `database()` are where another kind of database would be added. Moving goes from the built-in one with MeshCentral's own `--nedbtodb`, which writes to whichever database is set. From MySQL to MongoDB would need
  `--dbexport` and `--dbimport`, which leave the history behind, and `--dbimport` empties the target first.
- One server for each computer is assumed in: the folder, the service `meshcentral`, the nginx site (it passes on to 127.0.0.1), and `portBind` 127.0.0.1. A second server on another computer has to be reachable from the
  load balancer, over an encrypted or closed network.
- Two servers must never use one database without peering. `--take` therefore says that it takes the place of the old server.

## A way to try it
A few VMs as the company's servers: three with MongoDB, two of them with MeshCentral as well, and nginx in front.

## In Virt Menu itself
Virt Menu keeps any number of separate servers and is connected to all of them. Several servers behind one address count as one there: one sign-in, one entry. When the server that it is connected to fails, it connects to
the same address again, and the load balancer picks another one. That follows from how it reconnects, but it has not been tried with real peers.
