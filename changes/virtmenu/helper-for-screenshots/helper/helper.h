#include <stddef.h>
#include "picture.h"
#ifdef _WIN32
void note(const char *format, ...) __attribute__((format(gnu_printf, 1, 2)));     /* to the log file, and to the window once there is memory */
#else
void note(const char *format, ...) __attribute__((format(printf, 1, 2)));
#endif
void note_memory(struct pic *memory);
int run_capture(void *memory, size_t size);         /* does not return while things work */
int link_possible(void);                            /* is there a private network card? */
void *open_link(size_t *size);                      /* memory whose contents are sent to the window */
