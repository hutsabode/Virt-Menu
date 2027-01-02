/* Checks extend_all() of helper/capture.c without Windows and without monitors. test_extend_windows.py puts that part of the file where it says HELPER.
 * The made-up Windows remembers its last extended desktop, as Microsoft describes SetDisplayConfig, and that is what the virtual screen of a card with
 * two monitors fell victim to. The number on the command line says how many monitors the card has. */
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The few types and values of Windows that it needs. LONG has 32 bits there. */
typedef int32_t LONG;
typedef uint32_t UINT32;
typedef int BOOL;
enum { FALSE, TRUE };
typedef struct { LONG x, y; } POINTL;
typedef struct { uint32_t LowPart; LONG HighPart; } LUID;
typedef struct { UINT32 Numerator, Denominator; } DISPLAYCONFIG_RATIONAL;
typedef struct { UINT32 width, height; int pixelFormat; POINTL position; } DISPLAYCONFIG_SOURCE_MODE;
typedef struct { int infoType; UINT32 id; LUID adapterId; DISPLAYCONFIG_SOURCE_MODE sourceMode; } DISPLAYCONFIG_MODE_INFO;
typedef struct {
    struct { LUID adapterId; UINT32 id, modeInfoIdx; } sourceInfo;
    struct { LUID adapterId; UINT32 id, modeInfoIdx; int rotation, scaling; DISPLAYCONFIG_RATIONAL refreshRate; int scanLineOrdering; BOOL targetAvailable; } targetInfo;
    UINT32 flags;
} DISPLAYCONFIG_PATH_INFO;
typedef int DISPLAYCONFIG_TOPOLOGY_ID;
#define DISPLAYCONFIG_PATH_MODE_IDX_INVALID 0xffffffffu
enum { QDC_ALL_PATHS = 1, QDC_ONLY_ACTIVE_PATHS = 2, DISPLAYCONFIG_PATH_ACTIVE = 1, DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1, DISPLAYCONFIG_PIXELFORMAT_32BPP = 4,
       DISPLAYCONFIG_ROTATION_IDENTITY = 1, DISPLAYCONFIG_SCALING_PREFERRED = 128, DISPLAYCONFIG_SCANLINE_ORDERING_UNSPECIFIED = 0, ERROR_INVALID_PARAMETER = 87,
       SDC_TOPOLOGY_EXTEND = 4, SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x20, SDC_APPLY = 0x80, SDC_SAVE_TO_DATABASE = 0x200, SDC_ALLOW_CHANGES = 0x400 };

enum { OUTLETS = 3 };                               /* the last one is the virtual screen, on a card of its own */
struct place { BOOL on; LONG x; };
static struct place now[OUTLETS], extended[OUTLETS];
static BOOL remembered;                             /* was the desktop ever extended? */
static int card;                                    /* monitors on the card */

static BOOL there(int i) { return i < card || i == OUTLETS - 1; }
static LUID card_of(int i) { return (LUID){i == OUTLETS - 1 ? 2 : 1, 0}; }
static UINT32 source_id(int i) { return i == OUTLETS - 1 ? 0 : (UINT32)i; }

static LONG GetDisplayConfigBufferSizes(UINT32 which, UINT32 *paths, UINT32 *modes) { (void)which; *paths = *modes = 8; return 0; }

static LONG QueryDisplayConfig(UINT32 which, UINT32 *paths, DISPLAYCONFIG_PATH_INFO *path, UINT32 *modes, DISPLAYCONFIG_MODE_INFO *mode, DISPLAYCONFIG_TOPOLOGY_ID *id)
{
    UINT32 n = 0, m = 0;
    (void)id;
    for (int i = 0; i < OUTLETS; i++) {
        if (!there(i) || (which == QDC_ONLY_ACTIVE_PATHS && !now[i].on)) continue;
        path[n] = (DISPLAYCONFIG_PATH_INFO){.sourceInfo = {.adapterId = card_of(i), .id = source_id(i)}, .targetInfo = {.adapterId = card_of(i), .id = 100 + i, .targetAvailable = TRUE}};
        path[n].sourceInfo.modeInfoIdx = path[n].targetInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID;
        if (now[i].on) {
            path[n].flags = DISPLAYCONFIG_PATH_ACTIVE;
            path[n].sourceInfo.modeInfoIdx = m;
            mode[m] = (DISPLAYCONFIG_MODE_INFO){.infoType = DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE, .id = source_id(i), .adapterId = card_of(i)};
            mode[m++].sourceMode = (DISPLAYCONFIG_SOURCE_MODE){1920, 1080, DISPLAYCONFIG_PIXELFORMAT_32BPP, {now[i].x, 0}};
        }
        n++;
    }
    *paths = n;
    *modes = m;
    return 0;
}

static LONG SetDisplayConfig(UINT32 paths, DISPLAYCONFIG_PATH_INFO *path, UINT32 modes, DISPLAYCONFIG_MODE_INFO *mode, UINT32 flags)
{
    if (flags & SDC_TOPOLOGY_EXTEND) {              /* what Windows remembers, or everything side by side when there is nothing */
        for (int i = 0, x = 0; !remembered && i < OUTLETS; i++)
            if (there(i)) { extended[i] = (struct place){TRUE, x}; x += 1920; }
        memcpy(now, extended, sizeof now);
        return 0;
    }
    struct place next[OUTLETS] = {0};
    int on = 0;
    for (UINT32 i = 0; i < paths; i++) {
        UINT32 at = path[i].sourceInfo.modeInfoIdx;
        if (!(path[i].flags & DISPLAYCONFIG_PATH_ACTIVE) || at >= modes || mode[at].infoType != DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE) return ERROR_INVALID_PARAMETER;
        next[path[i].targetInfo.id - 100] = (struct place){TRUE, mode[at].sourceMode.position.x};
        on++;
    }
    memcpy(now, next, sizeof now);
    if ((flags & SDC_SAVE_TO_DATABASE) && on > 1) { memcpy(extended, now, sizeof now); remembered = TRUE; }
    return 0;
}

static void note(const char *format, ...)
{
    va_list all;
    va_start(all, format);
    vfprintf(stderr, format, all);
    va_end(all);
}

static BOOL path_is_virtual(const DISPLAYCONFIG_PATH_INFO *p) { return p->targetInfo.adapterId.LowPart == 2; }

/* HELPER */

static void say(const char *when)
{
    printf("%s:", when);
    for (int i = 0; i < OUTLETS; i++)
        if (now[i].on) printf(" %s%d@%d", i == OUTLETS - 1 ? "virtual" : "card", i == OUTLETS - 1 ? 1 : i + 1, now[i].x);
    printf("\n");
}

int main(int argc, char **argv)
{
    LONG bad = 0;
    card = argc > 1 ? atoi(argv[1]) : 2;
    SetDisplayConfig(0, NULL, 0, NULL, SDC_APPLY | SDC_TOPOLOGY_EXTEND);
    say("start");
    drop_virtual(&bad);
    say("only the card");
extend_all();
    say("for SPICE");
    drop_virtual(&bad);
    say("back again");
    now[OUTLETS - 1] = (struct place){TRUE, 0};     /* somebody duplicated it by hand */
    extend_all();
    say("taken apart");
    return 0;
}
