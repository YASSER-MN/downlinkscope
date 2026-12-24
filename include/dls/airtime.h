/*
 * airtime.h - time on air of a packet, as the gateway calculates it.
 */
#ifndef DLS_AIRTIME_H
#define DLS_AIRTIME_H

#include "dls/semtech.h"

#include <stdint.h>

/*
 * Time in whole microseconds, for a decoded packet: the bandwidth, or the FSK
 * rate, is not 0. The preamble has 8 symbols (LoRa) or 5 bytes (FSK).
 */
int64_t dls_airtime_us(const struct dls_packet *packet);

#endif /* DLS_AIRTIME_H */
