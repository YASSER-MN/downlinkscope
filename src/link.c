/*
 * link.c - link each order to its uplink, and each answer to its order or PUSH_DATA. At the end
 * of the capture: give the classes, put the copies of a frame together, and replay the radio.
 *
 * The searches go backward from the newest element. An element can be
 * skipped, but the search can stop only if all the older elements are too old:
 * the time can go back in a capture, so newest_us and not time_us decides.
 * A datagram with a time far in the future makes the later searches long (they
 * look at each element), and an order without an uplink looks at each uplink of the
 * last 35.8 minutes. The result is the same.
 */
#include "dls/link.h"

#include "dls/airtime.h"
#include "dls/group.h"
#include "dls/packet.h"
#include "dls/tmst.h"

#include <stdlib.h>
#include <string.h>

#define MAX_ORDER_AGE_US (INT64_C(1) << 31) /* after this, a counter value is ambiguous */
#define MAX_ANSWER_AGE_US (INT64_C(10) * DLS_US_PER_S)
#define SAME_RECEPTION_US 100000 /* two receptions of one transmission by one gateway */

/* --- Arrays ------------------------------------------------------------- */

/* Place for one more element. NULL: no memory, or a full list. The old array stays valid. */
static void *reserve(void *items, size_t count, size_t *max, size_t item_size)
{
    if (count < *max) {
        return items;
    }
    size_t new_max = *max == 0 ? 256 : *max * 2;
    if (new_max > DLS_MAX_ELEMENTS) {
        return NULL;
    }
    void *moved = reallocarray(items, new_max, item_size);
    if (moved != NULL) {
        *max = new_max;
    }
    return moved;
}

/* --- Addresses ---------------------------------------------------------- */

static struct dls_path path_of(const struct dls_datagram *datagram, bool to_server)
{
    struct dls_path path = {.ip_version = datagram->ip_version,
                            .server_port = to_server ? datagram->dst_port : datagram->src_port,
                            .gateway_port = to_server ? datagram->src_port : datagram->dst_port};
    memcpy(path.server, to_server ? datagram->dst : datagram->src, sizeof path.server);
    memcpy(path.gateway, to_server ? datagram->src : datagram->dst, sizeof path.gateway);
    return path;
}

static bool same_path(const struct dls_path *a, const struct dls_path *b)
{
    size_t len = a->ip_version == 6 ? 16 : 4;
    return a->ip_version == b->ip_version && a->server_port == b->server_port &&
           a->gateway_port == b->gateway_port && memcmp(a->server, b->server, len) == 0 &&
           memcmp(a->gateway, b->gateway, len) == 0;
}

/* --- Datagrams of the gateway ------------------------------------------- */

static bool add_push(struct dls_linker *linker, int64_t time_us,
                     const struct dls_datagram *datagram, const struct dls_semtech_msg *msg)
{
    struct dls_push *pushes =
        reserve(linker->pushes, linker->n_pushes, &linker->max_pushes, sizeof *linker->pushes);
    if (pushes == NULL) {
        return false;
    }
    linker->pushes = pushes;
    size_t n = linker->n_pushes++;
    pushes[n] = (struct dls_push){
        .time_us = time_us,
        .newest_us = n > 0 ? dls_larger(pushes[n - 1].newest_us, time_us) : time_us,
        .path = path_of(datagram, true),
    };
    memcpy(pushes[n].token, msg->token, sizeof pushes[n].token);
    return true;
}

/* A PUSH_ACK answers the last PUSH_DATA that waits for it. */
static void add_push_ack(struct dls_linker *linker, int64_t time_us,
                         const struct dls_datagram *datagram, const struct dls_semtech_msg *msg)
{
    struct dls_path path = path_of(datagram, false);
    for (size_t i = linker->n_pushes; i-- > 0;) {
        struct dls_push *push = &linker->pushes[i];
        if (time_us - push->newest_us > MAX_ANSWER_AGE_US) {
            return;
        }
        if (!push->answered && memcmp(push->token, msg->token, sizeof push->token) == 0 &&
            time_us - push->time_us <= MAX_ANSWER_AGE_US && same_path(&push->path, &path)) {
            push->answered = true;
            push->answer_us = time_us;
            return;
        }
    }
}

static bool add_report(struct dls_linker *linker, int64_t time_us,
                       const struct dls_semtech_msg *msg)
{
    struct dls_report *reports =
        reserve(linker->reports, linker->n_reports, &linker->max_reports, sizeof *linker->reports);
    if (reports == NULL) {
        return false;
    }
    linker->reports = reports;
    struct dls_report *report = &reports[linker->n_reports++];
    *report = (struct dls_report){.time_us = time_us, .has_txnb = msg->has_txnb, .txnb = msg->txnb};
    memcpy(report->gateway, msg->eui, sizeof report->gateway);
    return true;
}

/* --- Uplinks ------------------------------------------------------------ */

/* A packet of the last PUSH_DATA. */
static bool add_uplink(struct dls_linker *linker, int64_t time_us, const uint8_t *gateway,
                       const struct dls_packet *packet)
{
    struct dls_lorawan_frame frame;
    if (packet->crc < 0) {
        linker->bad_crc++;
        return true;
    }
    if (dls_packet_frame(packet, &frame) != DLS_PACKET_NO_ERROR ||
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
        .newest_us = n > 0 ? dls_larger(uplinks[n - 1].newest_us, time_us) : time_us,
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
        .push = (uint32_t)linker->n_pushes - 1,
        .first_order = DLS_NO_INDEX,
        .later_us = time_us,
        .class = DLS_CLASS_NO_ORDER,
        .order = {DLS_NO_INDEX, DLS_NO_INDEX},
    };
    memcpy(uplinks[n].gateway, gateway, sizeof uplinks[n].gateway);
    memcpy(uplinks[n].mic, frame.mic, sizeof uplinks[n].mic);
    return true;
}

/* --- Orders ------------------------------------------------------------- */

/* The window that this counter value opens after the uplink, or DLS_WINDOW_COUNT. */
static enum dls_window find_window(const struct dls_linker *linker, uint32_t order_tmst,
                                   uint32_t uplink_tmst)
{
    int64_t lead = dls_tmst_diff(order_tmst, uplink_tmst);
    if (lead == dls_window_lead(linker, DLS_WINDOW_RX1)) {
        return DLS_WINDOW_RX1;
    }
    return lead == dls_window_lead(linker, DLS_WINDOW_RX2) ? DLS_WINDOW_RX2 : DLS_WINDOW_COUNT;
}

/* An order that can have an uplink: a data frame that goes down at a known counter value. */
static bool decode_order(const struct dls_packet *packet, struct dls_lorawan_frame *frame)
{
    if (packet->imme || !packet->has_tmst ||
        dls_packet_frame(packet, frame) != DLS_PACKET_NO_ERROR) {
        return false;
    }
    return frame->type == DLS_LORAWAN_UNCONF_DOWN || frame->type == DLS_LORAWAN_CONF_DOWN;
}

/* The seconds from the uplink to the order, if they are a whole number from 1 to 16. Else 0. */
static uint32_t whole_seconds(uint32_t order_tmst, uint32_t uplink_tmst)
{
    int64_t lead = dls_tmst_diff(order_tmst, uplink_tmst);
    bool possible =
        lead > 0 && lead <= DLS_MAX_LEAD_S * (int64_t)DLS_US_PER_S && lead % DLS_US_PER_S == 0;
    return possible ? (uint32_t)(lead / DLS_US_PER_S) : 0;
}

/* Find the last uplink that is possible for this order, and write it in the order. */
static void find_uplink(struct dls_linker *linker, const struct dls_packet *packet,
                        struct dls_order *order)
{
    struct dls_lorawan_frame frame;
    if (!decode_order(packet, &frame)) {
        return;
    }
    uint32_t other_lead = 0; /* of the last uplink that another value of R would give */
    for (size_t i = linker->n_uplinks; i-- > 0;) {
        const struct dls_uplink *uplink = &linker->uplinks[i];
        if (order->time_us - uplink->newest_us > MAX_ORDER_AGE_US) {
            break;
        }
        if (uplink->dev_addr != frame.dev_addr ||
            order->time_us - uplink->time_us > MAX_ORDER_AGE_US) {
            continue;
        }
        enum dls_window window = find_window(linker, packet->tmst, uplink->tmst);
        if (window != DLS_WINDOW_COUNT) {
            order->uplink = (uint32_t)i;
            order->window = window;
            linker->window_orders[window]++;
            return;
        }
        if (other_lead == 0) {
            other_lead = whole_seconds(packet->tmst, uplink->tmst);
        }
    }
    linker->other_leads[other_lead]++; /* the element 0 has the orders without such an uplink */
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
        .newest_us = n > 0 ? dls_larger(orders[n - 1].newest_us, time_us) : time_us,
        .uplink = DLS_NO_INDEX,
        .path = path_of(datagram, false),
        .freq_hz = msg->packets[0].freq_hz,
        .airtime_us = dls_airtime_us(&msg->packets[0]),
    };
    memcpy(order->token, msg->token, sizeof order->token);
    find_uplink(linker, &msg->packets[0], order);
    if (order->uplink == DLS_NO_INDEX) {
        linker->orders_without_uplink++;
    } else if (linker->uplinks[order->uplink].first_order == DLS_NO_INDEX) {
        linker->uplinks[order->uplink].first_order = (uint32_t)n;
    }
    return true;
}

/* --- Answers ------------------------------------------------------------ */

/*
 * The oldest order that waits for this answer, or DLS_NO_INDEX. An answer closes
 * all the older orders between its addresses: they never get one. So the search
 * stops at the first of these orders that has its answer.
 */
static size_t find_order(const struct dls_linker *linker, int64_t time_us,
                         const struct dls_datagram *datagram, const uint8_t *token)
{
    struct dls_path path = path_of(datagram, true);
    size_t found = DLS_NO_INDEX;
    for (size_t i = linker->n_orders; i-- > 0;) {
        const struct dls_order *order = &linker->orders[i];
        if (time_us - order->newest_us > MAX_ANSWER_AGE_US) {
            break;
        }
        if (!same_path(&order->path, &path)) {
            continue;
        }
        if (order->answered) {
            break;
        }
        if (memcmp(order->token, token, sizeof order->token) == 0 &&
            time_us - order->time_us <= MAX_ANSWER_AGE_US) {
            found = i;
        }
    }
    return found;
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
    order->answered = true;
    order->result = msg->tx_result;
    order->warning = msg->tx_warning;
    memcpy(order->text, msg->tx_result == DLS_TX_ACCEPTED ? msg->tx_warn : msg->tx_error,
           sizeof order->text);
    order->answer_us = time_us;
    memcpy(order->answer_gateway, msg->eui, sizeof order->answer_gateway);
}

/* --- Interface ---------------------------------------------------------- */

void dls_linker_datagram(struct dls_linker *linker, int64_t time_us)
{
    if (!linker->started) {
        linker->started = true;
        linker->first_us = time_us;
    }
    if (linker->n_uplinks > 0) {
        struct dls_uplink *last = &linker->uplinks[linker->n_uplinks - 1];
        last->later_us = dls_larger(last->later_us, time_us);
    }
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
    if (msg->type == DLS_PUSH_ACK) {
        add_push_ack(linker, time_us, datagram, msg);
        return true;
    }
    if (msg->type != DLS_PUSH_DATA) {
        return true;
    }
    bool success = add_push(linker, time_us, datagram, msg) &&
                   (!msg->has_stat || add_report(linker, time_us, msg));
    for (size_t i = 0; success && i < msg->n_packets; i++) {
        success = add_uplink(linker, time_us, msg->eui, &msg->packets[i]);
    }
    return success;
}

bool dls_linker_is_full(const struct dls_linker *linker)
{
    return linker->n_uplinks == DLS_MAX_ELEMENTS || linker->n_orders == DLS_MAX_ELEMENTS ||
           linker->n_reports == DLS_MAX_ELEMENTS || linker->n_pushes == DLS_MAX_ELEMENTS;
}

struct dls_lead dls_linker_other_lead(const struct dls_linker *linker)
{
    uint64_t second = linker->window_orders[DLS_WINDOW_RX2];
    if (second > 0 && linker->window_orders[DLS_WINDOW_RX1] == 0) {
        return (struct dls_lead){.seconds = linker->rx1_delay_us / DLS_US_PER_S + 1,
                                 .orders = second};
    }
    struct dls_lead best = {0};
    for (unsigned seconds = 1; seconds <= DLS_MAX_LEAD_S; seconds++) {
        if (linker->other_leads[seconds] > best.orders) {
            best = (struct dls_lead){.seconds = seconds, .orders = linker->other_leads[seconds]};
        }
    }
    return best;
}

int64_t dls_window_lead(const struct dls_linker *linker, enum dls_window window)
{
    return (int64_t)linker->rx1_delay_us + (window == DLS_WINDOW_RX2 ? DLS_US_PER_S : 0);
}

bool dls_uplink_round_trip(const struct dls_linker *linker, const struct dls_uplink *uplink,
                           int64_t *round_trip_us)
{
    const struct dls_push *push = &linker->pushes[uplink->push];
    if (push->answered) {
        *round_trip_us = push->answer_us - push->time_us;
    }
    return push->answered;
}

bool dls_order_accepted(const struct dls_order *order)
{
    return order->answered && order->result == DLS_TX_ACCEPTED;
}

int64_t dls_order_arrival(const struct dls_linker *linker, const struct dls_order *order)
{
    return order->time_us - linker->uplinks[order->uplink].time_us;
}

int64_t dls_order_margin(const struct dls_linker *linker, const struct dls_order *order)
{
    return dls_window_lead(linker, order->window) - linker->lead_time_us -
           dls_order_arrival(linker, order);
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

/* latest_us: the largest time from this uplink to the end of the capture. */
static void classify(const struct dls_linker *linker, struct dls_uplink *uplink, int64_t latest_us)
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
        bool rx2_refused = rx2 != NULL && rx2->answered;
        int64_t window_us = dls_window_lead(linker, DLS_WINDOW_RX2);
        uplink->open = !rx2_refused && latest_us - uplink->time_us < window_us;
    }
}

/* --- Copies of a frame -------------------------------------------------- */

/* Older uplinks with the same address, counter and MIC, or DLS_NO_INDEX. */
struct older {
    uint32_t frame;   /* the last one */
    uint32_t gateway; /* the last one from the same gateway */
};

/* An element of the lists that qsort() sorts. */
struct reception {
    const struct dls_uplink *uplink;
};

/* Address, counter and MIC of the frame. */
static int compare_frames(const struct dls_uplink *a, const struct dls_uplink *b)
{
    int result = (a->dev_addr > b->dev_addr) - (a->dev_addr < b->dev_addr);
    if (result == 0) {
        result = (a->f_cnt > b->f_cnt) - (a->f_cnt < b->f_cnt);
    }
    return result != 0 ? result : memcmp(a->mic, b->mic, sizeof a->mic);
}

/* By frame, then by gateway, then by index. */
static int compare_receptions(const void *left, const void *right)
{
    const struct dls_uplink *a = ((const struct reception *)left)->uplink;
    const struct dls_uplink *b = ((const struct reception *)right)->uplink;
    int result = compare_frames(a, b);
    if (result == 0) {
        result = dls_compare_gateway(a->gateway, b->gateway);
    }
    return result != 0 ? result : (a > b) - (a < b);
}

/* The same without the gateway. */
static int compare_copies(const void *left, const void *right)
{
    const struct dls_uplink *a = ((const struct reception *)left)->uplink;
    const struct dls_uplink *b = ((const struct reception *)right)->uplink;
    int result = compare_frames(a, b);
    return result != 0 ? result : (a > b) - (a < b);
}

/*
 * Two sorts, and no search in the list for each uplink: many uplinks can come at the same time,
 * and the signals are ignored here. sorted and older have one element for each uplink.
 */
static void find_older(const struct dls_linker *linker, struct reception *sorted,
                       struct older *older)
{
    const struct dls_uplink *uplinks = linker->uplinks;
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        sorted[i].uplink = &uplinks[i];
        older[i] = (struct older){DLS_NO_INDEX, DLS_NO_INDEX};
    }
    qsort(sorted, linker->n_uplinks, sizeof *sorted, compare_copies);
    for (size_t i = 1; i < linker->n_uplinks; i++) {
        const struct dls_uplink *before = sorted[i - 1].uplink;
        const struct dls_uplink *uplink = sorted[i].uplink;
        if (compare_frames(before, uplink) == 0) {
            older[uplink - uplinks].frame = (uint32_t)(before - uplinks);
        }
    }
    qsort(sorted, linker->n_uplinks, sizeof *sorted, compare_receptions);
    for (size_t i = 1; i < linker->n_uplinks; i++) {
        const struct dls_uplink *before = sorted[i - 1].uplink;
        const struct dls_uplink *uplink = sorted[i].uplink;
        if (compare_frames(before, uplink) == 0 &&
            dls_same_gateway(before->gateway, uplink->gateway)) {
            older[uplink - uplinks].gateway = (uint32_t)(before - uplinks);
        }
    }
}

/*
 * The first copy of the frame of this uplink: the uplink itself, if the frame is new. All the
 * uplinks before it have their first copy. After the call, older[index].gateway is the first
 * uplink of this frame from the same gateway: the uplink itself, if there is no older one.
 */
static size_t find_frame(const struct dls_linker *linker, size_t index, struct older *older)
{
    const struct dls_uplink *uplinks = linker->uplinks;
    const struct dls_uplink *uplink = &uplinks[index];
    uint32_t last = older[index].frame;
    uint32_t same = older[index].gateway;
    older[index].gateway = (uint32_t)index;
    if (last == DLS_NO_INDEX || uplink->time_us - uplinks[uplinks[last].frame].time_us >=
                                    dls_window_lead(linker, DLS_WINDOW_RX2)) {
        return index;
    }
    size_t first = uplinks[last].frame;
    if (same == DLS_NO_INDEX || uplinks[same].frame != first) {
        return first;
    }
    /* This gateway has the frame already: the same transmission, or the device repeats it. */
    int64_t distance_us = dls_tmst_diff(uplink->tmst, uplinks[older[same].gateway].tmst);
    if (distance_us <= -SAME_RECEPTION_US || distance_us >= SAME_RECEPTION_US) {
        return index;
    }
    older[index].gateway = older[same].gateway;
    return first;
}

/* The first copy with the best class keeps it. The classes are in the order of the enumeration. */
static void choose_copies(struct dls_linker *linker, struct older *older)
{
    struct dls_uplink *uplinks = linker->uplinks;
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        uplinks[i].frame = (uint32_t)find_frame(linker, i, older);
        uplinks[i].keeper = (uint32_t)i;
        struct dls_uplink *first = &uplinks[uplinks[i].frame];
        if (uplinks[i].class < uplinks[first->keeper].class) {
            first->keeper = (uint32_t)i;
        }
    }
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        uplinks[i].keeper = uplinks[uplinks[i].frame].keeper;
        if (uplinks[i].keeper != i) {
            uplinks[i].class = DLS_CLASS_COPY;
        }
    }
}

/* false: no memory. */
static bool mark_copies(struct dls_linker *linker)
{
    if (linker->n_uplinks == 0) {
        return true;
    }
    struct reception *sorted = reallocarray(NULL, linker->n_uplinks, sizeof *sorted);
    struct older *older = reallocarray(NULL, linker->n_uplinks, sizeof *older);
    bool success = sorted != NULL && older != NULL;
    if (success) {
        find_older(linker, sorted, older);
        choose_copies(linker, older);
    }
    free(sorted);
    free(older);
    return success;
}

/* --- Busy radio --------------------------------------------------------- */

/* By gateway, then by start, then in the order of the capture. */
static int compare_transmissions(const void *left, const void *right)
{
    const struct dls_transmission *a = left;
    const struct dls_transmission *b = right;
    int result = dls_compare_gateway(a->gateway, b->gateway);
    if (result == 0) {
        result = (a->start_us > b->start_us) - (a->start_us < b->start_us);
    }
    return result != 0 ? result : (a->order > b->order) - (a->order < b->order);
}

/* The array has place for DLS_WINDOW_COUNT orders of each uplink. */
static size_t list_transmissions(const struct dls_linker *linker, struct dls_transmission *list)
{
    size_t count = 0;
    for (size_t i = 0; i < linker->n_uplinks * DLS_WINDOW_COUNT; i++) {
        const struct dls_uplink *uplink = &linker->uplinks[i / DLS_WINDOW_COUNT];
        enum dls_window window = i % DLS_WINDOW_COUNT == 0 ? DLS_WINDOW_RX1 : DLS_WINDOW_RX2;
        uint32_t order = uplink->order[window];
        if (order != DLS_NO_INDEX && dls_order_accepted(&linker->orders[order])) {
            list[count] = (struct dls_transmission){
                .start_us = uplink->time_us + dls_window_lead(linker, window), .order = order};
            memcpy(list[count].gateway, uplink->gateway, sizeof list[count].gateway);
            count++;
        }
    }
    return count;
}

/* A dropped order does not use the radio, so it does not move the end. */
static void replay_radio(struct dls_linker *linker, const struct dls_transmission *list,
                         size_t count)
{
    int64_t end_us = 0; /* end of the last transmitted order of this gateway */
    for (size_t i = 0; i < count; i++) {
        struct dls_order *order = &linker->orders[list[i].order];
        bool first = i == 0 || !dls_same_gateway(list[i].gateway, list[i - 1].gateway);
        order->radio_busy = !first && list[i].start_us - DLS_QUEUE_DELAY_US < end_us;
        if (!order->radio_busy) {
            end_us = list[i].start_us + order->airtime_us;
        }
    }
}

bool dls_linker_transmissions(const struct dls_linker *linker, struct dls_transmission **list,
                              size_t *count)
{
    *list = NULL;
    *count = 0;
    if (linker->n_uplinks == 0) {
        return true;
    }
    *list = reallocarray(NULL, linker->n_uplinks, DLS_WINDOW_COUNT * sizeof **list);
    if (*list == NULL) {
        return false;
    }
    *count = list_transmissions(linker, *list);
    qsort(*list, *count, sizeof **list, compare_transmissions);
    return true;
}

static bool mark_busy_radio(struct dls_linker *linker)
{
    struct dls_transmission *list = NULL;
    size_t count = 0;
    if (!dls_linker_transmissions(linker, &list, &count)) {
        return false;
    }
    replay_radio(linker, list, count);
    free(list);
    return true;
}

bool dls_linker_finish(struct dls_linker *linker)
{
    choose_orders(linker);
    int64_t latest_us = INT64_MIN; /* not the last time: the clock can go back */
    for (size_t i = linker->n_uplinks; i-- > 0;) {
        latest_us = dls_larger(latest_us, linker->uplinks[i].later_us);
        classify(linker, &linker->uplinks[i], latest_us);
    }
    return mark_copies(linker) && mark_busy_radio(linker);
}

void dls_linker_free(struct dls_linker *linker)
{
    free(linker->uplinks);
    free(linker->orders);
    free(linker->pushes);
    free(linker->reports);
    *linker = (struct dls_linker){0};
}
