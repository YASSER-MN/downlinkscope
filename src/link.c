/*
 * link.c - link each order to its uplink and each answer to its order.
 *
 * The two searches go backward from the newest element. An element can be
 * skipped, but the search can stop only if all the older elements are too old:
 * the time can go back in a capture, so newest_us and not time_us decides.
 */
#include "dls/link.h"

#include "dls/airtime.h"
#include "dls/lorawan.h"
#include "dls/tmst.h"

#include <stdlib.h>
#include <string.h>

#define MAX_ORDER_AGE_US (INT64_C(1) << 31) /* after this, a counter value is ambiguous */
#define MAX_ANSWER_AGE_US (INT64_C(10) * DLS_US_PER_S)
#define QUEUE_DELAY_US 35000 /* the gateway takes an order 30 to 40 ms before its start */

/* --- Arrays ------------------------------------------------------------- */

/* Make place for one more element. NULL: no memory, and the old array is still valid. */
static void *reserve(void *items, size_t count, size_t *max, size_t item_size)
{
    if (count < *max) {
        return items;
    }
    size_t new_max = *max == 0 ? 256 : *max * 2;
    if (new_max >= DLS_NO_INDEX) {
        return NULL;
    }
    void *moved = reallocarray(items, new_max, item_size);
    if (moved != NULL) {
        *max = new_max;
    }
    return moved;
}

static int64_t larger(int64_t a, int64_t b)
{
    return a > b ? a : b;
}

/* --- Uplinks ------------------------------------------------------------ */

static bool decode_frame(const struct dls_packet *packet, struct dls_lorawan_frame *frame)
{
    return packet->payload_status == DLS_PAYLOAD_OK &&
           dls_lorawan_decode(packet->payload, packet->payload_len, frame) == DLS_LORAWAN_OK;
}

static bool add_uplink(struct dls_linker *linker, int64_t time_us, const uint8_t *gateway,
                       const struct dls_packet *packet)
{
    struct dls_lorawan_frame frame;
    if (packet->crc < 0) {
        linker->bad_crc++;
        return true;
    }
    if (!decode_frame(packet, &frame) ||
        (frame.type != DLS_LORAWAN_UNCONF_UP && frame.type != DLS_LORAWAN_CONF_UP)) {
        linker->not_uplink++;
        return true;
    }
    struct dls_uplink *uplinks =
        reserve(linker->uplinks, linker->n_uplinks, &linker->max_uplinks, sizeof *linker->uplinks);
    if (uplinks == NULL) {
        return false;
    }
    linker->uplinks = uplinks;
    size_t n = linker->n_uplinks++;
    uplinks[n] = (struct dls_uplink){
        .time_us = time_us,
        .newest_us = n > 0 ? larger(uplinks[n - 1].newest_us, time_us) : time_us,
        .dev_addr = frame.dev_addr,
        .tmst = packet->tmst,
        .freq_hz = packet->freq_hz,
        .modu = packet->modu,
        .fsk_bps = packet->fsk_bps,
        .bw_khz = packet->bw_khz,
        .sf = packet->sf,
        .size = packet->size,
        .f_cnt = frame.f_cnt,
        .confirmed = frame.type == DLS_LORAWAN_CONF_UP,
        .class = DLS_CLASS_NO_ORDER,
        .order = {DLS_NO_INDEX, DLS_NO_INDEX},
    };
    memcpy(uplinks[n].gateway, gateway, sizeof uplinks[n].gateway);
    return true;
}

/* --- Orders ------------------------------------------------------------- */

static int64_t lead_of(const struct dls_linker *linker, enum dls_window window)
{
    return (int64_t)linker->rx1_delay_us + (window == DLS_WINDOW_RX2 ? DLS_US_PER_S : 0);
}

/* The window that this counter value opens after the uplink, or DLS_WINDOW_COUNT. */
static enum dls_window find_window(const struct dls_linker *linker, uint32_t order_tmst,
                                   uint32_t uplink_tmst)
{
    int64_t lead = dls_tmst_diff(order_tmst, uplink_tmst);
    if (lead == lead_of(linker, DLS_WINDOW_RX1)) {
        return DLS_WINDOW_RX1;
    }
    return lead == lead_of(linker, DLS_WINDOW_RX2) ? DLS_WINDOW_RX2 : DLS_WINDOW_COUNT;
}

/* An order that can have an uplink: a data frame that goes down at a known counter value. */
static bool decode_order(const struct dls_packet *packet, struct dls_lorawan_frame *frame)
{
    if (packet->imme || !packet->has_tmst || !decode_frame(packet, frame)) {
        return false;
    }
    return frame->type == DLS_LORAWAN_UNCONF_DOWN || frame->type == DLS_LORAWAN_CONF_DOWN;
}

/* Find the last uplink that is possible for this order, and write it in the order. */
static void find_uplink(const struct dls_linker *linker, const struct dls_packet *packet,
                        struct dls_order *order)
{
    struct dls_lorawan_frame frame;
    if (!decode_order(packet, &frame)) {
        return;
    }
    for (size_t i = linker->n_uplinks; i-- > 0;) {
        const struct dls_uplink *uplink = &linker->uplinks[i];
        if (order->time_us - uplink->newest_us > MAX_ORDER_AGE_US) {
            return;
        }
        enum dls_window window = find_window(linker, packet->tmst, uplink->tmst);
        if (window != DLS_WINDOW_COUNT && uplink->dev_addr == frame.dev_addr &&
            order->time_us - uplink->time_us <= MAX_ORDER_AGE_US) {
            order->uplink = (uint32_t)i;
            order->window = window;
            return;
        }
    }
}

static bool add_order(struct dls_linker *linker, int64_t time_us,
                      const struct dls_datagram *datagram, const struct dls_semtech_msg *msg)
{
    struct dls_order *orders =
        reserve(linker->orders, linker->n_orders, &linker->max_orders, sizeof *linker->orders);
    if (orders == NULL) {
        return false;
    }
    linker->orders = orders;
    size_t n = linker->n_orders++;
    struct dls_order *order = &orders[n];
    *order = (struct dls_order){
        .time_us = time_us,
        .newest_us = n > 0 ? larger(orders[n - 1].newest_us, time_us) : time_us,
        .uplink = DLS_NO_INDEX,
        .ip_version = datagram->ip_version,
        .server_port = datagram->src_port,
        .gateway_port = datagram->dst_port,
        .airtime_us = dls_airtime_us(&msg->packets[0]),
        .state = DLS_ORDER_WAITING,
    };
    memcpy(order->server, datagram->src, sizeof order->server);
    memcpy(order->gateway, datagram->dst, sizeof order->gateway);
    memcpy(order->token, msg->token, sizeof order->token);
    find_uplink(linker, &msg->packets[0], order);
    if (order->uplink == DLS_NO_INDEX) {
        linker->orders_without_uplink++;
    }
    return true;
}

/* --- Answers ------------------------------------------------------------ */

/* The answer goes between the same two addresses as the order, in the other direction. */
static bool same_addresses(const struct dls_order *order, const struct dls_datagram *answer)
{
    size_t len = order->ip_version == 6 ? 16 : 4;
    return order->ip_version == answer->ip_version && order->server_port == answer->dst_port &&
           order->gateway_port == answer->src_port &&
           memcmp(order->server, answer->dst, len) == 0 &&
           memcmp(order->gateway, answer->src, len) == 0;
}

/*
 * The oldest order that waits for this answer, or DLS_NO_INDEX. An answer closes
 * all the older orders between its addresses. So if one of these orders does not
 * wait any more, the orders before it do not wait either.
 */
static size_t find_order(const struct dls_linker *linker, int64_t time_us,
                         const struct dls_datagram *datagram, const uint8_t *token)
{
    size_t found = DLS_NO_INDEX;
    for (size_t i = linker->n_orders; i-- > 0;) {
        const struct dls_order *order = &linker->orders[i];
        if (time_us - order->newest_us > MAX_ANSWER_AGE_US) {
            break;
        }
        if (!same_addresses(order, datagram)) {
            continue;
        }
        if (order->state != DLS_ORDER_WAITING) {
            break;
        }
        if (memcmp(order->token, token, sizeof order->token) == 0 &&
            time_us - order->time_us <= MAX_ANSWER_AGE_US) {
            found = i;
        }
    }
    return found;
}

static void close_older_orders(struct dls_linker *linker, size_t index,
                               const struct dls_datagram *datagram)
{
    for (size_t i = index; i-- > 0;) {
        struct dls_order *order = &linker->orders[i];
        if (!same_addresses(order, datagram)) {
            continue;
        }
        if (order->state != DLS_ORDER_WAITING) {
            return;
        }
        order->state = DLS_ORDER_CLOSED;
    }
}

static void add_answer(struct dls_linker *linker, int64_t time_us,
                       const struct dls_datagram *datagram, const struct dls_semtech_msg *msg)
{
    size_t index = find_order(linker, time_us, datagram, msg->token);
    if (index == DLS_NO_INDEX) {
        linker->answers_without_order++;
        return;
    }
    struct dls_order *order = &linker->orders[index];
    order->state = DLS_ORDER_ANSWERED;
    order->result = msg->tx_result;
    order->warning = msg->tx_warning;
    memcpy(order->text, msg->tx_error, sizeof order->text);
    close_older_orders(linker, index, datagram);
}

/* --- Interface ---------------------------------------------------------- */

void dls_linker_datagram(struct dls_linker *linker, int64_t time_us)
{
    if (!linker->started) {
        linker->started = true;
        linker->first_us = time_us;
    }
    linker->last_us = time_us;
}

bool dls_linker_message(struct dls_linker *linker, int64_t time_us,
                        const struct dls_datagram *datagram, const struct dls_semtech_msg *msg)
{
    dls_linker_datagram(linker, time_us);
    if (msg->type == DLS_TX_ACK) {
        add_answer(linker, time_us, datagram, msg);
        return true;
    }
    if (msg->type == DLS_PULL_RESP) {
        return add_order(linker, time_us, datagram, msg);
    }
    bool success = true;
    for (size_t i = 0; success && i < msg->n_packets; i++) {
        success = add_uplink(linker, time_us, msg->eui, &msg->packets[i]);
    }
    return success;
}

bool dls_order_accepted(const struct dls_order *order)
{
    return order->state == DLS_ORDER_ANSWERED && order->result == DLS_TX_ACCEPTED;
}

int64_t dls_order_arrival(const struct dls_linker *linker, const struct dls_order *order)
{
    return order->time_us - linker->uplinks[order->uplink].time_us;
}

int64_t dls_order_margin(const struct dls_linker *linker, const struct dls_order *order)
{
    return lead_of(linker, order->window) - linker->lead_time_us - dls_order_arrival(linker, order);
}

/* For each window: the first accepted order, else the last order. */
static void choose_orders(struct dls_linker *linker)
{
    for (size_t i = 0; i < linker->n_orders; i++) {
        const struct dls_order *order = &linker->orders[i];
        if (order->uplink == DLS_NO_INDEX) {
            continue;
        }
        uint32_t *chosen = &linker->uplinks[order->uplink].order[order->window];
        if (*chosen == DLS_NO_INDEX || !dls_order_accepted(&linker->orders[*chosen])) {
            *chosen = (uint32_t)i;
        }
    }
}

static void classify(const struct dls_linker *linker, struct dls_uplink *uplink)
{
    const struct dls_order *orders[DLS_WINDOW_COUNT] = {NULL, NULL};
    for (size_t i = 0; i < DLS_WINDOW_COUNT; i++) {
        if (uplink->order[i] != DLS_NO_INDEX) {
            orders[i] = &linker->orders[uplink->order[i]];
        }
    }
    const struct dls_order *rx1 = orders[DLS_WINDOW_RX1];
    const struct dls_order *rx2 = orders[DLS_WINDOW_RX2];
    if (rx1 != NULL && dls_order_accepted(rx1)) {
        uplink->class = DLS_CLASS_RX1;
    } else if (rx2 != NULL && dls_order_accepted(rx2)) {
        uplink->class = DLS_CLASS_RX2;
    } else {
        uplink->class = rx1 != NULL || rx2 != NULL ? DLS_CLASS_LOST : DLS_CLASS_NO_ORDER;
        /* This order is not accepted, so an answer is a refusal. */
        bool rx2_refused = rx2 != NULL && rx2->state == DLS_ORDER_ANSWERED;
        uplink->open =
            !rx2_refused && linker->last_us - uplink->time_us < lead_of(linker, DLS_WINDOW_RX2);
    }
}

/* --- Busy radio --------------------------------------------------------- */

/* An accepted order that counts. */
struct transmission {
    uint8_t gateway[8];
    int64_t start_us;
    uint32_t order; /* index */
};

/* By gateway, then by start, then in the order of the capture. */
static int compare_transmissions(const void *left, const void *right)
{
    const struct transmission *a = left;
    const struct transmission *b = right;
    int result = memcmp(a->gateway, b->gateway, sizeof a->gateway);
    if (result == 0) {
        result = (a->start_us > b->start_us) - (a->start_us < b->start_us);
    }
    return result != 0 ? result : (a->order > b->order) - (a->order < b->order);
}

/* The array has place for DLS_WINDOW_COUNT orders of each uplink. */
static size_t list_transmissions(const struct dls_linker *linker, struct transmission *list)
{
    size_t count = 0;
    for (size_t i = 0; i < linker->n_uplinks * DLS_WINDOW_COUNT; i++) {
        const struct dls_uplink *uplink = &linker->uplinks[i / DLS_WINDOW_COUNT];
        enum dls_window window = i % DLS_WINDOW_COUNT == 0 ? DLS_WINDOW_RX1 : DLS_WINDOW_RX2;
        uint32_t order = uplink->order[window];
        if (order != DLS_NO_INDEX && dls_order_accepted(&linker->orders[order])) {
            list[count] = (struct transmission){
                .start_us = uplink->time_us + lead_of(linker, window), .order = order};
            memcpy(list[count].gateway, uplink->gateway, sizeof list[count].gateway);
            count++;
        }
    }
    return count;
}

/* A dropped order does not use the radio, so it does not move the end. */
static void replay_radio(struct dls_linker *linker, const struct transmission *list, size_t count)
{
    int64_t end_us = 0; /* end of the last transmitted order of this gateway */
    for (size_t i = 0; i < count; i++) {
        struct dls_order *order = &linker->orders[list[i].order];
        bool first = i == 0 || memcmp(list[i].gateway, list[i - 1].gateway, 8) != 0;
        order->radio_busy = !first && list[i].start_us - QUEUE_DELAY_US < end_us;
        if (!order->radio_busy) {
            end_us = list[i].start_us + order->airtime_us;
        }
    }
}

static bool mark_busy_radio(struct dls_linker *linker)
{
    if (linker->n_uplinks == 0) {
        return true;
    }
    struct transmission *list =
        reallocarray(NULL, linker->n_uplinks, DLS_WINDOW_COUNT * sizeof *list);
    if (list == NULL) {
        return false;
    }
    size_t count = list_transmissions(linker, list);
    qsort(list, count, sizeof *list, compare_transmissions);
    replay_radio(linker, list, count);
    free(list);
    return true;
}

bool dls_linker_finish(struct dls_linker *linker)
{
    choose_orders(linker);
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        classify(linker, &linker->uplinks[i]);
    }
    return mark_busy_radio(linker);
}

void dls_linker_free(struct dls_linker *linker)
{
    free(linker->uplinks);
    free(linker->orders);
    *linker = (struct dls_linker){0};
}
