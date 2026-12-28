/* Copied text in Windows, for share.c. */
#include <windows.h>
#include <stdlib.h>
#include "helper.h"
#include "share.h"

static BOOL open_clipboard(void)
{
    static HWND owner;                              /* Windows takes text only from a program that has a window */
    if (!owner) owner = CreateWindowExW(0, L"STATIC", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, NULL, NULL);
    for (int i = 0; i < 10; i++) {                  /* another program may have it open */
        if (OpenClipboard(owner)) return TRUE;
        Sleep(10);
    }
    return FALSE;
}

char *copied_text(size_t most)
{
    char *out = NULL;
    if (!IsClipboardFormatAvailable(CF_UNICODETEXT) || !open_clipboard()) return NULL;
    HANDLE h = GetClipboardData(CF_UNICODETEXT);
    const wchar_t *w = h ? GlobalLock(h) : NULL;
    if (w) {
        size_t chars = wcsnlen(w, GlobalSize(h) / sizeof *w), at = 0;
        int n = chars && chars <= most ? WideCharToMultiByte(CP_UTF8, 0, w, (int)chars, NULL, 0, NULL, NULL) : 0;
        if (n > 0 && (size_t)n <= most && (out = malloc((size_t)n + 1))) {
            WideCharToMultiByte(CP_UTF8, 0, w, (int)chars, out, n, NULL, NULL);
            for (int i = 0; i < n; i++)             /* Windows ends lines with two characters */
                if (out[i] != '\r' || i + 1 == n || out[i + 1] != '\n') out[at++] = out[i];
            out[at] = 0;
        }
        GlobalUnlock(h);
    }
    CloseClipboard();
    return out;
}

void copy_text(const char *text)
{
    size_t bytes = strlen(text), lines = 0;
    for (const char *p = text; *p; p++) lines += *p == '\n' && (p == text || p[-1] != '\r');
    char *full = malloc(bytes + lines + 1), *to = full;
    if (!full) return;
    for (const char *p = text; *p; *to++ = *p++)
        if (*p == '\n' && (p == text || p[-1] != '\r')) *to++ = '\r';
    *to = 0;
    int n = MultiByteToWideChar(CP_UTF8, 0, full, -1, NULL, 0);
    HGLOBAL h = n > 0 ? GlobalAlloc(GMEM_MOVEABLE, (size_t)n * sizeof(wchar_t)) : NULL;
    if (h) {
        MultiByteToWideChar(CP_UTF8, 0, full, -1, GlobalLock(h), n);
        GlobalUnlock(h);
        if (open_clipboard()) {
            EmptyClipboard();
            if (SetClipboardData(CF_UNICODETEXT, h)) h = NULL;      /* it is Windows' now */
            CloseClipboard();
        }
        if (h) GlobalFree(h);
    }
    free(full);
}
