/*
 * link.h - link each order to its uplink and each answer to its order, then give
 * one class to each uplink. The rules are in docs/spec/SPEC.md, section 9, and the
 * rules for several copies of a frame in section 13.
 *
 * All times are microseconds. An index refers to an array of the linker, because
 * an array can move when it grows.
 */
#ifndef DLS_LINK_H
#define DLS_LINK_H

#include "dls/datagram.h"
#include "dls/group.h"
#include "dls/semtech.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DLS_NO_INDEX UINT32_MAX

/*
 * The longest list: 2 million uplinks, orders, reports or PUSH_DATA. They stay until the end.
 * The Makefile gives a smaller number for one test.
 */
#ifndef DLS_MAX_ELEMENTS
#define DLS_MAX_ELEMENTS (UINT32_C(1) << 21)
#endif

/* The largest R + 1 s. */
#define DLS_MAX_LEAD_S 16

/* The gateway takes an order from its queue 30 to 40 ms before the start (F9). */
#define DLS_QUEUE_DELAY_US 35000

/* RX1 opens R after the uplink, and RX2 one second later. */
enum dls_window { DLS_WINDOW_RX1 = 0, DLS_WINDOW_RX2, DLS_WINDOW_COUNT };

enum dls_class {
    DLS_CLASS_RX1 = 0,
    DLS_CLASS_RX2,
    DLS_CLASS_LOST,
    DLS_CLASS_NO_ORDER,
    DLS_CLASS_COPY, /* another copy of the same frame has the class (section 13) */
    DLS_CLASS_COUNT
};

/* The two ends of a datagram, seen from the gateway. */
struct dls_path {
    uint8_t ip_version;
    uint8_t server[16];
    uint8_t gateway[16]; /* IP address, not the identifier */
    uint16_t server_port;
    uint16_t gateway_port;
};

/* A PUSH_DATA, also one without an uplink. */
struct dls_push {
    int64_t time_us;
    int64_t newest_us; /* the largest time of this PUSH_DATA and of those before it */
    struct dls_path path;
    uint8_t token[2];
    bool answered;
    int64_t answer_us; /* time of the PUSH_ACK, if answered */
};

/* A report of a gateway: the "stat" of a PUSH_DATA. */
struct dls_report {
    int64_t time_us;
    uint8_t gateway[DLS_GATEWAY_SIZE];
    bool has_txnb;
    uint32_t txnb; /* packets that the gateway transmitted since its last report */
};

struct dls_uplink {
    int64_t time_us;
    int64_t newest_us; /* the largest time of this uplink and of those before it */
    uint8_t gateway[DLS_GATEWAY_SIZE];
    uint32_t dev_addr;
    uint32_t tmst;
    uint32_t freq_hz;
    enum dls_modulation modu;
    uint32_t fsk_bps;
    uint16_t bw_khz;
    uint8_t sf;
    uint8_t size;
    uint16_t f_cnt;
    uint8_t mic[4];
    bool confirmed;
    uint32_t push;        /* index of its datagram */
    uint32_t first_order; /* index of its first order in the capture, or DLS_NO_INDEX */
    int64_t later_us;     /* the largest time from here to the next uplink */
    /*
     * The next fields are the result of dls_linker_finish(). After it, later_us is the largest
     * time to the end of the capture.
     */
    bool open;                        /* the class can still change */
    enum dls_class class;             /* class of the uplink */
    uint32_t order[DLS_WINDOW_COUNT]; /* index of the order that counts, or DLS_NO_INDEX */
    uint32_t frame;                   /* index of the first copy of the same frame */
    uint32_t keeper;                  /* index of the copy that has the class of the frame */
};

struct dls_order {
    int64_t time_us;
    int64_t newest_us; /* the largest time of this order and of those before it */
    int64_t airtime_us;
    uint32_t uplink; /* index of the uplink, or DLS_NO_INDEX */
    enum dls_window window;
    uint32_t freq_hz;
    struct dls_path path;
    uint8_t token[2];
    bool radio_busy; /* result of dls_linker_finish(): accepted, but not transmitted */
    bool answered;
    /* The next fields are valid if the order is answered, see struct dls_semtech_msg. */
    enum dls_tx_result result;
    enum dls_tx_result warning;
    char text[DLS_SEMTECH_ERROR_TEXT];        /* of the refusal, or of the warning */
    int64_t answer_us;                        /* time of the TX_ACK */
    uint8_t answer_gateway[DLS_GATEWAY_SIZE]; /* identifier in the TX_ACK */
};

/* An accepted order that counts, at the radio of the gateway of its uplink. */
struct dls_transmission {
    uint8_t gateway[DLS_GATEWAY_SIZE];
    int64_t start_us;
    uint32_t order; /* index */
};

/* Start value: {.lead_time_us = m, .rx1_delay_us = R}. */
struct dls_linker {
    int64_t lead_time_us;  /* time that the gateway needs before a transmission */
    uint32_t rx1_delay_us; /* 1 to 15 seconds */

    bool started;
    int64_t first_us; /* time of the first datagram */

    struct dls_uplink *uplinks;
    size_t n_uplinks;
    size_t max_uplinks; /* size of the array */
    struct dls_push *pushes;
    size_t n_pushes;
    size_t max_pushes;
    struct dls_report *reports;
    size_t n_reports;
    size_t max_reports;
    struct dls_order *orders;
    size_t n_orders;
    size_t max_orders;
    uint64_t window_orders[DLS_WINDOW_COUNT]; /* orders with an uplink, for each window */

    /* What is not used. */
    uint64_t bad_crc;
    uint64_t not_uplink;            /* rxpk with a CRC that is not bad, but not uplink data */
    uint64_t orders_without_uplink; /* they are in the array too */
    uint64_t answers_without_order;
    /* Of these orders: those that come 1 to 16 s after an uplink of their device: a wrong R. */
    uint64_t other_leads[DLS_MAX_LEAD_S + 1];
};

/* A datagram that the decoders refused: only its time counts. */
void dls_linker_datagram(struct dls_linker *linker, int64_t time_us);

/* A decoded message, in the order of the capture. false: no memory, or a list is full. */
bool dls_linker_message(struct dls_linker *linker, int64_t time_us,
                        const struct dls_datagram *datagram, const struct dls_semtech_msg *msg);

/* One list has DLS_MAX_ELEMENTS elements. */
bool dls_linker_is_full(const struct dls_linker *linker);

/* The time from the uplinks to many orders, in whole seconds. */
struct dls_lead {
    unsigned seconds;
    uint64_t orders;
};

/*
 * Do the orders show another value of R? {R + 1 s, their number} if there are orders for RX2 and
 * none for RX1: R is one second too short, or the server uses only RX2. Else the most frequent
 * value of other_leads. {0, 0} if nothing shows another value.
 */
struct dls_lead dls_linker_other_lead(const struct dls_linker *linker);

/*
 * The end of the capture: choose the orders that count, give the classes, and
 * replay the radio of each gateway. Call it one time. false: no memory.
 */
bool dls_linker_finish(struct dls_linker *linker);

/*
 * After dls_linker_finish(): the accepted orders that count, by gateway, then by start, then in
 * the order of the capture. Those with a busy radio are in the list too. The caller frees
 * *list, which can be NULL if *count is 0. false: no memory, and there is nothing to free.
 */
bool dls_linker_transmissions(const struct dls_linker *linker, struct dls_transmission **list,
                              size_t *count);

/* The gateway put the order in its queue. This does not mean "transmitted". */
bool dls_order_accepted(const struct dls_order *order);

/* cap(PULL_RESP) - cap(PUSH_DATA). The order must have an uplink. */
int64_t dls_order_arrival(const struct dls_linker *linker, const struct dls_order *order);

/* lead - m - arrival. Above 0, the order comes in time. The order must have an uplink. */
int64_t dls_order_margin(const struct dls_linker *linker, const struct dls_order *order);

/* R for RX1, R + 1 s for RX2. */
int64_t dls_window_lead(const struct dls_linker *linker, enum dls_window window);

/* cap(PUSH_ACK) - cap(PUSH_DATA) of the datagram of this uplink. false: no PUSH_ACK. */
bool dls_uplink_round_trip(const struct dls_linker *linker, const struct dls_uplink *uplink,
                           int64_t *round_trip_us);

/* Free the arrays. */
void dls_linker_free(struct dls_linker *linker);

#endif /* DLS_LINK_H */
