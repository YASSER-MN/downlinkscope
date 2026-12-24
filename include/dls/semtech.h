/*
 * semtech.h - decoder for the Semtech UDP protocol, version 2.
 *
 * One UDP datagram gives one structure. The caller owns the input and the
 * structure. No field points into the input, and there is nothing to free.
 */
#ifndef DLS_SEMTECH_H
#define DLS_SEMTECH_H

#include <stddef.h>
#include <stdint.h>

#define DLS_SEMTECH_ERROR_TEXT 32 /* with the final NUL */

enum dls_semtech_status {
    DLS_SEMTECH_OK = 0,
    DLS_SEMTECH_SHORT,            /* fewer bytes than the header of the type */
    DLS_SEMTECH_BAD_VERSION,      /* not protocol version 2 */
    DLS_SEMTECH_BAD_TYPE,         /* message type above 5 */
    DLS_SEMTECH_BAD_JSON,         /* not a JSON text, or another text after it */
    DLS_SEMTECH_MISSING_FIELD,    /* a necessary JSON field is absent */
    DLS_SEMTECH_WRONG_FIELD_TYPE, /* for example a string in place of a number */
    DLS_SEMTECH_BAD_VALUE,        /* the type is correct, the value is impossible */
    DLS_SEMTECH_TOO_MANY_PACKETS  /* more packets than the structure can hold */
};

/* The values are the message types of the protocol. */
enum dls_semtech_type {
    DLS_PUSH_DATA = 0,
    DLS_PUSH_ACK,
    DLS_PULL_DATA,
    DLS_PULL_RESP,
    DLS_PULL_ACK,
    DLS_TX_ACK
};

/* Answer of the gateway to an order. DLS_TX_UNKNOWN: a code that is not in the protocol. */
enum dls_tx_result {
    DLS_TX_ACCEPTED = 0,
    DLS_TX_TOO_LATE,
    DLS_TX_TOO_EARLY,
    DLS_TX_COLLISION_PACKET,
    DLS_TX_COLLISION_BEACON,
    DLS_TX_FREQ,
    DLS_TX_POWER,
    DLS_TX_GPS_UNLOCKED,
    DLS_TX_UNKNOWN
};

struct dls_semtech_msg {
    enum dls_semtech_type type;
    uint8_t token[2]; /* as received */
    uint8_t eui[8];   /* PUSH_DATA, PULL_DATA and TX_ACK. Zero for the other types */

    /*
     * TX_ACK only. "Accepted" means "in the queue of the gateway", not
     * "transmitted". The gateway can accept an order with a warning, for
     * example TX_POWER; tx_warning is DLS_TX_ACCEPTED if there is none.
     */
    enum dls_tx_result tx_result;
    enum dls_tx_result tx_warning;
    char tx_error[DLS_SEMTECH_ERROR_TEXT]; /* text of "error", else of "warn", cut */
};

/* Decode one datagram. If the status is not OK, *out must not be used. */
enum dls_semtech_status dls_semtech_decode(const uint8_t *buf, size_t len,
                                           struct dls_semtech_msg *out);

/* Name of a status for a report, for example "BAD_JSON". Static text. */
const char *dls_semtech_status_name(enum dls_semtech_status status);

#endif /* DLS_SEMTECH_H */
