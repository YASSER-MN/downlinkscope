/*
 * txtime.h - the transmit time of each gateway in one hour, and the legal limit
 * of each band. The rules are in docs/spec/SPEC.md, section 12.
 *
 * This module only calculates. The text of the alarms is in display.h, and the
 * one of the indicators in report.h.
 */
#ifndef DLS_TXTIME_H
#define DLS_TXTIME_H

#include "dls/link.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* In the order of the frequency. DLS_BAND_COUNT: in no band. */
enum dls_band { DLS_BAND_865 = 0, DLS_BAND_868, DLS_BAND_869, DLS_BAND_COUNT };

struct dls_tx_alarm {
    int64_t time_us; /* end of the transmission */
    uint8_t gateway[DLS_GATEWAY_SIZE];
    enum dls_band band;
    int64_t used_us; /* above the limit of the band */
};

struct dls_txtime {
    struct dls_tx_alarm *alarms; /* by time, then gateway, then band */
    size_t n_alarms;
    int64_t highest_us[DLS_BAND_COUNT]; /* the highest sum of all the gateways, or
                                           0 */
};

/* After dls_linker_finish(). false: no memory, and there is nothing to free. */
bool dls_txtime_calculate(const struct dls_linker *linker, struct dls_txtime *txtime);

void dls_txtime_free(struct dls_txtime *txtime);

/* The limits in MHz, for example "868.0-868.6". Static text. */
const char *dls_band_name(enum dls_band band);

/* The longest transmit time in one hour. */
int64_t dls_band_limit_us(enum dls_band band);

#endif /* DLS_TXTIME_H */
