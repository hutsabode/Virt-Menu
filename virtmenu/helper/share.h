/* The mouse and keyboard of the computer around the VM. share.c talks to it. The rest is different for each system: linux.c with
 * share_linux.c, and capture.c with share_windows.c. */
int run_share(void);                                /* does not return */
int start_playing(void);                            /* get ready to move the mouse and press keys. 0: it is not possible */
void play(const struct pic_input *e);
void play_beneath(const struct pic_input *e);       /* Windows only: the same, for the program that lies beneath a window of show_windows.c */
int play_holds(int button);                         /* whether this button is down because one of these pressed it */
void let_go(void);                                  /* of all keys and buttons that are down */
void whole_desktop(int *w, int *h);                 /* of all monitors together, in pixels */
char *copied_text(size_t most);                     /* UTF-8, to be freed, or NULL */
void copy_text(const char *text);
/* The mouse went to another screen, or came back: hide this VM's own pointer, or show it again. x, y: where it was put last, 0 to 65535 across the
 * whole desktop, or -1 when that is not known. It also comes back by itself as soon as anything here moves it, such as a mouse of this VM's own. */
void pointer_away(int away, int x, int y);
