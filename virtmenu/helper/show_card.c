/* Draws a lent monitor with the VM's own graphics card, instead of having the processor do it. Only for Windows, and only when the person has chosen it.
 *
 * Without this, the picture goes through the processor's memory twice more here: into the drawing, and from there into the memory that Windows keeps for the window, which Windows then brings
 * to the card. With this, only the part that changed goes to the card, once. The card keeps the whole picture and the pointer. It puts both together, makes them larger or smaller, and hands
 * them to the window. A pointer that moves needs no pixel from here at all.
 *
 * It is plain Direct3D 11, which the drivers of AMD, NVIDIA and Intel all have. The window stays an ordinary one: its shape, clicks that go through, and its absence from copies of the screen
 * work as before, because the older way of handing over pictures (DISCARD) draws into the window like any program. The newer ways don't go together with such a window.
 *
 * If anything fails, the caller goes back to drawing with the processor, so a driver that doesn't do this can't leave a monitor black. */
#define COBJMACROS
#include <winsock2.h>
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <d3dcompiler.h>
#include <stdlib.h>
#include "show.h"
#include "show_card.h"

struct card {
    ID3D11Device *device;
    ID3D11DeviceContext *context;
    IDXGISwapChain *chain;
    ID3D11RenderTargetView *target;
    ID3D11VertexShader *corners;
    ID3D11PixelShader *colours;
    ID3D11SamplerState *smooth;
    ID3D11RasterizerState *cut;
    ID3D11BlendState *mixed;
    ID3D11Texture2D *picture, *pointer;
    ID3D11ShaderResourceView *picture_view, *pointer_view;
    int ow, oh, w, h, pw, ph;                       /* the size of the monitor, the picture and the pointer */
    struct box pointer_box;                         /* where the pointer was drawn last, in the picture. Empty: not at all */
    uint32_t shape;                                 /* the shape_count of the pointer that the card has */
    int px, py;                                     /* the pointer's corner in the picture. It can lie outside */
    int left, top, vw, vh;                          /* where the picture is on the monitor */
};

/* Four corners that fill whatever part of the monitor is chosen, and the colour of the picture there. */
static const char program[] =
    "struct point { float4 at : SV_Position; float2 in_picture : TEXCOORD0; };"
    "point corners(uint n : SV_VertexID) { point p; p.in_picture = float2(n & 1, n >> 1); p.at = float4(p.in_picture.x * 2 - 1, 1 - p.in_picture.y * 2, 0, 1); return p; }"
    "Texture2D picture : register(t0); SamplerState smooth_ : register(s0);"
    "float4 colours(point p) : SV_Target { return picture.Sample(smooth_, p.in_picture); }";

#define DROP(p) do { if (p) { IUnknown_Release((IUnknown *)(p)); (p) = NULL; } } while (0)

void card_close(struct card *c)
{
    if (!c) return;
    if (c->context) ID3D11DeviceContext_ClearState(c->context);
    DROP(c->picture_view); DROP(c->pointer_view); DROP(c->picture); DROP(c->pointer);
    DROP(c->mixed); DROP(c->cut); DROP(c->smooth); DROP(c->colours); DROP(c->corners);
    DROP(c->target); DROP(c->chain); DROP(c->context); DROP(c->device);
    free(c);
}

/* The card that the monitor at this place is plugged into. A VM often has a second, imitated card. Drawing on that one would send every picture around through the processor's memory again. */
static IDXGIAdapter1 *card_at(int x, int y)
{
    IDXGIFactory1 *factory = NULL;
    IDXGIAdapter1 *a = NULL, *found = NULL;
    if (FAILED(CreateDXGIFactory1(&IID_IDXGIFactory1, (void **)&factory))) return NULL;
    for (UINT i = 0; !found && SUCCEEDED(IDXGIFactory1_EnumAdapters1(factory, i, &a)); i++) {
        IDXGIOutput *o;
        for (UINT j = 0; !found && SUCCEEDED(IDXGIAdapter1_EnumOutputs(a, j, &o)); j++) {
            DXGI_OUTPUT_DESC d;
            if (SUCCEEDED(IDXGIOutput_GetDesc(o, &d)) && d.DesktopCoordinates.left == x && d.DesktopCoordinates.top == y) {
                found = a;
                IDXGIAdapter1_AddRef(found);
            }
            IDXGIOutput_Release(o);
        }
        IDXGIAdapter1_Release(a);
    }
    IDXGIFactory1_Release(factory);
    return found;
}

static HRESULT shaders(struct card *c)
{
    ID3DBlob *code = NULL;
    HRESULT r;
    pD3DCompile compile;
    HMODULE m = LoadLibraryExW(L"d3dcompiler_47.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);        /* a part of Windows since 8.1 */
    FARPROC there = m ? GetProcAddress(m, "D3DCompile") : NULL;
    if (!there) return E_NOTIMPL;
    memcpy(&compile, &there, sizeof compile);
    r = compile(program, sizeof program - 1, NULL, NULL, NULL, "corners", "vs_4_0", 0, 0, &code, NULL);
    if (SUCCEEDED(r)) r = ID3D11Device_CreateVertexShader(c->device, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), NULL, &c->corners);
    DROP(code);
    if (SUCCEEDED(r)) r = compile(program, sizeof program - 1, NULL, NULL, NULL, "colours", "ps_4_0", 0, 0, &code, NULL);
    if (SUCCEEDED(r)) r = ID3D11Device_CreatePixelShader(c->device, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), NULL, &c->colours);
    DROP(code);
    return r;                                       /* the library stays loaded for the next monitor */
}

struct card *card_open(HWND w, int x, int y, int ow, int oh, char *why, size_t room)
{
    struct card *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    IDXGIAdapter1 *on = card_at(x, y);
    const char *step = "find the card of this monitor";
    HRESULT r = on ? S_OK : E_FAIL;
    DXGI_ADAPTER_DESC1 about = {0};
    if (on) {
        IDXGIAdapter1_GetDesc1(on, &about);
        DXGI_SWAP_CHAIN_DESC d = {.BufferDesc = {.Width = (UINT)ow, .Height = (UINT)oh, .Format = DXGI_FORMAT_B8G8R8A8_UNORM}, .SampleDesc = {1, 0},
                                  .BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT, .BufferCount = 1, .OutputWindow = w, .Windowed = TRUE, .SwapEffect = DXGI_SWAP_EFFECT_DISCARD};
        step = "use it";
        r = D3D11CreateDeviceAndSwapChain((IDXGIAdapter *)on, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, NULL, 0, D3D11_SDK_VERSION, &d, &c->chain, &c->device, NULL, &c->context);
        IDXGIAdapter1_Release(on);
    }
    if (SUCCEEDED(r)) {
        ID3D11Texture2D *back = NULL;
        step = "get the window's memory";
        r = IDXGISwapChain_GetBuffer(c->chain, 0, &IID_ID3D11Texture2D, (void **)&back);
        if (SUCCEEDED(r)) r = ID3D11Device_CreateRenderTargetView(c->device, (ID3D11Resource *)back, NULL, &c->target);
        DROP(back);
        IDXGIFactory1 *f = NULL;                    /* or DXGI would watch the window for Alt+Enter, which belongs to the program that is shown */
        if (SUCCEEDED(IDXGISwapChain_GetParent(c->chain, &IID_IDXGIFactory1, (void **)&f))) { IDXGIFactory1_MakeWindowAssociation(f, w, DXGI_MWA_NO_WINDOW_CHANGES | DXGI_MWA_NO_ALT_ENTER); IDXGIFactory1_Release(f); }
    }
    if (SUCCEEDED(r)) { step = "load the drawing program"; r = shaders(c); }
    if (SUCCEEDED(r)) {
        D3D11_SAMPLER_DESC s = {.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR, .AddressU = D3D11_TEXTURE_ADDRESS_CLAMP, .AddressV = D3D11_TEXTURE_ADDRESS_CLAMP, .AddressW = D3D11_TEXTURE_ADDRESS_CLAMP,
                                .ComparisonFunc = D3D11_COMPARISON_NEVER, .MaxLOD = D3D11_FLOAT32_MAX};
        D3D11_RASTERIZER_DESC a = {.FillMode = D3D11_FILL_SOLID, .CullMode = D3D11_CULL_NONE, .DepthClipEnable = TRUE, .ScissorEnable = TRUE};
        D3D11_BLEND_DESC b = {0};
        b.RenderTarget[0] = (D3D11_RENDER_TARGET_BLEND_DESC){TRUE, D3D11_BLEND_SRC_ALPHA, D3D11_BLEND_INV_SRC_ALPHA, D3D11_BLEND_OP_ADD, D3D11_BLEND_ONE, D3D11_BLEND_ONE, D3D11_BLEND_OP_ADD,
                                                            D3D11_COLOR_WRITE_ENABLE_ALL};
        step = "prepare the drawing";
        r = ID3D11Device_CreateSamplerState(c->device, &s, &c->smooth);
        if (SUCCEEDED(r)) r = ID3D11Device_CreateRasterizerState(c->device, &a, &c->cut);
        if (SUCCEEDED(r)) r = ID3D11Device_CreateBlendState(c->device, &b, &c->mixed);
    }
    if (FAILED(r)) {
        snprintf(why, room, "it could not %s (%08lx)", step, (unsigned long)r);
        card_close(c);
        return NULL;
    }
    snprintf(why, room, "%.90ls", about.Description);
    c->ow = ow;
    c->oh = oh;
    return c;
}

/* Memory on the card for pixels of this size. */
static int room_for(struct card *c, int w, int h, ID3D11Texture2D **t, ID3D11ShaderResourceView **view)
{
    D3D11_TEXTURE2D_DESC d = {.Width = (UINT)w, .Height = (UINT)h, .MipLevels = 1, .ArraySize = 1, .Format = DXGI_FORMAT_B8G8R8A8_UNORM, .SampleDesc = {1, 0},
                              .Usage = D3D11_USAGE_DEFAULT, .BindFlags = D3D11_BIND_SHADER_RESOURCE};
    DROP(*view);
    DROP(*t);
    return SUCCEEDED(ID3D11Device_CreateTexture2D(c->device, &d, NULL, t)) && SUCCEEDED(ID3D11Device_CreateShaderResourceView(c->device, (ID3D11Resource *)*t, NULL, view));
}

int card_take(struct card *c, struct show *s)
{
    struct box b = s->due, p = show_pointer(s);
    if (!s->front || s->vw < 1) return 0;
    if (!c->picture || c->w != (int)s->w || c->h != (int)s->h) {
        c->w = (int)s->w;
        c->h = (int)s->h;
        if (!room_for(c, c->w, c->h, &c->picture, &c->picture_view)) return -1;
        b = (struct box){0, 0, c->w, c->h};
    }
    int fresh = b.x < b.xx && b.y < b.yy, moved = memcmp(&p, &c->pointer_box, sizeof p) != 0;
    if (fresh) {
        D3D11_BOX to = {(UINT)b.x, (UINT)b.y, 0, (UINT)b.xx, (UINT)b.yy, 1};
        ID3D11DeviceContext_UpdateSubresource(c->context, (ID3D11Resource *)c->picture, 0, &to, s->front + (size_t)b.y * s->w + b.x, s->w * 4, 0);
    }
    if (p.xx > p.x && (!c->pointer || c->shape != s->shape_count)) {
        if (!c->pointer || c->pw != (int)s->pw || c->ph != (int)s->ph) {
            c->pw = (int)s->pw;
            c->ph = (int)s->ph;
            if (!room_for(c, c->pw, c->ph, &c->pointer, &c->pointer_view)) return -1;
        }
        ID3D11DeviceContext_UpdateSubresource(c->context, (ID3D11Resource *)c->pointer, 0, NULL, s->shape, s->pw * 4, 0);
        c->shape = s->shape_count;
        moved = 1;
    }
    s->due = (struct box){0, 0, 0, 0};
    c->pointer_box = p;
    c->left = s->left;
    c->top = s->top;
    c->vw = s->vw;
    c->vh = s->vh;
    c->px = s->px - (int)s->hot_x;
    c->py = s->py - (int)s->hot_y;
    return fresh || moved;
}

int card_show(struct card *c)
{
    static const float black[4] = {0, 0, 0, 1};
    ID3D11DeviceContext *x = c->context;
    D3D11_VIEWPORT v = {(float)c->left, (float)c->top, (float)c->vw, (float)c->vh, 0, 1};
    D3D11_RECT edge = {c->left, c->top, c->left + c->vw, c->top + c->vh};      /* a pointer at the edge doesn't reach into the black beside the picture */
    ID3D11DeviceContext_ClearRenderTargetView(x, c->target, black);
    ID3D11DeviceContext_OMSetRenderTargets(x, 1, &c->target, NULL);
    ID3D11DeviceContext_OMSetBlendState(x, NULL, NULL, 0xffffffff);
    ID3D11DeviceContext_RSSetState(x, c->cut);
    ID3D11DeviceContext_RSSetScissorRects(x, 1, &edge);
    ID3D11DeviceContext_RSSetViewports(x, 1, &v);
    ID3D11DeviceContext_IASetPrimitiveTopology(x, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
    ID3D11DeviceContext_VSSetShader(x, c->corners, NULL, 0);
    ID3D11DeviceContext_PSSetShader(x, c->colours, NULL, 0);
    ID3D11DeviceContext_PSSetSamplers(x, 0, 1, &c->smooth);
    ID3D11DeviceContext_PSSetShaderResources(x, 0, 1, &c->picture_view);
    ID3D11DeviceContext_Draw(x, 4, 0);
    if (c->pointer_box.xx > c->pointer_box.x) {
        D3D11_VIEWPORT p = {c->left + (float)c->px * c->vw / c->w, c->top + (float)c->py * c->vh / c->h, (float)c->pw * c->vw / c->w, (float)c->ph * c->vh / c->h, 0, 1};
        ID3D11DeviceContext_RSSetViewports(x, 1, &p);
        ID3D11DeviceContext_OMSetBlendState(x, c->mixed, NULL, 0xffffffff);
        ID3D11DeviceContext_PSSetShaderResources(x, 0, 1, &c->pointer_view);
        ID3D11DeviceContext_Draw(x, 4, 0);
    }
    /* At once, and not at the monitor's next turn: waiting here would hold up the next picture. Windows itself keeps halves of pictures off the glass */
    HRESULT r = IDXGISwapChain_Present(c->chain, 0, 0);
    return SUCCEEDED(r);                            /* a driver that was updated or has crashed says so here */
}
