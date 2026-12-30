/*
 * alarm.c - a repeated frame, and a burst of join requests.
 *
 * Each list keeps its newest elements: the element number n is at the place n modulo the
 * size. "The oldest" is a position in the capture, because the time can go back.
 */
#include "dls/alarm.h"

#include "dls/group.h"
#include "dls/tmst.h"

#include <stdlib.h>
#include <string.h>

#define MAX_DEVICES 4096
#define MAX_FRAMES 64 /* of one device */
#define MAX_GATEWAYS 256

/* A frame of a device. The address is not here: 16 bytes. */
struct seen_frame {
    int64_t first_us;
    uint8_t mic[4];
    uint16_t f_cnt;
};

struct device {
    uint64_t n_frames; /* different frames until now. The list has the last MAX_FRAMES */
    struct seen_frame frames[MAX_FRAMES];
};

struct gateway {
    uint8_t eui[DLS_GATEWAY_SIZE];
    uint64_t last;    /* position of its last join request */
    uint64_t n_joins; /* until now. The list has the last DLS_BURST_JOINS */
    int64_t joins_us[DLS_BURST_JOINS];
    bool in_burst;
};

/*
 * 4096 devices x 64 frames x 16 bytes: 4 MB, allocated one time. The addresses and the
 * positions are not in struct device: a search reads them all, and they are then side by side.
 */
struct dls_alarm_tables {
    size_t n_devices;
    uint32_t addresses[MAX_DEVICES];
    uint64_t last[MAX_DEVICES]; /* position of the last frame of the device */
    struct device devices[MAX_DEVICES];
    size_t n_gateways;
    struct gateway gateways[MAX_GATEWAYS];
};

bool dls_alarms_init(struct dls_alarms *alarms)
{
    *alarms = (struct dls_alarms){.tables = reallocarray(NULL, 1, sizeof *alarms->tables)};
    if (alarms->tables == NULL) {
        return false;
    }
    /* An element gets its values when it is used for the first time. */
    alarms->tables->n_devices = 0;
    alarms->tables->n_gateways = 0;
    return true;
}

/* --- Repeated frames ---------------------------------------------------- */

/* The place of the device. A new one takes a free place, or the one of the oldest device. */
static size_t place_of_device(struct dls_alarm_tables *tables, uint32_t dev_addr)
{
    size_t oldest = 0;
    for (size_t i = 0; i < tables->n_devices; i++) {
        if (tables->addresses[i] == dev_addr) {
            return i;
        }
        if (tables->last[i] < tables->last[oldest]) {
            oldest = i;
        }
    }
    size_t place = tables->n_devices < MAX_DEVICES ? tables->n_devices++ : oldest;
    tables->addresses[place] = dev_addr;
    tables->devices[place].n_frames = 0;
    return place;
}

/* The search goes from the newest frame to the oldest one. */
static struct dls_alarm check_uplink(struct dls_alarms *alarms, int64_t time_us,
                                     const struct dls_lorawan_frame *frame)
{
    size_t place = place_of_device(alarms->tables, frame->dev_addr);
    struct device *device = &alarms->tables->devices[place];
    alarms->tables->last[place] = alarms->frames;
    for (uint64_t age = 1; age <= MAX_FRAMES && age <= device->n_frames; age++) {
        const struct seen_frame *seen = &device->frames[(device->n_frames - age) % MAX_FRAMES];
        if (seen->f_cnt != frame->f_cnt || memcmp(seen->mic, frame->mic, sizeof seen->mic) != 0) {
            continue;
        }
        if (age == 1) {
            return (struct dls_alarm){.kind = DLS_ALARM_NONE};
        }
        alarms->replays++;
        return (struct dls_alarm){.kind = DLS_ALARM_REPLAY,
                                  .dev_addr = frame->dev_addr,
                                  .f_cnt = frame->f_cnt,
                                  .newest_f_cnt =
                                      device->frames[(device->n_frames - 1) % MAX_FRAMES].f_cnt,
                                  .first_us = seen->first_us};
    }
    struct seen_frame *newest = &device->frames[device->n_frames % MAX_FRAMES];
    *newest = (struct seen_frame){.first_us = time_us, .f_cnt = frame->f_cnt};
    memcpy(newest->mic, frame->mic, sizeof newest->mic);
    device->n_frames++;
    return (struct dls_alarm){.kind = DLS_ALARM_NONE};
}

/* --- Bursts of join requests -------------------------------------------- */

/* As place_of_device(). */
static struct gateway *find_gateway(struct dls_alarm_tables *tables, const uint8_t *eui)
{
    struct gateway *oldest = &tables->gateways[0];
    for (size_t i = 0; i < tables->n_gateways; i++) {
        struct gateway *gateway = &tables->gateways[i];
        if (dls_same_gateway(gateway->eui, eui)) {
            return gateway;
        }
        if (gateway->last < oldest->last) {
            oldest = gateway;
        }
    }
    struct gateway *place =
        tables->n_gateways < MAX_GATEWAYS ? &tables->gateways[tables->n_gateways++] : oldest;
    *place = (struct gateway){0};
    memcpy(place->eui, eui, sizeof place->eui);
    return place;
}

/* The last DLS_BURST_JOINS join requests came in less than DLS_BURST_US, also if the time goes
 * back. */
static bool is_burst(const struct gateway *gateway)
{
    int64_t first_us = gateway->joins_us[0];
    int64_t last_us = first_us;
    for (size_t i = 1; i < DLS_BURST_JOINS; i++) {
        int64_t time_us = gateway->joins_us[i];
        first_us = time_us < first_us ? time_us : first_us;
        last_us = dls_larger(last_us, time_us);
    }
    return gateway->n_joins >= DLS_BURST_JOINS && last_us - first_us < DLS_BURST_US;
}

static struct dls_alarm check_join(struct dls_alarms *alarms, int64_t time_us, const uint8_t *eui)
{
    struct gateway *gateway = find_gateway(alarms->tables, eui);
    gateway->last = alarms->frames;
    gateway->joins_us[gateway->n_joins % DLS_BURST_JOINS] = time_us;
    gateway->n_joins++;
    bool burst = is_burst(gateway);
    bool is_first = burst && !gateway->in_burst;
    gateway->in_burst = burst;
    alarms->bursts += is_first ? 1 : 0;
    return (struct dls_alarm){.kind = is_first ? DLS_ALARM_JOIN_BURST : DLS_ALARM_NONE};
}

/* --- Interface ---------------------------------------------------------- */

struct dls_alarm dls_alarms_frame(struct dls_alarms *alarms, int64_t time_us,
                                  const uint8_t *gateway, const struct dls_lorawan_frame *frame)
{
    alarms->frames++;
    if (frame->type == DLS_LORAWAN_JOIN_REQUEST) {
        return check_join(alarms, time_us, gateway);
    }
    if (frame->type == DLS_LORAWAN_UNCONF_UP || frame->type == DLS_LORAWAN_CONF_UP) {
        return check_uplink(alarms, time_us, frame);
    }
    return (struct dls_alarm){.kind = DLS_ALARM_NONE};
}

void dls_alarms_free(struct dls_alarms *alarms)
{
    free(alarms->tables);
    *alarms = (struct dls_alarms){0};
}
