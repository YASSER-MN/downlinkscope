/*
 * datagram.c - from a captured frame to the content of its UDP datagram.
 *
 * The lengths come from the headers, never from the end of the frame: Ethernet
 * fills a short frame to 60 bytes. The UDP checksum is not checked: on the
 * sender, a capture sees the packet before the network card computes it.
 */
#include "dls/datagram.h"

#include <string.h>

#define ETHERTYPE_IPV4 0x0800U
#define ETHERTYPE_IPV6 0x86DDU
#define PROTOCOL_UDP 17U
#define IPV4_MIN_HEADER 20U
#define IPV4_FRAGMENT 0x3FFFU /* the flag "more fragments" and the 13 bits of the offset */
#define IPV6_HEADER 40U
#define UDP_HEADER 8U

/* A part of the frame. */
struct view {
    const uint8_t *at;
    size_t len;
};

static uint16_t read16(const uint8_t *at)
{
    return (uint16_t)(at[0] << 8 | at[1]);
}

static size_t ipv4_header_size(const uint8_t *ip)
{
    return (size_t)(ip[0] & 0x0FU) * 4;
}

/* Check the fields that do not depend on the captured length. ip has 20 bytes or more. */
static enum dls_datagram_status check_ipv4(const uint8_t *ip)
{
    size_t header = ipv4_header_size(ip);
    if (header < IPV4_MIN_HEADER) {
        return DLS_DATAGRAM_BAD_HEADER;
    }
    if (ip[9] != PROTOCOL_UDP) {
        return DLS_DATAGRAM_NOT_UDP;
    }
    if ((read16(ip + 6) & IPV4_FRAGMENT) != 0) {
        return DLS_DATAGRAM_FRAGMENT;
    }
    return read16(ip + 2) < header ? DLS_DATAGRAM_BAD_HEADER : DLS_DATAGRAM_OK;
}

/*
 * The three readers have the same form: read the header at the start of *view,
 * then make *view the content of this header. "missing" is the status to give
 * if a length is above the captured bytes.
 */
static enum dls_datagram_status read_ipv4(struct view *view, enum dls_datagram_status missing,
                                          struct dls_datagram *out)
{
    const uint8_t *ip = view->at;
    if (view->len < IPV4_MIN_HEADER) {
        return missing;
    }
    enum dls_datagram_status status = check_ipv4(ip);
    if (status != DLS_DATAGRAM_OK) {
        return status;
    }
    size_t header = ipv4_header_size(ip);
    size_t total = read16(ip + 2);
    if (total > view->len) {
        return missing;
    }
    out->ip_version = 4;
    memcpy(out->src, ip + 12, 4);
    memcpy(out->dst, ip + 16, 4);
    *view = (struct view){ip + header, total - header};
    return DLS_DATAGRAM_OK;
}

/* The capture filter accepts UDP only directly after the header: no extension headers. */
static enum dls_datagram_status read_ipv6(struct view *view, enum dls_datagram_status missing,
                                          struct dls_datagram *out)
{
    const uint8_t *ip = view->at;
    if (view->len < IPV6_HEADER) {
        return missing;
    }
    if (ip[6] != PROTOCOL_UDP) {
        return DLS_DATAGRAM_NOT_UDP;
    }
    size_t length = read16(ip + 4);
    if (length > view->len - IPV6_HEADER) {
        return missing;
    }
    out->ip_version = 6;
    memcpy(out->src, ip + 8, 16);
    memcpy(out->dst, ip + 24, 16);
    *view = (struct view){ip + IPV6_HEADER, length};
    return DLS_DATAGRAM_OK;
}

/* The view ends at the IP length, so a UDP length above it does not agree with it. */
static enum dls_datagram_status read_udp(struct view *view, struct dls_datagram *out)
{
    const uint8_t *udp = view->at;
    if (view->len < UDP_HEADER) {
        return DLS_DATAGRAM_BAD_HEADER;
    }
    size_t length = read16(udp + 4);
    if (length < UDP_HEADER || length > view->len) {
        return DLS_DATAGRAM_BAD_HEADER;
    }
    out->src_port = read16(udp);
    out->dst_port = read16(udp + 2);
    *view = (struct view){udp + UDP_HEADER, length - UDP_HEADER};
    return DLS_DATAGRAM_OK;
}

/* Remove the link header, and give the version that it announces: 4, 6, or 0 for another one. */
static enum dls_datagram_status read_link(enum dls_link link, struct view *view,
                                          enum dls_datagram_status missing, unsigned int *version)
{
    static const struct {
        size_t size;
        size_t protocol_at;
    } headers[DLS_LINK_COUNT] = {
        [DLS_LINK_ETHERNET] = {14, 12},
        [DLS_LINK_RAW] = {0, 0},
        [DLS_LINK_SLL] = {16, 14},
        [DLS_LINK_SLL2] = {20, 0},
    };
    if ((unsigned int)link >= DLS_LINK_COUNT) {
        return DLS_DATAGRAM_NOT_UDP;
    }
    size_t size = headers[link].size;
    if (view->len <= size) { /* the version of the IP header needs one byte more */
        return missing;
    }
    *version = view->at[size] >> 4;
    if (link != DLS_LINK_RAW) {
        unsigned int protocol = read16(view->at + headers[link].protocol_at);
        unsigned int announced = protocol == ETHERTYPE_IPV4   ? 4
                                 : protocol == ETHERTYPE_IPV6 ? 6
                                                              : 0;
        *version = *version == announced ? announced : 0;
    }
    *view = (struct view){view->at + size, view->len - size};
    return DLS_DATAGRAM_OK;
}

enum dls_datagram_status dls_datagram_decode(enum dls_link link, const uint8_t *buf,
                                             size_t captured, size_t wire, struct dls_datagram *out)
{
    const enum dls_datagram_status missing =
        captured < wire ? DLS_DATAGRAM_TRUNCATED : DLS_DATAGRAM_BAD_HEADER;
    struct view view = {buf, captured};
    unsigned int version = 0;
    memset(out, 0, sizeof *out);

    enum dls_datagram_status status = read_link(link, &view, missing, &version);
    if (status != DLS_DATAGRAM_OK) {
        return status;
    }
    if (version == 4) {
        status = read_ipv4(&view, missing, out);
    } else if (version == 6) {
        status = read_ipv6(&view, missing, out);
    } else {
        status = DLS_DATAGRAM_NOT_UDP;
    }
    if (status == DLS_DATAGRAM_OK) {
        status = read_udp(&view, out);
    }
    if (status == DLS_DATAGRAM_OK) {
        out->content = view.at;
        out->content_len = view.len;
    }
    return status;
}

const char *dls_datagram_status_name(enum dls_datagram_status status)
{
    static const char *const names[DLS_DATAGRAM_STATUS_COUNT] = {
        [DLS_DATAGRAM_OK] = "OK",
        [DLS_DATAGRAM_TRUNCATED] = "TRUNCATED",
        [DLS_DATAGRAM_NOT_UDP] = "NOT_UDP",
        [DLS_DATAGRAM_FRAGMENT] = "FRAGMENT",
        [DLS_DATAGRAM_BAD_HEADER] = "BAD_HEADER",
    };
    size_t index = (size_t)status;
    return index < DLS_DATAGRAM_STATUS_COUNT ? names[index] : "?";
}
