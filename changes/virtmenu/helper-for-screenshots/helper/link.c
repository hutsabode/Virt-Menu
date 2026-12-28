/* The way to the window without shared memory: a TCP connection over a network card that exists only for this.
 *
 * Windows 11 no longer trusts the only driver there is for shared memory cards, and Secure Boot keeps Linux
 * programs away from them. So Virt Menu also gives the VM a network card on a network that ends inside the
 * computer. Its hardware address, which only the computer can choose, is how we recognize it: the picture is
 * never sent over any other card.
 *
 * The capture code and the window both keep working on memory laid out as in picture.h. Here one side's changes
 * are sent to the other. virtmenu/link.py is the other end. */
#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#include <iphlpapi.h>
#include <windows.h>
typedef SOCKET sock;
#define BAD INVALID_SOCKET
#define nap(ms) Sleep(ms)
#define now_ms() ((long long)GetTickCount64())
#else
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <netpacket/packet.h>
#include <pthread.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
typedef int sock;
#define BAD (-1)
#define closesocket close
#define nap(ms) usleep((ms) * 1000)
static long long now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}
#endif
#include <stdlib.h>
#include "helper.h"

#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)
#define MEMORY ((size_t)128 << 20)
#define ROWS 32                                     /* compared and sent together */

static const uint8_t card[5] = {0x52, 0x54, 0x00, 0x76, 0x6d};
enum { TO_STATE = 1, TO_ROWS, TO_SHOW, TO_POINTER, TO_LOG };
enum { FROM_BEAT = 1, FROM_INPUT, FROM_SHOWN };
struct head { uint32_t kind, a, b, size; };

static struct pic *pic;
static uint8_t *sent;                               /* what the window has */
static size_t sent_size;
static sock line;
static uint32_t in_flight;
static uint32_t broken;

/* The address of the private card, or 0. */
static uint32_t my_address(void)
{
    uint32_t found = 0;
#ifdef _WIN32
    static BYTE buf[65536];
    ULONG n = sizeof buf;
    IP_ADAPTER_ADDRESSES *a = (void *)buf;
    if (GetAdaptersAddresses(AF_INET, GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER, NULL, a, &n))
        return 0;
    for (; a && !found; a = a->Next)
        if (a->PhysicalAddressLength == 6 && !memcmp(a->PhysicalAddress, card, 5))
            for (IP_ADAPTER_UNICAST_ADDRESS *u = a->FirstUnicastAddress; u; u = u->Next)
                found = ntohl(((struct sockaddr_in *)u->Address.lpSockaddr)->sin_addr.s_addr);
#else
    struct ifaddrs *all, *a, *b;
    if (getifaddrs(&all))
        return 0;
    for (a = all; a && !found; a = a->ifa_next) {
        struct sockaddr_ll *l = (void *)a->ifa_addr;
        if (!l || l->sll_family != AF_PACKET || l->sll_halen != 6 || memcmp(l->sll_addr, card, 5))
            continue;
        for (b = all; b; b = b->ifa_next)
            if (b->ifa_addr && b->ifa_addr->sa_family == AF_INET && !strcmp(a->ifa_name, b->ifa_name))
                found = ntohl(((struct sockaddr_in *)b->ifa_addr)->sin_addr.s_addr);
    }
    freeifaddrs(all);
#endif
    return found >> 8 == (PIC_LINK_NET >> 8) ? found : 0;
}

static sock call(uint32_t from, uint32_t to, uint16_t port)
{
    struct sockaddr_in me = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(from)};
    struct sockaddr_in it = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(to), .sin_port = htons(port)};
    int one = 1, big = 4 << 20, hops = 1;
    sock s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == BAD)
        return BAD;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (void *)&one, sizeof one);
    setsockopt(s, SOL_SOCKET, SO_SNDBUF, (void *)&big, sizeof big);
    setsockopt(s, IPPROTO_IP, IP_TTL, (void *)&hops, sizeof hops);     /* never through a router */
    if (bind(s, (void *)&me, sizeof me) || connect(s, (void *)&it, sizeof it)) {
        closesocket(s);
        return BAD;
    }
    return s;
}

static int put(const void *data, size_t n)
{
    const char *p = data;
    while (n && !LOAD(broken)) {
        int r = (int)send(line, p, n > 1 << 20 ? 1 << 20 : (int)n, 0);
        if (r <= 0) STORE(broken, 1);
        else { p += r; n -= (size_t)r; }
    }
    return !LOAD(broken);
}

static int get(void *data, size_t n)
{
    char *p = data;
    while (n) {
        int r = (int)recv(line, p, (int)n, 0);
        if (r <= 0) return 0;
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

static int tell(uint32_t kind, uint32_t a, uint32_t b, const void *data, size_t size)
{
    struct head h = {kind, a, b, (uint32_t)size};
    return put(&h, sizeof h) && (!size || put(data, size));
}

static void listen_to_window(void)
{
    struct head h;
    struct pic_input in[64];
    while (get(&h, sizeof h)) {
        if (h.kind == FROM_BEAT)
            STORE(pic->host_beat, pic->host_beat + 1);
        else if (h.kind == FROM_SHOWN)
            __atomic_store_n(&in_flight, 0, __ATOMIC_RELEASE);
        else if (h.kind == FROM_INPUT && h.size <= sizeof in && h.size % sizeof *in == 0 && get(in, h.size)) {
            for (uint32_t i = 0; i < h.size / sizeof *in; i++) {
                uint32_t head = pic->in_head;
                for (int wait = 0; head - LOAD(pic->in_tail) >= PIC_INPUTS && wait < 100; wait++) nap(1);
                ((struct pic_input *)((uint8_t *)pic + PIC_INPUT_AT))[head % PIC_INPUTS] = in[i];
                STORE(pic->in_head, head + 1);
            }
        } else
            break;
    }
    STORE(broken, 1);
}

#ifdef _WIN32
static DWORD WINAPI listener(void *unused) { (void)unused; listen_to_window(); return 0; }
static HANDLE hearing;
#else
static void *listener(void *unused) { (void)unused; listen_to_window(); return NULL; }
static pthread_t hearing;
#endif

static int send_picture(void)
{
    uint32_t w, h, latest;
    for (int i = 0; i < 4; i++) {
        latest = LOAD(pic->latest);
        STORE(pic->reading, latest + 1);
        if (latest == LOAD(pic->latest)) break;
    }
    w = pic->width;
    h = pic->height;
    size_t row = (size_t)w * 4, size = row * h, slot = (size + 4095) & ~(size_t)4095;
    const uint8_t *from = (uint8_t *)pic + PIC_FRAMES_AT + latest * slot;
    if (!w || !h || PIC_FRAMES_AT + (latest + 1) * slot > MEMORY) return 1;
    int all = sent_size != size;
    if (all) {
        free(sent);
        sent = malloc(size);
        sent_size = sent ? size : 0;
        if (!sent) return 0;
    }
    int ok = 1;
    for (uint32_t y = 0; y < h && ok;) {            /* neighbouring changes go in one message */
        uint32_t first = y;
        while (y < h) {
            uint32_t n = h - y < ROWS ? h - y : ROWS;
            if (!all && !memcmp(sent + y * row, from + y * row, n * row)) break;
            y += n;
        }
        if (y > first) {
            memcpy(sent + first * row, from + first * row, (y - first) * row);
            ok = tell(TO_ROWS, first, y - first, sent + first * row, (y - first) * row);
        }
        if (y < h) y += h - y < ROWS ? h - y : ROWS;
    }
    STORE(pic->reading, 0);
    return ok;
}

static void talk(void)
{
    uint32_t seq = 0, cursor = 0, logged = 0, w = 0, h = 0;
    int32_t place[3] = {-1, -1, -1};
    long long state_at = 0;
    sent_size = 0;
    in_flight = 0;
    while (!LOAD(broken)) {
        uint32_t *total = (uint32_t *)((uint8_t *)pic + PIC_LOG_AT), written = LOAD(*total), slots = LOAD(pic->slots);
        int moved = 0;
        if (now_ms() - state_at > 300 || w != pic->width || h != pic->height) {
            uint8_t copy[192];
            memcpy(copy, (uint8_t *)pic + 64, sizeof copy);
            w = ((uint32_t *)copy)[2];
            h = ((uint32_t *)copy)[3];
            tell(TO_STATE, 0, 0, copy, sizeof copy);
            state_at = now_ms();
        }
        if (written - logged > PIC_LOG_SIZE) logged = written - PIC_LOG_SIZE;
        while (logged != written) {
            uint32_t at = logged % PIC_LOG_SIZE, n = written - logged;
            if (n > PIC_LOG_SIZE - at) n = PIC_LOG_SIZE - at;
            if (!tell(TO_LOG, 0, 0, (char *)(total + 1) + at, n)) break;
            logged += n;
        }
        uint32_t cs = LOAD(pic->cur_seq);
        int32_t here[3] = {(int32_t)pic->cur_visible, pic->cur_x, pic->cur_y};
        if (!(cs & 1) && (cs != cursor || memcmp(here, place, sizeof here))) {
            static uint8_t shape[32 + PIC_CURSOR_MAX * PIC_CURSOR_MAX * 4];
            size_t n = 32;
            memcpy(shape, (uint8_t *)pic + 384, 32);
            uint32_t cw = ((uint32_t *)shape)[6], ch = ((uint32_t *)shape)[7];
            if (cs != cursor && cw <= PIC_CURSOR_MAX && ch <= PIC_CURSOR_MAX) {
                n += (size_t)cw * ch * 4;
                memcpy(shape + 32, (uint8_t *)pic + PIC_CURSOR_AT, n - 32);
            }
            if (LOAD(pic->cur_seq) == cs) {
                tell(TO_POINTER, 0, 0, shape, n);
                cursor = cs;
                memcpy(place, here, sizeof here);
            }
            moved = 1;
        }
        if (slots && w == pic->width && h == pic->height && LOAD(pic->seq) != seq && LOAD(in_flight) < 2) {
            seq = LOAD(pic->seq);
            if (!send_picture()) break;
            __atomic_add_fetch(&in_flight, 1, __ATOMIC_ACQ_REL);
            tell(TO_SHOW, seq, 0, NULL, 0);
            moved = 1;
        }
        if (!moved) nap(1);
    }
}

static void keep_connected(void)
{
    for (;;) {
        uint32_t me = my_address();
        if (!me) {
            note("The private network card for the picture is missing or has no address yet.");
            nap(2000);
            continue;
        }
        line = call(me, PIC_LINK_NET | 1, (uint16_t)(PIC_LINK_PORT + (me & 255)));
        if (line == BAD) {                          /* no window is open */
            nap(500);
            continue;
        }
        STORE(broken, 0);
        note("Connected to the window over the private network.");
        put(PIC_LINK_HELLO, 8);
#ifdef _WIN32
        hearing = CreateThread(NULL, 0, listener, NULL, 0, NULL);
#else
        pthread_create(&hearing, NULL, listener, NULL);
#endif
        talk();
        STORE(broken, 1);
        shutdown(line, 2);
#ifdef _WIN32
        WaitForSingleObject(hearing, INFINITE);
        CloseHandle(hearing);
#else
        pthread_join(hearing, NULL);
#endif
        closesocket(line);
        note("Disconnected from the window.");
        nap(500);
    }
}

#ifdef _WIN32
static DWORD WINAPI connector(void *unused) { (void)unused; keep_connected(); return 0; }
#else
static void *connector(void *unused) { (void)unused; keep_connected(); return NULL; }
#endif

int link_possible(void)
{
#ifdef _WIN32
    static WSADATA w;
    if (!w.wVersion && WSAStartup(MAKEWORD(2, 2), &w)) return 0;
#endif
    return my_address() != 0;
}

void *open_link(size_t *size)
{
    *size = MEMORY;
#ifdef _WIN32
    pic = VirtualAlloc(NULL, MEMORY, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (pic) CloseHandle(CreateThread(NULL, 0, connector, NULL, 0, NULL));
#else
    pthread_t t;
    signal(SIGPIPE, SIG_IGN);
    pic = mmap(NULL, MEMORY, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (pic == MAP_FAILED || pthread_create(&t, NULL, connector, NULL)) pic = NULL;
#endif
    return pic;
}
