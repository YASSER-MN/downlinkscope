/*
 * delays.c - the round trip of the link and the time of the server.
 */
#include "dls/delays.h"

#include "dls/group.h"

#include <stdlib.h>
#include <string.h>

/* --- Lists of values ---------------------------------------------------- */

static int compare_values(const void *left, const void *right)
{
    const int64_t *a = left;
    const int64_t *b = right;
    return (*a > *b) - (*a < *b);
}

struct dls_spread dls_spread_of(int64_t *values_us, size_t count)
{
    static const size_t percents[DLS_SPREAD_VALUES] = {0, 5, 50, 95, 100};
    struct dls_spread spread = {.count = count};
    if (count == 0) {
        return spread;
    }
    qsort(values_us, count, sizeof *values_us, compare_values);
    for (size_t i = 0; i < DLS_SPREAD_VALUES; i++) {
        size_t position = (percents[i] * count + 99) / 100; /* rounded up, from 1 */
        spread.values_us[i] = values_us[position > 0 ? position - 1 : 0];
    }
    return spread;
}

/* The half, rounded down: -1 gives -1. */
static int64_t half(int64_t value)
{
    return value >= 0 ? value / 2 : -((1 - value) / 2);
}

static int64_t larger(int64_t a, int64_t b)
{
    return a > b ? a : b;
}

/* --- One gateway -------------------------------------------------------- */

/* An order for RX1 needs one round trip. The refusal and the order for RX2 need one more. */
static void set_limits(const struct dls_linker *linker, struct dls_gateway_delays *gateway)
{
    int64_t used_us = linker->lead_time_us + gateway->server.values_us[DLS_SPREAD_VALUES / 2];
    int64_t rx1_us = dls_window_lead(linker, DLS_WINDOW_RX1) - used_us;
    int64_t rx2_us = half(dls_window_lead(linker, DLS_WINDOW_RX2) - used_us);
    gateway->rx1_limit_us = larger(rx1_us, 0);
    gateway->rx2_limit_us = larger(larger(rx2_us, rx1_us), 0);
}

/* The array "values" has place for one value of each member. */
static struct dls_gateway_delays measure_gateway(const struct dls_linker *linker,
                                                 const struct dls_member *members, size_t count,
                                                 int64_t *values_us)
{
    struct dls_gateway_delays gateway = {.uplinks = count};
    memcpy(gateway.gateway, members[0].gateway, sizeof gateway.gateway);

    size_t n = 0;
    for (size_t i = 0; i < count; i++) {
        const struct dls_uplink *uplink = &linker->uplinks[members[i].index];
        n += dls_uplink_round_trip(linker, uplink, &values_us[n]) ? 1 : 0;
        gateway.with_order += uplink->first_order != DLS_NO_INDEX ? 1 : 0;
    }
    gateway.round_trip = dls_spread_of(values_us, n);

    n = 0;
    for (size_t i = 0; i < count; i++) {
        const struct dls_uplink *uplink = &linker->uplinks[members[i].index];
        int64_t round_trip_us = 0;
        if (uplink->first_order != DLS_NO_INDEX &&
            dls_uplink_round_trip(linker, uplink, &round_trip_us)) {
            const struct dls_order *order = &linker->orders[uplink->first_order];
            values_us[n++] = dls_order_arrival(linker, order) - round_trip_us;
        }
    }
    gateway.server = dls_spread_of(values_us, n);
    if (n > 0) {
        set_limits(linker, &gateway);
    }
    return gateway;
}

/* The arrays "members" and "values" have place for one element of each uplink. */
static bool measure_gateways(const struct dls_linker *linker, struct dls_member *members,
                             int64_t *values_us, struct dls_delays *delays)
{
    size_t count = linker->n_uplinks;
    for (size_t i = 0; i < count; i++) {
        members[i].index = (uint32_t)i;
        memcpy(members[i].gateway, linker->uplinks[i].gateway, sizeof members[i].gateway);
    }
    dls_group_sort(members, count);
    delays->gateways =
        reallocarray(NULL, dls_group_count(members, count), sizeof *delays->gateways);
    if (delays->gateways == NULL) {
        return false;
    }
    size_t end = 0;
    for (size_t start = 0; start < count; start = end) {
        end = dls_group_end(members, count, start);
        delays->gateways[delays->n_gateways++] =
            measure_gateway(linker, &members[start], end - start, values_us);
    }
    return true;
}

/* --- Frames of several gateways ----------------------------------------- */

/* The frame with this first copy. */
struct frame {
    bool several; /* copies from two gateways or more */
    bool in_time; /* lost, but in time through another gateway */
};

static bool same_gateway(const struct dls_uplink *a, const struct dls_uplink *b)
{
    return memcmp(a->gateway, b->gateway, sizeof a->gateway) == 0;
}

/*
 * The first order of the copy "lost" leaves the server half of a round trip before its
 * capture. Is it in time if it goes to the gateway of the copy "other"?
 */
static bool in_time_through(const struct dls_linker *linker, const struct dls_uplink *lost,
                            const struct dls_uplink *other)
{
    int64_t lost_trip_us = 0;
    int64_t other_trip_us = 0;
    if (!dls_uplink_round_trip(linker, lost, &lost_trip_us) ||
        !dls_uplink_round_trip(linker, other, &other_trip_us)) {
        return false;
    }
    const struct dls_order *order = &linker->orders[lost->first_order];
    int64_t arrival_us = order->time_us - half(lost_trip_us) + half(other_trip_us) - other->time_us;
    int64_t needed_us = arrival_us + linker->lead_time_us;
    if (needed_us < dls_window_lead(linker, order->window)) {
        return true;
    }
    return order->window == DLS_WINDOW_RX1 &&
           needed_us + other_trip_us < dls_window_lead(linker, DLS_WINDOW_RX2);
}

static bool is_lost(const struct dls_uplink *uplink)
{
    return uplink->class == DLS_CLASS_LOST && !uplink->open;
}

static int compare_gateways(const void *key, const void *item)
{
    const struct dls_gateway_delays *gateway = item;
    return memcmp(key, gateway->gateway, sizeof gateway->gateway);
}

static void count_frame(const struct dls_uplink *keeper, const struct frame *frame,
                        struct dls_delays *delays)
{
    delays->frames++;
    if (is_lost(keeper)) {
        delays->lost++;
        delays->in_time += frame->in_time ? 1 : 0;
    }
    struct dls_gateway_delays *gateway =
        bsearch(keeper->gateway, delays->gateways, delays->n_gateways, sizeof *delays->gateways,
                compare_gateways);
    if (gateway != NULL && keeper->first_order != DLS_NO_INDEX) {
        gateway->answers++;
    }
}

/* The array has one element for each uplink, all 0. */
static void compare_copies(const struct dls_linker *linker, struct frame *frames,
                           struct dls_delays *delays)
{
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        const struct dls_uplink *copy = &linker->uplinks[i];
        const struct dls_uplink *keeper = &linker->uplinks[copy->keeper];
        struct frame *frame = &frames[copy->frame];
        if (!same_gateway(copy, &linker->uplinks[copy->frame])) {
            frame->several = true;
        }
        if (is_lost(keeper) && !same_gateway(copy, keeper) &&
            in_time_through(linker, keeper, copy)) {
            frame->in_time = true;
        }
    }
    for (size_t i = 0; i < linker->n_uplinks; i++) {
        if (frames[i].several) {
            count_frame(&linker->uplinks[linker->uplinks[i].keeper], &frames[i], delays);
        }
    }
}

/* --- Interface ---------------------------------------------------------- */

bool dls_delays_calculate(const struct dls_linker *linker, struct dls_delays *delays)
{
    *delays = (struct dls_delays){0};
    size_t count = linker->n_uplinks;
    if (count == 0) {
        return true;
    }
    struct dls_member *members = reallocarray(NULL, count, sizeof *members);
    int64_t *values_us = reallocarray(NULL, count, sizeof *values_us);
    struct frame *frames = calloc(count, sizeof *frames);
    bool success = members != NULL && values_us != NULL && frames != NULL &&
                   measure_gateways(linker, members, values_us, delays);
    if (success) {
        compare_copies(linker, frames, delays);
    }
    free(members);
    free(values_us);
    free(frames);
    return success;
}

void dls_delays_free(struct dls_delays *delays)
{
    free(delays->gateways);
    *delays = (struct dls_delays){0};
}
