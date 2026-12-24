/*
 * base64.c - decoder for standard base64 (RFC 4648, section 4).
 */
#include "dls/base64.h"

#include <stdbool.h>
#include <string.h>

/* The position of a character is its value. */
static const char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/* Number of characters before the final "=" characters. */
static size_t length_without_padding(const uint8_t *text, size_t text_len)
{
    size_t n = text_len;
    while (n > 0 && text[n - 1] == '=') {
        n--;
    }
    return n;
}

/* The last group has 2 or 3 characters, or is complete. The padding is complete or absent. */
static bool lengths_are_valid(size_t n, size_t padding)
{
    size_t rest = n % 4;
    return rest != 1 && (padding == 0 || padding == (4 - rest) % 4);
}

/* Decode n characters. The caller checked the length and the space in out. */
static enum dls_base64_status decode_chars(const uint8_t *text, size_t n, uint8_t *out)
{
    uint32_t window = 0; /* the last characters, 6 bits for each */
    unsigned int bits = 0;
    for (size_t i = 0; i < n; i++) {
        /* strchr() also finds the final NUL of the alphabet, so NUL is refused first. */
        const char *found = text[i] == '\0' ? NULL : strchr(alphabet, text[i]);
        if (found == NULL) {
            return DLS_BASE64_BAD_CHAR;
        }
        window = (window << 6) | (uint32_t)(found - alphabet);
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            *out++ = (uint8_t)((window >> bits) & 0xFFU);
        }
    }
    return DLS_BASE64_OK;
}

enum dls_base64_status dls_base64_decode(const uint8_t *text, size_t text_len, uint8_t *out,
                                         size_t out_size, size_t *out_len)
{
    *out_len = 0;
    size_t n = length_without_padding(text, text_len);
    if (!lengths_are_valid(n, text_len - n)) {
        return DLS_BASE64_BAD_LENGTH;
    }
    size_t size = n / 4 * 3 + n % 4 * 3 / 4;
    if (size > out_size) {
        return DLS_BASE64_NO_SPACE;
    }
    enum dls_base64_status status = decode_chars(text, n, out);
    if (status == DLS_BASE64_OK) {
        *out_len = size;
    }
    return status;
}
