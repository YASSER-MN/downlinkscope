/*
 * semtech.c - decoder for the Semtech UDP protocol, version 2.
 *
 * Header: version (1), token (2), type (1), then the EUI of the gateway (8)
 * for the messages PUSH_DATA, PULL_DATA and TX_ACK. A JSON text can follow.
 */
#include "dls/semtech.h"

#include <cJSON.h>
#include <stdbool.h>
#include <string.h>

#define PROTOCOL_VERSION 2
#define SHORT_HEADER 4U
#define LONG_HEADER 12U

/* --- JSON helpers ------------------------------------------------------- */

static bool is_blank(char c, bool nul_is_blank)
{
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || (nul_is_blank && c == '\0');
}

static bool all_blank(const char *text, size_t len, bool nul_is_blank)
{
    size_t i = 0;
    while (i < len && is_blank(text[i], nul_is_blank)) {
        i++;
    }
    return i == len;
}

/* First field with this name, or NULL. The case of the letters counts. */
static const cJSON *field(const cJSON *object, const char *name)
{
    return cJSON_GetObjectItemCaseSensitive(object, name);
}

/* --- TX_ACK ------------------------------------------------------------- */

static enum dls_tx_result tx_result_of(const char *code)
{
    static const struct {
        const char *code;
        enum dls_tx_result result;
    } codes[] = {
        {"", DLS_TX_ACCEPTED},
        {"NONE", DLS_TX_ACCEPTED},
        {"TOO_LATE", DLS_TX_TOO_LATE},
        {"TOO_EARLY", DLS_TX_TOO_EARLY},
        {"COLLISION_PACKET", DLS_TX_COLLISION_PACKET},
        {"COLLISION_BEACON", DLS_TX_COLLISION_BEACON},
        {"TX_FREQ", DLS_TX_FREQ},
        {"TX_POWER", DLS_TX_POWER},
        {"GPS_UNLOCKED", DLS_TX_GPS_UNLOCKED},
    };
    for (size_t i = 0; i < sizeof codes / sizeof codes[0]; i++) {
        if (strcmp(code, codes[i].code) == 0) {
            return codes[i].result;
        }
    }
    return DLS_TX_UNKNOWN;
}

/* Read "error" or "warn". An absent field changes nothing and is not an error. */
static enum dls_semtech_status read_tx_code(const cJSON *ack, const char *name,
                                            enum dls_tx_result *result, char *text)
{
    const cJSON *item = field(ack, name);
    if (item == NULL) {
        return DLS_SEMTECH_OK;
    }
    if (!cJSON_IsString(item)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    *result = tx_result_of(item->valuestring);
    size_t len = strnlen(item->valuestring, DLS_SEMTECH_ERROR_TEXT - 1);
    memcpy(text, item->valuestring, len);
    text[len] = '\0';
    return DLS_SEMTECH_OK;
}

/* "error" is read after "warn", so its text replaces the text of "warn". */
static enum dls_semtech_status read_tx_ack(const cJSON *root, struct dls_semtech_msg *out)
{
    const cJSON *ack = field(root, "txpk_ack");
    if (ack == NULL) {
        return DLS_SEMTECH_MISSING_FIELD;
    }
    if (!cJSON_IsObject(ack)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    enum dls_semtech_status status = read_tx_code(ack, "warn", &out->tx_warning, out->tx_error);
    if (status == DLS_SEMTECH_OK) {
        status = read_tx_code(ack, "error", &out->tx_result, out->tx_error);
    }
    return status;
}

/* --- Datagram ----------------------------------------------------------- */

static enum dls_semtech_status read_root(const cJSON *root, struct dls_semtech_msg *out)
{
    if (!cJSON_IsObject(root)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    return out->type == DLS_TX_ACK ? read_tx_ack(root, out) : DLS_SEMTECH_OK;
}

/* Parse the JSON text, read the fields, and free the tree. */
static enum dls_semtech_status decode_json(const char *text, size_t len,
                                           struct dls_semtech_msg *out)
{
    const char *end = NULL;
    cJSON *root = cJSON_ParseWithLengthOpts(text, len, &end, 0);
    if (root == NULL) {
        return DLS_SEMTECH_BAD_JSON;
    }
    enum dls_semtech_status status = DLS_SEMTECH_BAD_JSON;
    if (all_blank(end, len - (size_t)(end - text), false)) {
        status = read_root(root, out);
    }
    cJSON_Delete(root);
    return status;
}

static size_t header_size(uint8_t type)
{
    return type == DLS_PUSH_DATA || type == DLS_PULL_DATA || type == DLS_TX_ACK ? LONG_HEADER
                                                                                : SHORT_HEADER;
}

static enum dls_semtech_status check_header(const uint8_t *buf, size_t len)
{
    if (len < SHORT_HEADER) {
        return DLS_SEMTECH_SHORT;
    }
    if (buf[0] != PROTOCOL_VERSION) {
        return DLS_SEMTECH_BAD_VERSION;
    }
    if (buf[3] > DLS_TX_ACK) {
        return DLS_SEMTECH_BAD_TYPE;
    }
    return len < header_size(buf[3]) ? DLS_SEMTECH_SHORT : DLS_SEMTECH_OK;
}

/* A TX_ACK without text means "accepted". */
static bool has_json(enum dls_semtech_type type, const char *text, size_t len)
{
    if (type == DLS_TX_ACK) {
        return !all_blank(text, len, true);
    }
    return type == DLS_PUSH_DATA || type == DLS_PULL_RESP;
}

enum dls_semtech_status dls_semtech_decode(const uint8_t *buf, size_t len,
                                           struct dls_semtech_msg *out)
{
    memset(out, 0, sizeof *out);
    enum dls_semtech_status status = check_header(buf, len);
    if (status != DLS_SEMTECH_OK) {
        return status;
    }
    out->type = (enum dls_semtech_type)buf[3];
    memcpy(out->token, buf + 1, sizeof out->token);
    size_t head = header_size(buf[3]);
    if (head == LONG_HEADER) {
        memcpy(out->eui, buf + SHORT_HEADER, sizeof out->eui);
    }
    const char *text = (const char *)buf + head;
    return has_json(out->type, text, len - head) ? decode_json(text, len - head, out)
                                                 : DLS_SEMTECH_OK;
}

const char *dls_semtech_status_name(enum dls_semtech_status status)
{
    static const char *const names[] = {
        [DLS_SEMTECH_OK] = "OK",
        [DLS_SEMTECH_SHORT] = "SHORT",
        [DLS_SEMTECH_BAD_VERSION] = "BAD_VERSION",
        [DLS_SEMTECH_BAD_TYPE] = "BAD_TYPE",
        [DLS_SEMTECH_BAD_JSON] = "BAD_JSON",
        [DLS_SEMTECH_MISSING_FIELD] = "MISSING_FIELD",
        [DLS_SEMTECH_WRONG_FIELD_TYPE] = "WRONG_FIELD_TYPE",
        [DLS_SEMTECH_BAD_VALUE] = "BAD_VALUE",
        [DLS_SEMTECH_TOO_MANY_PACKETS] = "TOO_MANY_PACKETS",
    };
    size_t index = (size_t)status;
    return index < sizeof names / sizeof names[0] ? names[index] : "?";
}
