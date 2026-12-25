/*
 * lorawan.c - fields of a LoRaWAN 1.0 frame that are not encrypted.
 *
 * Data frame: MHDR (1), DevAddr (4), FCtrl (1), FCnt (2), FOpts (0 to 15),
 * then FPort (1) and an encrypted payload if there is one, then MIC (4).
 */
#include "dls/lorawan.h"

#include <string.h>

#define MIC_SIZE 4U
#define MIN_FRAME (1U + MIC_SIZE)
#define DATA_HEADER 8U /* MHDR, DevAddr, FCtrl, FCnt */
#define FCTRL_ACK 0x20U
#define FCTRL_OPTIONS 0x0FU

static bool is_data_type(enum dls_lorawan_type type)
{
    return type >= DLS_LORAWAN_UNCONF_UP && type <= DLS_LORAWAN_CONF_DOWN;
}

/* DevAddr and FCnt are little-endian. */
static enum dls_lorawan_status decode_data(const uint8_t *buf, size_t len,
                                           struct dls_lorawan_frame *out)
{
    if (len < DATA_HEADER + MIC_SIZE) {
        return DLS_LORAWAN_SHORT;
    }
    out->dev_addr =
        (uint32_t)buf[1] | (uint32_t)buf[2] << 8 | (uint32_t)buf[3] << 16 | (uint32_t)buf[4] << 24;
    out->ack = (buf[5] & FCTRL_ACK) != 0;
    out->f_opts_len = buf[5] & FCTRL_OPTIONS;
    out->f_cnt = (uint16_t)(buf[6] | buf[7] << 8);

    size_t port_at = DATA_HEADER + out->f_opts_len;
    size_t mic_at = len - MIC_SIZE;
    if (port_at > mic_at) {
        return DLS_LORAWAN_BAD_OPTIONS;
    }
    if (port_at < mic_at) {
        out->has_f_port = true;
        out->f_port = buf[port_at];
    }
    memcpy(out->mic, buf + mic_at, sizeof out->mic);
    return DLS_LORAWAN_OK;
}

enum dls_lorawan_status dls_lorawan_decode(const uint8_t *buf, size_t len,
                                           struct dls_lorawan_frame *out)
{
    *out = (struct dls_lorawan_frame){0};
    if (len < MIN_FRAME) {
        return DLS_LORAWAN_SHORT;
    }
    out->type = (enum dls_lorawan_type)(buf[0] >> 5);
    out->is_data = is_data_type(out->type);
    return out->is_data ? decode_data(buf, len, out) : DLS_LORAWAN_OK;
}
