/*
 * capture.h - the source of the packets. Only capture.c uses libpcap for it.
 *
 * After the opening, the caller does not see the kind of the source. Only UDP
 * packets with the port 1700 come out.
 */
#ifndef DLS_CAPTURE_H
#define DLS_CAPTURE_H

#include "dls/datagram.h"

#include <stddef.h>
#include <stdint.h>

#define DLS_CAPTURE_ERROR_TEXT 512

struct dls_capture;

struct dls_captured {
    int64_t time_us;      /* microseconds since 1970 */
    const uint8_t *bytes; /* valid until the next call of a function of this file */
    size_t captured;      /* number of bytes */
    size_t wire;          /* length of the frame on the network */
};

enum dls_capture_status { DLS_CAPTURE_PACKET = 0, DLS_CAPTURE_END, DLS_CAPTURE_ERROR };

/*
 * Open a capture file. If it is not possible, the result is NULL and error has
 * a text of one line, at most DLS_CAPTURE_ERROR_TEXT bytes with the final NUL.
 */
struct dls_capture *dls_capture_open_file(const char *path, char *error);

/* Argument for dls_datagram_decode(). */
enum dls_link dls_capture_link(const struct dls_capture *capture);

/* Give the next packet. After END or ERROR, there are no more packets. */
enum dls_capture_status dls_capture_next(struct dls_capture *capture, struct dls_captured *packet);

/* Text of the last error of this source, on one line. */
const char *dls_capture_error(const struct dls_capture *capture);

void dls_capture_close(struct dls_capture *capture);

#endif /* DLS_CAPTURE_H */
