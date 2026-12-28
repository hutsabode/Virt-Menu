/* Sends the VM's main screen with the VNC protocol, so that the VNC button of Virt Menu shows it instead of the simulated screen.
 *
 * How it starts: this never listens, so there is no open port in the VM, and no firewall of the VM is in the way. Virt Menu writes one
 * line through the guest agent to a file that only the system can read: where to call, and a token for this one time. We call that
 * address, say the token, and from then on speak plain VNC as the server. Calling the viewer is an old custom of VNC ("reverse
 * connection"), and so is a first block of 250 bytes that starts with "ID:". virtmenu/main_screen.py is the other end.
 *
 * What it sends: the monitor that the VM's desktop calls its main one, and it follows when that changes. Uncompressed, because both ends
 * are in the same computer, where compressing would only cost time. Only the parts that changed are sent. */
#ifdef _WIN32
#include <winsock2.h>
#include <windows.h>
typedef SOCKET sock;
#define BAD INVALID_SOCKET
#define nap(ms) Sleep(ms)
#define now_ms() ((long long)GetTickCount64())
#define leave() ExitProcess(0)
#else
#include <pthread.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
typedef int sock;
#define BAD (-1)
#define nap(ms) usleep((ms) * 1000)
#define leave() _exit(0)
#define ASK_DIR "/run/virtmenu-vnc"                 /* only root may look into it */
#define ASK ASK_DIR "/ask"
static long long now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}
#endif
#include <stdlib.h>
#include "helper.h"
#include "vnc.h"

#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)
#define MEMORY ((size_t)256 << 20)                  /* reserved only. Pages that no picture needs are never used */
#define TILE 64                                     /* pixels in a row that are compared together */
#define ROWS 32                                     /* rows that are compared together */

/* What a viewer can ask for. The negative ones are not pictures, but messages in the shape of one. */
enum { RAW = 0, POINTER = -239, NEW_SIZE = -223, KEY_NUMBERS = -258, POINTER_ALPHA = -314 };

static sock line = BAD;
static struct pic *pic;
static uint32_t broken;                             /* the connection is of no more use */
static uint32_t can_size, can_pointer, can_alpha, can_keys;         /* what the viewer understands */
static uint32_t wanted, afresh;                     /* it waits for a picture; it wants all of it */
/* How the viewer wants its pixels: one shift for each colour, and whether the highest byte comes first. */
static struct { uint32_t red, green, blue, high_first; } look = {16, 8, 0, 0};
static uint32_t look_changed;

/* ---- the connection ---- */

static int put(const void *data, size_t n)
{
    for (const char *p = data; n && !LOAD(broken);) {
        if (pic) STORE(pic->host_beat, pic->host_beat + 1);     /* a large picture can take a while, and somebody still looks */
        int r = (int)send(line, p, n > 1 << 20 ? 1 << 20 : (int)n, 0);
        if (r <= 0) { STORE(broken, 1); break; }
        p += r;
        n -= (size_t)r;
    }
    return !LOAD(broken);
}

static int get(void *data, size_t n)
{
    for (char *p = data; n;) {
        int r = (int)recv(line, p, n > 1 << 20 ? 1 << 20 : (int)n, 0);
        if (r <= 0) { STORE(broken, 1); return 0; }
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

/* Numbers in VNC have their highest byte first. */
static uint32_t be16(const uint8_t *p) { return (uint32_t)p[0] << 8 | p[1]; }
static uint32_t be32(const uint8_t *p) { return be16(p) << 16 | be16(p + 2); }
static void to16(uint8_t *p, uint32_t v) { p[0] = (uint8_t)(v >> 8); p[1] = (uint8_t)v; }
static void to32(uint8_t *p, uint32_t v) { to16(p, v >> 16); to16(p + 2, v & 0xffff); }

/* The head of one part of a picture. */
static int put_rect(uint32_t x, uint32_t y, uint32_t w, uint32_t h, int32_t kind)
{
    uint8_t r[12];
    to16(r, x); to16(r + 2, y); to16(r + 4, w); to16(r + 6, h);
    to32(r + 8, (uint32_t)kind);
    return put(r, sizeof r);
}

/* The head of an update with n parts. */
static int put_update(uint32_t n)
{
    uint8_t m[4] = {0, 0, (uint8_t)(n >> 8), (uint8_t)n};
    return put(m, sizeof m);
}

/* ---- what the viewer says ---- */

/* Hand one event to the code that moves the mouse and presses keys. Both threads do this, so they take turns. */
static void push(uint32_t type, int32_t a, int32_t b, int32_t c)
{
    static uint32_t busy;
    while (__atomic_exchange_n(&busy, 1, __ATOMIC_ACQUIRE)) nap(1);
    uint32_t head = pic->in_head;
    for (int wait = 0; head - LOAD(pic->in_tail) >= PIC_INPUTS && wait < 100; wait++) nap(1);
    ((struct pic_input *)((uint8_t *)pic + PIC_INPUT_AT))[head % PIC_INPUTS] = (struct pic_input){type, a, b, c};
    STORE(pic->in_head, head + 1);
    STORE(busy, 0);
}

/* VNC names a key by the number that an old PC keyboard would send, with 128 added for the later keys. Linux wants its own number and
 * Windows the PC's. Up to 88 all are the same. */
static void press(uint32_t code, int down)
{
    /* {in VNC, in Linux}, the later keys */
    static const uint8_t later[][2] = {
        {0x9c, 96}, {0x9d, 97}, {0xb5, 98}, {0xb7, 99}, {0xb8, 100}, {0xc7, 102}, {0xc8, 103}, {0xc9, 104}, {0xcb, 105}, {0xcd, 106},
        {0xcf, 107}, {0xd0, 108}, {0xd1, 109}, {0xd2, 110}, {0xd3, 111}, {0xa0, 113}, {0xae, 114}, {0xb0, 115}, {0xc6, 119},
        {0xdb, 125}, {0xdc, 126}, {0xdd, 127}, {0x99, 163}, {0xa2, 164}, {0x90, 165}, {0xa4, 166},
        {0x73, 89}, {0x79, 92}, {0x70, 93}, {0x7b, 94}, {0x59, 117}, {0x7e, 121}, {0x7d, 124}};
    uint32_t number = code <= 88 ? code : 0, scan = code & 0x7f, late = code >> 7;
    for (size_t i = 0; i < sizeof later / sizeof *later; i++)
        if (later[i][0] == code) number = later[i][1];
    if (!code || code > 255) return;
    if (code == 0x45) late = 1;                     /* Num Lock and Pause share a number, and Windows tells them apart the other way round */
    if (code == 0xc6) { scan = 0x45; late = 0; }
    push(IN_KEY | number << 16, (int32_t)scan, down, (int32_t)late);
}

/* Buttons are bits, and the wheel is a button that is pressed for each step. */
static void point(uint32_t now, uint32_t x, uint32_t y)
{
    static uint32_t before;
    static const uint8_t button[] = {1, 2, 3, 0, 0, 0, 0, 4, 5};    /* bit to button. The zeros are the wheel */
    push(IN_MOVE_TO, (int32_t)x, (int32_t)y, 0);
    for (uint32_t i = 0; i < sizeof button; i++) {
        uint32_t bit = 1u << i;
        if (!((now ^ before) & bit)) continue;
        if (button[i]) push(IN_BUTTON, button[i], (now & bit) != 0, 0);
        else if (now & bit) push(IN_WHEEL, i == 3 ? 120 : i == 4 ? -120 : 0, i == 5 ? -120 : i == 6 ? 120 : 0, 0);
    }
    before = now;
}

/* Read messages until the connection ends or makes no sense. */
static void listen_to_viewer(void)
{
    uint8_t m[24], kind;
    while (get(&kind, 1)) {
        switch (kind) {
        case 0:                                     /* how it wants its pixels. Every viewer of today can take 32 bits */
            if (!get(m, 19)) return;
            if (m[3] != 32 || !m[6] || be16(m + 7) != 255 || be16(m + 9) != 255 || be16(m + 11) != 255 || m[13] > 24 || m[14] > 24 || m[15] > 24) {
                note("The VNC viewer wants colours that are not supported.");
                return;
            }
            look.red = m[13]; look.green = m[14]; look.blue = m[15];
            look.high_first = m[5] != 0;
            STORE(look_changed, 1);
            break;
        case 2:                                     /* what it understands */
            if (!get(m, 3)) return;
            can_size = can_pointer = can_alpha = 0;
            for (uint32_t n = be16(m + 1); n; n--) {
                if (!get(m, 4)) return;
                switch ((int32_t)be32(m)) {
                case NEW_SIZE: STORE(can_size, 1); break;
                case POINTER: STORE(can_pointer, 1); break;
                case POINTER_ALPHA: STORE(can_alpha, 1); break;
                case KEY_NUMBERS: STORE(can_keys, 1); break;
                default: break;                     /* ways to compress, which are not needed here */
                }
            }
            break;
        case 3:                                     /* it is ready for the next picture */
            if (!get(m, 9)) return;
            if (!m[0]) STORE(afresh, 1);
            STORE(wanted, 1);
            break;
        case 4:                                     /* a key by the letter on it. Virt Menu's viewer always sends numbers, see 255 */
            if (!get(m, 7)) return;
            break;
        case 5:
            if (!get(m, 5)) return;
            point(m[0], be16(m + 1), be16(m + 3));
            break;
        case 6:                                     /* copied text. SPICE carries that for Virt Menu, so it is only read past */
            if (!get(m, 7)) return;
            for (uint32_t n = be32(m + 3); n;) {
                uint32_t part = n < sizeof m ? n : (uint32_t)sizeof m;
                if (!get(m, part)) return;
                n -= part;
            }
            break;
        case 255:                                   /* a key by its number, which works with every keyboard layout */
            if (!get(m, 11) || m[0]) return;
            press(be32(m + 7), be16(m + 1) != 0);
            break;
        default:
            return;
        }
    }
}

/* ---- the picture ---- */

static uint8_t *sent;                               /* what the viewer has */
static uint32_t sent_w, sent_h;

/* Pixels as the viewer wants them. In memory they are blue, green, red, and a byte without meaning. */
static int put_pixels(const uint8_t *from, uint32_t n)
{
    static uint8_t out[1 << 16];
    if (look.red == 16 && look.green == 8 && !look.blue && !look.high_first) return put(from, (size_t)n * 4);
    while (n) {
        uint32_t part = n < sizeof out / 4 ? n : (uint32_t)sizeof out / 4;
        for (uint32_t i = 0; i < part; i++, from += 4) {
            uint32_t v = (uint32_t)from[0] << look.blue | (uint32_t)from[1] << look.green | (uint32_t)from[2] << look.red;
            for (int k = 0; k < 4; k++) out[i * 4 + (uint32_t)k] = (uint8_t)(v >> (look.high_first ? 24 - 8 * k : 8 * k));
        }
        if (!put(out, (size_t)part * 4)) return 0;
        n -= part;
    }
    return 1;
}

/* Is there a picture in the size that is given now? Right after a change of the size, the memory still holds the old one. */
static int is_there(void) { return LOAD(pic->slots) && LOAD(pic->seq) != LOAD(pic->since) && pic->width && pic->height; }

/* Send what changed since the last time, or everything. Returns 0 when nothing did, and then nothing was sent. */
static int send_picture(int all)
{
    static struct { uint32_t x, y, w, h; } part[65536 / ROWS + 1];
    uint32_t w = pic->width, h = pic->height, latest = 0, n = 0;
    size_t row = (size_t)w * 4, slot = (row * h + 4095) & ~(size_t)4095;
    /* Say which picture is being read, so that the copying code does not write into it meanwhile. */
    for (int i = 0; i < 4; i++) {
        latest = LOAD(pic->latest);
        STORE(pic->reading, latest + 1);
        if (latest == LOAD(pic->latest)) break;
    }
    if (!w || !h || w != sent_w || h != sent_h || PIC_FRAMES_AT + (latest + 1) * slot > MEMORY) return 0;
    const uint8_t *from = (uint8_t *)pic + PIC_FRAMES_AT + latest * slot;
    for (uint32_t y = 0; y < h; y += ROWS) {
        uint32_t rows = h - y < ROWS ? h - y : ROWS, left = w, right = 0;
        for (uint32_t x = 0; x < w; x += TILE) {
            uint32_t wide = w - x < TILE ? w - x : TILE;
            int same = !all;
            for (uint32_t r = y; same && r < y + rows; r++) same = !memcmp(sent + r * row + x * 4, from + r * row + x * 4, (size_t)wide * 4);
            if (same) continue;
            if (x < left) left = x;
            right = x + wide;
        }
        if (right <= left) continue;
        /* The copy is what is sent, so that it is also right when the picture changes during that. */
        for (uint32_t r = y; r < y + rows; r++) memcpy(sent + r * row + left * 4, from + r * row + left * 4, (size_t)(right - left) * 4);
        part[n].x = left; part[n].y = y; part[n].w = right - left; part[n].h = rows;
        n++;
    }
    STORE(pic->reading, 0);
    if (!is_there() || w != pic->width || h != pic->height) {       /* the size changed meanwhile, so what was read may be a mix */
        STORE(afresh, 1);
        return 0;
    }
    if (!n || !put_update(n)) return 0;
    for (uint32_t i = 0; i < n; i++) {
        if (!put_rect(part[i].x, part[i].y, part[i].w, part[i].h, RAW)) return 1;
        if (part[i].w == w) { if (!put_pixels(sent + part[i].y * row, w * part[i].h)) return 1; }
        else for (uint32_t r = 0; r < part[i].h; r++)
            if (!put_pixels(sent + (part[i].y + r) * row + part[i].x * 4, part[i].w)) return 1;
    }
    return 1;
}

/* The shape of the VM's pointer, when it changed. The viewer draws it itself, so the mouse feels as quick as this computer's own.
 * Returns whether something was sent. */
static int send_pointer(void)
{
    static uint32_t had, hidden;
    static uint8_t shape[PIC_CURSOR_MAX * PIC_CURSOR_MAX * 4], out[sizeof shape + PIC_CURSOR_MAX * PIC_CURSOR_MAX / 8];
    uint32_t seq = LOAD(pic->cur_seq), hide = !pic->cur_visible, w = pic->cur_w, h = pic->cur_h, x = pic->cur_hot_x, y = pic->cur_hot_y;
    int alpha = LOAD(can_alpha) != 0;
    if ((!alpha && !LOAD(can_pointer)) || seq & 1 || !seq || (seq == had && hide == hidden)) return 0;
    if (!w || !h || w > PIC_CURSOR_MAX || h > PIC_CURSOR_MAX) return 0;
    memcpy(shape, (uint8_t *)pic + PIC_CURSOR_AT, (size_t)w * h * 4);
    if (LOAD(pic->cur_seq) != seq) return 0;        /* it was being written. Next time */
    had = seq;
    hidden = hide;
    if (hide) { memset(shape, 0, sizeof shape); w = h = 1; x = y = 0; }    /* a program in the VM hides it, for example a game */
    if (!put_update(1) || !put_rect(x < w ? x : 0, y < h ? y : 0, w, h, alpha ? POINTER_ALPHA : POINTER)) return 1;
    if (alpha) {                                    /* red, green, blue and how solid it is */
        uint8_t kind[4] = {0};
        for (uint32_t i = 0; i < w * h; i++) {
            const uint8_t *p = shape + i * 4;
            out[i * 4] = p[2]; out[i * 4 + 1] = p[1]; out[i * 4 + 2] = p[0]; out[i * 4 + 3] = p[3];
        }
        put(kind, 4);
        put(out, (size_t)w * h * 4);
    } else {                                        /* pixels, then one bit for each that says whether it is there */
        uint32_t line_size = (w + 7) / 8;
        memset(out, 0, (size_t)line_size * h);
        for (uint32_t r = 0; r < h; r++)
            for (uint32_t c = 0; c < w; c++)
                if (shape[(r * w + c) * 4 + 3] > 127) out[r * line_size + c / 8] |= (uint8_t)(0x80 >> c % 8);
        put_pixels(shape, w * h);
        put(out, (size_t)line_size * h);
    }
    return 1;
}

/* Get ready for pictures of this size. */
static int fit(uint32_t w, uint32_t h)
{
    if (w > 65535 || h > 65535) return 0;
    free(sent);
    sent = calloc((size_t)w * h, 4);
    sent_w = w;
    sent_h = h;
    return sent != NULL;
}

/* The monitor to send, from 1, or 0 while the desktop has not said it. That is the desktop's main one, but one on a real card wins over a
 * simulated one: Windows often goes on calling the screen that it booted on its main one, when everything is on the card already. */
static uint32_t best_monitor(void)
{
    uint32_t main = LOAD(pic->main), cards = LOAD(pic->cards);
    return cards && main > cards ? 1 : main;
}

/* Ask for the main monitor. The desktop may say only later which one that is, and may change its mind. */
static void follow_main(void)
{
    static uint32_t asked;
    uint32_t main = best_monitor();
    if (main && main != asked) {
        push(IN_MONITOR, (int32_t)main - 1, 0, 0);
        asked = main;
        note("The main screen of this VM is monitor %u.", main);
    }
}

/* Wait until there is a picture of the main monitor. Monitors that sleep are woken by moving the mouse a little. */
static int first_picture(void)
{
    long long began = now_ms(), nudge = began + 1500;
    while (!LOAD(broken) && now_ms() - began < 12000) {
        STORE(pic->host_beat, pic->host_beat + 1);  /* the copying code runs only while somebody looks */
        follow_main();
        uint32_t main = best_monitor(), several = LOAD(pic->monitors) > 1;
        int right = !several || (main ? pic->monitor == main - 1 : now_ms() - began > 5000);    /* a desktop that doesn't say: the first one */
        if (is_there() && right) return 1;
        if (now_ms() > nudge && !LOAD(pic->slots)) {
            push(IN_MOVE_BY, 1, 0, 0);
            push(IN_MOVE_BY, -1, 0, 0);
            nudge = now_ms() + 3000;
        }
        nap(20);
    }
    return 0;
}

/* The start of a VNC connection. There is no VNC password: the token has shown that Virt Menu asked for this. */
static int greet(void)
{
    static const char name[] = "Main screen";
    uint8_t m[24 + sizeof name - 1] = {0}, two[2] = {1, 1}, none[4] = {0}, version[12], pick;
    if (!put("RFB 003.008\n", 12) || !get(version, 12) || memcmp(version, "RFB 003.008", 11)) return 0;
    if (!put(two, 2) || !get(&pick, 1) || pick != 1 || !put(none, 4) || !get(&pick, 1)) return 0;
    to16(m, sent_w);
    to16(m + 2, sent_h);
    m[4] = 32; m[5] = 24; m[7] = 1;                 /* bits of a pixel, how many count, and that they are colours */
    m[9] = m[11] = m[13] = 255;
    m[14] = 16; m[15] = 8;                          /* red and green. Blue is at 0 */
    to32(m + 20, sizeof name - 1);
    memcpy(m + 24, name, sizeof name - 1);
    return put(m, sizeof m);
}

#ifdef _WIN32
static DWORD WINAPI hear(void *unused) { (void)unused; listen_to_viewer(); STORE(broken, 1); return 0; }
#else
static void *hear(void *unused) { (void)unused; listen_to_viewer(); STORE(broken, 1); return NULL; }
#endif

static void talk(void)
{
    uint32_t seq = 0, told_keys = 0;
    if (!first_picture()) { note("The main screen shows nothing, so VNC stays on the simulated one."); return; }
    if (!fit(pic->width, pic->height) || !greet()) return;
#ifdef _WIN32
    CloseHandle(CreateThread(NULL, 0, hear, NULL, 0, NULL));
#else
    pthread_t t;
    if (pthread_create(&t, NULL, hear, NULL)) return;
#endif
    note("VNC shows the main screen, %ux%u.", sent_w, sent_h);
    while (!LOAD(broken)) {
        STORE(pic->host_beat, pic->host_beat + 1);
        follow_main();
        if (!LOAD(wanted)) { nap(1); continue; }    /* a viewer gets nothing that it did not ask for */
        if (!told_keys && LOAD(can_keys)) {         /* an empty part says that keys may come as numbers */
            told_keys = 1;
            STORE(wanted, 0);
            if (!put_update(1) || !put_rect(0, 0, sent_w, sent_h, KEY_NUMBERS)) return;
            continue;
        }
        uint32_t w = pic->width, h = pic->height;
        if (is_there() && w && h && (w != sent_w || h != sent_h)) {    /* another resolution, or another monitor became the main one */
            if (!LOAD(can_size) || !fit(w, h)) return;
            STORE(wanted, 0);
            STORE(afresh, 1);
            if (!put_update(1) || !put_rect(0, 0, w, h, NEW_SIZE)) return;
            continue;
        }
        if (send_pointer()) { STORE(wanted, 0); continue; }
        uint32_t new = LOAD(pic->seq), all = LOAD(afresh) | __atomic_exchange_n(&look_changed, 0, __ATOMIC_ACQ_REL);
        if (is_there() && (all || new != seq)) {
            STORE(wanted, 0);                       /* before it is sent, because the next wish may come before that is done */
            STORE(afresh, 0);
            if (send_picture(all != 0)) { seq = new; continue; }
            seq = new;
            if (all) STORE(afresh, 1);              /* it could not be read just now */
            STORE(wanted, 1);
        }
        nap(1);
    }
}

#ifdef _WIN32
static DWORD WINAPI speaker(void *unused)
#else
static void *speaker(void *unused)
#endif
{
    (void)unused;
    talk();
    STORE(broken, 1);
    shutdown(line, 2);
    note("The VNC connection ended.");
    nap(2500);                                      /* without a beat, the other thread lets go of all keys after two seconds */
    leave();
    return 0;
}

void *vnc_memory(size_t *size)
{
    *size = MEMORY;
#ifdef _WIN32
    pic = VirtualAlloc(NULL, MEMORY, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (pic) CloseHandle(CreateThread(NULL, 0, speaker, NULL, 0, NULL));
#else
    /* Shared with child processes, because linux.c starts one that asks the desktop about its monitors. */
    pthread_t t;
    pic = mmap(NULL, MEMORY, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (pic == MAP_FAILED || pthread_create(&t, NULL, speaker, NULL)) pic = NULL;
#endif
    return pic;
}

/* ---- being asked ---- */

/* The line that Virt Menu left for us, which is removed at once. Returns 0 while there is none, or while it is still being written. */
static int read_ask(char *text, size_t size)
{
    size_t n;
#ifdef _WIN32
    wchar_t path[MAX_PATH];                         /* the home of the system account. Other people in this Windows can't read there */
    GetSystemDirectoryW(path, MAX_PATH - 60);
    wcscat(path, L"\\config\\systemprofile\\virtmenu-vnc.txt");
    FILE *f = _wfopen(path, L"rb");
#else
    FILE *f = fopen(ASK, "rb");
#endif
    if (!f) return 0;
    n = fread(text, 1, size - 1, f);
    fclose(f);
    text[n] = 0;
    if (!n || text[n - 1] != '\n') return 0;
#ifdef _WIN32
    DeleteFileW(path);
#else
    unlink(ASK);
#endif
    return 1;
}

int vnc_wait(void)
{
    char text[200], token[65], hello[250];
    unsigned a, b, c, d, port;
#ifdef _WIN32
    static WSADATA w;
    if (WSAStartup(MAKEWORD(2, 2), &w)) return 0;
#else
    signal(SIGPIPE, SIG_IGN);
#endif
    for (;; nap(400)) {
#ifndef _WIN32
        mkdir(ASK_DIR, 0700);                       /* without it Virt Menu knows that this helper is too old, or not there */
#endif
        if (!read_ask(text, sizeof text)) continue;
        if (sscanf(text, "VMVNC1 %3u.%3u.%3u.%3u %5u %64[0-9a-f]", &a, &b, &c, &d, &port, token) != 6 || (a | b | c | d) > 255 || !port || port > 65535) {
            note("The request for VNC could not be understood.");
            continue;
        }
        line = dial(0, a << 24 | b << 16 | c << 8 | d, (uint16_t)port);
        if (line == BAD) {
            note("Virt Menu asked for the main screen over VNC, but could not be reached at %u.%u.%u.%u.", a, b, c, d);
            continue;
        }
        memset(hello, 0, sizeof hello);
        snprintf(hello, sizeof hello, "ID:%s", token);
        if (put(hello, sizeof hello)) return 1;
        return 0;
    }
}
