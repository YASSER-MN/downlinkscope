/*
 * lorawan.h - fields of a LoRaWAN 1.0 frame that are not encrypted.
 *
 * Nothing is decrypted and the MIC (the authentication code in the last 4
 * bytes) is not checked: the tool has no keys.
 */
#ifndef DLS_LORAWAN_H
#define DLS_LORAWAN_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum dls_lorawan_status {
    DLS_LORAWAN_OK = 0,
    DLS_LORAWAN_SHORT,      /* fewer than 12 bytes for a data frame, 5 for the other types */
    DLS_LORAWAN_BAD_OPTIONS /* the options (FOpts) do not fit in the frame */
};

/* Message type: the 3 high bits of the first byte (MHDR). */
enum dls_lorawan_type {
    DLS_LORAWAN_JOIN_REQUEST = 0,
    DLS_LORAWAN_JOIN_ACCEPT,
    DLS_LORAWAN_UNCONF_UP,
    DLS_LORAWAN_UNCONF_DOWN,
    DLS_LORAWAN_CONF_UP,
    DLS_LORAWAN_CONF_DOWN,
    DLS_LORAWAN_REJOIN,
    DLS_LORAWAN_PROPRIETARY
};

struct dls_lorawan_frame {
    enum dls_lorawan_type type;
    bool is_data; /* types 2 to 5. If false, all the next fields are 0 */
    uint32_t dev_addr;
    bool ack;
    uint16_t f_cnt; /* the 16 low bits of the counter: the frame has no more */
    uint8_t f_opts_len;
    bool has_f_port;
    uint8_t f_port;
    uint8_t mic[4]; /* as received. Not checked: it only shows that two frames are equal */
};

/* Decode one frame. If the status is not OK, *out must not be used. */
enum dls_lorawan_status dls_lorawan_decode(const uint8_t *buf, size_t len,
                                           struct dls_lorawan_frame *out);

#endif /* DLS_LORAWAN_H */
