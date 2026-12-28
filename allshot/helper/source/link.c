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
#include <sys/ioctl.h>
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

long long show_clock(void);                         /* show.c */

#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)
#define MEMORY ((size_t)128 << 20)
#define ROWS 32                                     /* compared and sent together */

static const uint8_t card[5] = {0x52, 0x54, 0x00, 0x76, 0x6d};
#ifndef _WIN32
static const uint8_t inner_card[5] = {0x52, 0x54, 0x00, 0x76, 0x6e};    /* from a computer that is a VM itself */
#endif
enum { TO_STATE = 1, TO_ROWS, TO_SHOW, TO_POINTER, TO_LOG };
enum { FROM_BEAT = 1, FROM_INPUT, FROM_SHOWN };
struct head { uint32_t kind, a, b, size; };

/* One connection for each monitor that is sent. */
struct link {
    struct pic *pic;
    int head;
    uint32_t wanted;
    uint8_t *sent;                                  /* what the window has */
    size_t sent_size;
    sock line;
    uint32_t in_flight;
    long long sent_at;                              /* when the last picture began its way, in microseconds */
    uint32_t trip_us;                               /* from then until the window had it and the answer was here. One clock, so it is right */
    uint32_t broken;
    uint8_t shape[32 + PIC_CURSOR_MAX * PIC_CURSOR_MAX * 4];
};
static struct link links[PIC_HEADS];

#ifndef _WIN32
/* Nothing in this VM gave the card an address: its network manager may leave new cards alone. We know the address,
 * because it ends with the same number as the hardware address. */
static void give_address(const char *name, uint32_t ip)
{
    struct ifreq r = {0};
    struct sockaddr_in *a = (void *)&r.ifr_addr;
    int s = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0), ok = 0;
    if (s < 0) return;
    memcpy(r.ifr_name, name, strnlen(name, IFNAMSIZ - 1));
    if (!ioctl(s, SIOCGIFFLAGS, &r)) {
        r.ifr_flags |= IFF_UP;
        ok = !ioctl(s, SIOCSIFFLAGS, &r);
    }
    *a = (struct sockaddr_in){.sin_family = AF_INET, .sin_addr.s_addr = htonl(ip)};
    ok = ok && !ioctl(s, SIOCSIFADDR, &r);
    a->sin_addr.s_addr = htonl(0xffffff00u);
    ok = ok && !ioctl(s, SIOCSIFNETMASK, &r);
    close(s);
    note(ok ? "Gave the private network card %s its address." : "The private network card %s could not be given an address.", name);
}
#endif

uint32_t private_address(const uint8_t start[5], uint32_t net)
{
    uint32_t found = 0;
#ifdef _WIN32
    static ULONGLONG buf[8192];
    ULONG n = sizeof buf;
    IP_ADAPTER_ADDRESSES *a = (void *)buf;
    if (GetAdaptersAddresses(AF_INET, GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER, NULL, a, &n))
        return 0;
    for (; a && !found; a = a->Next)
        if (a->PhysicalAddressLength == 6 && !memcmp(a->PhysicalAddress, start, 5))
            for (IP_ADAPTER_UNICAST_ADDRESS *u = a->FirstUnicastAddress; u; u = u->Next) {
                uint32_t ip = ntohl(((struct sockaddr_in *)u->Address.lpSockaddr)->sin_addr.s_addr);
                if ((ip & 0xffffff00u) == net) found = ip;
            }
#else
    static long long missing[4];                    /* since when, for each network */
    long long *since = &missing[(net >> 8) & 3];
    struct ifaddrs *all, *a, *b;
    if (getifaddrs(&all))
        return 0;
    for (a = all; a && !found; a = a->ifa_next) {
        struct sockaddr_ll *l = (void *)a->ifa_addr;
        if (!l || l->sll_family != AF_PACKET || l->sll_halen != 6 || memcmp(l->sll_addr, start, 5))
            continue;
        for (b = all; b; b = b->ifa_next)
            if (b->ifa_addr && b->ifa_addr->sa_family == AF_INET && !strcmp(a->ifa_name, b->ifa_name)) {
                uint32_t ip = ntohl(((struct sockaddr_in *)b->ifa_addr)->sin_addr.s_addr);
                if ((ip & 0xffffff00u) == net) found = ip;
            }
        if (!found && !*since) *since = now_ms();
        /* While the VM starts there is no network manager yet. Wait only until udev has given the card its name. */
        char named[64];
        snprintf(named, sizeof named, "/run/udev/data/n%d", l->sll_ifindex);
        int early = now_ms() < 60000 && !access(named, F_OK);
        if (!found && now_ms() - *since > (early ? 500 : 8000)) {
            give_address(a->ifa_name, net | l->sll_addr[5]);
            *since = 0;
        }
        if (found) *since = 0;
    }
    freeifaddrs(all);
#endif
    return found;
}

uint32_t my_address(void)
{
    uint32_t me = private_address(card, PIC_LINK_NET);
#ifndef _WIN32
    if (!me) me = private_address(inner_card, PIC_INNER_NET);
#endif
    return me;
}

sock dial(uint32_t from, uint32_t to, uint16_t port)
{
    struct sockaddr_in me = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(from)};
    struct sockaddr_in it = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(to), .sin_port = htons(port)};
    int one = 1, big = 4 << 20, hops = 1;
    sock s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == BAD)
        return BAD;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (void *)&one, sizeof one);
    setsockopt(s, SOL_SOCKET, SO_SNDBUF, (void *)&big, sizeof big);
#ifdef _WIN32
    /* Room for a whole picture on its way in, or the sender has to wait again and again. It counts only when it is set before connecting. Windows starts small and
     * grows it slowly, too slowly for pictures with pauses between them. Linux does it well by itself, and a fixed size would make it worse there. */
    setsockopt(s, SOL_SOCKET, SO_RCVBUF, (void *)&big, sizeof big);
#endif
#ifdef TCP_SYNCNT
    int tries = 2;                                  /* give up after seconds, not after two minutes */
    setsockopt(s, IPPROTO_TCP, TCP_SYNCNT, (void *)&tries, sizeof tries);
#endif
    setsockopt(s, IPPROTO_IP, IP_TTL, (void *)&hops, sizeof hops);     /* never through a router */
    if (bind(s, (void *)&me, sizeof me) || connect(s, (void *)&it, sizeof it)) {
        closesocket(s);
        return BAD;
    }
    return s;
}

static int put(struct link *l, const void *data, size_t n)
{
    const char *p = data;
    while (n && !LOAD(l->broken)) {
        int r = (int)send(l->line, p, n > 1 << 20 ? 1 << 20 : (int)n, 0);
        if (r <= 0) STORE(l->broken, 1);
        else { p += r; n -= (size_t)r; }
    }
    return !LOAD(l->broken);
}

static int get(struct link *l, void *data, size_t n)
{
    char *p = data;
    while (n) {
        int r = (int)recv(l->line, p, (int)n, 0);
        if (r <= 0) return 0;
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

static int tell(struct link *l, uint32_t kind, uint32_t a, uint32_t b, const void *data, size_t size)
{
    struct head h = {kind, a, b, (uint32_t)size};
    return put(l, &h, sizeof h) && (!size || put(l, data, size));
}

static void listen_to_window(struct link *l)
{
    struct head h;
    struct pic_input in[64];
    while (get(l, &h, sizeof h)) {
        if (h.kind == FROM_BEAT)
            STORE(l->pic->host_beat, l->pic->host_beat + 1);
        else if (h.kind == FROM_SHOWN) {
            if (LOAD(l->in_flight) == 1) STORE(l->trip_us, (uint32_t)(show_clock() - l->sent_at));      /* with two under way it could be the answer to either */
            __atomic_store_n(&l->in_flight, 0, __ATOMIC_RELEASE);
        } else if (h.kind == FROM_INPUT && h.size <= sizeof in && h.size % sizeof *in == 0 && get(l, in, h.size)) {
            for (uint32_t i = 0; i < h.size / sizeof *in; i++) {
                uint32_t head = l->pic->in_head;
                for (int wait = 0; head - LOAD(l->pic->in_tail) >= PIC_INPUTS && wait < 100; wait++) nap(1);
                ((struct pic_input *)((uint8_t *)l->pic + PIC_INPUT_AT))[head % PIC_INPUTS] = in[i];
                STORE(l->pic->in_head, head + 1);
            }
        } else
            break;
    }
    STORE(l->broken, 1);
}

#ifdef _WIN32
static DWORD WINAPI listener(void *l) { listen_to_window(l); return 0; }
#else
static void *listener(void *l) { listen_to_window(l); return NULL; }
#endif

static int send_picture(struct link *l)
{
    uint32_t w, h, latest;
    for (int i = 0; i < 4; i++) {
        latest = LOAD(l->pic->latest);
        STORE(l->pic->reading, latest + 1);
        if (latest == LOAD(l->pic->latest)) break;
    }
    w = l->pic->width;
    h = l->pic->height;
    size_t row = (size_t)w * 4, size = row * h, slot = (size + 4095) & ~(size_t)4095;
    const uint8_t *from = (uint8_t *)l->pic + PIC_FRAMES_AT + latest * slot;
    if (!w || !h || PIC_FRAMES_AT + (latest + 1) * slot > MEMORY) return 1;
    int all = l->sent_size != size;
    if (all) {
        free(l->sent);
        l->sent = malloc(size);
        l->sent_size = l->sent ? size : 0;
        if (!l->sent) return 0;
    }
    int ok = 1;
    for (uint32_t y = 0; y < h && ok;) {            /* neighbouring changes go in one message */
        uint32_t first = y;
        while (y < h) {
            uint32_t n = h - y < ROWS ? h - y : ROWS;
            if (!all && !memcmp(l->sent + y * row, from + y * row, n * row)) break;
            y += n;
        }
        if (y > first) {
            memcpy(l->sent + first * row, from + first * row, (y - first) * row);
            ok = tell(l, TO_ROWS, first, y - first, l->sent + first * row, (y - first) * row);
        }
        if (y < h) y += h - y < ROWS ? h - y : ROWS;
    }
    STORE(l->pic->reading, 0);
    return ok;
}

static void talk(struct link *l)
{
    uint32_t seq = 0, cursor = 0, logged = 0, w = 0, h = 0;
    int32_t place[3] = {-1, -1, -1};
    long long state_at = 0;
    l->sent_size = 0;
    l->in_flight = 0;
    while (!LOAD(l->broken) && LOAD(l->wanted)) {
        uint32_t *total = (uint32_t *)((uint8_t *)l->pic + PIC_LOG_AT), written = LOAD(*total), slots = LOAD(l->pic->slots);
        int moved = 0;
        if (now_ms() - state_at > 300 || w != l->pic->width || h != l->pic->height) {
            uint8_t copy[192];
            memcpy(copy, (uint8_t *)l->pic + 64, sizeof copy);
            w = ((uint32_t *)copy)[2];
            h = ((uint32_t *)copy)[3];
            /* After the names of card and monitor, see pic_names(), the time of a picture's way. Older windows stop reading before it. */
            char *names = (char *)copy + 64;
            size_t end = strnlen(names, 128) + 1;
            if (end < 128) end += strnlen(names + end, 128 - end) + 1;
            if (end < 128 - 14) snprintf(names + end, 128 - end, "T=%u", LOAD(l->trip_us));
            tell(l, TO_STATE, 0, 0, copy, sizeof copy);
            state_at = now_ms();
        }
        if (written - logged > PIC_LOG_SIZE) logged = written - PIC_LOG_SIZE;
        while (logged != written) {
            uint32_t at = logged % PIC_LOG_SIZE, n = written - logged;
            if (n > PIC_LOG_SIZE - at) n = PIC_LOG_SIZE - at;
            if (!tell(l, TO_LOG, 0, 0, (char *)(total + 1) + at, n)) break;
            logged += n;
        }
        uint32_t cs = LOAD(l->pic->cur_seq);
        int32_t here[3] = {(int32_t)l->pic->cur_visible, l->pic->cur_x, l->pic->cur_y};
        if (!(cs & 1) && (cs != cursor || memcmp(here, place, sizeof here))) {
            uint8_t *shape = l->shape;
            size_t n = 32;
            memcpy(shape, (uint8_t *)l->pic + 384, 32);
            uint32_t cw = ((uint32_t *)shape)[6], ch = ((uint32_t *)shape)[7];
            if (cs != cursor && cw <= PIC_CURSOR_MAX && ch <= PIC_CURSOR_MAX) {
                n += (size_t)cw * ch * 4;
                memcpy(shape + 32, (uint8_t *)l->pic + PIC_CURSOR_AT, n - 32);
            }
            if (LOAD(l->pic->cur_seq) == cs) {
                tell(l, TO_POINTER, 0, 0, shape, n);
                cursor = cs;
                memcpy(place, here, sizeof here);
            }
            moved = 1;
        }
        if (slots && w == l->pic->width && h == l->pic->height && LOAD(l->pic->seq) != seq && LOAD(l->in_flight) < 2) {
            seq = LOAD(l->pic->seq);
            if (!LOAD(l->in_flight)) l->sent_at = show_clock();
            if (!send_picture(l)) break;
            __atomic_add_fetch(&l->in_flight, 1, __ATOMIC_ACQ_REL);
            tell(l, TO_SHOW, seq, 0, NULL, 0);
            moved = 1;
        }
        if (!moved) nap(1);
    }
}

static void keep_connected(struct link *l)
{
#ifdef _WIN32
    HANDLE hearing;
#else
    pthread_t hearing;
#endif
    char hello[8] = PIC_LINK_HELLO;
    if (l->head) {
        memcpy(hello, PIC_LINK_HEAD, 8);
        hello[6] = (char)('0' + l->head);
    }
    for (;;) {
        if (!LOAD(l->wanted)) {
            nap(50);
            continue;
        }
        uint32_t me = my_address();
        if (!me) {
            note("The private network card for the picture is missing or has no address yet.");
            nap(2000);
            continue;
        }
        l->line = dial(me, WINDOW_OF(me), (uint16_t)(PIC_LINK_PORT + (me & 255)));
        if (l->line == BAD) {                          /* no window is open */
            nap(500);
            continue;
        }
        STORE(l->broken, 0);
        if (l->head) note("Monitor %d: connected to the window.", l->head + 1);
        else note("Connected to the window over the private network.");
        put(l, hello, 8);
#ifdef _WIN32
        hearing = CreateThread(NULL, 0, listener, l, 0, NULL);
#else
        pthread_create(&hearing, NULL, listener, l);
#endif
        talk(l);
        STORE(l->broken, 1);
        shutdown(l->line, 2);
#ifdef _WIN32
        WaitForSingleObject(hearing, INFINITE);
        CloseHandle(hearing);
#else
        pthread_join(hearing, NULL);
#endif
        closesocket(l->line);
        if (!l->head) note("Disconnected from the window.");
        nap(500);
    }
}

#ifdef _WIN32
static DWORD WINAPI connector(void *l) { keep_connected(l); return 0; }
#else
static void *connector(void *l) { keep_connected(l); return NULL; }
#endif

int link_possible(void)
{
#ifdef _WIN32
    static WSADATA w;
    if (!w.wVersion && WSAStartup(MAKEWORD(2, 2), &w)) return 0;
#endif
    return my_address() != 0;
}

void want_link(int head, int on)
{
    if (head) STORE(links[head].wanted, (uint32_t)on);
}

void *open_link_memory(void) { return links[0].pic; }

void *open_link(int head, size_t *size)
{
    struct link *l = &links[head];
    *size = MEMORY;
    if (l->pic) return l->pic;
    l->head = head;
    l->wanted = 1;
#ifdef _WIN32
    l->pic = VirtualAlloc(NULL, MEMORY, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (l->pic) CloseHandle(CreateThread(NULL, 0, connector, l, 0, NULL));
#else
    pthread_t t;
    signal(SIGPIPE, SIG_IGN);
    l->pic = mmap(NULL, MEMORY, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (l->pic == MAP_FAILED || pthread_create(&t, NULL, connector, l)) l->pic = NULL;
#endif
    return l->pic;
}
