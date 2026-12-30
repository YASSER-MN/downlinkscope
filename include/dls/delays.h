/*
 * delays.h - where the time goes: the round trip of the link and the time of the
 * server, for each gateway. The rules are in docs/spec/SPEC.md, section 13.
 *
 * This module only calculates. The text of the option -d is in report.h.
 */
#ifndef DLS_DELAYS_H
#define DLS_DELAYS_H

#include "dls/link.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DLS_SPREAD_VALUES 5

/* The values at 0 (the smallest), 5, 50, 95 and 100 % of a list. */
struct dls_spread {
    size_t count; /* length of the list. 0: no value */
    int64_t values_us[DLS_SPREAD_VALUES];
};

/* Sort the list and take the five values. */
struct dls_spread dls_spread_of(int64_t *values_us, size_t count);

struct dls_gateway_delays {
    uint8_t gateway[DLS_GATEWAY_SIZE]; /* the first field: it is the key of a search */
    size_t uplinks;
    size_t with_order;
    struct dls_spread round_trip;
    struct dls_spread server;
    /* The largest round trip that is in time. Valid if the server has a value. */
    int64_t rx1_limit_us;
    int64_t rx2_limit_us;
    size_t answers; /* frames of several gateways with their answer through this one */
};

/* Start value: {0}. */
struct dls_delays {
    struct dls_gateway_delays *gateways; /* in the order of the identifier */
    size_t n_gateways;
    size_t frames;  /* frames with copies from two gateways or more */
    size_t lost;    /* those of the class LOST that are not open */
    size_t in_time; /* those that another gateway receives in time */
};

/* After dls_linker_finish(). false: no memory, and there is nothing to free. */
bool dls_delays_calculate(const struct dls_linker *linker, struct dls_delays *delays);

void dls_delays_free(struct dls_delays *delays);

#endif /* DLS_DELAYS_H */
