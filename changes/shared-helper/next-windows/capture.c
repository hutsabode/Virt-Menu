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

#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)

static struct pic *pic;
static size_t pic_size;
static volatile LONG screen_x, screen_y;            /* where the copied monitor sits on the desktop */
static volatile LONG active;                        /* is a window looking? */
static BYTE *last;                                  /* previous picture, for screen copying */

/* ---- the screen that is copied ---- */

struct source {
    IDXGIAdapter1 *adapter;
    IDXGIOutput1 *output;
    RECT rect;
    BOOL real, turned;
    LONG wanted;                                    /* what "chosen" was */
    char name[128];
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

static volatile LONG chosen;                        /* the monitor that the window asked for */

/* Counts the monitors on real cards, or on the others, and fills in the one with this number. */
static UINT walk(IDXGIFactory1 *factory, BOOL want_real, UINT number, struct source *best)
{
    UINT n = 0;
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
            if (od.AttachedToDesktop && n++ == number) {
                drop_source(best);
                IDXGIAdapter1_AddRef(a);
                best->adapter = a;
                best->output = o1;
                o1 = NULL;
                best->rect = od.DesktopCoordinates;
                best->real = real;
                best->turned = od.Rotation > DXGI_MODE_ROTATION_IDENTITY;
                WideCharToMultiByte(CP_UTF8, 0, ad.Description, -1, best->name, sizeof best->name - 1, NULL, NULL);
            }
            if (o1) IDXGIOutput1_Release(o1);
            IDXGIOutput_Release(o);
        }
        IDXGIAdapter1_Release(a);
    }
    return n;
}

/* The chosen monitor on a real card, or on any card if there is none. */
static BOOL find_source(struct source *best)
{
    IDXGIFactory1 *factory;
    ZeroMemory(best, sizeof *best);
    if (FAILED(CreateDXGIFactory1(&IID_IDXGIFactory1, (void **)&factory)))
        return FALSE;
    LONG wanted = InterlockedOr(&chosen, 0);
    BOOL real = TRUE;
    UINT nth = (UINT)wanted, n = walk(factory, TRUE, nth, best);
    if (!n)
        n = walk(factory, real = FALSE, nth, best);
    if (n && nth >= n)                              /* it is off now */
        walk(factory, real, nth = 0, best);
    IDXGIFactory1_Release(factory);
    best->wanted = wanted;
    pic->monitor = nth;
    STORE(pic->monitors, n);
    return best->adapter != NULL;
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

static BOOL start_picture(const struct source *s, UINT method)
{
    UINT w = s->rect.right - s->rect.left, h = s->rect.bottom - s->rect.top;
    size_t room = (pic_size - PIC_FRAMES_AT) / slot_bytes(w, h);
    screen_x = s->rect.left;
    screen_y = s->rect.top;
    STORE(pic->slots, 0);                           /* nothing is valid while this changes */
    memcpy(pic->adapter, s->name, sizeof pic->adapter);
    pic->width = w;
    pic->height = h;
    pic->method = method;
    pic->latest = 0;
    STORE(pic->fault, room < 2 ? 1 : 0);
    if (room < 2)
        note("%ux%u needs more than the %u MiB of shared memory.", w, h, (UINT)(pic_size >> 20));
    if (room < 2)
        return FALSE;                               /* the window says that more memory is needed */
    STORE(pic->slots, room > PIC_SLOTS ? PIC_SLOTS : (uint32_t)room);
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
    ULONGLONG look = GetTickCount64() + 3000;
    while (InterlockedOr(&active, 0) && InterlockedOr(&chosen, 0) == s->wanted) {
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
        if (!s->real && GetTickCount64() > look)
            break;                                  /* has the real card got a monitor by now? */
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
    while (InterlockedOr(&active, 0) && InterlockedOr(&chosen, 0) == s->wanted && GetTickCount64() < look) {      /* then see if anything changed */
        ULONGLONG began = microseconds();
        if (!BitBlt(mem, 0, 0, w, h, screen, s->rect.left, s->rect.top, SRCCOPY | CAPTUREBLT))
            break;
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

static void copy_pointer(void)
{
    static HCURSOR shown;
    static DWORD buf[PIC_CURSOR_MAX * PIC_CURSOR_MAX], black[PIC_CURSOR_MAX * PIC_CURSOR_MAX];
    CURSORINFO ci = {.cbSize = sizeof ci};
    if (!GetCursorInfo(&ci))
        return;
    pic->cur_x = ci.ptScreenPos.x - screen_x;
    pic->cur_y = ci.ptScreenPos.y - screen_y;
    STORE(pic->cur_visible, (ci.flags & CURSOR_SHOWING) != 0);
    if (!(ci.flags & CURSOR_SHOWING) || ci.hCursor == shown)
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
            shown = ci.hCursor;
            SelectObject(dc, old);
            DeleteObject(dib);
        }
        DeleteDC(dc);
    }
    if (ii.hbmColor) DeleteObject(ii.hbmColor);
    if (ii.hbmMask) DeleteObject(ii.hbmMask);
}

static BYTE held[512];                              /* keys that are down: scancode, plus 256 if extended */
static BYTE held_button[6];

static void play(const struct pic_input *e)
{
    INPUT in = {.type = INPUT_MOUSE};
    static const DWORD down[] = {0, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_XDOWN,
                                 MOUSEEVENTF_XDOWN};
    int vw = GetSystemMetrics(SM_CXVIRTUALSCREEN), vh = GetSystemMetrics(SM_CYVIRTUALSCREEN);
    switch (e->type & 0xffff) {
    case IN_MOVE_TO:
        if (vw < 2 || vh < 2)
            return;
        /* Aim at the middle of the pixel, or rounding lands one pixel short. */
        in.mi.dx = (LONG)((((LONGLONG)e->a + screen_x - GetSystemMetrics(SM_XVIRTUALSCREEN)) * 2 + 1) * 32768 / vw);
        in.mi.dy = (LONG)((((LONGLONG)e->b + screen_y - GetSystemMetrics(SM_YVIRTUALSCREEN)) * 2 + 1) * 32768 / vh);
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
    case IN_MONITOR:
        InterlockedExchange(&chosen, e->a);
        return;
    default:
        return;
    }
    if (!SendInput(1, &in, sizeof in)) {            /* another desktop came up, such as a password prompt */
        follow_desktop();
        SendInput(1, &in, sizeof in);
    }
}

/* A window that vanished cannot let go of its keys. */
static void let_go(void)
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
    (void)unused;
    uint32_t beat = LOAD(pic->host_beat);
    ULONGLONG heard = 0, desk = 0;
    follow_desktop();
    for (;;) {
        ULONGLONG now = GetTickCount64();
        if (LOAD(pic->host_beat) != beat) {
            beat = LOAD(pic->host_beat);
            if (!InterlockedExchange(&active, 1)) {
                STORE(pic->in_tail, LOAD(pic->in_head));    /* old events are not for now */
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
        copy_pointer();
        Sleep(1);
    }
    return 0;
}

int run_capture(void *memory, size_t size)
{
    pic = memory;
    pic_size = size;
    if (size < PIC_FRAMES_AT + 4096)
        return 2;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    SetPriorityClass(GetCurrentProcess(), HIGH_PRIORITY_CLASS);
    timeBeginPeriod(1);
    STORE(pic->slots, 0);
    pic->session = GetTickCount();
    memcpy(pic->magic, PIC_MAGIC, 8);
    note_memory(pic);
    note("Helper started with %u MiB of shared memory.", (UINT)(size >> 20));
    CreateThread(NULL, 0, input_thread, NULL, 0, NULL);
    ULONGLONG gdi_until = 0;
    int misses = 0;
    for (;;) {
        struct source s;
        if (!InterlockedOr(&active, 0)) {
            Sleep(30);
            continue;
        }
        follow_desktop();
        if (!find_source(&s)) {                     /* asleep, or no monitor at all */
            STORE(pic->fault, 2);
            note("No graphics card in this VM shows anything.");
            rest(500);
            continue;
        }
        if (s.output && !s.turned && GetTickCount64() >= gdi_until) {
            HRESULT hr = copy_with_gpu(&s);
            if (hr == E_NOTIMPL || hr == DXGI_ERROR_UNSUPPORTED || hr == E_NOINTERFACE)
                gdi_until = GetTickCount64() + 60000;
            else if (FAILED(hr)) {
                if (hr != DXGI_ERROR_ACCESS_LOST && ++misses >= 20) {
                    misses = 0;
                    gdi_until = GetTickCount64() + 10000;
                }
                rest(100);
            } else
                misses = 0;
        } else
            copy_with_gdi(&s);
        drop_source(&s);
    }
}
