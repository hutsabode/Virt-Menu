/* Copies what a graphics card shows into the shared memory, and plays back keyboard and mouse.
 *
 * Windows' desktop duplication hands out the finished picture of one monitor while that monitor keeps
 * showing it. Where that is not available (old drivers, turned monitors) plain screen copying is used. */
#define COBJMACROS
#include <initguid.h>
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <stdio.h>
#include "helper.h"
#include "desk.h"
#include "repeat.h"
#include "share.h"
#include "through.h"

#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)

/* Each monitor that is copied has a thread, with a memory of its own to write to. The first one's also has the keys and the mouse. */
static __thread struct pic *pic;
static __thread size_t pic_size;
static __thread LONG mine;                          /* the number of this thread's monitor, from 0, when all are sent */
static __thread BYTE *last;                         /* previous picture, for screen copying */
static struct pic *whole;                           /* the first monitor's memory, and all of it when it is shared out */
static size_t whole_size;
static volatile LONG active;                        /* is a window looking? */
static volatile LONG all;                           /* does it want every monitor? */
static volatile LONG chosen;                        /* if not, the one that it asked for */
static volatile LONG round_now;                     /* goes up when the monitors change: every thread begins again */
static volatile LONG heads;                         /* monitors that are sent beside the first one, plus one. 0: only one is sent */
static volatile LONG busy;                          /* threads that write to their part of the memory */
static BOOL linked;                                 /* the picture goes over the private network */
static struct spot { volatile LONG x, y, w, h; struct pic *pic; wchar_t device[32]; } spots[PIC_HEADS];     /* on the desktop */

#define SEE(x) InterlockedOr(&(x), 0)

/* ---- the screen that is copied ---- */

struct source {
    IDXGIAdapter1 *adapter;
    IDXGIOutput1 *output;
    RECT rect;
    wchar_t device[32];                             /* what Windows calls the monitor */
    BOOL real, turned;                              /* real: a real card shows something, if not this monitor, then another one */
    LONG wanted, round;                             /* what "chosen" and "round_now" were */
    UINT cards;                                     /* how many monitors are on real cards. Those are the first ones */
    UINT number, there, main;                       /* which monitor this is, how many there are, and the desktop's main one, from 1 */
    uint32_t size[PIC_HEADS][2];                    /* of all of them */
    char name[128];
    wchar_t seen[PIC_HEADS * 2][32];                /* those that a graphics card reports, by their names */
    UINT seen_n;
    char list[600];                                 /* all of them, for the log */
};

static void drop_source(struct source *s)
{
    if (s->output) IDXGIOutput1_Release(s->output);
    if (s->adapter) IDXGIAdapter1_Release(s->adapter);
    ZeroMemory(s, sizeof *s);
}

static BOOL is_virtual(UINT vendor)
{
    return vendor == 0x1414 /* Microsoft */ || vendor == 0x1b36 /* QXL */ || vendor == 0x1af4 /* virtio */ ||
           vendor == 0x1234 /* standard VGA */ || vendor == 0x15ad /* VMware */;
}

/* Where Windows has a monitor at this moment. While Windows moves its monitors, find_source can still get the old places. */
struct sought { const wchar_t *device; RECT rect; BOOL found; };

static BOOL CALLBACK compare_monitor(HMONITOR monitor, HDC dc, RECT *rect, LPARAM p)
{
    struct sought *s = (struct sought *)p;
    MONITORINFOEXW about = {.cbSize = sizeof about};
    (void)dc;
    (void)rect;
    if (!GetMonitorInfoW(monitor, (MONITORINFO *)&about) || wcscmp(about.szDevice, s->device))
        return TRUE;
    s->rect = about.rcMonitor;
    s->found = TRUE;
    return FALSE;
}

BOOL place_now(const wchar_t *device, RECT *rect)
{
    struct sought s = {.device = device};
    if (*device)
        EnumDisplayMonitors(NULL, NULL, compare_monitor, (LPARAM)&s);
    if (s.found)
        *rect = s.rect;
    return s.found;
}

static void list_monitor(struct source *best, UINT n, const wchar_t *device, const RECT *r, const char *how)
{
    size_t used = strlen(best->list);
    snprintf(best->list + used, sizeof best->list - used, "%s%u: %ls %ldx%ld at %ld, %ld, %s", n ? "; " : "", n + 1, device,
             r->right - r->left, r->bottom - r->top, r->left, r->top, how);
}

/* For the log: every graphics card with a monitor, also one that Windows leaves unused. Virt Menu cannot show such a monitor, because no desktop
 * is on it, and nothing else in the log would tell that it exists. The numbers of the card are its maker and model. */
static void note_cards(void)
{
    static char told[600];
    char now[sizeof told] = "";
    size_t at = 0;
    DISPLAY_DEVICEW d = {.cb = sizeof d};
    for (DWORD i = 0; at < sizeof now - 1 && EnumDisplayDevicesW(NULL, i, &d, 0); i++, d.cb = sizeof d) {
        DISPLAY_DEVICEW monitor = {.cb = sizeof monitor};
        char one[160];
        BOOL used = (d.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP) != 0;
        if (!used && !EnumDisplayDevicesW(d.DeviceName, 0, &monitor, 0))
            continue;                               /* an outlet with nothing on it */
        snprintf(one, sizeof one, "%s%.20ls on %.60ls (%.21ls)%s", at ? "; " : "", d.DeviceName, d.DeviceString, d.DeviceID,
                 used ? "" : ", not used by the desktop");
        size_t n = strlen(one);
        if (n > sizeof now - 1 - at) n = sizeof now - 1 - at;
        memcpy(now + at, one, n);
        now[at += n] = 0;
    }
    if (strcmp(now, told)) {
        strcpy(told, now);
        note("Cards with monitors: %s.", now);
    }
}

/* Counts the monitors on real cards, or on the others, on from n, and fills in the one with this number. */
static UINT walk(IDXGIFactory1 *factory, BOOL want_real, UINT number, struct source *best, UINT n)
{
    IDXGIAdapter1 *a;
    for (UINT i = 0; SUCCEEDED(IDXGIFactory1_EnumAdapters1(factory, i, &a)); i++) {
        DXGI_ADAPTER_DESC1 ad;
        IDXGIAdapter1_GetDesc1(a, &ad);
        BOOL real = !is_virtual(ad.VendorId) && !(ad.Flags & DXGI_ADAPTER_FLAG_SOFTWARE);
        IDXGIOutput *o;
        for (UINT j = 0; real == want_real && SUCCEEDED(IDXGIAdapter1_EnumOutputs(a, j, &o)); j++) {
            DXGI_OUTPUT_DESC od;
            IDXGIOutput1 *o1 = NULL;
            IDXGIOutput_GetDesc(o, &od);
            IDXGIOutput_QueryInterface(o, &IID_IDXGIOutput1, (void **)&o1);     /* missing on very old systems */
            if (od.AttachedToDesktop) {
                if (!od.DesktopCoordinates.left && !od.DesktopCoordinates.top)
                    best->main = n + 1;             /* Windows counts from its corner */
                if (best->seen_n < PIC_HEADS * 2)
                    memcpy(best->seen[best->seen_n++], od.DeviceName, sizeof best->seen[0]);
                char card[128] = "";
                WideCharToMultiByte(CP_UTF8, 0, ad.Description, -1, card, sizeof card - 1, NULL, NULL);
                list_monitor(best, n, od.DeviceName, &od.DesktopCoordinates, card);
                if (n < PIC_HEADS) {
                    best->size[n][0] = (uint32_t)(od.DesktopCoordinates.right - od.DesktopCoordinates.left);
                    best->size[n][1] = (uint32_t)(od.DesktopCoordinates.bottom - od.DesktopCoordinates.top);
                }
                if (n++ == number) {
                    if (best->output) IDXGIOutput1_Release(best->output);
                    if (best->adapter) IDXGIAdapter1_Release(best->adapter);
                    IDXGIAdapter1_AddRef(a);
                    best->adapter = a;
                    best->output = o1;
                    o1 = NULL;
                    best->rect = od.DesktopCoordinates;
                    memcpy(best->device, od.DeviceName, sizeof best->device);
                    RECT now;                       /* the size is DXGI's, the place is always the newest one */
                    if (place_now(best->device, &now))
                        OffsetRect(&best->rect, now.left - best->rect.left, now.top - best->rect.top);
                    best->turned = od.Rotation > DXGI_MODE_ROTATION_IDENTITY;
                    WideCharToMultiByte(CP_UTF8, 0, ad.Description, -1, best->name, sizeof best->name - 1, NULL, NULL);
                }
            }
            if (o1) IDXGIOutput1_Release(o1);
            IDXGIOutput_Release(o);
        }
        IDXGIAdapter1_Release(a);
    }
    return n;
}

/* Windows can have a monitor on its desktop that no graphics card reports to programs, for example on a driver that only shows pictures.
 * Those come last, and are copied the slow way. */
struct extra { struct source *best; UINT number, n; };

static BOOL CALLBACK add_monitor(HMONITOR monitor, HDC dc, RECT *rect, LPARAM p)
{
    struct extra *x = (struct extra *)p;
    struct source *best = x->best;
    MONITORINFOEXW about = {.cbSize = sizeof about};
    (void)dc;
    (void)rect;
    if (!GetMonitorInfoW(monitor, (MONITORINFO *)&about) || wcsncmp(about.szDevice, L"\\\\.\\DISPLAY", 11))      /* without any it names a "WinDisc" */
        return TRUE;
    for (UINT i = 0; i < best->seen_n; i++)
        if (!wcscmp(best->seen[i], about.szDevice))
            return TRUE;
    const RECT *r = &about.rcMonitor;
    list_monitor(best, x->n, about.szDevice, r, "not reported by a graphics card");
    if (about.dwFlags & MONITORINFOF_PRIMARY)
        best->main = x->n + 1;
    if (x->n < PIC_HEADS) {
        best->size[x->n][0] = (uint32_t)(r->right - r->left);
        best->size[x->n][1] = (uint32_t)(r->bottom - r->top);
    }
    if (x->n++ == x->number) {
        best->rect = *r;
        memcpy(best->device, about.szDevice, sizeof best->device);
        snprintf(best->name, sizeof best->name, "%ls", about.szDevice);
    }
    return TRUE;
}

static UINT all_monitors(IDXGIFactory1 *factory, UINT number, struct source *best)
{
    best->seen_n = 0;
    best->list[0] = 0;
    UINT real = walk(factory, TRUE, number, best, 0);
    struct extra x = {best, number, walk(factory, FALSE, number, best, real)};
    EnumDisplayMonitors(NULL, NULL, add_monitor, (LPARAM)&x);
    best->real = real != 0;
    best->cards = real;
    return x.n;
}

/* This monitor: first come those on real cards, then the VM's virtual screen, if the desktop uses that one, too. If it is off, the first
 * one, unless it must be this one. */
static BOOL find_source(struct source *best, LONG wanted, BOOL only)
{
    IDXGIFactory1 *factory;
    ZeroMemory(best, sizeof *best);
    best->wanted = wanted;
    best->round = SEE(round_now);
    if (FAILED(CreateDXGIFactory1(&IID_IDXGIFactory1, (void **)&factory)))
        return FALSE;
    UINT nth = (UINT)wanted, n = all_monitors(factory, nth, best);
    if (n && nth >= n && !only)
        n = all_monitors(factory, nth = 0, best);
    best->number = nth;
    best->there = n;
    IDXGIFactory1_Release(factory);
    return best->device[0] != 0;
}

/* Is it still this monitor that this thread should copy? */
static BOOL still_wanted(const struct source *s)
{
    return SEE(active) && SEE(round_now) == s->round && (mine || (SEE(chosen) == s->wanted && (SEE(all) && s->there > 1) == (SEE(heads) != 0)));
}

/* Windows ends the copying of a monitor when that one changes, but not always when another one comes or goes. */
struct setup { int n, x, y, w, h; };

static struct setup monitors_now(void)
{
    return (struct setup){GetSystemMetrics(SM_CMONITORS), GetSystemMetrics(SM_XVIRTUALSCREEN), GetSystemMetrics(SM_YVIRTUALSCREEN),
                          GetSystemMetrics(SM_CXVIRTUALSCREEN), GetSystemMetrics(SM_CYVIRTUALSCREEN)};
}

/* Is the monitor still where it was when its copying began? */
static BOOL moved(const struct source *s)
{
    RECT now;
    return place_now(s->device, &now) && (now.left != s->rect.left || now.top != s->rect.top);
}

/* The mouse goes by these places, so they are kept right even while nothing can be copied. */
static void follow_places(void)
{
    LONG most = SEE(heads);
    RECT now;
    for (LONG i = 0; i < (most ? most : 1); i++)
        if (SEE(spots[i].w) && place_now(spots[i].device, &now)) {
            InterlockedExchange(&spots[i].x, now.left);
            InterlockedExchange(&spots[i].y, now.top);
        }
}

/* ---- writing pictures ---- */

static ULONGLONG microseconds(void)
{
    LARGE_INTEGER now, per_second;
    QueryPerformanceCounter(&now);
    QueryPerformanceFrequency(&per_second);
    return (ULONGLONG)(now.QuadPart / per_second.QuadPart * 1000000 + now.QuadPart % per_second.QuadPart * 1000000 / per_second.QuadPart);
}

static size_t slot_bytes(UINT w, UINT h)
{
    return ((size_t)w * h * 4 + 4095) & ~(size_t)4095;
}

/* The parts of Windows' desktop (sources), the monitors that show them (targets), and how they are joined (paths). DXGI and the older functions
 * leave out a monitor that only repeats another one's picture, but here it is. NULL: Windows does not tell. The caller frees both lists. */
static DISPLAYCONFIG_PATH_INFO *read_paths(UINT32 which, UINT32 *paths, DISPLAYCONFIG_MODE_INFO **mode, UINT32 *modes)
{
    *mode = NULL;
    if (GetDisplayConfigBufferSizes(which, paths, modes) || !*paths)
        return NULL;
    DISPLAYCONFIG_PATH_INFO *path = calloc(*paths, sizeof *path);
    *mode = calloc(*modes ? *modes : 1, sizeof **mode);
    if (path && *mode && !QueryDisplayConfig(which, paths, path, modes, *mode, NULL))
        return path;
    free(path);
    free(*mode);
    *mode = NULL;
    return NULL;
}

/* Only what is in use now, which is what most of this file needs. */
static DISPLAYCONFIG_PATH_INFO *display_paths(UINT32 *paths, DISPLAYCONFIG_MODE_INFO **mode, UINT32 *modes)
{
    return read_paths(QDC_ONLY_ACTIVE_PATHS, paths, mode, modes);
}

/* The place and size of the part of the desktop that a path shows, or NULL. */
static DISPLAYCONFIG_SOURCE_MODE *source_of(const DISPLAYCONFIG_PATH_INFO *p, DISPLAYCONFIG_MODE_INFO *mode, UINT32 modes)
{
    UINT32 i = p->sourceInfo.modeInfoIdx;
    return i < modes && mode[i].infoType == DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE ? &mode[i].sourceMode : NULL;
}

/* What the monitor calls itself, such as "LG TV SSCR2", or "". When Windows duplicates it, several monitors show the same picture, and all of them are
 * named, as "A + B". Two monitors on the same card then share a source. On two cards each has its own, and both are at the same place. */
static void monitor_name(const wchar_t *device, char *name, size_t size)
{
    UINT32 paths, modes;
    size_t used = 0, count = 0, named = 0;
    DISPLAYCONFIG_MODE_INFO *mode;
    DISPLAYCONFIG_PATH_INFO *path = display_paths(&paths, &mode, &modes);
    const DISPLAYCONFIG_SOURCE_MODE *here = NULL;
    BOOL known = FALSE;
    name[0] = 0;
    for (int look = 1; path && look >= 0; look--)       /* first where this one is, then who else is there */
        for (UINT32 i = 0; i < paths; i++) {
            DISPLAYCONFIG_SOURCE_DEVICE_NAME from = {.header = {DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME, sizeof from, path[i].sourceInfo.adapterId, path[i].sourceInfo.id}};
            DISPLAYCONFIG_TARGET_DEVICE_NAME to = {.header = {DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME, sizeof to, path[i].targetInfo.adapterId, path[i].targetInfo.id}};
            const DISPLAYCONFIG_SOURCE_MODE *at = source_of(&path[i], mode, modes);
            BOOL same = !DisplayConfigGetDeviceInfo(&from.header) && !wcscmp(from.viewGdiDeviceName, device);
            char one[64 * 3 + 1] = "";
            if (look) {
                if (same) { here = at; known = TRUE; }
                continue;
            }
            if (!known || (!same && !(here && at && here->position.x == at->position.x && here->position.y == at->position.y)))
                continue;
            count++;
            if (!DisplayConfigGetDeviceInfo(&to.header))
                WideCharToMultiByte(CP_UTF8, 0, to.monitorFriendlyDeviceName, -1, one, sizeof one, NULL, NULL);
            if (one[0]) named++; else strcpy(one, "a monitor without a name");
            if (used + strlen(one) + 4 > size)
                continue;
            used += (size_t)snprintf(name + used, size - used, "%s%s", used ? " + " : "", one);
        }
    if (count == 1 && !named)
        name[0] = 0;
    free(path);
    free(mode);
}

static __thread BOOL written;                       /* is there a picture since the copying began? */

/* Tells the window which monitor this is and where it stands, also before there is a picture of it. */
static void describe(const struct source *s)
{
    UINT w = s->rect.right - s->rect.left, h = s->rect.bottom - s->rect.top;
    struct setup d = monitors_now();
    struct spot *spot = &spots[mine];
    memcpy(spot->device, s->device, sizeof spot->device);
    InterlockedExchange(&spot->x, s->rect.left);
    InterlockedExchange(&spot->y, s->rect.top);
    InterlockedExchange(&spot->w, (LONG)w);
    InterlockedExchange(&spot->h, (LONG)h);
    STORE(pic->slots, 0);                           /* nothing is valid while this changes */
    STORE(pic->since, pic->seq);
    char monitor[48];
    monitor_name(s->device, monitor, sizeof monitor);
    pic_names(pic->adapter, s->name, monitor);
    static __thread char doubled[48];               /* said once: whoever counts screens looks for the second one */
    if (strstr(monitor, " + ") && strcmp(monitor, doubled))
        note("Windows duplicates monitor %u, so these show the same picture and count as one: %s.", s->number + 1, monitor);
    strcpy(doubled, strstr(monitor, " + ") ? monitor : "");
    pic->width = w;
    pic->height = h;
    pic->monitor = s->number;
    pic->cards = s->cards;
    pic->main = s->main;
    STORE(pic->monitors, s->there);
    BOOL fits = s->rect.left >= d.x && s->rect.top >= d.y && s->rect.right <= d.x + d.w && s->rect.bottom <= d.y + d.h && d.w < 65536 && d.h < 65536;
    pic->desk_x = fits ? (uint16_t)(s->rect.left - d.x) : 0;
    pic->desk_y = fits ? (uint16_t)(s->rect.top - d.y) : 0;
    pic->desk_w = fits ? (uint16_t)d.w : 0;
    pic->desk_h = fits ? (uint16_t)d.h : 0;
}

static BOOL start_picture(const struct source *s, UINT method)
{
    UINT w = s->rect.right - s->rect.left, h = s->rect.bottom - s->rect.top;
    size_t room = (pic_size - PIC_FRAMES_AT) / slot_bytes(w, h);
    describe(s);
    pic->method = method;
    written = FALSE;
    pic->latest = 0;
    STORE(pic->fault, room < 2 ? 1 : 0);
    if (room < 2)
        note("%ux%u needs more than the %u MiB of shared memory.", w, h, (UINT)(pic_size >> 20));
    if (room < 2)
        return FALSE;                               /* the window says that more memory is needed */
    STORE(pic->slots, room > PIC_SLOTS ? PIC_SLOTS : (uint32_t)room);
    if (s->there > 1)
        note("Copying monitor %u of %u, %ux%u, from %s, %s.", s->number + 1, s->there, w, h, s->name, method == PIC_BY_GPU ? "directly" : "the slow way");
    else
        note("Copying %ux%u from %s, %s.", w, h, s->name, method == PIC_BY_GPU ? "directly" : "the slow way");
    return TRUE;
}

static void write_picture(const BYTE *from, size_t pitch)
{
    UINT w = pic->width, h = pic->height, n = pic->slots, slot = pic->latest;
    for (UINT i = 0; i < n; i++) {
        slot = (slot + 1) % n;
        if (slot != pic->latest && slot + 1 != LOAD(pic->reading))
            break;
    }
    if (slot == pic->latest || slot + 1 == LOAD(pic->reading))
        slot = (pic->latest + 1) % n;               /* two slots and a slow reader: the reader checks and retries */
    BYTE *to = (BYTE *)pic + PIC_FRAMES_AT + slot * slot_bytes(w, h);
    if (pitch == (size_t)w * 4)
        memcpy(to, from, pitch * h);
    else
        for (UINT y = 0; y < h; y++)
            memcpy(to + (size_t)y * w * 4, from + y * pitch, (size_t)w * 4);
    STORE(pic->latest, slot);
    STORE(pic->seq, pic->seq + 1);
    written = TRUE;
}

/* Lock screen, password prompts and the normal desktop are separate; follow the one that shows. */
static void follow_desktop(void)
{
    static __thread HDESK mine;
    HDESK d = OpenInputDesktop(0, FALSE, GENERIC_ALL);
    if (!d)
        return;
    if (SetThreadDesktop(d)) {
        if (mine) CloseDesktop(mine);
        mine = d;
    } else
        CloseDesktop(d);
}

static void rest(DWORD ms)
{
    STORE(pic->beat, pic->beat + 1);
    Sleep(ms);
}

/* One picture the slow way, of a monitor that does not change. */
static void copy_once(const struct source *s)
{
    int w = pic->width, h = pic->height;
    BITMAPINFO bi = {.bmiHeader = {.biSize = sizeof bi.bmiHeader, .biWidth = w, .biHeight = -h, .biPlanes = 1,
                                   .biBitCount = 32, .biCompression = BI_RGB}};
    BYTE *bits = NULL;
    HDC screen = GetDC(NULL), mem = CreateCompatibleDC(screen);
    HBITMAP bmp = CreateDIBSection(screen, &bi, DIB_RGB_COLORS, (void **)&bits, NULL, 0);
    if (bmp) {
        HGDIOBJ old = SelectObject(mem, bmp);
        if (BitBlt(mem, 0, 0, w, h, screen, s->rect.left, s->rect.top, SRCCOPY | CAPTUREBLT)) {
            GdiFlush();
            write_picture(bits, (size_t)w * 4);
            note("Monitor %u does not change, so its first picture was copied the slow way.", s->number + 1);
        }
        SelectObject(mem, old);
        DeleteObject(bmp);
    }
    DeleteDC(mem);
    ReleaseDC(NULL, screen);
}

/* Returns when the picture has to be set up again. */
static HRESULT copy_with_gpu(struct source *s)
{
    ID3D11Device *dev = NULL;
    ID3D11DeviceContext *ctx = NULL;
    IDXGIOutputDuplication *dup = NULL;
    ID3D11Texture2D *stage = NULL;
    HRESULT hr = D3D11CreateDevice((IDXGIAdapter *)s->adapter, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, NULL, 0,
                                   D3D11_SDK_VERSION, &dev, NULL, &ctx);
    if (SUCCEEDED(hr))
        hr = IDXGIOutput1_DuplicateOutput(s->output, (IUnknown *)dev, &dup);
    if (FAILED(hr)) {
        note("Direct copying from %s is not possible now (error %08lx).", s->name, (unsigned long)hr);
        goto out;
    }
    DXGI_OUTDUPL_DESC dd;
    IDXGIOutputDuplication_GetDesc(dup, &dd);
    D3D11_TEXTURE2D_DESC td = {.Width = dd.ModeDesc.Width, .Height = dd.ModeDesc.Height, .MipLevels = 1, .ArraySize = 1,
                               .Format = DXGI_FORMAT_B8G8R8A8_UNORM, .SampleDesc = {1, 0}, .Usage = D3D11_USAGE_STAGING,
                               .CPUAccessFlags = D3D11_CPU_ACCESS_READ};
    hr = ID3D11Device_CreateTexture2D(dev, &td, NULL, &stage);
    if (FAILED(hr))
        goto out;
    s->rect.right = s->rect.left + (LONG)td.Width;
    s->rect.bottom = s->rect.top + (LONG)td.Height;
    if (!start_picture(s, PIC_BY_GPU)) {
        rest(1000);
        goto out;
    }
    ULONGLONG look = GetTickCount64() + 3000, still = GetTickCount64() + 400;
    struct setup before = monitors_now();
    while (still_wanted(s)) {
        DXGI_OUTDUPL_FRAME_INFO info;
        IDXGIResource *res = NULL;
        STORE(pic->beat, pic->beat + 1);
        hr = IDXGIOutputDuplication_AcquireNextFrame(dup, 100, &info, &res);
        if (hr == DXGI_ERROR_WAIT_TIMEOUT)
            hr = S_OK;
        else if (FAILED(hr))
            break;                                  /* resolution change, lock screen, full screen game */
        else {
            ID3D11Texture2D *tex = NULL;
            D3D11_MAPPED_SUBRESOURCE map;
            BOOL fresh = info.LastPresentTime.QuadPart != 0;    /* zero: only the pointer moved */
            if (fresh && SUCCEEDED(IDXGIResource_QueryInterface(res, &IID_ID3D11Texture2D, (void **)&tex))) {
                ID3D11DeviceContext_CopyResource(ctx, (ID3D11Resource *)stage, (ID3D11Resource *)tex);
                ID3D11Texture2D_Release(tex);
            } else
                fresh = FALSE;
            IDXGIResource_Release(res);
            IDXGIOutputDuplication_ReleaseFrame(dup);
            if (fresh) {
                ULONGLONG began = microseconds();
                hr = ID3D11DeviceContext_Map(ctx, (ID3D11Resource *)stage, 0, D3D11_MAP_READ, 0, &map);
                if (FAILED(hr))
                    break;
                write_picture(map.pData, map.RowPitch);
                ID3D11DeviceContext_Unmap(ctx, (ID3D11Resource *)stage, 0);
                pic->copy_us = (uint32_t)(microseconds() - began);
            }
        }
        if (GetTickCount64() > still && !written) {    /* Windows only reports changes, and nothing changes on an empty desktop */
            still = GetTickCount64() + 2000;
            copy_once(s);
        }
        if (GetTickCount64() > look) {
            struct setup d = monitors_now();
            if (!s->real || memcmp(&d, &before, sizeof d) || moved(s))
                break;                              /* has the real card got a monitor by now, or one more? */
            look = GetTickCount64() + 1000;
        }
    }
out:
    if (stage) ID3D11Texture2D_Release(stage);
    if (dup) IDXGIOutputDuplication_Release(dup);
    if (ctx) ID3D11DeviceContext_Release(ctx);
    if (dev) ID3D11Device_Release(dev);
    return hr;
}

static void copy_with_gdi(struct source *s)
{
    int w = s->rect.right - s->rect.left, h = s->rect.bottom - s->rect.top;
    BITMAPINFO bi = {.bmiHeader = {.biSize = sizeof bi.bmiHeader, .biWidth = w, .biHeight = -h, .biPlanes = 1,
                                   .biBitCount = 32, .biCompression = BI_RGB}};
    BYTE *bits = NULL;
    HDC screen = GetDC(NULL), mem = CreateCompatibleDC(screen);
    HBITMAP bmp = CreateDIBSection(screen, &bi, DIB_RGB_COLORS, (void **)&bits, NULL, 0), old = NULL;
    size_t size = (size_t)w * h * 4;
    ULONGLONG look = GetTickCount64() + 3000;
    BOOL first = TRUE;
    free(last);
    last = malloc(size);
    if (!bmp || !last || !start_picture(s, PIC_BY_GDI)) {
        rest(1000);
        goto out;
    }
    old = SelectObject(mem, bmp);
    while (still_wanted(s) && GetTickCount64() < look && !moved(s)) {     /* then see if anything changed */
        ULONGLONG began = microseconds();
        if (!BitBlt(mem, 0, 0, w, h, screen, s->rect.left, s->rect.top, SRCCOPY | CAPTUREBLT)) {
            if (mine && !written)
                STORE(pic->fault, 3);
            note("Monitor %u cannot be copied the slow way either (error %lu).", s->number + 1, GetLastError());
            rest(200);
            break;
        }
        GdiFlush();
        if (first || memcmp(last, bits, size)) {
            memcpy(last, bits, size);
            write_picture(bits, (size_t)w * 4);
            pic->copy_us = (uint32_t)(microseconds() - began);
            first = FALSE;
        }
        rest(16);
    }
out:
    if (old) SelectObject(mem, old);
    if (bmp) DeleteObject(bmp);
    DeleteDC(mem);
    ReleaseDC(NULL, screen);
}

/* ---- pointer, keyboard and mouse ---- */

static void copy_pointer(struct pic *pic, const struct spot *on, HCURSOR *had)
{
    static DWORD buf[PIC_CURSOR_MAX * PIC_CURSOR_MAX], black[PIC_CURSOR_MAX * PIC_CURSOR_MAX];
    CURSORINFO ci = {.cbSize = sizeof ci};
    if (!GetCursorInfo(&ci))
        return;
    LONG x = ci.ptScreenPos.x - on->x, y = ci.ptScreenPos.y - on->y;
    pic->cur_x = x;
    pic->cur_y = y;
    STORE(pic->cur_visible, (ci.flags & CURSOR_SHOWING) && ci.hCursor && x >= 0 && y >= 0 && x < on->w && y < on->h);
    if (!(ci.flags & CURSOR_SHOWING) || !ci.hCursor || ci.hCursor == *had)      /* none: the window under it wants to have none */
        return;
    ICONINFO ii;
    if (!GetIconInfo(ci.hCursor, &ii))
        return;
    BITMAP bm = {0};
    GetObject(ii.hbmColor ? ii.hbmColor : ii.hbmMask, sizeof bm, &bm);
    int w = bm.bmWidth, h = ii.hbmColor ? bm.bmHeight : bm.bmHeight / 2;
    if (w > 0 && h > 0 && w <= PIC_CURSOR_MAX && h <= PIC_CURSOR_MAX) {
        BITMAPINFO bi = {.bmiHeader = {.biSize = sizeof bi.bmiHeader, .biWidth = w, .biHeight = -h, .biPlanes = 1,
                                       .biBitCount = 32, .biCompression = BI_RGB}};
        DWORD *bits;
        HDC dc = CreateCompatibleDC(NULL);
        HBITMAP dib = CreateDIBSection(dc, &bi, DIB_RGB_COLORS, (void **)&bits, NULL, 0);
        if (dib) {
            /* Drawn on black and on white, the difference is the transparency, for every kind of pointer. */
            HGDIOBJ old = SelectObject(dc, dib);
            memset(bits, 0, (size_t)w * h * 4);
            DrawIconEx(dc, 0, 0, ci.hCursor, w, h, 0, NULL, DI_NORMAL);
            GdiFlush();
            memcpy(black, bits, (size_t)w * h * 4);
            memset(bits, 0xff, (size_t)w * h * 4);
            DrawIconEx(dc, 0, 0, ci.hCursor, w, h, 0, NULL, DI_NORMAL);
            GdiFlush();
            for (int i = 0; i < w * h; i++) {
                int on_black = (black[i] >> 8) & 0xff, on_white = (bits[i] >> 8) & 0xff;
                int alpha = 255 - (on_white - on_black);
                if (alpha > 255) {                  /* it inverts what is below it: draw that part black */
                    buf[i] = 0xff000000;
                    continue;
                }
                DWORD px = (DWORD)alpha << 24;      /* colours are premultiplied, as they come */
                buf[i] = px | (black[i] & 0xffffff);
            }
            STORE(pic->cur_seq, pic->cur_seq | 1);  /* odd: being written */
            memcpy((BYTE *)pic + PIC_CURSOR_AT, buf, (size_t)w * h * 4);
            pic->cur_w = w;
            pic->cur_h = h;
            pic->cur_hot_x = ii.xHotspot;
            pic->cur_hot_y = ii.yHotspot;
            STORE(pic->cur_seq, pic->cur_seq + 1);
            *had = ci.hCursor;
            SelectObject(dc, old);
            DeleteObject(dib);
        }
        DeleteDC(dc);
    }
    if (ii.hbmColor) DeleteObject(ii.hbmColor);
    if (ii.hbmMask) DeleteObject(ii.hbmMask);
}

/* Where the window has the monitors that show this VM's, see IN_PLACE. No width: it shows on none. */
static struct desk_part shown_at[PIC_HEADS];

/* Arranges Windows' desktop like that. The main monitor stays the main one, which for Windows means that it is at 0, 0. */
static void place_all(void)
{
    struct source s;
    struct desk_part part[PIC_HEADS * 2];
    int n = 0, chief = -1, change = 0;
    LONG bad = 0;
    if (!find_source(&s, 0, TRUE)) {
        note("Windows does not say which monitors it has, so they stay where they are.");
        drop_source(&s);
        return;
    }
    DEVMODEW now[PIC_HEADS * 2];
    for (UINT i = 0; i < s.seen_n; i++, n++) {
        now[n] = (DEVMODEW){.dmSize = sizeof now[n]};
        if (!EnumDisplaySettingsExW(s.seen[i], ENUM_CURRENT_SETTINGS, &now[n], 0)) {
            note("Windows does not say where %ls is, so all monitors stay where they are.", s.seen[i]);
            drop_source(&s);
            return;
        }
        part[n] = i < PIC_HEADS ? shown_at[i] : (struct desk_part){0};
        part[n].wide = now[n].dmPelsWidth;
        part[n].high = now[n].dmPelsHeight;
        if (!now[n].dmPosition.x && !now[n].dmPosition.y) chief = n;
    }
    desk_lay_out(part, n);
    for (int i = 0; i < n; i++) {
        POINTL to = {(LONG)(part[i].at_x - (chief < 0 ? 0 : part[chief].at_x)), (LONG)(part[i].at_y - (chief < 0 ? 0 : part[chief].at_y))};
        change |= to.x != now[i].dmPosition.x || to.y != now[i].dmPosition.y;
        now[i].dmPosition = to;
        now[i].dmFields = DM_POSITION;
    }
    /* All of them are noted first and then done at once. One after the other, Windows would push each away from those that have not moved yet. */
    for (int i = 0; change && i < n; i++) {
        LONG r = ChangeDisplaySettingsExW(s.seen[i], &now[i], NULL, CDS_UPDATEREGISTRY | CDS_NORESET | (i == chief ? CDS_SET_PRIMARY : 0), NULL);
        if (r) bad = r;
    }
    if (change) {
        LONG r = ChangeDisplaySettingsExW(NULL, NULL, NULL, 0, NULL);
        if (r) bad = r;
    }
    if (bad) note("The monitors could not be arranged like those that show them (%ld).", bad);
    else note(change ? "The monitors are arranged like those that show them." : "The monitors already stand like those that show them.");
    drop_source(&s);
}

/* The main monitor is the one whose corner is at 0, 0, so all of them move. */
static void make_main(LONG number)
{
    struct source s;
    DEVMODEW m = {.dmSize = sizeof m};
    LONG bad = -1;
    if (find_source(&s, number, TRUE) && s.device[0] && EnumDisplaySettingsExW(s.device, ENUM_CURRENT_SETTINGS, &m, 0)) {
        POINTL to = m.dmPosition;
        DISPLAY_DEVICEW d = {.cb = sizeof d};
        bad = 0;
        for (int others = 0; others < 2; others++)      /* the new main one goes first */
            for (DWORD i = 0; EnumDisplayDevicesW(NULL, i, &d, 0); i++) {
                DEVMODEW one = {.dmSize = sizeof one};
                if (!(d.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP) || !!wcscmp(d.DeviceName, s.device) != others ||
                    !EnumDisplaySettingsExW(d.DeviceName, ENUM_CURRENT_SETTINGS, &one, 0))
                    continue;
                one.dmFields = DM_POSITION;
                one.dmPosition.x -= to.x;
                one.dmPosition.y -= to.y;
                LONG r = ChangeDisplaySettingsExW(d.DeviceName, &one, NULL, CDS_UPDATEREGISTRY | CDS_NORESET | (others ? 0 : CDS_SET_PRIMARY), NULL);
                if (r) bad = r;
            }
        LONG r = ChangeDisplaySettingsExW(NULL, NULL, NULL, 0, NULL);
        if (r) bad = r;
    }
    if (bad)
        note("Monitor %ld could not be made the main one (%ld).", number + 1, bad);
    else
        note("Monitor %ld was made the main one.", number + 1);
    drop_source(&s);
}

static BYTE held[512];                              /* keys that are down: scancode, plus 256 if extended */
static void only_card(LONG wish);

/* Is this path's monitor on a virtual card? Its device path has the maker of the card, as in "PCI#VEN_1AF4&DEV_1050". Windows' own simple driver, which
 * serves a virtual screen without a driver of its own, has ROOT there. */
static BOOL path_is_virtual(const DISPLAYCONFIG_PATH_INFO *p)
{
    DISPLAYCONFIG_ADAPTER_NAME a = {.header = {DISPLAYCONFIG_DEVICE_INFO_GET_ADAPTER_NAME, sizeof a, p->targetInfo.adapterId, 0}};
    if (DisplayConfigGetDeviceInfo(&a.header))
        return FALSE;                               /* not known: hands off */
    _wcsupr(a.adapterDevicePath);
    const wchar_t *maker = wcsstr(a.adapterDevicePath, L"VEN_");
    return maker ? is_virtual((UINT)wcstoul(maker + 4, NULL, 16)) : wcsstr(a.adapterDevicePath, L"BASICDISPLAY") != NULL;
}

/* Leaves out the paths that are marked, and moves the rest so that one of them is at 0, 0, which makes it the main one. Returns how many are left. */
static UINT32 drop_paths(DISPLAYCONFIG_PATH_INFO *path, UINT32 paths, DISPLAYCONFIG_MODE_INFO *mode, UINT32 modes, const BOOL *gone)
{
    UINT32 left = 0;
    POINTL to = {0};
    BOOL main = FALSE;
    for (UINT32 i = 0; i < paths; i++)
        if (!gone[i])
            path[left++] = path[i];
    for (UINT32 i = 0; i < left; i++) {
        const DISPLAYCONFIG_SOURCE_MODE *s = source_of(&path[i], mode, modes);
        if (s && !s->position.x && !s->position.y)
            main = TRUE;
        if (s && !i)
            to = s->position;
    }
    for (UINT32 i = 0; !main && i < modes; i++)
        if (mode[i].infoType == DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE) {
            mode[i].sourceMode.position.x -= to.x;
            mode[i].sourceMode.position.y -= to.y;
        }
    return left;
}

/* Takes away the virtual cards' monitors, those that extend the desktop and those that only repeat a picture of the card. The second kind is not in
 * the list of screens, but it holds the card's monitor to a size and a speed that both can do. Returns how many it took, 0 if there are none or only
 * those, or -1 with the reason in bad. */
static int drop_virtual(LONG *bad)
{
    UINT32 paths, modes;
    int count = 0;
    DISPLAYCONFIG_MODE_INFO *mode;
    DISPLAYCONFIG_PATH_INFO *path = display_paths(&paths, &mode, &modes);
    BOOL *gone = path ? calloc(paths, sizeof *gone) : NULL;
    for (UINT32 i = 0; gone && i < paths; i++)
        count += gone[i] = path_is_virtual(&path[i]);
    if (gone && count && count < (int)paths) {
        UINT32 left = drop_paths(path, paths, mode, modes, gone);
        *bad = SetDisplayConfig(left, path, modes, mode, SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | SDC_SAVE_TO_DATABASE);
        if (*bad)
            count = -1;
    } else
        count = 0;
    free(gone);
    free(path);
    free(mode);
    return count;
}

static BOOL same_card(LUID a, LUID b)
{
    return a.LowPart == b.LowPart && a.HighPart == b.HighPart;
}

/* Puts the virtual cards' monitors on the desktop, to the right of the others, which stay exactly as they are. This is the opposite of drop_virtual().
 *
 * It names them itself, because "extend" (SDC_TOPOLOGY_EXTEND) means the last extended desktop that Windows remembers. When the card has several monitors,
 * that is the one that drop_virtual() saved: the card's monitors extend the desktop, and the virtual one is off. Windows then says that all went well, and
 * the virtual screen stays off and black. With one monitor on the card nothing was extended there, so Windows works out a new arrangement with both.
 *
 * Returns how many it added, 0 if none is off or one is duplicated, or -1 with the reason in bad. */
static int add_virtual(LONG *bad)
{
    UINT32 paths, modes, left = 0, was;
    int count = 0;
    BOOL twice = FALSE;
    LONG edge = 0;
    DISPLAYCONFIG_MODE_INFO *had;
    /* Every way in which an outlet could be joined to a part of the desktop, with those in use marked. An outlet that is off is there several times. */
    DISPLAYCONFIG_PATH_INFO *path = read_paths(QDC_ALL_PATHS, &paths, &had, &modes);
    DISPLAYCONFIG_PATH_INFO *use = path ? calloc(paths, sizeof *use) : NULL;
    DISPLAYCONFIG_MODE_INFO *mode = path ? calloc(modes + paths, sizeof *mode) : NULL;      /* room for one more size per path */
    if (use && mode) {
        DISPLAYCONFIG_SOURCE_MODE like = {.width = 1920, .height = 1080, .pixelFormat = DISPLAYCONFIG_PIXELFORMAT_32BPP};
        memcpy(mode, had, modes * sizeof *mode);
        for (UINT32 i = 0; i < paths; i++) {        /* first what is in use, unchanged */
            const DISPLAYCONFIG_SOURCE_MODE *s = source_of(&path[i], mode, modes);
            if (!(path[i].flags & DISPLAYCONFIG_PATH_ACTIVE))
                continue;
            if (s && s->position.x + (LONG)s->width > edge)
                edge = s->position.x + (LONG)s->width;
            if (s && !s->position.x && !s->position.y) {
                like.width = s->width;              /* as large as the main one. size_virtual() makes it exact afterwards */
                like.height = s->height;
            }
            use[left++] = path[i];
        }
        was = left;
        /* One that repeats another one's picture has to be taken apart first, which the caller does with SDC_TOPOLOGY_EXTEND. */
        for (UINT32 i = 0; i < was; i++) {
            const DISPLAYCONFIG_SOURCE_MODE *s = source_of(&use[i], mode, modes);
            for (UINT32 j = 0; s && !twice && path_is_virtual(&use[i]) && j < was; j++) {
                const DISPLAYCONFIG_SOURCE_MODE *o = source_of(&use[j], mode, modes);
                twice = j != i && o && o->position.x == s->position.x && o->position.y == s->position.y;
            }
        }
        for (UINT32 i = 0; was && !twice && i < paths; i++) {
            BOOL taken = !path[i].targetInfo.targetAvailable || !path_is_virtual(&path[i]);
            /* Not twice the same outlet, and not two outlets with one picture, which would be duplicating. */
            for (UINT32 j = 0; !taken && j < left; j++)
                taken = (same_card(use[j].targetInfo.adapterId, path[i].targetInfo.adapterId) && use[j].targetInfo.id == path[i].targetInfo.id) ||
                        (same_card(use[j].sourceInfo.adapterId, path[i].sourceInfo.adapterId) && use[j].sourceInfo.id == path[i].sourceInfo.id);
            if (taken)
                continue;
            DISPLAYCONFIG_PATH_INFO *p = &use[left++];
            *p = path[i];
            p->flags |= DISPLAYCONFIG_PATH_ACTIVE;
            p->sourceInfo.modeInfoIdx = modes;
            p->targetInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID;        /* Windows chooses the signal */
            p->targetInfo.rotation = DISPLAYCONFIG_ROTATION_IDENTITY;
            p->targetInfo.scaling = DISPLAYCONFIG_SCALING_PREFERRED;
            p->targetInfo.refreshRate = (DISPLAYCONFIG_RATIONAL){0};
            p->targetInfo.scanLineOrdering = DISPLAYCONFIG_SCANLINE_ORDERING_UNSPECIFIED;
            mode[modes] = (DISPLAYCONFIG_MODE_INFO){.infoType = DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE, .id = p->sourceInfo.id, .adapterId = p->sourceInfo.adapterId};
            mode[modes].sourceMode = like;
            mode[modes++].sourceMode.position = (POINTL){edge, 0};
            edge += (LONG)like.width;
            count++;
        }
        /* It is saved, so that Windows doesn't go back when a monitor sleeps or wakes. drop_virtual() saves the other arrangement again afterwards. */
        if (count && (*bad = SetDisplayConfig(left, use, modes, mode, SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | SDC_SAVE_TO_DATABASE)))
            count = -1;
    }
    free(use);
    free(mode);
    free(path);
    free(had);
    return count;
}

/* The desktop shall use the virtual screen besides the card's. Returns 0, or why Windows refused. */
static LONG extend_all(void)
{
    LONG bad = 0;
    int added = add_virtual(&bad);
    if (added > 0)
        return 0;
    if (added < 0)
        note("Windows refused the virtual screen beside the card's (%ld), so the older way is tried.", bad);
    /* The same as "Extend these displays" in the settings. It also takes screens apart that were duplicated. */
    LONG r = SetDisplayConfig(0, NULL, 0, NULL, SDC_APPLY | SDC_TOPOLOGY_EXTEND);
    if (!r && !added && add_virtual(&bad) < 0)      /* that can have brought back the arrangement without the virtual screen */
        note("Windows refused the virtual screen beside the card's (%ld).", bad);
    return r;
}

/* Gives the virtual screens beside the card's the size of the card's first one, so that the VM looks the same in every kind of display. */
static void size_virtual(const struct source *s)
{
    DEVMODEW m = {.dmSize = sizeof m};
    if (!s->cards || !EnumDisplaySettingsExW(s->seen[0], ENUM_CURRENT_SETTINGS, &m, 0))
        return;
    for (UINT i = s->cards; i < s->seen_n; i++) {
        DEVMODEW want = {.dmSize = sizeof want, .dmFields = DM_PELSWIDTH | DM_PELSHEIGHT, .dmPelsWidth = m.dmPelsWidth, .dmPelsHeight = m.dmPelsHeight};
        LONG r = ChangeDisplaySettingsExW(s->seen[i], &want, NULL, CDS_UPDATEREGISTRY, NULL);
        note(r ? "The virtual screen cannot have %lu x %lu (%ld)." : "The virtual screen has %lu x %lu, too.", m.dmPelsWidth, m.dmPelsHeight, r);
    }
}

/* The virtual screen that the desktop uses now, by the maker in its card's name: "PCI\VEN_1AF4&DEV_1050". A driver that only shows pictures, as virtio's does, is not always
 * among the graphics cards that programs hear of, so the list of those comes second. */
static BOOL virtual_monitor(const struct source *s, wchar_t device[32])
{
    DISPLAY_DEVICEW d = {.cb = sizeof d};
    for (DWORD i = 0; EnumDisplayDevicesW(NULL, i, &d, 0); i++, d.cb = sizeof d) {
        const wchar_t *maker = wcsstr(d.DeviceID, L"VEN_");
        if ((d.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP) && maker && is_virtual((UINT)wcstoul(maker + 4, NULL, 16))) {
            memcpy(device, d.DeviceName, 32 * sizeof *device);
            return TRUE;
        }
    }
    if (s->seen_n <= s->cards)
        return FALSE;
    memcpy(device, s->seen[s->cards], 32 * sizeof *device);
    return TRUE;
}

/* Where Windows does not duplicate: the virtual screen stands beside the card's monitors, and the helper draws the picture of the card's first one there. */
static void draw_card(void)
{
    struct source s = {0};
    wchar_t there[32];
    BOOL ready = FALSE;
    LONG r = extend_all();
    if (r) {
        note("The virtual screen could not repeat the card's picture (%ld).", r);
        return;
    }
    for (int tries = 0; !ready && tries < 30; tries++) {        /* a monitor that was off needs a moment */
        if (tries) rest(100);
        drop_source(&s);
        ready = find_source(&s, 0, TRUE) && s.cards && virtual_monitor(&s, there);
    }
    if (!ready)
        note("The virtual screen could not repeat the card's picture (Windows does not use it).");
    else {
        if (s.main > s.cards)
            make_main(0);                           /* the task bar belongs on the card's monitor, and QEMU's mouse goes to the main one */
        size_virtual(&s);
        repeat_start(s.seen[0], there);
        note("The virtual screen repeats the card's picture. The helper draws it there.");
    }
    drop_source(&s);
}

/* Lets the virtual screen repeat the card's picture. With one monitor on the card this is "Duplicate these displays" in the settings. Windows may then
 * pick a smaller size that both can do, so the card's own one is asked for afterwards. With several monitors duplicating would
 * join those, too, and Windows can refuse it between two cards. In both cases the helper draws the picture. */
static void repeat_card(const struct source *s)
{
    DEVMODEW was = {.dmSize = sizeof was}, now = {.dmSize = sizeof now};
    char monitor[48];
    if (s->cards > 1) {
        draw_card();
        return;
    }
    monitor_name(s->seen[0], monitor, sizeof monitor);
    if (!strstr(monitor, " + ")) {
        BOOL known = EnumDisplaySettingsExW(s->seen[0], ENUM_CURRENT_SETTINGS, &was, 0);
        LONG r = SetDisplayConfig(0, NULL, 0, NULL, SDC_APPLY | SDC_TOPOLOGY_CLONE);
        if (r) {
            note("Windows does not duplicate the card's monitor on the virtual screen (%ld).", r);
            draw_card();
            return;
        }
        if (known && EnumDisplaySettingsExW(s->seen[0], ENUM_CURRENT_SETTINGS, &now, 0) && (now.dmPelsWidth != was.dmPelsWidth || now.dmPelsHeight != was.dmPelsHeight)) {
            was.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT;
            r = ChangeDisplaySettingsExW(s->seen[0], &was, NULL, CDS_UPDATEREGISTRY, NULL);
            if (r)
                note("Windows can duplicate the screens only in %lu x %lu (%ld).", now.dmPelsWidth, now.dmPelsHeight, r);
        }
    }
    note("The virtual screen repeats the card's picture.");
}

/* Takes the virtual screen off the desktop when the card has a monitor there, or brings it back. Windows remembers its settings for each set
 * of monitors. So it uses the virtual screen again by itself when the card's monitors are gone, and nobody ends up without any screen.
 * It is done once in the life of this program: whoever switches the screen on again in Windows' own settings shall keep it. */
static void only_card(LONG wish)
{
    static LONG done;                               /* which wish was met last. 0: none */
    static ULONGLONG next;
    struct source s;
    if (wish == ONLY_BOTH) {
        repeat_stop();                              /* the person wants to use that screen */
        LONG r = extend_all();                      /* also when they were duplicated */
        note(r ? "The virtual screen could not be brought back (%ld)." : "The desktop uses all screens again, the virtual one as well.", r);
        if (!r && find_source(&s, 0, TRUE)) {
            size_virtual(&s);
            drop_source(&s);
        }
        done = 0;                                   /* the window can ask for only the card's again */
        return;
    }
    if (wish == ONLY_CARD_NOW) {
        done = 0;
        next = 0;
        wish = ONLY_CARD;
    }
    if ((wish != ONLY_CARD && wish != ONLY_SAME) || done == wish || GetTickCount64() < next)
        return;
    next = GetTickCount64() + 3000;                 /* asked every second, but looking takes a moment */
    /* Those on real cards come first in the list, then those on virtual ones. Monitors that no card reports are not in seen: they can be real
     * ones, for example on a USB adapter, so they are left alone. */
    if (!find_source(&s, 0, TRUE) || !s.cards) {
        drop_source(&s);
        return;                                     /* the card shows nothing yet, so the virtual screen is needed */
    }
    done = wish;
    if (wish == ONLY_SAME) {
        repeat_card(&s);
        drop_source(&s);
        return;
    }
    repeat_stop();
    LONG bad = 0;
    UINT off = 0;
    int dropped = drop_virtual(&bad);
    if (dropped) {
        if (dropped > 0) {
            note("The desktop uses only the graphics card's screens now. The virtual one is off.");
            drop_source(&s);
            return;
        }
        note("Windows refused the new arrangement of screens (%ld), so the older way is tried.", bad);
    }
    bad = 0;
    if (s.cards < s.seen_n && s.main > s.cards)
        make_main(0);                               /* Windows does not switch its main screen off */
    for (UINT i = s.cards; i < s.seen_n; i++) {
        DEVMODEW none = {.dmSize = sizeof none, .dmFields = DM_POSITION | DM_PELSWIDTH | DM_PELSHEIGHT};      /* no size: off the desktop */
        LONG r = ChangeDisplaySettingsExW(s.seen[i], &none, NULL, CDS_UPDATEREGISTRY | CDS_NORESET, NULL);
        if (r) bad = r; else off++;
    }
    if (off) {
        LONG r = ChangeDisplaySettingsExW(NULL, NULL, NULL, 0, NULL);
        if (r) bad = r;
    }
    if (bad)
        note("The virtual screen could not be taken off the desktop (%ld).", bad);
    else if (off)
        note("The desktop uses only the graphics card's screens now. The virtual one is off.");
    drop_source(&s);
}

static BYTE held_button[6];
static BOOL from_picture;                           /* this process plays the mouse and keys of a window that shows this VM elsewhere, and not those of somebody at its monitor */

/* A monitor here can be covered with another VM's picture, see show_windows.c. Say for whom the next event of the mouse is: the program beneath, or that window. */
static void aim_through(void)
{
    static HWND shows;
    static ULONGLONG looked, told;
    ULONGLONG now = GetTickCount64();
    DWORD_PTR answer;
    if (!shows || !IsWindow(shows)) {
        if (looked && now - looked < 1000) return;      /* most of the time there is an older helper's or none */
        looked = now;
        shows = FindWindowExW(HWND_MESSAGE, NULL, L"VirtMenuShow", NULL);
        if (!shows) return;
    }
    if (from_picture ? now - told < 200 : !GetPropW(shows, SHOW_THROUGH_MARK)) return;
    told = now;
    SendMessageTimeoutW(shows, SHOW_THROUGH, from_picture, 0, SMTO_ABORTIFHUNG, 50, &answer);      /* it has to be done before the event, so this waits */
}

void play(const struct pic_input *e)
{
    INPUT in = {.type = INPUT_MOUSE};
    static const DWORD down[] = {0, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_XDOWN,
                                 MOUSEEVENTF_XDOWN};
    int vw = GetSystemMetrics(SM_CXVIRTUALSCREEN), vh = GetSystemMetrics(SM_CYVIRTUALSCREEN);
    switch (e->type & 0xffff) {
    case IN_MOVE_TO: {
        const struct spot *on = &spots[e->c > 0 && e->c <= PIC_HEADS ? e->c - 1 : 0];
        if (vw < 2 || vh < 2 || !on->w)
            return;
        /* Aim at the middle of the pixel, or rounding lands one pixel short. */
        in.mi.dx = (LONG)((((LONGLONG)e->a + on->x - GetSystemMetrics(SM_XVIRTUALSCREEN)) * 2 + 1) * 32768 / vw);
        in.mi.dy = (LONG)((((LONGLONG)e->b + on->y - GetSystemMetrics(SM_YVIRTUALSCREEN)) * 2 + 1) * 32768 / vh);
        in.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;
        break;
    }
    case IN_MONITOR:
        InterlockedExchange(&chosen, e->b || e->a < 0 ? 0 : e->a);
        InterlockedExchange(&all, e->b == 1);
        return;
    case IN_MAIN:
        if (e->a >= 0 && e->a < 16)
            make_main(e->a);
        return;
    case IN_ONLY:
        only_card(e->a);
        return;
    case IN_PLACE:
        if (e->a >= 0 && e->a < PIC_HEADS)
            shown_at[e->a] = (struct desk_part){.x = (int16_t)e->b, .y = (int16_t)(e->b >> 16), .w = e->c & 0xffff, .h = (e->c >> 16) & 0xffff};
        if (e->a == PLACE_DONE) {
            place_all();
            ZeroMemory(shown_at, sizeof shown_at);      /* the next one names all of them again */
        }
        return;
    case IN_MOVE_FAR:
        in.mi.dx = e->a;
        in.mi.dy = e->b;
        in.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;
        break;
    case IN_MOVE_BY:
        in.mi.dx = e->a;
        in.mi.dy = e->b;
        in.mi.dwFlags = MOUSEEVENTF_MOVE;
        break;
    case IN_BUTTON:
        if (e->a < 1 || e->a > 5)
            return;
        held_button[e->a] = e->b != 0;
        in.mi.dwFlags = e->b ? down[e->a] : down[e->a] << 1;
        in.mi.mouseData = e->a == 4 ? XBUTTON1 : e->a == 5 ? XBUTTON2 : 0;
        break;
    case IN_WHEEL:
        in.mi.dwFlags = e->a ? MOUSEEVENTF_WHEEL : MOUSEEVENTF_HWHEEL;
        in.mi.mouseData = (DWORD)(e->a ? e->a : e->b);
        break;
    case IN_KEY:
        if (e->a < 1 || e->a > 255)
            return;
        held[e->a + (e->c ? 256 : 0)] = e->b != 0;
        in.type = INPUT_KEYBOARD;
        in.ki.wScan = (WORD)e->a;
        in.ki.dwFlags = KEYEVENTF_SCANCODE | (e->b ? 0 : KEYEVENTF_KEYUP) | (e->c ? KEYEVENTF_EXTENDEDKEY : 0);
        break;
    default:
        return;
    }
    if (in.type == INPUT_MOUSE) aim_through();
    else if (from_picture) in.ki.dwExtraInfo = SHOW_KEY_MARK;
    if (!SendInput(1, &in, sizeof in)) {            /* another desktop came up, such as a password prompt */
        follow_desktop();
        SendInput(1, &in, sizeof in);
    }
}

/* For show_windows.c, in its own process: the mouse and keys that belong to what is seen around the host's programs. A window of show_windows.c leaves them to the program beneath,
 * and doesn't send them back to where they came from. */
void play_beneath(const struct pic_input *e)
{
    from_picture = TRUE;
    play(e);
}

int play_holds(int button) { return button > 0 && button < 6 && held_button[button]; }

/* A window that vanished cannot let go of its keys. */
void let_go(void)
{
    for (int i = 0; i < 512; i++)
        if (held[i])
            play(&(struct pic_input){IN_KEY, i & 255, 0, i >> 8});
    for (int i = 1; i < 6; i++)
        if (held_button[i])
            play(&(struct pic_input){IN_BUTTON, i, 0, 0});
}

static DWORD WINAPI input_thread(void *unused)
{
    static HCURSOR shown[PIC_HEADS];
    static struct pic *into[PIC_HEADS];
    (void)unused;
    pic = whole;
    uint32_t beat = LOAD(pic->host_beat);
    ULONGLONG heard = 0, desk = 0;
    from_picture = TRUE;
    follow_desktop();
    for (;;) {
        ULONGLONG now = GetTickCount64();
        if (LOAD(pic->host_beat) != beat) {
            beat = LOAD(pic->host_beat);
            if (!SEE(active)) {
                STORE(pic->in_tail, LOAD(pic->in_head));    /* old events are not for now */
                InterlockedExchange(&all, 0);               /* it asks for all if it knows how to show them */
                InterlockedExchange(&active, 1);
                note("A window opened.");
            }
            heard = now;
        } else if (now - heard > 2000 && InterlockedExchange(&active, 0)) {
            note("The window closed.");
            let_go();
        }
        if (!InterlockedOr(&active, 0)) {
            rest(50);
            continue;
        }
        if (now > desk) {
            follow_desktop();
            follow_places();
            desk = now + 500;
        }
        uint32_t tail = pic->in_tail, head = LOAD(pic->in_head);
        if (head - tail > PIC_INPUTS)
            tail = head;                            /* nonsense or overrun */
        while (tail != head) {
            struct pic_input e = ((struct pic_input *)((BYTE *)pic + PIC_INPUT_AT))[tail % PIC_INPUTS];
            play(&e);
            tail++;
        }
        STORE(pic->in_tail, tail);
        LONG most = SEE(heads);
        for (LONG i = 0; i < (most ? most : 1); i++) {
            struct pic *to = __atomic_load_n(&spots[i].pic, __ATOMIC_ACQUIRE);
            if (into[i] != to) shown[i] = NULL;
            if ((into[i] = to)) copy_pointer(to, &spots[i], &shown[i]);
        }
        Sleep(1);
    }
    return 0;
}

int start_playing(void)
{
    static BOOL ready;
    if (!ready) SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    ready = TRUE;
    follow_desktop();
    return 1;
}

void whole_desktop(int *w, int *h)
{
    follow_desktop();                               /* the lock screen may have come up */
    *w = GetSystemMetrics(SM_CXVIRTUALSCREEN);
    *h = GetSystemMetrics(SM_CYVIRTUALSCREEN);
}

/* Copies this thread's monitor, in whichever way works. */
static void copy_monitor(struct source *s)
{
    static __thread ULONGLONG gdi_until;
    static __thread int misses;
    if (!LOAD(pic->slots))
        describe(s);
    if (s->output && !s->turned && GetTickCount64() >= gdi_until) {
        HRESULT hr = copy_with_gpu(s);
        if (hr == E_NOTIMPL || hr == DXGI_ERROR_UNSUPPORTED || hr == E_NOINTERFACE)
            gdi_until = GetTickCount64() + 60000;
        else if (FAILED(hr)) {
            if (mine && !LOAD(pic->slots))
                STORE(pic->fault, 3);               /* the slow way may still do it */
            if (hr != DXGI_ERROR_ACCESS_LOST && ++misses >= 20) {
                misses = 0;
                gdi_until = GetTickCount64() + 10000;
            }
            rest(100);
        } else
            misses = 0;
    } else
        copy_with_gdi(s);
}

static void begin(struct pic *p)
{
    STORE(p->slots, 0);
    p->session = GetTickCount();
    p->can = PIC_CAN_ALL | PIC_CAN_MAIN | PIC_CAN_ONLY | PIC_CAN_PLACE;
    memcpy(p->magic, PIC_MAGIC, 8);
}

/* A further monitor, while the window wants all of them. */
static DWORD WINAPI head_thread(void *number)
{
    struct pic *own = NULL;
    size_t own_size = 0;
    mine = (LONG)(LONG_PTR)number;
    for (;;) {
        InterlockedIncrement(&busy);                /* first this, then look: the first thread does it the other way round */
        LONG round = SEE(round_now);
        BOOL on = SEE(active) && SEE(heads) > mine && !(round & 1);
        if (linked)
            want_link(mine, on);
        if (!on) {
            __atomic_store_n(&spots[mine].pic, NULL, __ATOMIC_RELEASE);
            InterlockedDecrement(&busy);
            Sleep(20);
            continue;
        }
        if (linked) {
            if (!own && (own = open_link((int)mine, &own_size)))
                begin(own);
            pic = own;
            pic_size = own_size;
        } else {
            const struct pic_split *split = (const struct pic_split *)((BYTE *)whole + PIC_SPLIT_AT);
            struct pic *part = (struct pic *)((BYTE *)whole + split->part[mine].page * (size_t)4096);
            pic_size = split->part[mine].pages * (size_t)4096;
            if (pic != part || spots[mine].pic != part)
                begin(part);
            pic = part;
        }
        if (pic) {
            struct source s;
            __atomic_store_n(&spots[mine].pic, pic, __ATOMIC_RELEASE);
            follow_desktop();
            if (find_source(&s, mine, TRUE) && s.round == round)
                copy_monitor(&s);
            else
                rest(100);
            drop_source(&s);
        }
        InterlockedDecrement(&busy);
    }
    return 0;
}

/* Shares the memory out among the monitors, when the window wants all of them and they are not the same as before. */
static BOOL share_out(const struct source *s)
{
    static uint32_t had[PIC_HEADS][2];
    static LONG started = 1;
    LONG n = SEE(all) && s->there > 1 ? (LONG)(s->there < PIC_HEADS ? s->there : PIC_HEADS) : 0;
    if (n == SEE(heads) && (!n || !memcmp(had, s->size, sizeof had)))
        return FALSE;
    __atomic_store_n(&spots[0].pic, NULL, __ATOMIC_RELEASE);
    InterlockedIncrement(&round_now);               /* odd: stop */
    while (SEE(busy))
        rest(1);
    InterlockedExchange(&heads, n);
    memcpy(had, s->size, sizeof had);
    STORE(whole->slots, 0);
    if (!linked) {
        const struct pic_split *split = (const struct pic_split *)((BYTE *)whole + PIC_SPLIT_AT);
        split_memory(whole, whole_size, s->size, n);
        pic_size = split->heads ? split->part[0].pages * (size_t)4096 : whole_size;
    }
    InterlockedIncrement(&round_now);
    __atomic_store_n(&spots[0].pic, whole, __ATOMIC_RELEASE);
    for (; started < n; started++)
        CloseHandle(CreateThread(NULL, 0, head_thread, (void *)(LONG_PTR)started, 0, NULL));
    if (n)
        note("Sending all %ld monitors.", n);
    return TRUE;
}

int run_capture(void *memory, size_t size)
{
    pic = whole = memory;
    pic_size = whole_size = size;
    linked = memory == open_link_memory();
    if (size < PIC_FRAMES_AT + 4096)
        return 2;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    SetPriorityClass(GetCurrentProcess(), HIGH_PRIORITY_CLASS);
    timeBeginPeriod(1);
    split_memory(pic, size, NULL, 0);
    begin(pic);
    spots[0].pic = pic;
    note_memory(pic);
    note("Helper started with %u MiB of shared memory.", (UINT)(size >> 20));
    CreateThread(NULL, 0, input_thread, NULL, 0, NULL);
    static char listed[sizeof ((struct source *)0)->list];
    for (;;) {
        struct source s;
        if (!SEE(active)) {
            Sleep(30);
            continue;
        }
        follow_desktop();
        if (!find_source(&s, SEE(chosen), FALSE)) { /* asleep, or no monitor at all */
            STORE(pic->fault, 2);
            note("No graphics card in this VM shows anything.");
            rest(500);
            continue;
        }
        if (strcmp(s.list, listed)) {
            strcpy(listed, s.list);
            note_cards();
            note("Windows has %u monitors: %s.", s.there, listed);
        }
        if (share_out(&s)) {
            drop_source(&s);
            continue;
        }
        copy_monitor(&s);
        drop_source(&s);
    }
}
