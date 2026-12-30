/*
 * airtime.c - time on air of a packet, as loragw_aux.c of Semtech calculates it.
 */
#include "dls/airtime.h"

/*
 * Symbols of the payload. A block of cr symbols (5 for the rate 4/5, 8 for 4/8) carries
 * 4 * (sf - 2 * low) bits. The first block, which carries the header, is in the constants.
 */
static int64_t payload_symbols(const struct dls_packet *packet)
{
    int64_t sf = packet->sf;
    int64_t low = sf >= 11 ? 1 : 0; /* "low data rate optimize" */
    int64_t bits =
        8 * (int64_t)packet->size - 4 * sf + (packet->ncrc ? 0 : 16) + (sf >= 7 ? 8 : 0) + 20;
    int64_t block = 4 * (sf - 2 * low);
    int64_t blocks = bits > 0 ? (bits + block - 1) / block : 0;
    int64_t symbols = packet->cr != 0 ? packet->cr : 5; /* cr is 5 for the rate 4/5 */
    return blocks * symbols;
}

int64_t dls_airtime_us(const struct dls_packet *packet)
{
    if (packet->modu == DLS_MODU_FSK) {
        int64_t bytes = 9 + (int64_t)packet->size + (packet->ncrc ? 0 : 2);
        return bytes * 8 * 1000000 / packet->fsk_bps;
    }
    int64_t symbol_us = (INT64_C(1000) << packet->sf) / packet->bw_khz;
    /* 8 + 4.25 + 8 symbols before the payload, and 2 more for SF5 and SF6: in quarters */
    int64_t quarters = (packet->sf >= 7 ? 81 : 89) + 4 * payload_symbols(packet);
    return quarters * symbol_us / 4;
}
