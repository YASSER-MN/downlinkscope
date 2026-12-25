/*
 * display.c - the text of the options -v and -a, and the counters of the last line.
 *
 * Every text that comes from the network goes through write_quoted(): a
 * message must not control the terminal.
 */
#include "dls/display.h"

#include "dls/lorawan.h"

#include <arpa/inet.h>
#include <inttypes.h>

#define TIME_TEXT 32

/* --- One packet --------------------------------------------------------- */

/* Check the payload, then the LoRaWAN frame. FSK packets carry LoRaWAN too. */
static enum dls_packet_error check_packet(const struct dls_packet *packet,
                                          struct dls_lorawan_frame *frame)
{
    if (packet->payload_status == DLS_PAYLOAD_BAD_BASE64) {
        return DLS_PACKET_BAD_BASE64;
    }
    if (packet->payload_status != DLS_PAYLOAD_OK) {
        return DLS_PACKET_BAD_SIZE;
    }
    switch (dls_lorawan_decode(packet->payload, packet->payload_len, frame)) {
    case DLS_LORAWAN_OK:
        return DLS_PACKET_NO_ERROR;
    case DLS_LORAWAN_SHORT:
        return DLS_PACKET_LORAWAN_SHORT;
    default:
        return DLS_PACKET_LORAWAN_BAD_OPTIONS;
    }
}

static void write_lorawan(FILE *out, const struct dls_lorawan_frame *frame)
{
    static const char *const names[] = {
        [DLS_LORAWAN_JOIN_REQUEST] = "JOIN_REQUEST", [DLS_LORAWAN_JOIN_ACCEPT] = "JOIN_ACCEPT",
        [DLS_LORAWAN_UNCONF_UP] = "UNCONFIRMED_UP",  [DLS_LORAWAN_UNCONF_DOWN] = "UNCONFIRMED_DOWN",
        [DLS_LORAWAN_CONF_UP] = "CONFIRMED_UP",      [DLS_LORAWAN_CONF_DOWN] = "CONFIRMED_DOWN",
        [DLS_LORAWAN_REJOIN] = "REJOIN_REQUEST",     [DLS_LORAWAN_PROPRIETARY] = "PROPRIETARY",
    };
    fprintf(out, " lorawan=%s", names[frame->type]);
    if (!frame->is_data) {
        return;
    }
    fprintf(out, " addr=%08" PRIx32 " fcnt=%u ack=%d", frame->dev_addr, frame->f_cnt, frame->ack);
    if (frame->has_f_port) {
        fprintf(out, " port=%u", frame->f_port);
    } else {
        fputs(" port=none", out);
    }
    if (frame->f_opts_len > 0) {
        fprintf(out, " opts=%u", frame->f_opts_len);
    }
}

static void write_order_time(FILE *out, const struct dls_packet *packet)
{
    if (packet->has_tmst) {
        fprintf(out, " tmst=%" PRIu32, packet->tmst);
    } else {
        fputs(" tmst=none", out);
    }
    if (packet->imme) {
        fputs(" imme=1", out);
    }
}

static void write_radio(FILE *out, const struct dls_packet *packet)
{
    fprintf(out, " freq=%" PRIu32 ".%06" PRIu32, packet->freq_hz / 1000000,
            packet->freq_hz % 1000000);
    if (packet->modu == DLS_MODU_LORA) {
        fprintf(out, " datr=SF%uBW%u", packet->sf, packet->bw_khz);
    } else {
        fprintf(out, " datr=FSK%" PRIu32, packet->fsk_bps);
    }
    if (packet->cr != 0) {
        fprintf(out, " codr=4/%u", packet->cr);
    } else {
        fputs(" codr=?", out);
    }
}

static void write_packet(FILE *out, bool is_order, const struct dls_packet *packet,
                         enum dls_packet_error error, const struct dls_lorawan_frame *frame)
{
    static const char *const errors[DLS_PACKET_ERROR_COUNT] = {
        [DLS_PACKET_BAD_BASE64] = "payload=BAD_BASE64",
        [DLS_PACKET_BAD_SIZE] = "payload=BAD_SIZE",
        [DLS_PACKET_LORAWAN_SHORT] = "lorawan=SHORT",
        [DLS_PACKET_LORAWAN_BAD_OPTIONS] = "lorawan=BAD_OPTIONS",
    };
    write_order_time(out, packet);
    write_radio(out, packet);
    if (!is_order) {
        fprintf(out, " crc=%s", packet->crc > 0 ? "ok" : packet->crc < 0 ? "bad" : "none");
    }
    if (packet->ncrc) {
        fputs(" ncrc=1", out);
    }
    fprintf(out, " size=%u", packet->size);
    if (error == DLS_PACKET_NO_ERROR) {
        write_lorawan(out, frame);
    } else {
        fprintf(out, " %s", errors[error]);
    }
}

/* --- Parts of a line ---------------------------------------------------- */

/* The time after the first datagram. It can be negative. */
static const char *time_after_first(char *text, const struct dls_display *display, int64_t time_us)
{
    int64_t since = time_us - display->first_us;
    uint64_t size = since < 0 ? 0 - (uint64_t)since : (uint64_t)since;
    snprintf(text, TIME_TEXT, "%s%" PRIu64 ".%06" PRIu64, since < 0 ? "-" : "", size / 1000000,
             size % 1000000);
    return text;
}

/* The same, on 11 characters. */
static void write_time(FILE *out, const struct dls_display *display, int64_t time_us)
{
    char text[TIME_TEXT];
    fprintf(out, "%11s", time_after_first(text, display, time_us));
}

/* " gw=0123456789abcdef" */
static void write_gateway(FILE *out, const uint8_t *eui)
{
    fputs(" gw=", out);
    for (size_t i = 0; i < 8; i++) {
        fprintf(out, "%02x", eui[i]);
    }
}

static void write_endpoint(FILE *out, uint8_t ip_version, const uint8_t *address, uint16_t port)
{
    char text[INET6_ADDRSTRLEN] = "?";
    if (ip_version == 6) {
        inet_ntop(AF_INET6, address, text, sizeof text);
        fprintf(out, "[%s]:%u", text, port);
    } else {
        inet_ntop(AF_INET, address, text, sizeof text);
        fprintf(out, "%s:%u", text, port);
    }
}

/* " NAME SOURCE > DESTINATION" */
static void write_head(FILE *out, const char *name, const struct dls_datagram *datagram)
{
    fprintf(out, " %-9s ", name);
    write_endpoint(out, datagram->ip_version, datagram->src, datagram->src_port);
    fputs(" > ", out);
    write_endpoint(out, datagram->ip_version, datagram->dst, datagram->dst_port);
}

static void write_token(FILE *out, const struct dls_semtech_msg *msg)
{
    fprintf(out, " token=%02x%02x", msg->token[0], msg->token[1]);
    if (msg->type == DLS_PUSH_DATA || msg->type == DLS_PULL_DATA || msg->type == DLS_TX_ACK) {
        write_gateway(out, msg->eui);
    }
}

static void write_quoted(FILE *out, const char *text)
{
    fputc('"', out);
    for (; *text != '\0'; text++) {
        unsigned char byte = (unsigned char)*text;
        if (byte < 0x20 || byte > 0x7E || byte == '"' || byte == '\\') {
            fprintf(out, "\\x%02x", byte);
        } else {
            fputc(byte, out);
        }
    }
    fputc('"', out);
}

static void write_tx_ack(FILE *out, const struct dls_semtech_msg *msg)
{
    static const char *const names[] = {
        [DLS_TX_ACCEPTED] = "ACCEPTED",
        [DLS_TX_TOO_LATE] = "TOO_LATE",
        [DLS_TX_TOO_EARLY] = "TOO_EARLY",
        [DLS_TX_COLLISION_PACKET] = "COLLISION_PACKET",
        [DLS_TX_COLLISION_BEACON] = "COLLISION_BEACON",
        [DLS_TX_FREQ] = "TX_FREQ",
        [DLS_TX_POWER] = "TX_POWER",
        [DLS_TX_GPS_UNLOCKED] = "GPS_UNLOCKED",
        [DLS_TX_UNKNOWN] = "UNKNOWN",
    };
    fprintf(out, " result=%s", names[msg->tx_result]);
    if (msg->tx_warning != DLS_TX_ACCEPTED) {
        fprintf(out, " warning=%s", names[msg->tx_warning]);
    }
    if (msg->tx_result == DLS_TX_UNKNOWN || msg->tx_warning == DLS_TX_UNKNOWN) {
        fputs(" text=", out);
        write_quoted(out, msg->tx_error);
    }
}

/* --- Alarms ------------------------------------------------------------- */

static void write_alarm_start(const struct dls_display *display, int64_t time_us, const char *name,
                              const uint8_t *gateway)
{
    write_time(display->alarm_out, display, time_us);
    fprintf(display->alarm_out, " ALARM %s", name);
    write_gateway(display->alarm_out, gateway);
}

/* A correct packet of a PUSH_DATA. */
static void check_alarm(const struct dls_display *display, int64_t time_us, const uint8_t *gateway,
                        const struct dls_lorawan_frame *frame)
{
    struct dls_alarm alarm = dls_alarms_frame(display->alarms, time_us, gateway, frame);
    if (alarm.kind == DLS_ALARM_REPLAY) {
        char first[TIME_TEXT];
        write_alarm_start(display, time_us, "REPLAY", gateway);
        fprintf(display->alarm_out, " addr=%08" PRIx32 " fcnt=%u first=%s newest=%u\n",
                alarm.dev_addr, alarm.f_cnt, time_after_first(first, display, alarm.first_us),
                alarm.newest_f_cnt);
    } else if (alarm.kind == DLS_ALARM_JOIN_BURST) {
        write_alarm_start(display, time_us, "JOIN_BURST", gateway);
        fprintf(display->alarm_out, " joins=%d window=%" PRId64 "s\n", DLS_BURST_JOINS,
                DLS_BURST_US / 1000000);
    }
}

void dls_display_tx_time(const struct dls_display *display, const struct dls_txtime *txtime)
{
    for (size_t i = 0; i < txtime->n_alarms; i++) {
        const struct dls_tx_alarm *alarm = &txtime->alarms[i];
        int64_t used_ms = (alarm->used_us + 500) / 1000;
        write_alarm_start(display, alarm->time_us, "TX_TIME", alarm->gateway);
        fprintf(display->alarm_out, " band=%s used=%" PRId64 ".%03" PRId64 "s limit=%" PRId64 "s\n",
                dls_band_name(alarm->band), used_ms / 1000, used_ms % 1000,
                dls_band_limit_us(alarm->band) / 1000000);
    }
}

/* --- Datagrams ---------------------------------------------------------- */

static void count_datagram(struct dls_display *display, int64_t time_us)
{
    if (!display->started) {
        display->started = true;
        display->first_us = time_us;
    }
    display->datagrams++;
}

void dls_display_bad_frame(struct dls_display *display, int64_t time_us,
                           enum dls_datagram_status status, size_t captured)
{
    count_datagram(display, time_us);
    display->bad_frames[status]++;
    if (display->out != NULL) {
        write_time(display->out, display, time_us);
        fprintf(display->out, " MALFORMED error=%s bytes=%zu\n", dls_datagram_status_name(status),
                captured);
    }
}

/* The start of a line, the same for each packet of the message. */
static void write_message_start(const struct dls_display *display, int64_t time_us,
                                const struct dls_datagram *datagram,
                                const struct dls_semtech_msg *msg)
{
    static const char *const names[] = {
        [DLS_PUSH_DATA] = "PUSH_DATA", [DLS_PUSH_ACK] = "PUSH_ACK", [DLS_PULL_DATA] = "PULL_DATA",
        [DLS_PULL_RESP] = "PULL_RESP", [DLS_PULL_ACK] = "PULL_ACK", [DLS_TX_ACK] = "TX_ACK",
    };
    write_time(display->out, display, time_us);
    write_head(display->out, names[msg->type], datagram);
    write_token(display->out, msg);
}

static void show_packets(struct dls_display *display, int64_t time_us,
                         const struct dls_datagram *datagram, const struct dls_semtech_msg *msg)
{
    for (size_t i = 0; i < msg->n_packets; i++) {
        struct dls_lorawan_frame frame;
        enum dls_packet_error error = check_packet(&msg->packets[i], &frame);
        display->packets++;
        if (error != DLS_PACKET_NO_ERROR) {
            display->bad_packets[error]++;
        }
        if (display->out != NULL) {
            write_message_start(display, time_us, datagram, msg);
            write_packet(display->out, msg->type == DLS_PULL_RESP, &msg->packets[i], error, &frame);
            fputc('\n', display->out);
        }
        if (display->alarms != NULL && msg->type == DLS_PUSH_DATA && error == DLS_PACKET_NO_ERROR &&
            msg->packets[i].crc >= 0) {
            check_alarm(display, time_us, msg->eui, &frame);
        }
    }
}

void dls_display_message(struct dls_display *display, int64_t time_us,
                         const struct dls_datagram *datagram, enum dls_semtech_status status,
                         const struct dls_semtech_msg *msg)
{
    count_datagram(display, time_us);
    if (status != DLS_SEMTECH_OK) {
        display->bad_messages[status]++;
        if (display->out != NULL) {
            write_time(display->out, display, time_us);
            write_head(display->out, "MALFORMED", datagram);
            fprintf(display->out, " error=%s bytes=%zu\n", dls_semtech_status_name(status),
                    datagram->content_len);
        }
        return;
    }
    if (msg->n_packets > 0) {
        show_packets(display, time_us, datagram, msg);
    } else if (display->out != NULL) {
        write_message_start(display, time_us, datagram, msg);
        if (msg->type == DLS_PUSH_DATA) {
            fputs(" rxpk=0", display->out);
        } else if (msg->type == DLS_TX_ACK) {
            write_tx_ack(display->out, msg);
        }
        fputc('\n', display->out);
    }
}

/* --- Last line ---------------------------------------------------------- */

static uint64_t sum(const uint64_t *counts, size_t n)
{
    uint64_t total = 0;
    for (size_t i = 0; i < n; i++) {
        total += counts[i];
    }
    return total;
}

/* "NAME COUNT" if the count is not 0, after " (" for the first one and ", " for the next. */
static void write_error(FILE *out, const char *name, uint64_t count, bool *is_first)
{
    if (count > 0) {
        fprintf(out, "%s%s %" PRIu64, *is_first ? " (" : ", ", name, count);
        *is_first = false;
    }
}

void dls_display_last_line(const struct dls_display *display, const uint64_t *dropped, FILE *out)
{
    static const char *const packet_errors[DLS_PACKET_ERROR_COUNT] = {
        [DLS_PACKET_BAD_BASE64] = "BAD_BASE64",
        [DLS_PACKET_BAD_SIZE] = "BAD_SIZE",
        [DLS_PACKET_LORAWAN_SHORT] = "LORAWAN_SHORT",
        [DLS_PACKET_LORAWAN_BAD_OPTIONS] = "LORAWAN_BAD_OPTIONS",
    };
    const size_t n_messages = sizeof display->bad_messages / sizeof display->bad_messages[0];

    fprintf(out, "downlinkscope: %" PRIu64 " datagrams, %" PRIu64 " malformed", display->datagrams,
            sum(display->bad_frames, DLS_DATAGRAM_STATUS_COUNT) +
                sum(display->bad_messages, n_messages));
    bool is_first = true;
    for (size_t i = 0; i < DLS_DATAGRAM_STATUS_COUNT; i++) {
        write_error(out, dls_datagram_status_name((enum dls_datagram_status)i),
                    display->bad_frames[i], &is_first);
    }
    for (size_t i = 0; i < n_messages; i++) {
        write_error(out, dls_semtech_status_name((enum dls_semtech_status)i),
                    display->bad_messages[i], &is_first);
    }
    fprintf(out, "%s; %" PRIu64 " packets, %" PRIu64 " malformed", is_first ? "" : ")",
            display->packets, sum(display->bad_packets, DLS_PACKET_ERROR_COUNT));
    is_first = true;
    for (size_t i = 0; i < DLS_PACKET_ERROR_COUNT; i++) {
        write_error(out, packet_errors[i], display->bad_packets[i], &is_first);
    }
    fputs(is_first ? "" : ")", out);
    if (dropped != NULL) {
        fprintf(out, "; %" PRIu64 " dropped by the kernel", *dropped);
    }
    fputc('\n', out);
}
