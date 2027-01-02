/* Drawing a lent monitor with the VM's graphics card, see show_card.c. */
#ifndef SHOW_CARD_H
#define SHOW_CARD_H
struct card;
/* w: the window, which covers the monitor at x, y with ow x oh pixels. why: gets the card's name, or what went wrong. Returns NULL then. */
struct card *card_open(HWND w, int x, int y, int ow, int oh, char *why, size_t room);
int card_take(struct card *c, struct show *s);      /* gives the card what is new. Call it locked. Returns whether there is something to draw, -1 when the card can't */
int card_show(struct card *c);                      /* draws it. 0: the card can't any more */
void card_close(struct card *c);
#endif
