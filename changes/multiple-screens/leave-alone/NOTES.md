# leave-alone, on top of swap (../swap/swap.patch on 1.50.10)

The user tried MeshCentral screens on the arrangement page. Adding one on the AMD monitor closed and reopened the one on the LG, which hadn't changed. At a MeshCentral computer each new
connection can show a message or a question again.

- Show closes only the windows whose source is another one now. A window whose display failed is opened anew, because Show also means "try again". A window that draws from another one's
  display stays only when that one stays.
- The log has each step of a MeshCentral screen with its time: connecting, the server has asked the agent, the agent is there, what the other computer says (such as that somebody has to
  agree), the first part of the picture, no picture, and why it ended.
- The log says "the VM has drawn the first picture" for a loan. "Got a picture" at Show is now "get a picture now", because nothing had arrived at that moment.

Tested: all unit tests, and ten changes in a row in the whole program on two simulated monitors, with a VNC VM and a Direct Access VM (what stays keeps the same window and connection).
NOT tested: a real MeshCentral server.
