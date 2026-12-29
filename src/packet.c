/*
 * packet.c - the LoRaWAN frame of one packet of a Semtech message.
 */
#include "dls/packet.h"

enum dls_packet_error dls_packet_frame(const struct dls_packet *packet,
                                       struct dls_lorawan_frame *frame)
{
    if (packet->payload_status == DLS_PAYLOAD_BAD_BASE64) {
        return DLS_PACKET_BAD_BASE64;
    }
    if (packet->payload_status != DLS_PAYLOAD_OK) {
        return DLS_PACKET_BAD_SIZE;
    }
    switch (dls_lorawan_decode(packet->payload, packet->payload_len, frame)) {
    case DLS_LORAWAN_OK:
        return DLS_PACKET_NO_ERROR;
    case DLS_LORAWAN_SHORT:
        return DLS_PACKET_LORAWAN_SHORT;
    default:
        return DLS_PACKET_LORAWAN_BAD_OPTIONS;
    }
}
