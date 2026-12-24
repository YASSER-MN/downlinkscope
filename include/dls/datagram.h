/*
 * datagram.h - from a captured frame to the content of its UDP datagram.
 *
 * Pure function: no I/O and no memory allocation. The checksums are not
 * checked, see datagram.c.
 */
#ifndef DLS_DATAGRAM_H
#define DLS_DATAGRAM_H

#include <stddef.h>
#include <stdint.h>

/* Kind of the header before the IP header. */
enum dls_link {
    DLS_LINK_ETHERNET = 0,
    DLS_LINK_RAW,  /* no header: the frame starts with the IP header */
    DLS_LINK_SLL,  /* Linux "cooked" header, version 1 */
    DLS_LINK_SLL2, /* Linux "cooked" header, version 2 */
    DLS_LINK_COUNT
};

enum dls_datagram_status {
    DLS_DATAGRAM_OK = 0,
    DLS_DATAGRAM_TRUNCATED,  /* the capture kept fewer bytes than the headers announce */
    DLS_DATAGRAM_NOT_UDP,    /* not IPv4 or IPv6 with UDP directly after it */
    DLS_DATAGRAM_FRAGMENT,   /* a part of an IPv4 datagram */
    DLS_DATAGRAM_BAD_HEADER, /* lengths that do not agree */
    DLS_DATAGRAM_STATUS_COUNT
};

struct dls_datagram {
    uint8_t ip_version; /* 4 or 6 */
    uint8_t src[16];    /* network byte order. IPv4 uses the first 4 bytes */
    uint8_t dst[16];
    uint16_t src_port;
    uint16_t dst_port;
    const uint8_t *content; /* points into the frame, content_len bytes */
    size_t content_len;
};

/*
 * Decode one frame. "captured" is the number of bytes in buf, "wire" is the
 * length of the frame on the network. *out is valid as long as buf is. If the
 * status is not OK, *out must not be used.
 */
enum dls_datagram_status dls_datagram_decode(enum dls_link link, const uint8_t *buf,
                                             size_t captured, size_t wire,
                                             struct dls_datagram *out);

/* Name of a status for a report, for example "BAD_HEADER". Static text. */
const char *dls_datagram_status_name(enum dls_datagram_status status);

#endif /* DLS_DATAGRAM_H */
