/*
 * packet.h - the LoRaWAN frame of one packet of a Semtech message.
 *
 * One definition of a correct packet, for the text of -v, for the alarms and for the
 * linking.
 */
#ifndef DLS_PACKET_H
#define DLS_PACKET_H

#include "dls/lorawan.h"
#include "dls/semtech.h"

/* What can be wrong in one packet of a valid message. */
enum dls_packet_error {
    DLS_PACKET_BAD_BASE64 = 0,
    DLS_PACKET_BAD_SIZE,
    DLS_PACKET_LORAWAN_SHORT,
    DLS_PACKET_LORAWAN_BAD_OPTIONS,
    DLS_PACKET_NO_ERROR /* the last one: its value is the number of errors */
};
#define DLS_PACKET_ERROR_COUNT DLS_PACKET_NO_ERROR

/* Decode the frame. FSK packets carry LoRaWAN too. *frame is valid only without an error. */
enum dls_packet_error dls_packet_frame(const struct dls_packet *packet,
                                       struct dls_lorawan_frame *frame);

#endif /* DLS_PACKET_H */
