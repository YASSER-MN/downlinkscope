/*
 * report.c - the CSV file (option -o), the indicators (option -s, with -a too) and the
 * delays (option -d).
 *
 * The numbers are calculated without "double": the texts are exact.
 */
#include "dls/report.h"

#include "dls/delays.h"
#include "dls/tmst.h"
#include "dls/txnb.h"

#include <ctype.h>
#include <inttypes.h>
#include <stdlib.h>

#define NUMBER_TEXT 32

/* Microseconds as seconds with 6 decimals, or as milliseconds with 3. */
static const char *decimal(char *text, int64_t value_us, uint64_t unit, int decimals)
{
    uint64_t size = value_us < 0 ? 0 - (uint64_t)value_us : (uint64_t)value_us;
    snprintf(text, NUMBER_TEXT, "%s%" PRIu64 ".%0*" PRIu64, value_us < 0 ? "-" : "", size / unit,
             decimals, size % unit);
    return text;
}

static const char *milliseconds(char *text, int64_t value_us)
{
    return decimal(text, value_us, 1000, 3);
}

/* The order that counts for this window, or NULL. */
static const struct dls_order *order_of(const struct dls_linker *linker,
                                        const struct dls_uplink *uplink, enum dls_window window)
{
    uint32_t index = uplink->order[window];
    return index != DLS_NO_INDEX ? &linker->orders[index] : NULL;
}

/* --- CSV file ----------------------------------------------------------- */

/* The program never calls setlocale(), so isalnum() knows only the ASCII letters and digits. */
static bool is_plain(char c)
{
    return isalnum((unsigned char)c) || c == ' ' || c == '_' || c == '.';
}

/* A text of the network cannot end the column, and cannot start a formula. */
static void write_escaped(FILE *out, const char *text)
{
    for (; *text != '\0'; text++) {
        if (is_plain(*text)) {
            fputc(*text, out);
        } else {
            fprintf(out, "\\x%02x", (unsigned char)*text);
        }
    }
}

static void write_answer(FILE *out, const struct dls_order *order)
{
    if (!order->answered) {
        fputs("NO_TX_ACK", out);
    } else if (order->result != DLS_TX_ACCEPTED) {
        write_escaped(out, order->text);
    } else if (order->warning != DLS_TX_ACCEPTED) {
        fputs("warn:", out);
        write_escaped(out, order->text);
    } else {
        fputs("NONE", out);
    }
}

static void write_gateway(FILE *out, const uint8_t *gateway)
{
    for (size_t i = 0; i < 8; i++) {
        fprintf(out, "%02x", gateway[i]);
    }
}

/* "arrival,margin,answer," */
static void write_order(FILE *out, const struct dls_linker *linker, const struct dls_order *order)
{
    char arrival[NUMBER_TEXT];
    char margin[NUMBER_TEXT];
    if (order == NULL) {
        fputs(",,,", out);
        return;
    }
    fprintf(out, "%s,%s,", milliseconds(arrival, dls_order_arrival(linker, order)),
            milliseconds(margin, dls_order_margin(linker, order)));
    write_answer(out, order);
    fputc(',', out);
}

/* The columns "time_s" to "size". */
static void write_uplink(FILE *out, const struct dls_linker *linker,
                         const struct dls_uplink *uplink)
{
    char text[NUMBER_TEXT];
    fprintf(out, "%s,", decimal(text, uplink->time_us - linker->first_us, DLS_US_PER_S, 6));
    write_gateway(out, uplink->gateway);
    fprintf(out, ",%08" PRIx32 ",%u,%d,%" PRIu32 ",%s,", uplink->dev_addr, uplink->f_cnt,
            uplink->confirmed, uplink->tmst, decimal(text, uplink->freq_hz, 1000000, 6));
    if (uplink->modu == DLS_MODU_LORA) {
        fprintf(out, "SF%uBW%u", uplink->sf, uplink->bw_khz);
    } else {
        fprintf(out, "FSK%" PRIu32, uplink->fsk_bps);
    }
    fprintf(out, ",%u,", uplink->size);
}

/*
 * The order that gives the class RX1 or RX2 was accepted, but the radio was busy.
 * A copy has such an order too, so the orders decide, and not the class.
 */
static bool met_busy_radio(const struct dls_linker *linker, const struct dls_uplink *uplink)
{
    const struct dls_order *order = order_of(linker, uplink, DLS_WINDOW_RX1);
    if (order == NULL || !dls_order_accepted(order)) {
        order = order_of(linker, uplink, DLS_WINDOW_RX2);
    }
    return order != NULL && order->radio_busy; /* only an accepted order can meet a busy radio */
}

static const char *const class_names[DLS_CLASS_COUNT] = {
    [DLS_CLASS_RX1] = "RX1",           [DLS_CLASS_RX2] = "RX2",   [DLS_CLASS_LOST] = "LOST",
    [DLS_CLASS_NO_ORDER] = "NO_ORDER", [DLS_CLASS_COPY] = "COPY",
};

void dls_report_csv(const struct dls_linker *linker, FILE *out)
{
    char lead_time[NUMBER_TEXT];
    milliseconds(lead_time, linker->lead_time_us);
    fputs("time_s,gateway,dev_addr,f_cnt,confirmed,tmst,freq_mhz,datr,size,class,complete,"
          "rx1_arrival_ms,rx1_margin_ms,rx1_answer,rx2_arrival_ms,rx2_margin_ms,rx2_answer,"
          "radio_busy,m_ms,rx1_delay_s\n",
          out);
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        const struct dls_uplink *uplink = &linker->uplinks[i];
        write_uplink(out, linker, uplink);
        fprintf(out, "%s,%d,", class_names[uplink->class], !uplink->open);
        write_order(out, linker, order_of(linker, uplink, DLS_WINDOW_RX1));
        write_order(out, linker, order_of(linker, uplink, DLS_WINDOW_RX2));
        fprintf(out, "%d,%s,%" PRIu32 "\n", met_busy_radio(linker, uplink), lead_time,
                linker->rx1_delay_us / DLS_US_PER_S);
    }
}

/* --- Indicators: classes ------------------------------------------------ */

/* One decimal, a half is rounded up. "-" for 0 of 0. */
static const char *rate(char *text, uint64_t count, uint64_t total)
{
    if (total == 0) {
        return "-";
    }
    uint64_t tenths = (2000 * count + total) / (2 * total);
    snprintf(text, NUMBER_TEXT, "%" PRIu64 ".%" PRIu64, tenths / 10, tenths % 10);
    return text;
}

/* The lines count frames: a copy counts only in "Uplinks" and in its own line. */
static void write_classes(FILE *out, const struct dls_linker *linker)
{
    char text[NUMBER_TEXT];
    uint64_t counts[DLS_CLASS_COUNT] = {0};
    uint64_t confirmed = 0;
    uint64_t open = 0;
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        const struct dls_uplink *uplink = &linker->uplinks[i];
        if (uplink->confirmed && uplink->class == DLS_CLASS_COPY) {
            counts[DLS_CLASS_COPY]++;
        } else if (uplink->confirmed) {
            confirmed++;
            open += uplink->open ? 1 : 0;
            counts[uplink->class] += uplink->open ? 0 : 1;
        }
    }
    fprintf(out, "Uplinks: %zu, confirmed: %" PRIu64 ", open at the end: %" PRIu64 "\n\n",
            linker->n_uplinks, confirmed, open);
    fprintf(out, "Confirmed uplinks (R = %" PRIu32 " s, m = %s ms)\n",
            linker->rx1_delay_us / DLS_US_PER_S, milliseconds(text, linker->lead_time_us));
    for (size_t i = 0; i < DLS_CLASS_COPY; i++) {
        fprintf(out, "  %-22s%8" PRIu64 " %6s %%\n", class_names[i], counts[i],
                rate(text, counts[i], confirmed - open));
    }
    if (counts[DLS_CLASS_COPY] > 0) {
        fprintf(out, "  %-22s%8" PRIu64 "\n", class_names[DLS_CLASS_COPY], counts[DLS_CLASS_COPY]);
    }
}

/* --- Indicators: answers ------------------------------------------------ */

/* The lines of the text, in this order. */
enum answer_line {
    LINE_NONE = 0,
    LINE_WARNING,
    LINE_TOO_LATE,
    LINE_TOO_EARLY,
    LINE_COLLISION_PACKET,
    LINE_COLLISION_BEACON,
    LINE_TX_FREQ,
    LINE_TX_POWER,
    LINE_GPS_UNLOCKED,
    LINE_ANOTHER_TEXT,
    LINE_NO_TX_ACK,
    LINE_COUNT
};

static enum answer_line line_of(const struct dls_order *order)
{
    static const enum answer_line lines[] = {
        [DLS_TX_ACCEPTED] = LINE_NONE,
        [DLS_TX_TOO_LATE] = LINE_TOO_LATE,
        [DLS_TX_TOO_EARLY] = LINE_TOO_EARLY,
        [DLS_TX_COLLISION_PACKET] = LINE_COLLISION_PACKET,
        [DLS_TX_COLLISION_BEACON] = LINE_COLLISION_BEACON,
        [DLS_TX_FREQ] = LINE_TX_FREQ,
        [DLS_TX_POWER] = LINE_TX_POWER,
        [DLS_TX_GPS_UNLOCKED] = LINE_GPS_UNLOCKED,
        [DLS_TX_UNKNOWN] = LINE_ANOTHER_TEXT,
    };
    if (!order->answered) {
        return LINE_NO_TX_ACK;
    }
    if (order->result == DLS_TX_ACCEPTED && order->warning != DLS_TX_ACCEPTED) {
        return LINE_WARNING;
    }
    return lines[order->result];
}

static void write_answers(FILE *out, const struct dls_linker *linker)
{
    static const char *const names[LINE_COUNT] = {
        [LINE_NONE] = "NONE",
        [LINE_WARNING] = "NONE with a warning",
        [LINE_TOO_LATE] = "TOO_LATE",
        [LINE_TOO_EARLY] = "TOO_EARLY",
        [LINE_COLLISION_PACKET] = "COLLISION_PACKET",
        [LINE_COLLISION_BEACON] = "COLLISION_BEACON",
        [LINE_TX_FREQ] = "TX_FREQ",
        [LINE_TX_POWER] = "TX_POWER",
        [LINE_GPS_UNLOCKED] = "GPS_UNLOCKED",
        [LINE_ANOTHER_TEXT] = "another text",
        [LINE_NO_TX_ACK] = "no TX_ACK",
    };
    uint64_t counts[LINE_COUNT] = {0};
    for (size_t i = 0; i < linker->n_orders; i++) {
        counts[line_of(&linker->orders[i])]++;
    }
    fputs("\nAnswers to the orders\n", out);
    for (size_t i = 0; i < LINE_COUNT; i++) {
        fprintf(out, "  %-22s%8" PRIu64 "\n", names[i], counts[i]);
    }
}

/* --- Indicators: margins ------------------------------------------------ */

/* The five values, or five times "-". */
static void write_spread(FILE *out, const struct dls_spread *spread)
{
    for (size_t i = 0; i < DLS_SPREAD_VALUES; i++) {
        char text[NUMBER_TEXT] = "-";
        if (spread->count > 0) {
            milliseconds(text, spread->values_us[i]);
        }
        fprintf(out, "%11s", text);
    }
    fputc('\n', out);
}

/* The orders that count. The array has place for one value of each uplink. */
static void write_margins(FILE *out, const struct dls_linker *linker, enum dls_window window,
                          int64_t *margins)
{
    size_t count = 0;
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        const struct dls_order *order = order_of(linker, &linker->uplinks[i], window);
        if (order != NULL) {
            margins[count++] = dls_order_margin(linker, order);
        }
    }
    struct dls_spread spread = dls_spread_of(margins, count);
    fprintf(out, "  %-4s%10zu", window == DLS_WINDOW_RX1 ? "RX1" : "RX2", count);
    write_spread(out, &spread);
}

/* --- Indicators: checks ------------------------------------------------- */

/* The margin says something about these answers only. */
static bool has_time_answer(const struct dls_order *order)
{
    return order->answered &&
           (order->result == DLS_TX_ACCEPTED || order->result == DLS_TX_TOO_LATE ||
            order->result == DLS_TX_TOO_EARLY);
}

static void write_sign(FILE *out, const struct dls_linker *linker)
{
    uint64_t total = 0;
    uint64_t equal = 0;
    for (size_t i = 0; i < linker->n_uplinks * DLS_WINDOW_COUNT; i++) {
        uint32_t index = linker->uplinks[i / DLS_WINDOW_COUNT].order[i % DLS_WINDOW_COUNT];
        if (index != DLS_NO_INDEX && has_time_answer(&linker->orders[index])) {
            const struct dls_order *order = &linker->orders[index];
            total++;
            equal += dls_order_accepted(order) == (dls_order_margin(linker, order) > 0) ? 1 : 0;
        }
    }
    fprintf(out, "\nSign of the margin equal to the answer: %" PRIu64 " of %" PRIu64 "\n", equal,
            total);
}

static void write_not_used(FILE *out, const struct dls_linker *linker)
{
    uint64_t busy = 0;
    for (size_t i = 0; i < linker->n_orders; i++) {
        busy += linker->orders[i].radio_busy ? 1 : 0;
    }
    fprintf(out, "Accepted orders with a busy radio: %" PRIu64 "\n", busy);
    fprintf(out,
            "Not used: %" PRIu64 " packets with a bad CRC, %" PRIu64
            " packets that are not uplink data, %" PRIu64 " orders without an uplink, %" PRIu64
            " TX_ACK without an order\n",
            linker->bad_crc, linker->not_uplink, linker->orders_without_uplink,
            linker->answers_without_order);
}

/* --- Indicators: orders that the gateway transmitted --------------------- */

static void write_transmitted(FILE *out, const struct dls_transmitted *lines, size_t count)
{
    if (count == 0) {
        return;
    }
    fputs("\nOrders that the gateway transmitted (txnb)\n", out);
    fprintf(out, "  %-16s%11s%13s%10s%10s%12s\n", "gateway", "reports", "period_s", "accepted",
            "txnb", "difference");
    for (size_t i = 0; i < count; i++) {
        const struct dls_transmitted *line = &lines[i];
        char period[NUMBER_TEXT];
        fputs("  ", out);
        write_gateway(out, line->gateway);
        fprintf(out, "%11zu%13s%10" PRIu64 "%10" PRIu64 "%12" PRId64 "\n", line->reports,
                decimal(period, line->last_us - line->first_us, DLS_US_PER_S, 6), line->accepted,
                line->txnb, (int64_t)line->accepted - (int64_t)line->txnb);
    }
}

bool dls_report_summary(const struct dls_linker *linker, FILE *out)
{
    struct dls_transmitted *transmitted = NULL;
    size_t n_transmitted = 0;
    /* One more element: an allocation of 0 bytes can give NULL. */
    int64_t *margins = reallocarray(NULL, linker->n_uplinks + 1, sizeof *margins);
    if (margins == NULL || !dls_transmitted_list(linker, &transmitted, &n_transmitted)) {
        free(margins);
        return false;
    }
    write_classes(out, linker);
    write_answers(out, linker);
    fputs("\nMargin of the orders in ms\n", out);
    fprintf(out, "  %-4s%10s%11s%11s%11s%11s%11s\n", "", "orders", "min", "5 %", "50 %", "95 %",
            "max");
    write_margins(out, linker, DLS_WINDOW_RX1, margins);
    write_margins(out, linker, DLS_WINDOW_RX2, margins);
    write_sign(out, linker);
    write_not_used(out, linker);
    write_transmitted(out, transmitted, n_transmitted);
    free(margins);
    free(transmitted);
    return true;
}

/* --- Indicators: alarms -------------------------------------------------- */

void dls_report_alarms(const struct dls_alarms *alarms, const struct dls_txtime *txtime, FILE *out)
{
    fprintf(out, "\nAlarms: REPLAY %" PRIu64 ", JOIN_BURST %" PRIu64 ", TX_TIME %zu\n",
            alarms->replays, alarms->bursts, txtime->n_alarms);
    fputs("Highest transmit time in one hour\n", out);
    for (size_t i = 0; i < DLS_BAND_COUNT; i++) {
        enum dls_band band = (enum dls_band)i;
        char name[NUMBER_TEXT];
        char used[NUMBER_TEXT];
        snprintf(name, sizeof name, "%s MHz", dls_band_name(band));
        int64_t used_ms = (txtime->highest_us[i] + 500) / 1000;
        fprintf(out, "  %-16s%10s s of %3" PRId64 " s\n", name, decimal(used, used_ms, 1000, 3),
                dls_band_limit_us(band) / DLS_US_PER_S);
    }
}

/* --- Delays ------------------------------------------------------------- */

static void write_gateway_delays(FILE *out, const struct dls_gateway_delays *gateway)
{
    char rx1[NUMBER_TEXT];
    char rx2[NUMBER_TEXT];
    fputs("Gateway ", out);
    write_gateway(out, gateway->gateway);
    fprintf(out, ": %zu uplinks, %zu with a round trip, %zu with an order\n", gateway->uplinks,
            gateway->round_trip.count, gateway->with_order);
    fprintf(out, "  %-17s%11s%11s%11s%11s%11s\n", "", "min", "5 %", "50 %", "95 %", "max");
    fprintf(out, "  %-17s", "Round trip in ms");
    write_spread(out, &gateway->round_trip);
    fprintf(out, "  %-17s", "Server in ms");
    write_spread(out, &gateway->server);
    if (gateway->server.count == 0) {
        fputs("  No time of the server: no limit\n\n", out);
        return;
    }
    fprintf(out, "  RX1 in time up to a round trip of %s ms, RX2 up to %s ms\n\n",
            milliseconds(rx1, gateway->rx1_limit_us), milliseconds(rx2, gateway->rx2_limit_us));
}

static void write_frames(FILE *out, const struct dls_delays *delays)
{
    fprintf(out, "Frames of several gateways: %zu, answer through ", delays->frames);
    for (size_t i = 0; i < delays->n_gateways; i++) {
        fputs(i > 0 ? ", " : "", out);
        write_gateway(out, delays->gateways[i].gateway);
        fprintf(out, ": %zu", delays->gateways[i].answers);
    }
    fprintf(out, "\nLOST: %zu, in time through another gateway: %zu\n", delays->lost,
            delays->in_time);
}

bool dls_report_delays(const struct dls_linker *linker, bool after_summary, FILE *out)
{
    struct dls_delays delays;
    if (!dls_delays_calculate(linker, &delays)) {
        return false;
    }
    if (after_summary && delays.n_gateways > 0) {
        fputc('\n', out);
    }
    for (size_t i = 0; i < delays.n_gateways; i++) {
        write_gateway_delays(out, &delays.gateways[i]);
    }
    if (delays.frames > 0) {
        write_frames(out, &delays);
    }
    dls_delays_free(&delays);
    return true;
}
