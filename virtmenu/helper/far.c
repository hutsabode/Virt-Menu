/* The line to a virtual-virtman on another computer, for showing its programs here as windows, see show.h.
 *
 * In a VM, the picture comes over a network card that ends inside the computer, so nobody else can listen or speak there. Here it is a real network, or even the internet. So everything goes through
 * TLS 1.3, and both sides have to prove who they are: each has a key that never leaves its computer, and knows the other one's certificate since "far on". Nobody else is let in, whatever network
 * it is, and a MeshCentral server that passes the line on sees only encrypted bytes.
 *
 * Three programs take part here:
 *   show    shows the windows, with the rights of the person who is signed in. It doesn't know of all this: far_dial() gives it an ordinary socket
 *   line    this file's run_line(), with the system's rights, because it has the key. It connects the two others, and does nothing else. It runs twice: once for the windows, and once as the part
 *           "drives" for the files of drives.c. They are separate lines, so that a large file that is copied never holds up a window
 *   agent   MeshCentral's, if the line goes through it
 *
 * There are two ways for the line. At first this side calls the addresses that virtual-virtman gave, which is the quick way inside one network. It calls and is not called, so nothing has to be
 * opened in this computer's firewall. When that doesn't work, virtual-virtman comes in through MeshCentral's agent, which can reach what listens on this computer only (127.0.0.1). Whoever else
 * calls there gets no further than the check of the certificate.
 *
 * It is all done by one thread, one thing after the other, because the TLS library is the safest to use like that. virtmenu/far.py is the other end. */
#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <sddl.h>
typedef SOCKET sock;
#define BAD INVALID_SOCKET
#define nap(ms) Sleep(ms)
#define poll WSAPoll
#define now_ms() ((long long)GetTickCount64())
#ifndef TCP_KEEPIDLE                                /* Windows 10 knows them since 2017, and an older one goes on without */
#define TCP_KEEPIDLE 3
#define TCP_KEEPCNT 16
#define TCP_KEEPINTVL 17
#endif
#define waits() (WSAGetLastError() == WSAEWOULDBLOCK)
#else
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
typedef int sock;
#define BAD (-1)
#define closesocket close
#define nap(ms) usleep((ms) * 1000)
#define waits() (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
static long long now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mbedtls/base64.h"
#include "mbedtls/ctr_drbg.h"
#include "mbedtls/entropy.h"
#include "mbedtls/net_sockets.h"
#include "mbedtls/platform_util.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"
#include "psa/crypto.h"
#include "show.h"
#include "far.h"

#define FAR_PORT 47799                              /* on 127.0.0.1 only. The VMs' own numbers begin at 47800 */
#define DRIVES_PORT 47798                           /* the same for the files */
#define FROM_SHOW "VMLOCAL1"                        /* the first word of "show", and then the secret */
#define FROM_FAR "VMFARIN1"                         /* the first word of virtual-virtman, when it comes through the agent. TLS comes after it */
#define READY "VMFAROK1"                            /* virtual-virtman's first word inside TLS. Only then is it sure that it took our certificate, too */
#define NOBODY "NOBODY\0"                           /* our answer when nobody is signed in here, and so no window can be shown */
#define OTHER "virtual-virtman"                     /* the name in its certificate */
#define SECRET 32
#define SECRET_IN "VIRTMENU_LINE"                   /* the environment variable with the secret */
#define ADDRESSES 12

/* ---- where things are kept ---- */

enum { KEY, CERT, CONF, ALONE, BAR, FIRST };       /* from BAR on, "show" reads them, which has only the person's rights */
static const char *const names[] = {"key", "cert", "conf", "alone", "bar", "first"};

/* Only the system may read the folder in Windows, and the key in Linux. The bar is no secret, and "show" has to read it as the person in Windows, so it lies outside. */
#ifdef _WIN32
static void folder(char *to, size_t n, int open)
{
    char base[MAX_PATH] = "";
    if (!GetEnvironmentVariableA("ProgramW6432", base, sizeof base)) GetEnvironmentVariableA("ProgramFiles", base, sizeof base);
    snprintf(to, n, "%s\\Virt Menu Helper%s", base, open ? "" : "\\far");
}
static void path_of(int which, char *to, size_t n)
{
    char dir[MAX_PATH + 40];
    folder(dir, sizeof dir, which >= BAR);
    snprintf(to, n, "%s\\%s%s", dir, which >= BAR ? "far-" : "", names[which]);
}
#else
#define FOLDER "/etc/virtual-virtman-far"
static void path_of(int which, char *to, size_t n) { snprintf(to, n, FOLDER "/%s", names[which]); }
#endif

static int make_folder(void)
{
#ifdef _WIN32
    char dir[MAX_PATH + 40];
    SECURITY_ATTRIBUTES sa = {.nLength = sizeof sa};
    folder(dir, sizeof dir, 1);
    CreateDirectoryA(dir, NULL);
    folder(dir, sizeof dir, 0);
    /* the system and the administrators, and nothing that is inherited from outside */
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorA("D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", SDDL_REVISION_1, &sa.lpSecurityDescriptor, NULL)) return 0;
    int ok = CreateDirectoryA(dir, &sa) || GetLastError() == ERROR_ALREADY_EXISTS;
    LocalFree(sa.lpSecurityDescriptor);
    return ok;
#else
    return !mkdir(FOLDER, 0755) || errno == EEXIST;
#endif
}

/* A whole file with a zero after it, or NULL. */
static char *slurp_at(const char *path, size_t *size)
{
    FILE *f = fopen(path, "rb");
    char *all = NULL;
    long n = -1;
    if (f && !fseek(f, 0, SEEK_END)) n = ftell(f);
    if (n >= 0 && n < 16 << 20 && !fseek(f, 0, SEEK_SET) && (all = malloc((size_t)n + 1)) && fread(all, 1, (size_t)n, f) != (size_t)n) { free(all); all = NULL; }
    if (f) fclose(f);
    if (all) all[n] = 0;
    if (size) *size = all ? (size_t)n : 0;
    return all;
}

static char *slurp_one(int which, size_t *size)
{
    char path[400];
    path_of(which, path, sizeof path);
    return slurp_at(path, size);
}

static int spill(int which, const void *data, size_t n)
{
    char path[400];
    path_of(which, path, sizeof path);
    remove(path);                                   /* so that the rights are those of a new file */
#ifdef _WIN32
    FILE *f = fopen(path, "wb");
#else
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, which == KEY ? 0600 : 0644);
    FILE *f = fd < 0 ? NULL : fdopen(fd, "wb");
#endif
    int ok = f && fwrite(data, 1, n, f) == n;
    if (f && fclose(f)) ok = 0;
    return ok;
}

static void drop(int which)
{
    char path[400];
    path_of(which, path, sizeof path);
    remove(path);
}

static int there(int which)
{
    char path[400];
    path_of(which, path, sizeof path);
    FILE *f = fopen(path, "rb");
    if (f) fclose(f);
    return f != NULL;
}

int far_ready(void) { return there(CONF) && there(KEY) && there(CERT); }
int far_alone(void) { return there(ALONE); }

/* The value of a line "name=value" of the settings, which is copied to "to". from: where to go on looking, or the beginning. Returns where the line ends, or NULL. */
static const char *setting(const char *from, const char *name, char *to, size_t n)
{
    size_t k = strlen(name);
    for (const char *p = from; p && *p; p = strchr(p, '\n') ? strchr(p, '\n') + 1 : NULL) {
        if (strncmp(p, name, k) || p[k] != '=') continue;
        size_t length = strcspn(p + k + 1, "\r\n");
        if (length >= n) return NULL;
        memcpy(to, p + k + 1, length);
        to[length] = 0;
        return p + k + 1 + length;
    }
    return NULL;
}

/* ---- random numbers and our own certificate ---- */

static mbedtls_entropy_context entropy;
static mbedtls_ctr_drbg_context dice;

static int dice_ready(void)
{
    static int ready;
    if (ready) return 1;
    mbedtls_entropy_init(&entropy);
    mbedtls_ctr_drbg_init(&dice);
    return ready = !mbedtls_ctr_drbg_seed(&dice, mbedtls_entropy_func, &entropy, (const uint8_t *)OTHER, sizeof OTHER) && psa_crypto_init() == PSA_SUCCESS;
}

/* Makes the key of this computer and a certificate for it, both in the form DER. They stay when "far on" is done again, so that the other side can know this computer again. */
static int make_key(void)
{
    static uint8_t der[4096];
    mbedtls_pk_context key;
    mbedtls_x509write_cert w;
    uint8_t number[16];
    int n = -1, m = -1;
    if (there(KEY) && there(CERT)) return 1;
    mbedtls_pk_init(&key);
    mbedtls_x509write_crt_init(&w);
    if (dice_ready() && !mbedtls_pk_setup(&key, mbedtls_pk_info_from_type(MBEDTLS_PK_ECKEY)) &&
        !mbedtls_ecp_gen_key(MBEDTLS_ECP_DP_SECP256R1, mbedtls_pk_ec(key), mbedtls_ctr_drbg_random, &dice) && (n = mbedtls_pk_write_key_der(&key, der, sizeof der)) > 0 &&
        spill(KEY, der + sizeof der - n, (size_t)n) && !mbedtls_ctr_drbg_random(&dice, number, sizeof number)) {
        number[0] &= 0x7f;
        mbedtls_x509write_crt_set_version(&w, MBEDTLS_X509_CRT_VERSION_3);
        mbedtls_x509write_crt_set_md_alg(&w, MBEDTLS_MD_SHA256);
        mbedtls_x509write_crt_set_subject_key(&w, &key);
        mbedtls_x509write_crt_set_issuer_key(&w, &key);
        /* A certificate has to have dates. Nobody looks at them: what counts is that it is exactly this one */
        if (!mbedtls_x509write_crt_set_serial_raw(&w, number, sizeof number) && !mbedtls_x509write_crt_set_subject_name(&w, "CN=virtual-virtman helper") &&
            !mbedtls_x509write_crt_set_issuer_name(&w, "CN=virtual-virtman helper") && !mbedtls_x509write_crt_set_validity(&w, "20200101000000", "21000101000000") &&
            !mbedtls_x509write_crt_set_basic_constraints(&w, 0, -1))
            m = mbedtls_x509write_crt_der(&w, der, sizeof der, mbedtls_ctr_drbg_random, &dice);
    }
    int ok = m > 0 && spill(CERT, der + sizeof der - m, (size_t)m);
    mbedtls_platform_zeroize(der, sizeof der);
    mbedtls_x509write_crt_free(&w);
    mbedtls_pk_free(&key);
    return ok;
}

/* ---- between "show" and "line" ---- */

static uint8_t secret[SECRET];
static int secret_known;

int far_secret(void)
{
    if (!dice_ready() || mbedtls_ctr_drbg_random(&dice, secret, sizeof secret)) return 0;
    secret_known = 1;
#ifdef _WIN32                                       /* the parts are programs of their own there, and get what the service has in its environment. In Linux they are copies of this very process */
    char text[2 * SECRET + 1];
    for (int i = 0; i < SECRET; i++) snprintf(text + 2 * i, 3, "%02x", secret[i]);
    SetEnvironmentVariableA(SECRET_IN, text);
#endif
    return 1;
}

int far_linked(void)
{
#ifdef _WIN32
    char text[2 * SECRET + 2];
    unsigned one;
    if (!secret_known && GetEnvironmentVariableA(SECRET_IN, text, sizeof text) == 2 * SECRET) {
        for (int i = 0; i < SECRET; i++) if (sscanf(text + 2 * i, "%2x", &one) != 1) return 0; else secret[i] = (uint8_t)one;
        secret_known = 1;
    }
#endif
    return secret_known;
}

static void patience(sock s, int ms)                /* for reading and writing. 0: for ever */
{
#ifdef _WIN32
    DWORD t = (DWORD)ms;
#else
    struct timeval t = {ms / 1000, ms % 1000 * 1000};
#endif
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (void *)&t, sizeof t);
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, (void *)&t, sizeof t);
}

static int whole(sock s, void *data, size_t n)
{
    for (char *p = data; n;) {
        int r = (int)recv(s, p, (int)n, 0);
        if (r <= 0) return 0;
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

static void quick(sock s)
{
    int one = 1;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (void *)&one, sizeof one);
}

static struct sockaddr_in at_home(int drives)
{
    return (struct sockaddr_in){.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK), .sin_port = htons(drives ? DRIVES_PORT : FAR_PORT)};
}

intptr_t far_call(int drives)
{
    struct sockaddr_in to = at_home(drives);
    sock s = far_linked() ? socket(AF_INET, SOCK_STREAM, 0) : BAD;
    if (s == BAD) return -1;
    quick(s);
    if (!connect(s, (void *)&to, sizeof to) && send(s, FROM_SHOW, 8, 0) == 8 && send(s, (void *)secret, SECRET, 0) == SECRET) return (intptr_t)s;
    closesocket(s);
    return -1;
}

int far_answered(intptr_t s)
{
    char said;
    return whole((sock)s, &said, 1) && said == '!';
}

intptr_t far_dial(void)
{
    intptr_t s = far_call(0);
    if (s == -1) return -1;
    /* The answer comes when the other computer is there, which can take days. So this waits without an end, until "line" ends or has something */
    if (far_answered(s)) return s;
    closesocket((sock)s);
    return -1;
}

/* ---- the line ---- */

static mbedtls_x509_crt other, mine;
static mbedtls_pk_context key;
static mbedtls_ssl_config rules;
static char address[ADDRESSES][64];
static int addresses;

static int load_settings(void)
{
    static char text[8192];
    static uint8_t der[6144];
    size_t n = 0;
    char *conf = slurp_one(CONF, NULL), *bytes;
    int ok = conf && dice_ready() && setting(conf, "cert", text, sizeof text) && !mbedtls_base64_decode(der, sizeof der, &n, (uint8_t *)text, strlen(text));
    mbedtls_x509_crt_init(&other);
    mbedtls_x509_crt_init(&mine);
    mbedtls_pk_init(&key);
    ok = ok && !mbedtls_x509_crt_parse_der(&other, der, n);
    bytes = slurp_one(CERT, &n);
    ok = ok && bytes && !mbedtls_x509_crt_parse_der(&mine, (uint8_t *)bytes, n);
    free(bytes);
    bytes = slurp_one(KEY, &n);
    ok = ok && bytes && !mbedtls_pk_parse_key(&key, (uint8_t *)bytes, n, NULL, 0, mbedtls_ctr_drbg_random, &dice);
    if (bytes) mbedtls_platform_zeroize(bytes, n);
    free(bytes);
    for (const char *p = conf; p && addresses < ADDRESSES && (p = setting(p, "at", address[addresses], sizeof *address));) addresses++;
    free(conf);
    mbedtls_ssl_config_init(&rules);
    ok = ok && !mbedtls_ssl_config_defaults(&rules, MBEDTLS_SSL_IS_CLIENT, MBEDTLS_SSL_TRANSPORT_STREAM, MBEDTLS_SSL_PRESET_DEFAULT) && !mbedtls_ssl_conf_own_cert(&rules, &mine, &key);
    mbedtls_ssl_conf_rng(&rules, mbedtls_ctr_drbg_random, &dice);
    mbedtls_ssl_conf_min_tls_version(&rules, MBEDTLS_SSL_VERSION_TLS1_3);
    mbedtls_ssl_conf_authmode(&rules, MBEDTLS_SSL_VERIFY_REQUIRED);
    mbedtls_ssl_conf_ca_chain(&rules, &other, NULL);        /* trusted is this one certificate, and no authority. hands_shaken() compares it byte for byte as well */
    return ok;
}

static int out_of(void *s, const uint8_t *data, size_t n)
{
    int r = (int)send(*(sock *)s, (const char *)data, (int)n, 0);
    return r >= 0 ? r : waits() ? MBEDTLS_ERR_SSL_WANT_WRITE : MBEDTLS_ERR_NET_SEND_FAILED;
}

static int into(void *s, uint8_t *data, size_t n)
{
    int r = (int)recv(*(sock *)s, (char *)data, (int)n, 0);
    return r >= 0 ? r : waits() ? MBEDTLS_ERR_SSL_WANT_READ : MBEDTLS_ERR_NET_RECV_FAILED;
}

static void never_wait(sock s, int on)
{
#ifdef _WIN32
    u_long v = (u_long)on;
    ioctlsocket(s, FIONBIO, &v);
#else
    fcntl(s, F_SETFL, on ? fcntl(s, F_GETFL) | O_NONBLOCK : fcntl(s, F_GETFL) & ~O_NONBLOCK);
#endif
}

static int later(int r) { return r == MBEDTLS_ERR_SSL_WANT_READ || r == MBEDTLS_ERR_SSL_WANT_WRITE || r == MBEDTLS_ERR_SSL_RECEIVED_NEW_SESSION_TICKET; }

static void wait_for(sock s, int r)
{
    struct pollfd p = {.fd = s, .events = r == MBEDTLS_ERR_SSL_WANT_WRITE ? POLLOUT : POLLIN};
    poll(&p, 1, 100);
}

/* TLS with whoever is at the other end of this socket, until both are sure of each other. how: for the log. */
static int hands_shaken(mbedtls_ssl_context *t, sock *s, const char *how)
{
    char said[8];
    long long until = now_ms() + 6000;
    int r, got = 0;
    never_wait(*s, 1);
    mbedtls_ssl_init(t);
    if (mbedtls_ssl_setup(t, &rules) || mbedtls_ssl_set_hostname(t, OTHER)) return 0;
    mbedtls_ssl_set_bio(t, s, out_of, into, NULL);
    while ((r = mbedtls_ssl_handshake(t)) && later(r) && now_ms() < until) wait_for(*s, r);
    const mbedtls_x509_crt *shown = r ? NULL : mbedtls_ssl_get_peer_cert(t);
    if (!shown || shown->raw.len != other.raw.len || memcmp(shown->raw.p, other.raw.p, other.raw.len)) {
        note("No secure line %s: %s (-0x%04x).", how, r == MBEDTLS_ERR_X509_CERT_VERIFY_FAILED || !r ? "it is not the computer that this one was connected to" : "the other end did not go on", (unsigned)-r);
        return 0;
    }
    while (got < 8 && now_ms() < until) {
        r = mbedtls_ssl_read(t, (uint8_t *)said + got, (size_t)(8 - got));
        if (r > 0) got += r;
        else if (later(r)) wait_for(*s, r);
        else break;
    }
    if (got == 8 && !memcmp(said, READY, 8)) return 1;
    note("No secure line %s: the other computer does not know this one any more, or wants nothing now.", how);
    return 0;
}

/* Sends all of it, for the few bytes of an answer. */
static void answer(mbedtls_ssl_context *t, sock s, const char *text)
{
    int r;
    for (long long until = now_ms() + 2000; later(r = mbedtls_ssl_write(t, (const uint8_t *)text, 8)) && now_ms() < until;) wait_for(s, r);
    mbedtls_ssl_close_notify(t);
}

static sock door = BAD, show_at = BAD;              /* where others call, and "show", which waits for a line */

static int open_door(int drives)
{
    struct sockaddr_in at = at_home(drives);
    int one = 1;
    door = socket(AF_INET, SOCK_STREAM, 0);
#ifdef _WIN32
    setsockopt(door, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, (void *)&one, sizeof one);       /* otherwise another program could take calls away from us */
#else
    setsockopt(door, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
#endif
    if (door != BAD && !bind(door, (void *)&at, sizeof at) && !listen(door, 8)) return 1;
    if (door != BAD) closesocket(door);
    door = BAD;
    return 0;
}

/* Somebody calls at the door. Returns the socket when it is virtual-virtman, or says that it is. "show" is put down in show_at. */
static sock called(void)
{
    char word[8];
    uint8_t its[SECRET], differs = 0;
    sock s = accept(door, NULL, NULL);
    if (s == BAD) return BAD;
    never_wait(s, 0);                               /* Windows gives it what the door has */
    patience(s, 1000);
    quick(s);
    if (whole(s, word, 8)) {
        if (!memcmp(word, FROM_FAR, 8)) return s;
        if (!memcmp(word, FROM_SHOW, 8) && whole(s, its, SECRET)) {
            for (int i = 0; i < SECRET; i++) differs |= its[i] ^ secret[i];
            if (!differs) {
                if (show_at != BAD) closesocket(show_at);       /* it has started anew */
                patience(s, 0);
                show_at = s;
                return BAD;
            }
        }
    }
    closesocket(s);
    return BAD;
}

/* Has "show" ended? It says nothing while it waits. */
static void look_at_show(void)
{
    struct pollfd p = {.fd = show_at, .events = POLLIN};
    if (show_at == BAD || poll(&p, 1, 0) <= 0) return;
    closesocket(show_at);
    show_at = BAD;
}

/* Calls one address, "192.168.1.5:47790". */
static sock call(const char *to)
{
    struct sockaddr_in at = {.sin_family = AF_INET};
    char host[64];
    const char *colon = strrchr(to, ':');
    if (!colon || (size_t)(colon - to) >= sizeof host) return BAD;
    memcpy(host, to, (size_t)(colon - to));
    host[colon - to] = 0;
    at.sin_port = htons((uint16_t)atoi(colon + 1));
    if (inet_pton(AF_INET, host, &at.sin_addr) != 1) return BAD;
    sock s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == BAD) return BAD;
    quick(s);
#ifdef _WIN32
    int big = 4 << 20;                              /* as in dial() of link.c, which says why only here */
    setsockopt(s, SOL_SOCKET, SO_RCVBUF, (void *)&big, sizeof big);
#endif
    /* A computer that vanishes without a word, such as one whose cable is pulled, has to be noticed while nothing is sent, too: after half a minute */
    int on = 1, after = 15, between = 5, times = 3;
    setsockopt(s, SOL_SOCKET, SO_KEEPALIVE, (void *)&on, sizeof on);
    setsockopt(s, IPPROTO_TCP, TCP_KEEPIDLE, (void *)&after, sizeof after);
    setsockopt(s, IPPROTO_TCP, TCP_KEEPINTVL, (void *)&between, sizeof between);
    setsockopt(s, IPPROTO_TCP, TCP_KEEPCNT, (void *)&times, sizeof times);
    never_wait(s, 1);
    struct pollfd p = {.fd = s, .events = POLLOUT};
    int wrong = 1;
    socklen_t n = sizeof wrong;
#ifdef _WIN32
    int begun = !connect(s, (void *)&at, sizeof at) || WSAGetLastError() == WSAEWOULDBLOCK;
#else
    int begun = !connect(s, (void *)&at, sizeof at) || errno == EINPROGRESS;
#endif
    if (begun && poll(&p, 1, 1200) > 0 && !getsockopt(s, SOL_SOCKET, SO_ERROR, (void *)&wrong, &n) && !wrong) return s;
    closesocket(s);
    return BAD;
}

/* One direction of the line, with what was taken from one end and not yet given to the other. */
struct way { uint8_t data[1 << 16]; size_t from, to; };

/* Carries everything between "show" and virtual-virtman until one of them ends. Returns a new caller at the door when that is why it ends: then the line before is dead, and only nobody here has
 * noticed, such as after the agent lost its server. */
static sock carry(mbedtls_ssl_context *t, sock s)
{
    static struct way in, out;                      /* in: to "show", out: to virtual-virtman */
    sock newer = BAD;
    in.from = in.to = out.from = out.to = 0;
    never_wait(show_at, 1);
    for (int ended = 0; !ended;) {
        int moved = 0, r, tls_waits = MBEDTLS_ERR_SSL_WANT_READ;
        /* Each step takes what there is. The library has data of its own that poll() can't know of, so poll() comes only when nothing moved at all */
        if (in.from == in.to) {
            in.from = in.to = 0;
            while (in.to + 16384 <= sizeof in.data && (r = mbedtls_ssl_read(t, in.data + in.to, sizeof in.data - in.to)) > 0) in.to += (size_t)r, moved = 1;
            if (in.to + 16384 <= sizeof in.data && !later(r)) ended = 1;
        }
        while (in.from < in.to) {
            r = (int)send(show_at, (char *)in.data + in.from, (int)(in.to - in.from), 0);
            if (r > 0) in.from += (size_t)r, moved = 1;
            else { if (!waits()) ended = 1; break; }
        }
        if (out.from == out.to) {
            r = (int)recv(show_at, (char *)out.data, sizeof out.data, 0);
            if (r > 0) out.from = 0, out.to = (size_t)r, moved = 1;
            else if (!r || !waits()) ended = 1;
        }
        while (out.from < out.to) {                 /* the same bytes again after a wait, as the library wants it */
            r = mbedtls_ssl_write(t, out.data + out.from, out.to - out.from);
            if (r > 0) out.from += (size_t)r, moved = 1;
            else { if (later(r)) tls_waits = r; else ended = 1; break; }
        }
        if (moved || ended) continue;
        struct pollfd p[3] = {{.fd = s, .events = (short)((in.from == in.to ? POLLIN : 0) | (tls_waits == MBEDTLS_ERR_SSL_WANT_WRITE ? POLLOUT : 0))},
                              {.fd = show_at, .events = (short)((out.from == out.to ? POLLIN : 0) | (in.from < in.to ? POLLOUT : 0))}, {.fd = door, .events = POLLIN}};
        if (poll(p, 3, 500) > 0 && p[2].revents) {
            sock was = show_at;
            newer = called();
            if (newer != BAD || show_at != was) return newer;
        }
    }
    closesocket(show_at);                           /* "show" gives all monitors back now, and calls again */
    show_at = BAD;
    return BAD;
}

/* Everything that happens with a connection to virtual-virtman, from the first byte to the last. */
static sock serve_far(sock s, const char *how)
{
    mbedtls_ssl_context t;
    sock newer = BAD;
    look_at_show();
    if (hands_shaken(&t, &s, how)) {
        if (show_at == BAD || send(show_at, "!", 1, 0) != 1) answer(&t, s, NOBODY);
        else {
            note("The line to the other computer is up, %s, with %s.", how, mbedtls_ssl_get_ciphersuite(&t));
            newer = carry(&t, s);
            mbedtls_ssl_close_notify(&t);
            note("The line to the other computer has ended.");
        }
    }
    mbedtls_ssl_free(&t);
    closesocket(s);
    return newer;
}

int run_line(int drives)
{
#ifdef _WIN32
    WSADATA w;
    WSAStartup(MAKEWORD(2, 2), &w);
#else
    signal(SIGPIPE, SIG_IGN);
#endif
    if (!far_linked() || !load_settings()) { note("The settings for the line to the other computer can't be read."); nap(60000); return 1; }
    while (!open_door(drives)) { note("Port %d of this computer is in use, so the other computer can't come in through MeshCentral.", drives ? DRIVES_PORT : FAR_PORT); nap(3000); }
    long long next = 0;
    int pause = 2000;
    for (;;) {
        struct pollfd p = {.fd = door, .events = POLLIN};
        sock s = BAD;
        if (poll(&p, 1, 300) > 0) s = called();
        while (s != BAD) { s = serve_far(s, "through MeshCentral"); next = 0; }
        look_at_show();
        if (show_at == BAD) { next = 0; continue; }  /* nobody is signed in, or the drives are not wanted, so there is nothing to call for */
        if (now_ms() < next) continue;
        for (int i = 0; i < addresses && s == BAD && poll(&p, 1, 0) <= 0; i++) {
            char how[100];
            snprintf(how, sizeof how, "straight to %.64s", address[i]);
            long long began = now_ms();
            if ((s = call(address[i])) == BAD) continue;
            s = serve_far(s, how);
            while (s != BAD) s = serve_far(s, "through MeshCentral");
            if (now_ms() - began > 10000) { pause = 2000; break; }      /* it worked. Soon again, because virtual-virtman may only have been started anew */
        }
        /* Less often when nobody answers, such as at night or in another place. virtual-virtman comes by itself through MeshCentral then */
        next = now_ms() + pause;
        pause = pause < 20000 ? pause * 2 : 30000;
    }
}

/* ---- what the person here sees ---- */

const struct far_bar *far_bar(void)
{
    static struct far_bar bar;
    size_t n;
    if (bar.pixels) return &bar;
    char *all = slurp_one(BAR, &n);
    if (!all) return NULL;
    memcpy(&bar, all, n < 12 ? n : 12);
    if (n < 12 || bar.w < 16 || bar.h < 8 || bar.w > 4096 || bar.h > 512 || bar.button >= bar.w || n != 12 + (size_t)bar.w * bar.h * 4) { free(all); return NULL; }
    bar.pixels = (uint32_t *)(void *)(all + 12);
    return &bar;
}

int far_shows(int *x, int *y, int *w)
{
    struct place all[SHOWS];
    int n = show_places(all, SHOWS), found = -1;
    show_lock();
    for (int i = 0; i < n && found < 0; i++)
        if (shows[i].on && shows[i].front && (!shows[i].cut || shows[i].parts || shows[i].programs)) found = i;
    show_unlock();
    if (found < 0) return 0;
    *x = all[found].x;
    *y = all[found].y;
    *w = all[found].w;
    return 1;
}

void far_end(void)
{
    for (int i = 0; i < SHOWS; i++) {
        show_lock();
        int on = shows[i].on;
        show_unlock();
        if (on) show_leave(i);
    }
    note("The person here sent the other computer's windows away.");
}

/* ---- connecting and disconnecting this computer ---- */

static FILE *result;                                /* virtual-virtman reads this file through MeshCentral. A Windows program without a console has no other way to answer */

static int ends(const char *text, int code)
{
    if (result) { fprintf(result, "%s\n", text); fclose(result); }
    return code;
}

static int far_on(const char *file, int (*put_in)(void))
{
    static char text[8192], old[8192], cert[8192];
    static uint8_t der[6144];
    size_t n = 0, size;
    char *conf = slurp_at(file, &size), *before, *bytes, number[40], replace[4] = "";
    if (!conf || !setting(conf, "cert", text, sizeof text) || mbedtls_base64_decode(der, sizeof der, &n, (uint8_t *)text, strlen(text))) return ends("PROBLEM The settings are not complete.", 1);
    /* Only one computer at a time can show its programs here. It is not taken from another one without a word */
    setting(conf, "replace", replace, sizeof replace);
    before = slurp_one(CONF, NULL);
    if (before && *replace != '1' && setting(before, "cert", old, sizeof old) && strcmp(old, text)) {
        if (!setting(before, "name", old, sizeof old)) strcpy(old, "another computer");
        snprintf(text, sizeof text, "TAKEN %s", old);
        return ends(text, 3);
    }
    free(before);
    if (!make_folder() || !make_key()) return ends("PROBLEM The key could not be made.", 1);
    /* The bar goes into a file of its own: width, height and where the button begins, and then the pixels */
    char *b = strstr(conf, "\nbar=");
    unsigned w, h, button;
    int skip = 0;
    if (b && sscanf(b + 5, "%u,%u,%u,%n", &w, &h, &button, &skip) == 3 && skip && w <= 4096 && h <= 512) {
        size_t length = strcspn(b + 5 + skip, "\r\n"), room = 12 + (size_t)w * h * 4;
        uint8_t *out = malloc(room + 4);
        uint32_t head[3] = {w, h, button};
        if (out && !mbedtls_base64_decode(out + 12, room - 12, &n, (uint8_t *)b + 5 + skip, length) && n == room - 12) {
            memcpy(out, head, sizeof head);
            spill(BAR, out, room);
        }
        free(out);
        *b = '\n', b[1] = 0;                        /* the rest of the settings is small, and the bar is the last of them */
    }
    if (!there(BAR)) return ends("PROBLEM The bar that says whose windows are shown is missing.", 1);      /* nobody's windows appear here without saying so */
    /* This computer can be a VM of the other one as well, whose windows come over the private network. That line is the better one, and virtual-virtman says with this word that it is such a VM. Until 2.32.0
     * the word meant that the VM gave up its own line, and then no program and no mouse went to its monitors any more */
    if (setting(conf, "first", replace, sizeof replace) && *replace == '1') spill(FIRST, "1", 1); else drop(FIRST);
    if (!spill(CONF, conf, strlen(conf))) return ends("PROBLEM The settings could not be written.", 1);
    free(conf);
    if (put_in()) return ends("PROBLEM The helper could not be started as a service.", 1);
    bytes = slurp_one(CERT, &size);
    if (!bytes || mbedtls_base64_encode((uint8_t *)cert, sizeof cert, &n, (uint8_t *)bytes, size)) return ends("PROBLEM The certificate can't be read.", 1);
    snprintf(number, sizeof number, "VERSION %s", HELPER_VERSION);
    if (result) fprintf(result, "%s\nCERT %s\n", number, cert);
    return ends("DONE", 0);
}

static int far_off(int (*take_out)(void))
{
    int alone = far_alone();
    for (int i = 0; i <= FIRST; i++) drop(i);
#ifdef _WIN32
    char dir[MAX_PATH + 40];
    folder(dir, sizeof dir, 0);
    RemoveDirectoryA(dir);
#else
    rmdir(FOLDER);
#endif
    if (take_out && alone ? take_out() : 0) return ends("PROBLEM Not everything could be removed.", 1);
    return ends(alone ? "DONE removed" : "DONE", 0);
}

int far_first(void)
{
    static int known = -1;                          /* in Linux, it is asked for with the system's rights first, as the bar is */
    if (known < 0) known = there(FIRST);
    return known;
}

void far_mark_alone(int on) { if (!on) drop(ALONE); else if (make_folder()) spill(ALONE, "1", 1); }

/* put_in: installs the helper if it is missing, or restarts it. It calls far_mark_alone(1) when there was none. take_out: removes it. */
int far_command(int argc, const char *const *argv, int (*put_in)(void), int (*take_out)(void))
{
    int on = argc == 3 && !strcmp(argv[0], "on");
    if (!on && !(argc == 2 && !strcmp(argv[0], "off"))) return 2;
    result = fopen(argv[argc - 1], "wb");
    return on ? far_on(argv[1], put_in) : far_off(take_out);
}
