/*
 * text.h - small parts of a text that several modules write or read.
 */
#ifndef DLS_TEXT_H
#define DLS_TEXT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#define DLS_NUMBER_TEXT 32 /* bytes for the text of dls_text_decimal() */

/*
 * A whole number with a decimal point, without "double": the text is exact. For example
 * -1500 with 3 decimals is "-1.500": microseconds become milliseconds. With 6 decimals,
 * they become seconds, and hertz become megahertz. The result is "text".
 */
const char *dls_text_decimal(char *text, int64_t value, int decimals);

/* The identifier of a gateway as 16 hexadecimal digits. */
void dls_text_gateway(FILE *out, const uint8_t *gateway);

/* Read 1 to max_digits digits (9 at most), and move *at after them. false: no digit. */
bool dls_text_read_digits(const char **at, size_t max_digits, uint32_t *value);

#endif /* DLS_TEXT_H */
