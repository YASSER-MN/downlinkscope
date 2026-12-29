/*
 * text.c - small parts of a text that several modules write or read.
 */
#include "dls/text.h"

#include "dls/group.h"

#include <inttypes.h>

const char *dls_text_decimal(char *text, int64_t value, int decimals)
{
    uint64_t unit = 1;
    for (int i = 0; i < decimals; i++) {
        unit *= 10;
    }
    uint64_t size = value < 0 ? 0 - (uint64_t)value : (uint64_t)value; /* also for INT64_MIN */
    snprintf(text, DLS_NUMBER_TEXT, "%s%" PRIu64 ".%0*" PRIu64, value < 0 ? "-" : "", size / unit,
             decimals, size % unit);
    return text;
}

void dls_text_gateway(FILE *out, const uint8_t *gateway)
{
    for (size_t i = 0; i < DLS_GATEWAY_SIZE; i++) {
        fprintf(out, "%02x", gateway[i]);
    }
}

bool dls_text_read_digits(const char **at, size_t max_digits, uint32_t *value)
{
    size_t n = 0;
    *value = 0;
    while (n < max_digits && **at >= '0' && **at <= '9') {
        *value = *value * 10 + (uint32_t)(**at - '0');
        (*at)++;
        n++;
    }
    return n > 0;
}
