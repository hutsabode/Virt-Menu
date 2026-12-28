/* The mouse and keyboard of the computer around the VM. share.c talks to it. The rest is different for each system: linux.c with
 * share_linux.c, and capture.c with share_windows.c. */
int run_share(void);                                /* does not return */
int start_playing(void);                            /* get ready to move the mouse and press keys. 0: it is not possible */
void play(const struct pic_input *e);
void let_go(void);                                  /* of all keys and buttons that are down */
void whole_desktop(int *w, int *h);                 /* of all monitors together, in pixels */
char *copied_text(size_t most);                     /* UTF-8, to be freed, or NULL */
void copy_text(const char *text);
