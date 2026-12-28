# MeshCentral computers on monitors at VMs' cards

Apply after `multiple-screens/desk-mouse/desk-mouse.patch`. No new helper is needed.

- On Arrange all screens, a MeshCentral computer can go on a monitor that a VM lends. New: `lend_mesh.py`. The first time, Virt Menu asks as it does for a VM.
- Keys go by their place on the keyboard, so letters follow the other computer's layout. The pointer is always an arrow. A computer with several monitors shows what its agent chooses.

## Tested
Unit tests with a stand-in for MeshCentral: tiles, scrolling, mouse, keys, nothing left pressed, the picture arriving at a stand-in helper, the end of a connection.

## Not tested
A real MeshCentral server, a real VM and a real monitor. The page itself was not run with it.
