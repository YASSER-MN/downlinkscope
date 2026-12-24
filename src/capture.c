/*
 * capture.c - the source of the packets, with libpcap.
 */
#include "dls/capture.h"

#include <errno.h>
#include <pcap/pcap.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FILTER "udp port 1700"

struct dls_capture {
    pcap_t *pcap;
    enum dls_link link;
    char error[PCAP_ERRBUF_SIZE];
};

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
        snprintf(capture->error, sizeof capture->error, "%s", pcap_geterr(capture->pcap));
        return false;
    }
    int result = pcap_setfilter(capture->pcap, &program);
    pcap_freecode(&program);
    if (result != 0) {
        snprintf(capture->error, sizeof capture->error, "%s", pcap_geterr(capture->pcap));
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

enum dls_link dls_capture_link(const struct dls_capture *capture)
{
    return capture->link;
}

enum dls_capture_status dls_capture_next(struct dls_capture *capture, struct dls_captured *packet)
{
    struct pcap_pkthdr *header = NULL;
    const u_char *bytes = NULL;
    int result = pcap_next_ex(capture->pcap, &header, &bytes);
    if (result == PCAP_ERROR_BREAK) {
        return DLS_CAPTURE_END;
    }
    if (result != 1) {
        snprintf(capture->error, sizeof capture->error, "%s", pcap_geterr(capture->pcap));
        return DLS_CAPTURE_ERROR;
    }
    packet->time_us = (int64_t)header->ts.tv_sec * 1000000 + header->ts.tv_usec;
    packet->bytes = bytes;
    packet->captured = header->caplen;
    packet->wire = header->len;
    return DLS_CAPTURE_PACKET;
}

const char *dls_capture_error(const struct dls_capture *capture)
{
    return capture->error;
}

void dls_capture_close(struct dls_capture *capture)
{
    pcap_close(capture->pcap);
    free(capture);
}
