/*
 * semtech.h - decoder for the Semtech UDP protocol, version 2.
 *
 * One UDP datagram gives one structure. The caller owns the input and the
 * structure. No field points into the input, and there is nothing to free.
 */
#ifndef DLS_SEMTECH_H
#define DLS_SEMTECH_H

#include "dls/group.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DLS_SEMTECH_ERROR_TEXT 32 /* with the final NUL */
#define DLS_SEMTECH_MAX_PACKETS 255
#define DLS_SEMTECH_MAX_PAYLOAD 255

enum dls_semtech_status {
    DLS_SEMTECH_OK = 0,
    DLS_SEMTECH_SHORT,            /* fewer bytes than the header of the type */
    DLS_SEMTECH_BAD_VERSION,      /* not protocol version 2 */
    DLS_SEMTECH_BAD_TYPE,         /* message type above 5 */
    DLS_SEMTECH_BAD_JSON,         /* not a JSON text, or another text after it */
    DLS_SEMTECH_MISSING_FIELD,    /* a necessary JSON field is absent */
    DLS_SEMTECH_WRONG_FIELD_TYPE, /* for example a string in place of a number */
    DLS_SEMTECH_BAD_VALUE,        /* the type is correct, the value is impossible */
    DLS_SEMTECH_TOO_MANY_PACKETS, /* more packets than the structure can hold */
    DLS_SEMTECH_NO_MEMORY,        /* the computer has no memory: the datagram can be correct */
    DLS_SEMTECH_STATUS_COUNT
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

enum dls_modulation { DLS_MODU_LORA = 0, DLS_MODU_FSK };

enum dls_payload_status {
    DLS_PAYLOAD_OK = 0,
    DLS_PAYLOAD_BAD_BASE64, /* "data" is not standard base64 */
    DLS_PAYLOAD_BAD_SIZE    /* "size" is not the length of "data", or "data" is above 255 bytes */
};

/*
 * One received packet (rxpk) or one order (txpk). A bad payload does not refuse
 * the datagram: the caller must read payload_status and count the bad ones.
 */
struct dls_packet {
    bool has_tmst; /* always true for rxpk */
    bool imme;     /* txpk: transmit immediately */
    bool ncrc;     /* txpk: transmit without the CRC of the radio */
    uint32_t tmst; /* concentrator time in microseconds, see tmst.h */
    uint32_t freq_hz;
    enum dls_modulation modu;
    uint8_t sf;       /* LORA: spreading factor, 5 to 12 */
    uint16_t bw_khz;  /* LORA: bandwidth */
    uint8_t cr;       /* LORA: 5 to 8 for the coding rates 4/5 to 4/8. 0: not known */
    uint32_t fsk_bps; /* FSK: bits for each second */
    int8_t crc;       /* rxpk: 1 = correct, -1 = wrong, 0 = no CRC or not known */
    uint8_t size;     /* the field "size" */
    enum dls_payload_status payload_status;
    uint8_t payload_len; /* equal to size, or 0 if payload_status is not OK */
    uint8_t payload[DLS_SEMTECH_MAX_PAYLOAD];
};

/* About 70 kilobytes: use one structure again, do not make one for each datagram. */
struct dls_semtech_msg {
    enum dls_semtech_type type;
    uint8_t token[2];              /* as received */
    uint8_t eui[DLS_GATEWAY_SIZE]; /* PUSH_DATA, PULL_DATA and TX_ACK. Zero for the other types */

    /*
     * TX_ACK only. "Accepted" means "in the queue of the gateway", not
     * "transmitted". The gateway can accept an order with a warning, for
     * example TX_POWER; tx_warning is DLS_TX_ACCEPTED if there is none.
     */
    enum dls_tx_result tx_result;
    enum dls_tx_result tx_warning;
    char tx_error[DLS_SEMTECH_ERROR_TEXT]; /* the text of "error", cut */
    char tx_warn[DLS_SEMTECH_ERROR_TEXT];  /* the text of "warn", cut */

    /*
     * PUSH_DATA only: the report of the gateway ("stat"). txnb is the number of
     * packets that it transmitted since the last report. A txnb that is not an
     * integer of 32 bits is the same as no txnb.
     */
    bool has_stat;
    bool has_txnb;
    uint32_t txnb;

    /* PUSH_DATA: 0 or more packets. PULL_RESP: 1 order. Other types: 0. */
    uint16_t n_packets;
    struct dls_packet packets[DLS_SEMTECH_MAX_PACKETS];
};

/* Decode one datagram. If the status is not OK, *out must not be used. */
enum dls_semtech_status dls_semtech_decode(const uint8_t *buf, size_t len,
                                           struct dls_semtech_msg *out);

/* Name of a status for a report, for example "BAD_JSON". Static text. */
const char *dls_semtech_status_name(enum dls_semtech_status status);

#endif /* DLS_SEMTECH_H */
