#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#include <iphlpapi.h>
#include <windows.h>
typedef SOCKET sock;
#define BAD INVALID_SOCKET
#define nap(ms) Sleep(ms)
#else
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <netpacket/packet.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
typedef int sock;
#define BAD (-1)
#define closesocket close
#define nap(ms) usleep((ms) * 1000)
#endif
#include <string.h>
#include "link.h"

/* The start of the hardware address and the network that goes with it. The second one belongs to Virt Menu,
 * and is shared with it when a VM has it already. */
static const struct { uint8_t card[5]; uint32_t net; } ways[] = {
    {{0x52, 0x54, 0x00, 0x61, 0x73}, 0x0ad54e00u},      /* 10.213.78.0/24 */
    {{0x52, 0x54, 0x00, 0x76, 0x6d}, 0x0ad54d00u},      /* 10.213.77.0/24 */
};
#define WAYS 2
static sock line = BAD;

/* This VM's address on the network of one way, or 0. */
static uint32_t my_address(int way)
{
    uint32_t found = 0;
#ifdef _WIN32
    static ULONGLONG buf[8192];
    ULONG n = sizeof buf;
    IP_ADAPTER_ADDRESSES *a = (void *)buf;
    if (GetAdaptersAddresses(AF_INET, GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER, NULL, a, &n))
        return 0;
    for (; a; a = a->Next)
        if (a->PhysicalAddressLength == 6 && !memcmp(a->PhysicalAddress, ways[way].card, 5))
            for (IP_ADAPTER_UNICAST_ADDRESS *u = a->FirstUnicastAddress; u; u = u->Next) {
                uint32_t ip = ntohl(((struct sockaddr_in *)u->Address.lpSockaddr)->sin_addr.s_addr);
                if ((ip & 0xffffff00u) == ways[way].net) found = ip;
            }
#else
    struct ifaddrs *all, *a, *b;
    if (getifaddrs(&all))
        return 0;
    for (a = all; a; a = a->ifa_next) {
        struct sockaddr_ll *l = (void *)a->ifa_addr;
        if (!l || l->sll_family != AF_PACKET || l->sll_halen != 6 || memcmp(l->sll_addr, ways[way].card, 5))
            continue;
        for (b = all; b; b = b->ifa_next)
            if (b->ifa_addr && b->ifa_addr->sa_family == AF_INET && !strcmp(a->ifa_name, b->ifa_name)) {
                uint32_t ip = ntohl(((struct sockaddr_in *)b->ifa_addr)->sin_addr.s_addr);
                if ((ip & 0xffffff00u) == ways[way].net) found = ip;
            }
    }
    freeifaddrs(all);
#endif
    return found;
}

static sock call(uint32_t from, uint32_t to, uint16_t port)
{
    struct sockaddr_in me = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(from)};
    struct sockaddr_in it = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(to), .sin_port = htons(port)};
    int hops = 1;
    sock s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == BAD)
        return BAD;
    setsockopt(s, IPPROTO_IP, IP_TTL, (void *)&hops, sizeof hops);      /* never through a router */
#ifdef _WIN32
    DWORD limit = 15000;
#else
    struct timeval limit = {15, 0};
#endif
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (void *)&limit, sizeof limit);
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, (void *)&limit, sizeof limit);
    if (bind(s, (void *)&me, sizeof me) || connect(s, (void *)&it, sizeof it)) {
        closesocket(s);
        return BAD;
    }
    return s;
}

static int put(const void *data, size_t n)
{
    const char *p = data;
    while (n && line != BAD) {
        int r = (int)send(line, p, n > 1 << 20 ? 1 << 20 : (int)n, 0);
        if (r <= 0) link_close();
        else { p += r; n -= (size_t)r; }
    }
    return !n;
}

static int asked(void)
{
    char ask[8];
    for (int n = 0; n < 8;) {
        int r = (int)recv(line, ask + n, 8 - n, 0);
        if (r <= 0) return 0;
        n += r;
    }
    return !memcmp(ask, LINK_ASK, 8);
}

void link_close(void)
{
    if (line != BAD) closesocket(line);
    line = BAD;
}

void link_wait(void)
{
#ifdef _WIN32
    static WSADATA w;
    if (!w.wVersion) WSAStartup(MAKEWORD(2, 2), &w);
#endif
    for (;;) {
        int cards = 0;
        for (int i = 0; i < WAYS; i++) {
            uint32_t me = my_address(i);
            if (!me) continue;
            cards++;
            line = call(me, ways[i].net | 1, (uint16_t)(LINK_PORT + (me & 255)));
            if (line == BAD) continue;              /* nobody takes a screenshot now */
            if (put(LINK_HELLO, 8) && asked()) return;
            link_close();
        }
        if (cards) note("Ready.");
        else note("The private network card is missing or has no address yet. Set up this VM in All Shot.");
        nap(cards ? 700 : 3000);
    }
}

int link_picture(uint32_t index, uint32_t w, uint32_t h, int32_t x, int32_t y, const char *name, const void *bgra)
{
    struct msg m = {.kind = MSG_PICTURE, .index = index, .width = w, .height = h, .x = x, .y = y, .size = w * h * 4};
    strncpy(m.name, name, sizeof m.name - 1);
    return put(&m, sizeof m) && put(bgra, (size_t)w * h * 4);
}

void link_text(const char *text)
{
    struct msg m = {.kind = MSG_TEXT, .size = (uint32_t)strlen(text)};
    note("%s", text);
    if (put(&m, sizeof m)) put(text, m.size);
}

/* The computer closes the line once it has everything. */
void link_end(void)
{
    struct msg m = {.kind = MSG_END};
    char c;
    if (put(&m, sizeof m)) recv(line, &c, 1, 0);
    link_close();
}
