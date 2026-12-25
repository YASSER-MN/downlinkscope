/*
 * queue.c - the queue of the Semtech gateway, for the simulated gateway of the bench.
 *
 * The decision to accept or to refuse an order is the original code: jitqueue.c and
 * loragw_aux.c of sx1302_hal 2.1.0, in third_party/semtech, without a change. This
 * file only gives them the values of an order. bench/semtech_queue.py loads the
 * result, build/libgateway.so. All the times are the 32-bit counter of the gateway,
 * in microseconds.
 */
#include "jitqueue.h"
#include "loragw_aux.h"
#include "loragw_hal.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* The queue calls this function of loragw_hal.c, a file that needs the radio. This is
 * the same calculation for a LoRa packet: milliseconds, rounded to the nearest one. */
uint32_t lgw_time_on_air(const struct lgw_pkt_tx_s *packet)
{
    const uint32_t us = lora_packet_time_on_air(
        packet->bandwidth, (uint8_t)packet->datarate, packet->coderate, packet->preamble,
        packet->no_header, packet->no_crc, (uint8_t)packet->size, NULL, NULL, NULL);
    return (uint32_t)((double)us / 1000.0 + 0.5);
}

/* When jit_peek() drops the only order of the queue, it reads nodes[-1] (F15 of the
 * specification). It then gives no order, whatever it reads. The guard makes sure that
 * these bytes belong to us. */
struct dls_queue {
    struct jit_node_s guard;
    struct jit_queue_s queue;
};
_Static_assert(offsetof(struct dls_queue, queue) + offsetof(struct jit_queue_s, nodes) >=
                   sizeof(struct jit_node_s),
               "the node before the first one is outside of the memory");

size_t dls_queue_size(void);
void dls_queue_init(struct dls_queue *memory);
int dls_queue_order(struct dls_queue *memory, uint32_t now, uint32_t start,
                    uint8_t spreading_factor, uint16_t size, bool no_crc);
bool dls_queue_take(struct dls_queue *memory, uint32_t now, uint32_t *start);

size_t dls_queue_size(void)
{
    return sizeof(struct dls_queue);
}

void dls_queue_init(struct dls_queue *memory)
{
    *memory = (struct dls_queue){0};
    jit_queue_init(&memory->queue);
}

/* thread_down(): an order from the server, as LoRa with 125 kHz, 4/5 and 8 preamble symbols.
 * The result is a value of enum jit_error_e, 0 for an accepted order. */
int dls_queue_order(struct dls_queue *memory, uint32_t now, uint32_t start,
                    uint8_t spreading_factor, uint16_t size, bool no_crc)
{
    struct lgw_pkt_tx_s packet = {
        .tx_mode = TIMESTAMPED,
        .count_us = start,
        .modulation = MOD_LORA,
        .bandwidth = BW_125KHZ,
        .datarate = spreading_factor,
        .coderate = CR_LORA_4_5,
        .preamble = 8,
        .no_crc = no_crc,
        .size = size,
    };
    return (int)jit_enqueue(&memory->queue, now, &packet, JIT_PKT_TYPE_DOWNLINK_CLASS_A);
}

/* thread_jit(): take the next order from the queue if the gateway must give it to its radio
 * now. The result is false if there is no such order. */
bool dls_queue_take(struct dls_queue *memory, uint32_t now, uint32_t *start)
{
    struct jit_queue_s *queue = &memory->queue;
    struct lgw_pkt_tx_s packet;
    enum jit_pkt_type_e type;
    int index = -1;
    if (jit_peek(queue, now, &index) != JIT_ERROR_OK || index < 0 ||
        jit_dequeue(queue, index, &packet, &type) != JIT_ERROR_OK) {
        return false;
    }
    *start = packet.count_us;
    return true;
}
