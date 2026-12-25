/*
 * txtime.c - the transmit time of each gateway and band in one hour.
 */
#include "dls/txtime.h"

#include "dls/tmst.h"

#include <stdlib.h>
#include <string.h>

#define HOUR_US (INT64_C(3600) * DLS_US_PER_S)

struct band_limits {
    const char *name;
    uint32_t first_hz;
    uint32_t last_hz; /* it is in the band */
    int64_t limit_us;
};

static const struct band_limits bands[DLS_BAND_COUNT] = {
    [DLS_BAND_865] = {"865.0-868.0", 865000000, 867999999, INT64_C(36) * DLS_US_PER_S},
    [DLS_BAND_868] = {"868.0-868.6", 868000000, 868600000, INT64_C(36) * DLS_US_PER_S},
    [DLS_BAND_869] = {"869.4-869.65", 869400000, 869650000, INT64_C(360) * DLS_US_PER_S},
};

const char *dls_band_name(enum dls_band band)
{
    return bands[band].name;
}

int64_t dls_band_limit_us(enum dls_band band)
{
    return bands[band].limit_us;
}

/* The transmissions of one gateway in one band that count for the last one of
 * them. */
struct window {
    size_t oldest; /* index of the first one that can count */
    int64_t used_us;
    bool above;
};

/* The band where the gateway transmitted this order, or DLS_BAND_COUNT. */
static enum dls_band band_of(const struct dls_order *order)
{
    if (order->radio_busy) {
        return DLS_BAND_COUNT;
    }
    size_t band = 0;
    while (band < DLS_BAND_COUNT &&
           (order->freq_hz < bands[band].first_hz || order->freq_hz > bands[band].last_hz)) {
        band++;
    }
    return (enum dls_band)band;
}

/*
 * The radio sends one frame after the other, so the ends of the transmissions
 * of a gateway go up as their starts: one that is too old for this end is too
 * old for all the next ones.
 */
static void add_transmission(const struct dls_linker *linker, const struct dls_transmission *list,
                             size_t index, struct window *windows, struct dls_txtime *txtime)
{
    const struct dls_order *order = &linker->orders[list[index].order];
    enum dls_band band = band_of(order);
    if (band == DLS_BAND_COUNT) {
        return;
    }
    struct window *window = &windows[band];
    int64_t end_us = list[index].start_us + order->airtime_us;
    for (; window->oldest < index && end_us - list[window->oldest].start_us >= HOUR_US;
         window->oldest++) {
        const struct dls_order *old = &linker->orders[list[window->oldest].order];
        window->used_us -= band_of(old) == band ? old->airtime_us : 0;
    }
    window->used_us += order->airtime_us;
    if (window->used_us > txtime->highest_us[band]) {
        txtime->highest_us[band] = window->used_us;
    }
    bool above = window->used_us > bands[band].limit_us;
    if (above && !window->above) {
        struct dls_tx_alarm *alarm = &txtime->alarms[txtime->n_alarms++];
        *alarm = (struct dls_tx_alarm){.time_us = end_us, .band = band, .used_us = window->used_us};
        memcpy(alarm->gateway, list[index].gateway, sizeof alarm->gateway);
    }
    window->above = above;
}

/* By time, then by gateway. A gateway sends one frame at a time: the band never
 * decides. */
static int compare_alarms(const void *left, const void *right)
{
    const struct dls_tx_alarm *a = left;
    const struct dls_tx_alarm *b = right;
    if (a->time_us != b->time_us) {
        return a->time_us > b->time_us ? 1 : -1;
    }
    int result = memcmp(a->gateway, b->gateway, sizeof a->gateway);
    return result != 0 ? result : (a->band > b->band) - (a->band < b->band);
}

bool dls_txtime_calculate(const struct dls_linker *linker, struct dls_txtime *txtime)
{
    *txtime = (struct dls_txtime){0};
    struct dls_transmission *list = NULL;
    size_t count = 0;
    if (!dls_linker_transmissions(linker, &list, &count)) {
        return false;
    }
    if (count == 0) {
        free(list);
        return true;
    }
    txtime->alarms = reallocarray(NULL, count, sizeof *txtime->alarms);
    if (txtime->alarms == NULL) {
        free(list);
        return false;
    }
    struct window windows[DLS_BAND_COUNT] = {0};
    for (size_t i = 0; i < count; i++) {
        if (i > 0 && memcmp(list[i].gateway, list[i - 1].gateway, sizeof list[i].gateway) != 0) {
            for (size_t band = 0; band < DLS_BAND_COUNT; band++) {
                windows[band] = (struct window){.oldest = i};
            }
        }
        add_transmission(linker, list, i, windows, txtime);
    }
    free(list);
    qsort(txtime->alarms, txtime->n_alarms, sizeof *txtime->alarms, compare_alarms);
    return true;
}

void dls_txtime_free(struct dls_txtime *txtime)
{
    free(txtime->alarms);
    *txtime = (struct dls_txtime){0};
}
