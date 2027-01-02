/* The jobs of Red Hat's guest tools, installed by our helper: see tools.c. */
#ifndef TOOLS_H
#define TOOLS_H
#include <windows.h>

/* What can be installed. The values are bits, so that several can be chosen at once. */
enum { PART_DRIVERS = 1, PART_AGENT = 2, PART_SPICE = 4, PART_HELPER = 8, PART_USBSHARE = 16, PART_ALL = 31 };

/* Where a line of progress goes: into the window, or into the log. */
typedef void (*tell_fn)(const wchar_t *line);

BOOL in_a_vm(void);                                     /* is this Windows in a VM, or on a real computer? */
BOOL tools_here(const wchar_t *dir);                    /* is there a folder "tools" with installers in dir? */
unsigned parts_in(const wchar_t *words);                /* "drivers,agent" as bits, or 0 when a word is unknown */
unsigned add_tools(const wchar_t *dir, unsigned parts, const wchar_t *logs, tell_fn tell);     /* returns the parts that failed */
extern BOOL tools_restart;                              /* Windows has to restart to finish something */
int ask_parts(int (*helper)(void), const wchar_t *(*why)(void), const wchar_t *dir, const wchar_t *logs);     /* the window */
#endif
