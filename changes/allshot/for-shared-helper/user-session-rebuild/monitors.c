/* Takes a picture of every monitor of a Windows desktop.
 *
 * Desktop duplication hands out the finished picture of a monitor, whichever card it is on. Where that is not
 * available (old drivers, turned monitors) or nothing arrives, plain screen copying is used. */
#define COBJMACROS
#include <initguid.h>
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <stdio.h>
#include "link.h"

void show_taken(void);                              /* windows.c */
DWORD WINAPI take_pictures(void *unused);

/* BGRA pixels without gaps, or NULL. */
static BYTE *copy_with_gpu(IDXGIAdapter1 *adapter, IDXGIOutput *plain, int w, int h)
{
    ID3D11Device *dev = NULL;
    ID3D11DeviceContext *ctx = NULL;
    IDXGIOutput1 *output = NULL;
    IDXGIOutputDuplication *dup = NULL;
    ID3D11Texture2D *stage = NULL;
    BYTE *out = NULL;
    HRESULT hr = IDXGIOutput_QueryInterface(plain, &IID_IDXGIOutput1, (void **)&output);
    if (SUCCEEDED(hr))
        hr = D3D11CreateDevice((IDXGIAdapter *)adapter, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, NULL, 0, D3D11_SDK_VERSION, &dev, NULL, &ctx);
    if (SUCCEEDED(hr))
        hr = IDXGIOutput1_DuplicateOutput(output, (IUnknown *)dev, &dup);
    D3D11_TEXTURE2D_DESC td = {.Width = (UINT)w, .Height = (UINT)h, .MipLevels = 1, .ArraySize = 1, .Format = DXGI_FORMAT_B8G8R8A8_UNORM,
                               .SampleDesc = {1, 0}, .Usage = D3D11_USAGE_STAGING, .CPUAccessFlags = D3D11_CPU_ACCESS_READ};
    if (SUCCEEDED(hr))
        hr = ID3D11Device_CreateTexture2D(dev, &td, NULL, &stage);
    ULONGLONG end = GetTickCount64() + 700;
    while (SUCCEEDED(hr) && !out && GetTickCount64() < end) {
        DXGI_OUTDUPL_FRAME_INFO info;
        IDXGIResource *res = NULL;
        ID3D11Texture2D *tex = NULL;
        D3D11_MAPPED_SUBRESOURCE map;
        hr = IDXGIOutputDuplication_AcquireNextFrame(dup, 100, &info, &res);
        if (hr == DXGI_ERROR_WAIT_TIMEOUT) { hr = S_OK; continue; }
        if (FAILED(hr)) break;
        if (info.LastPresentTime.QuadPart && SUCCEEDED(IDXGIResource_QueryInterface(res, &IID_ID3D11Texture2D, (void **)&tex))) {
            D3D11_TEXTURE2D_DESC real;              /* zero: only the pointer moved, and there may be no picture yet */
            ID3D11Texture2D_GetDesc(tex, &real);
            if (real.Width == td.Width && real.Height == td.Height && real.Format == td.Format) {
                ID3D11DeviceContext_CopyResource(ctx, (ID3D11Resource *)stage, (ID3D11Resource *)tex);
                hr = ID3D11DeviceContext_Map(ctx, (ID3D11Resource *)stage, 0, D3D11_MAP_READ, 0, &map);
                if (SUCCEEDED(hr)) {
                    out = malloc((size_t)w * h * 4);
                    for (int y = 0; out && y < h; y++)
                        memcpy(out + (size_t)y * w * 4, (BYTE *)map.pData + (size_t)y * map.RowPitch, (size_t)w * 4);
                    ID3D11DeviceContext_Unmap(ctx, (ID3D11Resource *)stage, 0);
                }
            } else
                hr = E_NOTIMPL;
            ID3D11Texture2D_Release(tex);
        }
        IDXGIResource_Release(res);
        IDXGIOutputDuplication_ReleaseFrame(dup);
    }
    if (!out) note("Direct copying gave no picture (%08lx).", (unsigned long)hr);
    if (stage) ID3D11Texture2D_Release(stage);
    if (dup) IDXGIOutputDuplication_Release(dup);
    if (output) IDXGIOutput1_Release(output);
    if (ctx) ID3D11DeviceContext_Release(ctx);
    if (dev) ID3D11Device_Release(dev);
    return out;
}

static BYTE *copy_with_gdi(const RECT *r)
{
    int w = r->right - r->left, h = r->bottom - r->top;
    BITMAPINFO bi = {.bmiHeader = {.biSize = sizeof bi.bmiHeader, .biWidth = w, .biHeight = -h, .biPlanes = 1,
                                   .biBitCount = 32, .biCompression = BI_RGB}};
    BYTE *bits = NULL, *out = NULL;
    HDC screen = GetDC(NULL), mem = CreateCompatibleDC(screen);
    HBITMAP bmp = CreateDIBSection(screen, &bi, DIB_RGB_COLORS, (void **)&bits, NULL, 0);
    if (bmp) {
        HGDIOBJ old = SelectObject(mem, bmp);
        if (BitBlt(mem, 0, 0, w, h, screen, r->left, r->top, SRCCOPY | CAPTUREBLT)) {
            GdiFlush();
            out = malloc((size_t)w * h * 4);
            if (out) memcpy(out, bits, (size_t)w * h * 4);
        }
        SelectObject(mem, old);
        DeleteObject(bmp);
    }
    DeleteDC(mem);
    ReleaseDC(NULL, screen);
    return out;
}

static uint32_t done;

static void shoot(IDXGIAdapter1 *adapter, IDXGIOutput *output, const RECT *r, BOOL turned, const char *card)
{
    int w = r->right - r->left, h = r->bottom - r->top;
    char text[200];
    BYTE *px = output && !turned ? copy_with_gpu(adapter, output, w, h) : NULL;
    const char *how = px ? "directly" : "by screen copying";
    if (!px) px = copy_with_gdi(r);
    if (px) {
        link_picture(done++, (uint32_t)w, (uint32_t)h, r->left, r->top, card, px);
        note("Monitor %u, %dx%d on %s, copied %s.", done, w, h, card, how);
        free(px);
    } else {
        snprintf(text, sizeof text, "A monitor on %s could not be copied.", card);
        link_text(text);
    }
}

static BOOL CALLBACK each_monitor(HMONITOR m, HDC dc, RECT *r, LPARAM unused)
{
    (void)m; (void)dc; (void)unused;
    shoot(NULL, NULL, r, FALSE, "Monitor");
    return TRUE;
}

static void shoot_all(void)
{
    IDXGIFactory1 *factory = NULL;
    IDXGIAdapter1 *a;
    done = 0;
    if (SUCCEEDED(CreateDXGIFactory1(&IID_IDXGIFactory1, (void **)&factory))) {
        for (UINT i = 0; SUCCEEDED(IDXGIFactory1_EnumAdapters1(factory, i, &a)); i++) {
            DXGI_ADAPTER_DESC1 ad;
            IDXGIOutput *o;
            char card[64] = "";
            IDXGIAdapter1_GetDesc1(a, &ad);
            if (!WideCharToMultiByte(CP_UTF8, 0, ad.Description, -1, card, sizeof card, NULL, NULL)) card[sizeof card - 1] = 0;
            for (UINT j = 0; SUCCEEDED(IDXGIAdapter1_EnumOutputs(a, j, &o)); j++) {
                DXGI_OUTPUT_DESC od;
                IDXGIOutput_GetDesc(o, &od);
                if (od.AttachedToDesktop)
                    shoot(a, o, &od.DesktopCoordinates, od.Rotation > DXGI_MODE_ROTATION_IDENTITY, card);
                IDXGIOutput_Release(o);
            }
            IDXGIAdapter1_Release(a);
        }
        IDXGIFactory1_Release(factory);
    }
    if (!done)
        EnumDisplayMonitors(NULL, NULL, each_monitor, 0);
    if (!done)
        link_text("No monitor of this VM is on.");
}

/* The lock screen and password prompts belong to Windows alone, and are not copied. */
static BOOL locked(void)
{
    wchar_t name[64] = L"";
    HDESK d = OpenInputDesktop(0, FALSE, DESKTOP_READOBJECTS);
    if (!d) return TRUE;
    GetUserObjectInformationW(d, UOI_NAME, name, sizeof name, NULL);
    CloseDesktop(d);
    return _wcsicmp(name, L"Default") != 0;
}

DWORD WINAPI take_pictures(void *unused)
{
    (void)unused;
    for (;;) {
        link_wait();
        if (locked())
            link_text("Windows is locked or asks for a password, so it cannot be copied now.");
        else {
            shoot_all();
            show_taken();
        }
        link_end();
    }
    return 0;
}
