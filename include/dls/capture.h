/*
 * capture.h - the source of the packets. Only capture.c uses libpcap for it.
 *
 * After the opening, the caller does not see the kind of the source. Only UDP
 * packets with the port 1700 come out.
 */
#ifndef DLS_CAPTURE_H
#define DLS_CAPTURE_H

#include "dls/datagram.h"

#include <stdbool.h>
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

enum dls_capture_status {
    DLS_CAPTURE_PACKET = 0,
    DLS_CAPTURE_END,
    DLS_CAPTURE_STOPPED, /* a file: the stop came before its end */
    DLS_CAPTURE_ERROR
};

/*
 * Open a capture file. If it is not possible, the result is NULL and error has
 * a text of one line, at most DLS_CAPTURE_ERROR_TEXT bytes with the final NUL.
 */
struct dls_capture *dls_capture_open_file(const char *path, char *error);

/*
 * Start a capture on an interface. The errors are the same, with a second line
 * if the right to capture is missing. If the capture starts with a warning,
 * the result is not NULL and error has the text; else error is empty.
 */
struct dls_capture *dls_capture_open_live(const char *interface, char *error);

/*
 * Write each packet that dls_capture_next() gives to a new capture file. An
 * existing file is replaced. false: the reason is in dls_capture_error().
 */
bool dls_capture_write_to(struct dls_capture *capture, const char *path);

/* Argument for dls_datagram_decode(). */
enum dls_link dls_capture_link(const struct dls_capture *capture);

/*
 * Wait for the next packet and give it. After another result than PACKET, there are no more
 * packets. After a stop, a live capture gives all the packets that the kernel
 * received before, then END. It does not give a later packet. If the interface
 * disappears, it does the same, then gives ERROR. A failed write to the file of
 * dls_capture_write_to() gives END too, and dls_capture_close() reports it.
 */
enum dls_capture_status dls_capture_next(struct dls_capture *capture, struct dls_captured *packet);

/* Ask for the end of the capture. A signal handler can call it, more than one time. */
void dls_capture_stop(struct dls_capture *capture);

/* Live capture only: the number of packets that the kernel dropped. false: not known. */
bool dls_capture_dropped(struct dls_capture *capture, uint64_t *dropped);

/* Text of the last error of this source. */
const char *dls_capture_error(const struct dls_capture *capture);

/* Free everything. false: the file of dls_capture_write_to() is not complete. */
bool dls_capture_close(struct dls_capture *capture);

#endif /* DLS_CAPTURE_H */
