/*
 * capture.c - the source of the packets, with libpcap.
 *
 * The kernel gives the packets of a live capture in blocks, READ_TIMEOUT_MS
 * after the first packet of the block or later. So after a stop, the last
 * packets are still in the kernel: see start_drain().
 */
#include "dls/capture.h"

#include <errno.h>
#include <pcap/pcap.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define FILTER "udp port 1700"
#define READ_TIMEOUT_MS 100
/* The largest IPv6 packet with the largest link header: no datagram is cut. */
#define SNAPSHOT_LENGTH (65535 + 40 + 20)
#define MAX_SECONDS 253402300799 /* the end of the year 9999 */

struct dls_capture {
    pcap_t *pcap;
    enum dls_link link;
    bool live;
    volatile sig_atomic_t stopped; /* dls_capture_stop() was called */
    bool draining;                 /* a stop or an error came: read what the kernel still holds */
    int64_t drain_end_us;          /* time of the stop or of the error */
    bool failed;                   /* libpcap gave an error, and its text is in error */
    pcap_dumper_t *dumper;         /* file of dls_capture_write_to(), or NULL */
    char error[PCAP_ERRBUF_SIZE];
};

static void keep_error(struct dls_capture *capture, const char *text)
{
    snprintf(capture->error, sizeof capture->error, "%s", text);
}

/* --- Opening ------------------------------------------------------------ */

static bool find_link(int type, enum dls_link *link)
{
    static const struct {
        int type;
        enum dls_link link;
    } links[] = {{DLT_EN10MB, DLS_LINK_ETHERNET},
                 {DLT_RAW, DLS_LINK_RAW},
                 {DLT_LINUX_SLL, DLS_LINK_SLL},
                 {DLT_LINUX_SLL2, DLS_LINK_SLL2}};
    for (size_t i = 0; i < sizeof links / sizeof links[0]; i++) {
        if (links[i].type == type) {
            *link = links[i].link;
            return true;
        }
    }
    return false;
}

/* Check the link type before the filter: libpcap has no filter for some types. */
static bool set_link_and_filter(struct dls_capture *capture)
{
    int type = pcap_datalink(capture->pcap);
    if (!find_link(type, &capture->link)) {
        const char *name = pcap_datalink_val_to_name(type);
        snprintf(capture->error, sizeof capture->error, "the link type %d (%s) is not supported",
                 type, name != NULL ? name : "no name");
        return false;
    }
    struct bpf_program program;
    if (pcap_compile(capture->pcap, &program, FILTER, 1, PCAP_NETMASK_UNKNOWN) != 0) {
        keep_error(capture, pcap_geterr(capture->pcap));
        return false;
    }
    int result = pcap_setfilter(capture->pcap, &program);
    pcap_freecode(&program);
    if (result != 0) {
        keep_error(capture, pcap_geterr(capture->pcap));
    }
    return result == 0;
}

/* The end of each opening. It takes pcap, and closes it if there is an error. */
static struct dls_capture *finish_open(pcap_t *pcap, const char *name, char *error)
{
    struct dls_capture *capture = calloc(1, sizeof *capture);
    if (capture == NULL) {
        snprintf(error, DLS_CAPTURE_ERROR_TEXT, "%s: no memory", name);
        pcap_close(pcap);
        return NULL;
    }
    capture->pcap = pcap;
    if (!set_link_and_filter(capture)) {
        snprintf(error, DLS_CAPTURE_ERROR_TEXT, "%s: %s", name, capture->error);
        dls_capture_close(capture);
        return NULL;
    }
    return capture;
}

struct dls_capture *dls_capture_open_file(const char *path, char *error)
{
    FILE *file = fopen(path, "rbe");
    if (file == NULL) {
        snprintf(error, DLS_CAPTURE_ERROR_TEXT, "%s: %s", path, strerror(errno));
        return NULL;
    }
    char reason[PCAP_ERRBUF_SIZE] = "";
    pcap_t *pcap = pcap_fopen_offline(file, reason); /* then pcap_close() closes the file */
    if (pcap == NULL) {
        snprintf(error, DLS_CAPTURE_ERROR_TEXT, "%s: %s", path, reason);
        fclose(file);
        return NULL;
    }
    /* The file belongs to pcap now. The analyzer does not know this. */
    return finish_open(pcap, path, error); /* NOLINT(clang-analyzer-unix.Stream) */
}

/* Text for a result of pcap_activate() that is not 0: an error or a warning. */
static void describe_activation(pcap_t *pcap, int result, const char *interface, char *error)
{
    const char *reason = pcap_geterr(pcap);
    if (reason[0] == '\0') {
        reason = pcap_statustostr(result);
    }
    const char *help = "";
    if (result == PCAP_ERROR_PERM_DENIED) {
        help = "\nGive the right one time with: sudo setcap cap_net_raw+ep PROGRAM, or use sudo";
    }
    snprintf(error, DLS_CAPTURE_ERROR_TEXT, "%s: %s%s", interface, reason, help);
}

/* No immediate mode: it needs the full snapshot length for each packet, and drops a burst. */
struct dls_capture *dls_capture_open_live(const char *interface, char *error)
{
    char reason[PCAP_ERRBUF_SIZE] = "";
    error[0] = '\0';
    pcap_t *pcap = pcap_create(interface, reason);
    if (pcap == NULL) {
        snprintf(error, DLS_CAPTURE_ERROR_TEXT, "%s: %s", interface, reason);
        return NULL;
    }
    pcap_set_snaplen(pcap, SNAPSHOT_LENGTH);
    pcap_set_timeout(pcap, READ_TIMEOUT_MS);
    int result = pcap_activate(pcap);
    if (result != 0) {
        describe_activation(pcap, result, interface, error);
    }
    if (result < 0) {
        pcap_close(pcap);
        return NULL;
    }
    struct dls_capture *capture = finish_open(pcap, interface, error);
    if (capture != NULL) {
        capture->live = true;
    }
    return capture;
}

bool dls_capture_write_to(struct dls_capture *capture, const char *path)
{
    FILE *file = fopen(path, "wbe");
    if (file == NULL) {
        keep_error(capture, strerror(errno));
        return false;
    }
    /* The file belongs to the dumper now, and libpcap closes it if this call fails. */
    capture->dumper = pcap_dump_fopen(capture->pcap, file); /* NOLINT(clang-analyzer-unix.Stream) */
    if (capture->dumper == NULL) {
        keep_error(capture, pcap_geterr(capture->pcap));
    }
    return capture->dumper != NULL;
}

/* --- Reading ------------------------------------------------------------ */

enum dls_link dls_capture_link(const struct dls_capture *capture)
{
    return capture->link;
}

/*
 * Keep the time of the stop, then wait until the kernel gives its last block. A
 * signal does not make the wait shorter. The kernel takes the packet times from
 * the same clock. A packet after drain_end_us ends the capture: else it never
 * ends while the traffic is faster than the output.
 */
static bool start_drain(struct dls_capture *capture)
{
    struct timespec now = {0};
    clock_gettime(CLOCK_REALTIME, &now);
    capture->drain_end_us = (int64_t)now.tv_sec * 1000000 + now.tv_nsec / 1000;
    struct timespec left = {.tv_nsec = 2L * READ_TIMEOUT_MS * 1000000};
    while (nanosleep(&left, &left) != 0 && errno == EINTR) {
    }
    capture->draining = true;
    char reason[PCAP_ERRBUF_SIZE] = "";
    if (pcap_setnonblock(capture->pcap, 1, reason) == 0) {
        return true;
    }
    if (!capture->failed) { /* the first error is the cause */
        keep_error(capture, reason);
    }
    return false;
}

/*
 * pcap_next_ex() gave no packet. true: read again. false: the capture ends, and *status says how.
 */
static bool read_again(struct dls_capture *capture, int result, enum dls_capture_status *status)
{
    if (result != 0 && result != PCAP_ERROR_BREAK && !capture->failed) {
        keep_error(capture, pcap_geterr(capture->pcap)); /* the first error is the cause */
        capture->failed = true;
    }
    *status = capture->failed ? DLS_CAPTURE_ERROR : DLS_CAPTURE_END;
    if (!capture->live && !capture->failed && capture->stopped) {
        *status = DLS_CAPTURE_STOPPED;
    }
    if (!capture->live || (capture->draining && result != PCAP_ERROR_BREAK)) {
        return false;
    }
    if (result == 0 || capture->draining) { /* a timeout, or one more signal in the drain */
        return true;
    }
    /* A stop, or the interface disappeared: the kernel can still hold a block. */
    *status = DLS_CAPTURE_ERROR;
    return start_drain(capture);
}

enum dls_capture_status dls_capture_next(struct dls_capture *capture, struct dls_captured *packet)
{
    if (capture->dumper != NULL && ferror(pcap_dump_file(capture->dumper)) != 0) {
        return DLS_CAPTURE_END;
    }
    struct pcap_pkthdr *header = NULL;
    const u_char *bytes = NULL;
    int result = 0;
    while ((result = pcap_next_ex(capture->pcap, &header, &bytes)) != 1) {
        enum dls_capture_status status = DLS_CAPTURE_END;
        if (!read_again(capture, result, &status)) {
            return status;
        }
    }
    /* A pcapng file can have any 64-bit time. In this range, no calculation overflows. */
    if (header->ts.tv_sec < -MAX_SECONDS || header->ts.tv_sec > MAX_SECONDS) {
        keep_error(capture, "a packet has an impossible time");
        return DLS_CAPTURE_ERROR;
    }
    int64_t time_us = (int64_t)header->ts.tv_sec * 1000000 + header->ts.tv_usec;
    if (capture->draining && time_us > capture->drain_end_us) {
        return capture->failed ? DLS_CAPTURE_ERROR : DLS_CAPTURE_END;
    }
    if (capture->dumper != NULL) {
        pcap_dump((u_char *)capture->dumper, header, bytes);
    }
    packet->time_us = time_us;
    packet->bytes = bytes;
    packet->captured = header->caplen;
    packet->wire = header->len;
    return DLS_CAPTURE_PACKET;
}

void dls_capture_stop(struct dls_capture *capture)
{
    capture->stopped = 1;
    pcap_breakloop(capture->pcap);
}

/* Only ps_drop: ps_recv counts each packet two times on the interface "lo". */
bool dls_capture_dropped(struct dls_capture *capture, uint64_t *dropped)
{
    struct pcap_stat stat = {0};
    if (!capture->live || pcap_stats(capture->pcap, &stat) != 0) {
        return false;
    }
    *dropped = stat.ps_drop;
    return true;
}

const char *dls_capture_error(const struct dls_capture *capture)
{
    return capture->error;
}

bool dls_capture_close(struct dls_capture *capture)
{
    bool complete = true;
    if (capture->dumper != NULL) {
        bool flushed = pcap_dump_flush(capture->dumper) == 0;
        complete = flushed && ferror(pcap_dump_file(capture->dumper)) == 0;
        pcap_dump_close(capture->dumper);
    }
    pcap_close(capture->pcap);
    free(capture);
    return complete;
}
