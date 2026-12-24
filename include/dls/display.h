/*
 * display.h - the text of the option -v, and the counters of the last line.
 *
 * The text is defined in docs/spec/SPEC.md, section 8. The functions write to
 * the FILE of the caller. The caller must check it for write errors.
 */
#ifndef DLS_DISPLAY_H
#define DLS_DISPLAY_H

#include "dls/datagram.h"
#include "dls/semtech.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

/* What can be wrong in one packet of a valid message. */
enum dls_packet_error {
    DLS_PACKET_BAD_BASE64 = 0,
    DLS_PACKET_BAD_SIZE,
    DLS_PACKET_LORAWAN_SHORT,
    DLS_PACKET_LORAWAN_BAD_OPTIONS,
    DLS_PACKET_NO_ERROR /* the last one: its value is the number of errors */
};
#define DLS_PACKET_ERROR_COUNT DLS_PACKET_NO_ERROR

/* Start value: {.out = FILE, or NULL to count without a text}. */
struct dls_display {
    FILE *out;
    bool started;
    int64_t first_us; /* time of the first datagram */
    uint64_t datagrams;
    uint64_t bad_frames[DLS_DATAGRAM_STATUS_COUNT];
    uint64_t bad_messages[DLS_SEMTECH_TOO_MANY_PACKETS + 1];
    uint64_t packets;
    uint64_t bad_packets[DLS_PACKET_ERROR_COUNT];
};

/* A frame that dls_datagram_decode() refused. The times are microseconds. */
void dls_display_bad_frame(struct dls_display *display, int64_t time_us,
                           enum dls_datagram_status status, size_t captured);

/* The result of dls_semtech_decode() for one datagram. msg is read only if status is OK. */
void dls_display_message(struct dls_display *display, int64_t time_us,
                         const struct dls_datagram *datagram, enum dls_semtech_status status,
                         const struct dls_semtech_msg *msg);

/* The last line. dropped: packets that the kernel dropped, or NULL for a file. */
void dls_display_last_line(const struct dls_display *display, const uint64_t *dropped, FILE *out);

#endif /* DLS_DISPLAY_H */
