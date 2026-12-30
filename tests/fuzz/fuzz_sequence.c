/*
 * fuzz_sequence.c - fuzz target for the linker, the report and the alarms (libFuzzer).
 *
 * The input is a sequence of datagrams. Before each one, 2 bytes: the 4 high
 * bits select the time after the datagram before it, and the 12 low bits give
 * the length. The direction comes from the type of the message. The length of the
 * complete input selects R (1 s or 5 s), and if the program writes the text of -v.
 */
#include "dls/delays.h"
#include "dls/display.h"
#include "dls/link.h"
#include "dls/report.h"
#include "dls/txnb.h"
#include "dls/txtime.h"

#include <stdio.h>
#include <stdlib.h>

#define MAX_AGE_US (INT64_C(1) << 31)

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size);

static void require(bool condition, const char *text)
{
    if (!condition) {
        fprintf(stderr, "false invariant: %s\n", text);
        abort();
    }
}

/* The limits of section 9 and the values beside them. The clock can go back. */
static int64_t time_step(unsigned int index)
{
    static const int64_t steps[16] = {0,
                                      1,
                                      10,
                                      15000,
                                      300000,
                                      957499,
                                      957500,
                                      1000000,
                                      2000000,
                                      10000000,
                                      10000001,
                                      INT64_C(1) << 31,
                                      (INT64_C(1) << 31) + 1,
                                      INT64_C(1) << 32,
                                      -1000000,
                                      -INT64_C(3600000000)};
    return steps[index & 15];
}

/* Directly after an order: all the uplinks of the array were captured before it. */
static void check_new_order(const struct dls_linker *linker, size_t n_uplinks_before)
{
    const struct dls_order *order = &linker->orders[linker->n_orders - 1];
    require(linker->n_uplinks == n_uplinks_before, "an order adds no uplink");
    require(!order->answered, "a new order has no answer");
    require(order->airtime_us >= 0, "time on air"); /* 0 for an impossible FSK rate */
    if (order->uplink != DLS_NO_INDEX) {
        require(order->uplink < n_uplinks_before, "no order belongs to a later uplink");
        require(dls_order_arrival(linker, order) <= MAX_AGE_US, "age of the uplink");
        require(order->window < DLS_WINDOW_COUNT, "window in range");
    }
}

static void link_message(struct dls_linker *linker, struct dls_display *display, int64_t time_us,
                         const struct dls_semtech_msg *msg)
{
    const size_t n_uplinks_before = linker->n_uplinks;
    bool down = msg->type == DLS_PULL_RESP || msg->type == DLS_PUSH_ACK;
    struct dls_datagram datagram = {.ip_version = 4,
                                    .src = {10, 0, 0, down ? 2 : 1},
                                    .dst = {10, 0, 0, down ? 1 : 2},
                                    .src_port = 1700,
                                    .dst_port = 1700};
    require(dls_linker_message(linker, time_us, &datagram, msg), "memory");
    dls_display_message(display, time_us, &datagram, DLS_SEMTECH_OK, msg);
    if (msg->type == DLS_PULL_RESP) {
        check_new_order(linker, n_uplinks_before);
    }
}

/* What the messages contain, counted without the linker. */
struct totals {
    uint64_t packets; /* in PUSH_DATA */
    uint64_t orders;
    uint64_t answers;
    uint64_t accepting; /* the answers that accept an order */
};

static void count_message(struct totals *totals, const struct dls_semtech_msg *msg)
{
    totals->packets += msg->type == DLS_PUSH_DATA ? msg->n_packets : 0;
    totals->orders += msg->type == DLS_PULL_RESP ? 1 : 0;
    if (msg->type == DLS_TX_ACK) {
        totals->answers++;
        totals->accepting += msg->tx_result == DLS_TX_ACCEPTED ? 1 : 0;
    }
}

static struct totals link_sequence(struct dls_linker *linker, struct dls_display *display,
                                   const uint8_t *data, size_t size)
{
    static struct dls_semtech_msg msg;
    struct totals totals = {0};
    int64_t time_us = INT64_C(1798117200000000);
    while (size >= 2) {
        size_t len = ((size_t)(data[0] & 15) << 8) | data[1];
        time_us += time_step(data[0] >> 4);
        data += 2;
        size -= 2;
        len = len < size ? len : size;
        if (dls_semtech_decode(data, len, &msg) == DLS_SEMTECH_OK) {
            link_message(linker, display, time_us, &msg);
            count_message(&totals, &msg);
        } else {
            dls_linker_datagram(linker, time_us);
        }
        data += len;
        size -= len;
    }
    return totals;
}

static bool window_accepted(const struct dls_linker *linker, const struct dls_uplink *uplink,
                            enum dls_window window)
{
    uint32_t index = uplink->order[window];
    return index != DLS_NO_INDEX && dls_order_accepted(&linker->orders[index]);
}

/* The class again, from the orders that count. */
static enum dls_class expected_class(const struct dls_linker *linker,
                                     const struct dls_uplink *uplink)
{
    if (window_accepted(linker, uplink, DLS_WINDOW_RX1)) {
        return DLS_CLASS_RX1;
    }
    if (window_accepted(linker, uplink, DLS_WINDOW_RX2)) {
        return DLS_CLASS_RX2;
    }
    bool has_order = uplink->order[DLS_WINDOW_RX1] != DLS_NO_INDEX ||
                     uplink->order[DLS_WINDOW_RX2] != DLS_NO_INDEX;
    return has_order ? DLS_CLASS_LOST : DLS_CLASS_NO_ORDER;
}

/* The rules of section 13. Each frame has exactly one uplink that is not a copy. */
static void check_copies(const struct dls_linker *linker, size_t index)
{
    const struct dls_uplink *uplink = &linker->uplinks[index];
    require(uplink->frame <= index, "the first copy comes first");
    require(uplink->keeper < linker->n_uplinks, "keeper in range");
    const struct dls_uplink *first = &linker->uplinks[uplink->frame];
    const struct dls_uplink *keeper = &linker->uplinks[uplink->keeper];
    require(first->frame == uplink->frame, "the first copy belongs to its own frame");
    require(keeper->frame == uplink->frame, "the keeper belongs to the frame");
    require(keeper->class != DLS_CLASS_COPY, "the keeper has one of the four classes");
    require((uplink->class == DLS_CLASS_COPY) == (uplink->keeper != index), "one keeper");
    require(first->dev_addr == uplink->dev_addr && first->f_cnt == uplink->f_cnt, "same frame");
    require(uplink->frame == index ||
                uplink->time_us - first->time_us < dls_window_lead(linker, DLS_WINDOW_RX2),
            "age of a copy");
    require(keeper->class <= expected_class(linker, uplink), "the keeper has the best class");
}

static void check_uplinks(const struct dls_linker *linker, const struct totals *totals)
{
    size_t counts[DLS_CLASS_COUNT] = {0};
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        const struct dls_uplink *uplink = &linker->uplinks[i];
        require(uplink->class < DLS_CLASS_COUNT, "one class for each uplink");
        counts[uplink->class]++;
        enum dls_class own_class = expected_class(linker, uplink);
        require(uplink->class == own_class || uplink->class == DLS_CLASS_COPY,
                "class of the uplink");
        require(!uplink->open || own_class == DLS_CLASS_LOST || own_class == DLS_CLASS_NO_ORDER,
                "an open uplink has no accepted order");
        check_copies(linker, i);
        for (size_t window = 0; window < DLS_WINDOW_COUNT; window++) {
            uint32_t order = uplink->order[window];
            require(order == DLS_NO_INDEX || linker->orders[order].uplink == i, "order and uplink");
        }
    }
    require(counts[DLS_CLASS_RX1] + counts[DLS_CLASS_RX2] + counts[DLS_CLASS_LOST] +
                    counts[DLS_CLASS_NO_ORDER] + counts[DLS_CLASS_COPY] ==
                linker->n_uplinks,
            "the five counts add up to the uplinks");
    require(linker->n_uplinks + linker->bad_crc + linker->not_uplink == totals->packets,
            "each packet is an uplink or is counted as not used");
}

/* Each answer went to exactly one order, or to none. */
static void check_orders(const struct dls_linker *linker, const struct totals *totals)
{
    uint64_t answered = 0;
    uint64_t accepted = 0;
    uint64_t without_uplink = 0;
    for (size_t i = 0; i < linker->n_orders; i++) {
        const struct dls_order *order = &linker->orders[i];
        answered += order->answered ? 1 : 0;
        accepted += dls_order_accepted(order) ? 1 : 0;
        without_uplink += order->uplink == DLS_NO_INDEX ? 1 : 0;
        require(!dls_order_accepted(order) || order->answered, "an accepted order has an answer");
        require(!order->radio_busy || dls_order_accepted(order), "a busy radio needs an order");
    }
    require(linker->n_orders == totals->orders, "number of orders");
    require(answered + linker->answers_without_order == totals->answers, "number of answers");
    require(accepted <= totals->accepting, "each accepted order has its own accepting answer");
    require(without_uplink == linker->orders_without_uplink, "orders without an uplink");
}

static void check_spread(const struct dls_spread *spread, size_t most)
{
    require(spread->count <= most, "length of a list");
    for (size_t i = 1; i < DLS_SPREAD_VALUES; i++) {
        require(spread->values_us[i - 1] <= spread->values_us[i], "the values go up");
    }
}

static void check_delays(const struct dls_linker *linker)
{
    struct dls_delays delays;
    require(dls_delays_calculate(linker, &delays), "memory");
    size_t uplinks = 0;
    size_t answers = 0;
    for (size_t i = 0; i < delays.n_gateways; i++) {
        const struct dls_gateway_delays *gateway = &delays.gateways[i];
        uplinks += gateway->uplinks;
        answers += gateway->answers;
        require(gateway->with_order <= gateway->uplinks, "uplinks with an order");
        check_spread(&gateway->round_trip, gateway->uplinks);
        check_spread(&gateway->server, gateway->with_order);
        require(gateway->rx1_limit_us >= 0, "no negative limit");
        require(gateway->rx2_limit_us >= gateway->rx1_limit_us, "RX2 is later than RX1");
    }
    require(uplinks == linker->n_uplinks, "each uplink has one gateway");
    require(answers <= delays.frames, "one answer for each frame");
    require(delays.in_time <= delays.lost && delays.lost <= delays.frames, "lost frames");
    dls_delays_free(&delays);
}

static void check_transmitted(const struct dls_linker *linker, const struct totals *totals)
{
    struct dls_transmitted *lines = NULL;
    size_t count = 0;
    uint64_t accepted = 0;
    size_t reports = 0;
    require(dls_transmitted_list(linker, &lines, &count), "memory");
    for (size_t i = 0; i < count; i++) {
        accepted += lines[i].accepted;
        reports += lines[i].reports;
        require(lines[i].reports >= 2, "two reports");
    }
    require(accepted <= totals->accepting, "each accepted order has one gateway");
    require(reports <= linker->n_reports, "each report has one gateway");
    free(lines);
}

static void check_tx_time(const struct dls_linker *linker, const struct dls_txtime *txtime)
{
    size_t transmitted = 0;
    for (size_t i = 0; i < linker->n_orders; i++) {
        const struct dls_order *order = &linker->orders[i];
        transmitted += dls_order_accepted(order) && !order->radio_busy ? 1 : 0;
    }
    require(txtime->n_alarms <= transmitted, "each alarm has its own transmission");
    for (size_t i = 0; i < txtime->n_alarms; i++) {
        const struct dls_tx_alarm *alarm = &txtime->alarms[i];
        require(alarm->band < DLS_BAND_COUNT, "band in range");
        require(alarm->used_us > dls_band_limit_us(alarm->band), "an alarm is above the limit");
        require(alarm->used_us <= txtime->highest_us[alarm->band], "the highest value");
        require(i == 0 || txtime->alarms[i - 1].time_us <= alarm->time_us, "the times go up");
    }
}

/* The frames of the alarms are uplinks, or join requests, which are "not used". */
static void check_alarms(const struct dls_linker *linker, const struct dls_alarms *alarms)
{
    require(alarms->replays == 0 || alarms->replays + 2 <= linker->n_uplinks,
            "two different frames come before the first replay");
    require(alarms->bursts == 0 || alarms->bursts + DLS_BURST_JOINS - 1 <= linker->not_uplink,
            "nine join requests come before the first burst");
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    static FILE *out;
    if (out == NULL) {
        out = fopen("/dev/null", "we");
        require(out != NULL, "/dev/null");
    }
    struct dls_linker linker = {.lead_time_us = 42500,
                                .rx1_delay_us = size % 4 == 3 ? 5000000 : 1000000};
    struct dls_alarms alarms;
    struct dls_txtime txtime;
    require(dls_alarms_init(&alarms), "memory");
    struct dls_display display = {
        .out = size % 4 == 2 ? out : NULL, .alarms = &alarms, .alarm_out = out};
    struct totals totals = link_sequence(&linker, &display, data, size);
    require(dls_linker_finish(&linker), "memory");
    check_uplinks(&linker, &totals);
    check_orders(&linker, &totals);
    check_delays(&linker);
    check_transmitted(&linker, &totals);
    require(dls_txtime_calculate(&linker, &txtime), "memory");
    check_tx_time(&linker, &txtime);
    check_alarms(&linker, &alarms);
    dls_display_tx_time(&display, &txtime);
    dls_report_csv(&linker, out);
    require(dls_report_summary(&linker, out), "memory");
    dls_report_alarms(&alarms, &txtime, out);
    require(dls_report_delays(&linker, true, out), "memory");
    dls_txtime_free(&txtime);
    dls_alarms_free(&alarms);
    dls_linker_free(&linker);
    return 0;
}
