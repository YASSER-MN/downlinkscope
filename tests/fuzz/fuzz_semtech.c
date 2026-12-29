/*
 * fuzz_semtech.c - fuzz target for the decoders (libFuzzer, "make fuzz").
 *
 * The fuzzer calls this function with many inputs. A read outside a buffer or
 * a false invariant stops the program, and the fuzzer stores the input.
 */
#include "dls/base64.h"
#include "dls/datagram.h"
#include "dls/lorawan.h"
#include "dls/semtech.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size);

static void require(bool condition, const char *text)
{
    if (!condition) {
        fprintf(stderr, "false invariant: %s\n", text);
        abort();
    }
}

static void check_base64(const uint8_t *data, size_t size)
{
    static uint8_t out[255];
    size_t out_len = 0;
    enum dls_base64_status status = dls_base64_decode(data, size, out, sizeof out, &out_len);
    require(status <= DLS_BASE64_NO_SPACE, "base64: status in range");
    require(out_len <= sizeof out, "base64: length in range");
    require(status == DLS_BASE64_OK || out_len == 0, "base64: no length with an error");
}

static void check_lorawan(const uint8_t *data, size_t size)
{
    struct dls_lorawan_frame frame;
    enum dls_lorawan_status status = dls_lorawan_decode(data, size, &frame);
    require(status <= DLS_LORAWAN_BAD_OPTIONS, "lorawan: status in range");
    if (status != DLS_LORAWAN_OK) {
        return;
    }
    require(size >= (frame.is_data ? 12U : 5U), "lorawan: minimum length");
    require(frame.type <= DLS_LORAWAN_PROPRIETARY, "lorawan: type in range");
    require(frame.f_opts_len <= 15, "lorawan: length of the options");
    require(frame.is_data || !frame.has_f_port, "lorawan: port only in a data frame");
}

static void check_modulation(const struct dls_packet *p)
{
    require(p->modu <= DLS_MODU_FSK, "packet: modulation in range");
    require(p->cr == 0 || (p->cr >= 5 && p->cr <= 8), "packet: coding rate in range");
    if (p->modu == DLS_MODU_LORA) {
        require(p->sf >= 5 && p->sf <= 12, "packet: spreading factor in range");
        require(p->bw_khz >= 1 && p->bw_khz <= 999, "packet: bandwidth in range");
    }
}

static void check_packet(const struct dls_packet *p)
{
    require(p->freq_hz > 0, "packet: frequency");
    require(p->crc >= -1 && p->crc <= 1, "packet: CRC in range");
    require(p->payload_status <= DLS_PAYLOAD_BAD_SIZE, "packet: payload status in range");
    uint8_t expected = p->payload_status == DLS_PAYLOAD_OK ? p->size : 0;
    require(p->payload_len == expected, "packet: payload length");
    check_modulation(p);
    check_lorawan(p->payload, p->payload_len);
}

static void check_message(const struct dls_semtech_msg *msg)
{
    require(msg->type <= DLS_TX_ACK, "message: type in range");
    require(msg->tx_result <= DLS_TX_UNKNOWN, "message: result in range");
    require(msg->tx_warning <= DLS_TX_UNKNOWN, "message: warning in range");
    require(memchr(msg->tx_error, '\0', sizeof msg->tx_error) != NULL, "message: final NUL");
    require(memchr(msg->tx_warn, '\0', sizeof msg->tx_warn) != NULL, "warning: final NUL");
    require(msg->n_packets <= DLS_SEMTECH_MAX_PACKETS, "message: number of packets");
    require(msg->type != DLS_PULL_RESP || msg->n_packets == 1, "message: one order");
    for (size_t i = 0; i < msg->n_packets; i++) {
        require(msg->type == DLS_PULL_RESP || msg->packets[i].has_tmst, "packet: rxpk has tmst");
        check_packet(&msg->packets[i]);
    }
}

static bool same_packet(const struct dls_packet *a, const struct dls_packet *b)
{
    bool same_radio = a->has_tmst == b->has_tmst && a->imme == b->imme && a->tmst == b->tmst &&
                      a->freq_hz == b->freq_hz && a->modu == b->modu && a->sf == b->sf &&
                      a->bw_khz == b->bw_khz && a->cr == b->cr && a->fsk_bps == b->fsk_bps;
    return same_radio && a->ncrc == b->ncrc && a->crc == b->crc && a->size == b->size &&
           a->payload_status == b->payload_status && a->payload_len == b->payload_len &&
           memcmp(a->payload, b->payload, a->payload_len) == 0;
}

static bool same_message(const struct dls_semtech_msg *a, const struct dls_semtech_msg *b)
{
    bool same = a->type == b->type && memcmp(a->token, b->token, sizeof a->token) == 0 &&
                memcmp(a->eui, b->eui, sizeof a->eui) == 0 && a->tx_result == b->tx_result &&
                a->tx_warning == b->tx_warning && strcmp(a->tx_error, b->tx_error) == 0 &&
                strcmp(a->tx_warn, b->tx_warn) == 0 && a->n_packets == b->n_packets;
    for (size_t i = 0; same && i < a->n_packets; i++) {
        same = same_packet(&a->packets[i], &b->packets[i]);
    }
    return same;
}

/* The two structures start with different bytes: a field that is not written is visible. */
static void check_semtech(const uint8_t *data, size_t size)
{
    static struct dls_semtech_msg first;
    static struct dls_semtech_msg second;
    memset(&first, 0x00, sizeof first);
    memset(&second, 0xFF, sizeof second);
    enum dls_semtech_status status = dls_semtech_decode(data, size, &first);
    require(status <= DLS_SEMTECH_TOO_MANY_PACKETS, "semtech: status in range");
    require(status == dls_semtech_decode(data, size, &second), "semtech: same status");
    if (status == DLS_SEMTECH_OK) {
        check_message(&first);
        require(same_message(&first, &second), "semtech: same result");
    }
}

/* The content must be inside the input. Then it is a message for the Semtech decoder. */
static void check_datagram(enum dls_link link, const uint8_t *data, size_t size, size_t wire)
{
    struct dls_datagram datagram;
    enum dls_datagram_status status = dls_datagram_decode(link, data, size, wire, &datagram);
    require(status < DLS_DATAGRAM_STATUS_COUNT, "datagram: status in range");
    require(wire > size || status != DLS_DATAGRAM_TRUNCATED, "datagram: truncated");
    if (status != DLS_DATAGRAM_OK) {
        return;
    }
    require(datagram.ip_version == 4 || datagram.ip_version == 6, "datagram: version");
    require(datagram.content >= data && datagram.content <= data + size, "datagram: start");
    require(datagram.content_len <= (size_t)(data + size - datagram.content), "datagram: end");
    check_semtech(datagram.content, datagram.content_len);
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    for (int link = 0; link < DLS_LINK_COUNT; link++) {
        check_datagram((enum dls_link)link, data, size, size);
        check_datagram((enum dls_link)link, data, size, size + 1);
    }
    check_base64(data, size);
    check_lorawan(data, size);
    check_semtech(data, size);
    return 0;
}
