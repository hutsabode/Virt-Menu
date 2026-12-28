/* The VM's main screen over the VNC protocol (RFB 3.8, RFC 6143). vnc.c does the talking and is the same for each system. The picture
 * and the input come from the code that already serves Direct GPU Access, which writes to and reads from memory laid out as in
 * picture.h. So VNC sees exactly what that sees: the real card's screens, the sign-in screen and password prompts too. */
#include <stddef.h>
int vnc_wait(void);                                 /* returns 1 when Virt Menu asked for the screen and is connected */
void *vnc_memory(size_t *size);                     /* then: memory whose picture is sent as VNC, or NULL. The process ends with the connection */
