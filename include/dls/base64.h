/*
 * base64.h - decoder for standard base64 (RFC 4648, section 4).
 *
 * The final padding is optional, because the examples of the Semtech protocol
 * document have both forms. Unused bits that are not zero are accepted.
 */
#ifndef DLS_BASE64_H
#define DLS_BASE64_H

#include <stddef.h>
#include <stdint.h>

enum dls_base64_status {
    DLS_BASE64_OK = 0,
    DLS_BASE64_BAD_CHAR,   /* not in the alphabet, or "=" before the end */
    DLS_BASE64_BAD_LENGTH, /* impossible number of characters or of "=" */
    DLS_BASE64_NO_SPACE    /* the result does not fit in the output */
};

/*
 * Decode text_len characters of text. The text needs no final NUL.
 * The function writes at most out_size bytes to out, and the number of
 * decoded bytes to *out_len (0 if the status is not OK).
 */
enum dls_base64_status dls_base64_decode(const uint8_t *text, size_t text_len, uint8_t *out,
                                         size_t out_size, size_t *out_len);

#endif /* DLS_BASE64_H */
