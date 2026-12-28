/* Virt Menu and All Shot both bring this helper along. The newest one stays, whichever program put it in. */
#include <stdio.h>
#include <string.h>
#include "helper.h"

__attribute__((used)) static const char mark[] = HELPER_MARK HELPER_VERSION;

static long number(const char *text)
{
    int a, b, c;
    return sscanf(text, "%d.%d.%d", &a, &b, &c) == 3 ? a * 1000000L + b * 1000L + c : 0;
}

/* Is the helper in this file newer than we are? Files from before 2.0.0 have no mark. */
int newer_than_us(FILE *f)
{
    static char buf[1 << 16];
    size_t keep = 0, n, len = strlen(HELPER_MARK);
    long found = 0;
    while (f && (n = fread(buf + keep, 1, sizeof buf - 1 - keep, f)) > 0) {
        n += keep;
        buf[n] = 0;
        for (size_t i = 0; i + len < n; i++)
            if (buf[i] == *HELPER_MARK && !memcmp(buf + i, HELPER_MARK, len) && number(buf + i + len) > found)
                found = number(buf + i + len);
        keep = n < 64 ? n : 64;                     /* the mark may lie across two pieces */
        memmove(buf, buf + n - keep, keep);
    }
    return found > number(mark + len);
}
