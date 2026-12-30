/*
 * alarm.h - two signs of an attack that the Semtech UDP protocol permits: a repeated frame,
 * and a burst of join requests. The rules are in docs/spec/SPEC.md, section 12.
 *
 * This module only decides. display.h gives it the packets, and writes the text of -a.
 */
#ifndef DLS_ALARM_H
#define DLS_ALARM_H

#include "dls/lorawan.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DLS_BURST_JOINS 10
#define DLS_BURST_US INT64_C(10000000)

enum dls_alarm_kind { DLS_ALARM_NONE = 0, DLS_ALARM_REPLAY, DLS_ALARM_JOIN_BURST };

struct dls_alarm {
    enum dls_alarm_kind kind;
    /* The next fields are for a REPLAY only. */
    uint32_t dev_addr;
    uint16_t f_cnt;
    uint16_t newest_f_cnt; /* counter of the newest frame of this device */
    int64_t first_us;      /* time of the first arrival of the frame */
};

struct dls_alarm_tables;

/* Start: dls_alarms_init(). */
struct dls_alarms {
    uint64_t replays; /* number of alarms of each kind */
    uint64_t bursts;
    uint64_t frames;                 /* all the frames until now: the position of the present one */
    struct dls_alarm_tables *tables; /* about 4 MB, for all the devices and gateways */
};

/* false: no memory, and there is nothing to free. */
bool dls_alarms_init(struct dls_alarms *alarms);

/*
 * One frame of a PUSH_DATA, in the order of the capture. The caller leaves out a malformed
 * packet and a packet with a bad CRC. The result: zero or one alarm for this frame.
 */
struct dls_alarm dls_alarms_frame(struct dls_alarms *alarms, int64_t time_us,
                                  const uint8_t *gateway, const struct dls_lorawan_frame *frame);

void dls_alarms_free(struct dls_alarms *alarms);

#endif /* DLS_ALARM_H */
