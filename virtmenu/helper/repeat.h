#include <windows.h>
/* The helper itself draws one monitor's picture on another one, see repeat_windows.c. Both are named as Windows names them, such as \\.\DISPLAY1. */
void repeat_start(const wchar_t *from, const wchar_t *to);     /* goes on until repeat_stop(), or as long as the helper runs */
void repeat_stop(void);
BOOL place_now(const wchar_t *device, RECT *rect);             /* where that monitor is on the desktop. FALSE: it is not in use. In capture.c */
