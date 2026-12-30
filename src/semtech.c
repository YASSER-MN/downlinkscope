/*
 * semtech.c - decoder for the Semtech UDP protocol, version 2.
 *
 * Header: version (1), token (2), type (1), then the EUI of the gateway (8)
 * for the messages PUSH_DATA, PULL_DATA and TX_ACK. A JSON text can follow.
 */
#include "dls/semtech.h"

#include "dls/base64.h"
#include "dls/text.h"

#include <cJSON.h>
#include <ctype.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#define PROTOCOL_VERSION 2
#define SHORT_HEADER 4U
#define LONG_HEADER 12U

/* --- JSON helpers ------------------------------------------------------- */

/*
 * cJSON returns NULL for a bad text, and also if there is no memory. This tells them apart.
 * reallocarray() as in the other files: tests/unit/test_memory.c replaces it by one that fails.
 */
static bool no_memory;

static void *allocate(size_t size)
{
    void *block = reallocarray(NULL, 1, size);
    no_memory = no_memory || block == NULL;
    return block;
}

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

/* Check the "\" at the start of text. "\u" needs 4 hexadecimal digits that are not 0000. */
static bool escape_is_valid(const char *text, size_t len)
{
    if (len < 2 || text[1] != 'u') {
        return true; /* cJSON checks the other escapes */
    }
    if (len < 6 || memcmp(text + 2, "0000", 4) == 0) {
        return false;
    }
    size_t i = 2;
    while (i < 6 && isxdigit((unsigned char)text[i])) {
        i++;
    }
    return i == 6;
}

/*
 * Refuse what cJSON accepts but JSON does not: control bytes, and "\u" without
 * 4 digits. Refuse "\u0000" too: cJSON gives C strings, so a NUL would hide the
 * text after it, and "\u0000TOO_LATE" would look like an accepted order.
 * Section 8 of the specification has the list of what the program still accepts.
 */
static bool text_is_clean(const char *text, size_t len)
{
    size_t i = 0;
    while (i < len) {
        if ((unsigned char)text[i] < ' ' && !is_blank(text[i], false)) {
            return false;
        }
        if (text[i] == '\\' && !escape_is_valid(text + i, len - i)) {
            return false;
        }
        i += text[i] == '\\' ? 2 : 1; /* the character after "\" is not a new escape */
    }
    return true;
}

/* First field with this name, or NULL. The case of the letters counts. */
static const cJSON *field(const cJSON *object, const char *name)
{
    return cJSON_GetObjectItemCaseSensitive(object, name);
}

/*
 * Read an integer from 0 to max. valuedouble is exact for these values;
 * valueint is not used, because it stops at 2147483647.
 */
static enum dls_semtech_status read_uint(const cJSON *item, uint32_t max, uint32_t *value)
{
    if (item == NULL) {
        return DLS_SEMTECH_MISSING_FIELD;
    }
    if (!cJSON_IsNumber(item)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    double number = item->valuedouble;
    if (!(number >= 0.0 && number <= (double)max)) {
        return DLS_SEMTECH_BAD_VALUE;
    }
    *value = (uint32_t)number;
    return (double)*value == number ? DLS_SEMTECH_OK : DLS_SEMTECH_BAD_VALUE;
}

static enum dls_semtech_status read_string(const cJSON *item, const char **text)
{
    if (item == NULL) {
        return DLS_SEMTECH_MISSING_FIELD;
    }
    if (!cJSON_IsString(item)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    *text = item->valuestring;
    return DLS_SEMTECH_OK;
}

/* --- Packets: rxpk and txpk --------------------------------------------- */

typedef enum dls_semtech_status (*field_reader)(const cJSON *object, struct dls_packet *out);

static enum dls_semtech_status read_tmst(const cJSON *object, struct dls_packet *out)
{
    enum dls_semtech_status status = read_uint(field(object, "tmst"), UINT32_MAX, &out->tmst);
    out->has_tmst = status == DLS_SEMTECH_OK;
    return status;
}

/* The time of an order: "imme" true, a counter value "tmst", or a GPS time "tmms". */
static enum dls_semtech_status read_order_time(const cJSON *object, struct dls_packet *out)
{
    const cJSON *imme = field(object, "imme");
    const cJSON *tmms = field(object, "tmms");
    if ((imme != NULL && !cJSON_IsBool(imme)) || (tmms != NULL && !cJSON_IsNumber(tmms))) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    out->imme = cJSON_IsTrue(imme) != 0;
    if (field(object, "tmst") == NULL && (out->imme || tmms != NULL)) {
        return DLS_SEMTECH_OK;
    }
    return read_tmst(object, out);
}

static enum dls_semtech_status read_ncrc(const cJSON *object, struct dls_packet *out)
{
    const cJSON *item = field(object, "ncrc");
    if (item != NULL && !cJSON_IsBool(item)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    out->ncrc = cJSON_IsTrue(item) != 0;
    return DLS_SEMTECH_OK;
}

/* "stat" of a packet is the result of the CRC of the radio. */
static enum dls_semtech_status read_crc(const cJSON *object, struct dls_packet *out)
{
    const cJSON *item = field(object, "stat");
    if (item == NULL) {
        return DLS_SEMTECH_OK;
    }
    if (!cJSON_IsNumber(item)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    for (int8_t crc = -1; crc <= 1; crc++) {
        if (item->valuedouble == (double)crc) {
            out->crc = crc;
            return DLS_SEMTECH_OK;
        }
    }
    return DLS_SEMTECH_BAD_VALUE;
}

/* The unit is MHz. The conversion rounds: 863.00981 is not exact in binary. */
static enum dls_semtech_status read_frequency(const cJSON *object, struct dls_packet *out)
{
    const cJSON *item = field(object, "freq");
    if (item == NULL) {
        return DLS_SEMTECH_MISSING_FIELD;
    }
    if (!cJSON_IsNumber(item)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    double hz = item->valuedouble * 1e6 + 0.5;
    if (!(hz >= 1.0 && hz < (double)UINT32_MAX + 1.0)) {
        return DLS_SEMTECH_BAD_VALUE;
    }
    out->freq_hz = (uint32_t)hz;
    return DLS_SEMTECH_OK;
}

/* For example "SF7BW125". */
static bool parse_lora_rate(const char *text, uint32_t *sf, uint32_t *bw_khz)
{
    if (strncmp(text, "SF", 2) != 0) {
        return false;
    }
    text += 2;
    if (!dls_text_read_digits(&text, 2, sf) || strncmp(text, "BW", 2) != 0) {
        return false;
    }
    text += 2;
    return dls_text_read_digits(&text, 3, bw_khz) && *text == '\0';
}

static enum dls_semtech_status read_lora_rate(const cJSON *item, struct dls_packet *out)
{
    const char *text = NULL;
    enum dls_semtech_status status = read_string(item, &text);
    if (status != DLS_SEMTECH_OK) {
        return status;
    }
    uint32_t sf = 0;
    uint32_t bw_khz = 0;
    if (!parse_lora_rate(text, &sf, &bw_khz) || sf < 5 || sf > 12 || bw_khz == 0) {
        return DLS_SEMTECH_BAD_VALUE;
    }
    out->sf = (uint8_t)sf;
    out->bw_khz = (uint16_t)bw_khz;
    return DLS_SEMTECH_OK;
}

/* "datr" is a string for LORA and a number for FSK. */
static enum dls_semtech_status read_modulation(const cJSON *object, struct dls_packet *out)
{
    const char *modu = NULL;
    enum dls_semtech_status status = read_string(field(object, "modu"), &modu);
    if (status != DLS_SEMTECH_OK) {
        return status;
    }
    const cJSON *datr = field(object, "datr");
    if (strcmp(modu, "LORA") == 0) {
        out->modu = DLS_MODU_LORA;
        return read_lora_rate(datr, out);
    }
    if (strcmp(modu, "FSK") == 0) {
        out->modu = DLS_MODU_FSK;
        status = read_uint(datr, UINT32_MAX, &out->fsk_bps);
        return status == DLS_SEMTECH_OK && out->fsk_bps == 0 ? DLS_SEMTECH_BAD_VALUE : status;
    }
    return DLS_SEMTECH_BAD_VALUE;
}

/* Gateways also send "OFF" and "?": the coding rate is then not known. */
static enum dls_semtech_status read_coding_rate(const cJSON *object, struct dls_packet *out)
{
    static const struct {
        const char *text;
        uint8_t cr;
    } rates[] = {{"4/5", 5}, {"4/6", 6}, {"2/3", 6}, {"4/7", 7}, {"4/8", 8}, {"1/2", 8}};
    const cJSON *item = field(object, "codr");
    if (item == NULL) {
        return DLS_SEMTECH_OK;
    }
    if (!cJSON_IsString(item)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    for (size_t i = 0; i < sizeof rates / sizeof rates[0]; i++) {
        if (strcmp(item->valuestring, rates[i].text) == 0) {
            out->cr = rates[i].cr;
        }
    }
    return DLS_SEMTECH_OK;
}

static void decode_payload(const char *data, struct dls_packet *out)
{
    size_t len = 0;
    enum dls_base64_status status = dls_base64_decode((const uint8_t *)data, strlen(data),
                                                      out->payload, sizeof out->payload, &len);
    if (status == DLS_BASE64_BAD_CHAR || status == DLS_BASE64_BAD_LENGTH) {
        out->payload_status = DLS_PAYLOAD_BAD_BASE64;
    } else if (status == DLS_BASE64_NO_SPACE || len != out->size) {
        out->payload_status = DLS_PAYLOAD_BAD_SIZE;
    } else {
        out->payload_status = DLS_PAYLOAD_OK;
        out->payload_len = out->size;
    }
}

static enum dls_semtech_status read_payload(const cJSON *object, struct dls_packet *out)
{
    uint32_t size = 0;
    enum dls_semtech_status status =
        read_uint(field(object, "size"), DLS_SEMTECH_MAX_PAYLOAD, &size);
    if (status != DLS_SEMTECH_OK) {
        return status;
    }
    const char *data = NULL;
    status = read_string(field(object, "data"), &data);
    if (status != DLS_SEMTECH_OK) {
        return status;
    }
    out->size = (uint8_t)size;
    decode_payload(data, out);
    return DLS_SEMTECH_OK;
}

static enum dls_semtech_status read_packet(const cJSON *object, const field_reader *readers,
                                           size_t n_readers, struct dls_packet *out)
{
    if (!cJSON_IsObject(object)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    enum dls_semtech_status status = DLS_SEMTECH_OK;
    for (size_t i = 0; i < n_readers && status == DLS_SEMTECH_OK; i++) {
        status = readers[i](object, out);
    }
    return status;
}

static enum dls_semtech_status read_rxpk(const cJSON *rxpk, struct dls_semtech_msg *out)
{
    static const field_reader readers[] = {read_tmst,       read_crc,         read_frequency,
                                           read_modulation, read_coding_rate, read_payload};
    if (!cJSON_IsArray(rxpk)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    const cJSON *item = NULL;
    cJSON_ArrayForEach(item, rxpk)
    {
        if (out->n_packets == DLS_SEMTECH_MAX_PACKETS) {
            return DLS_SEMTECH_TOO_MANY_PACKETS;
        }
        enum dls_semtech_status status = read_packet(
            item, readers, sizeof readers / sizeof readers[0], &out->packets[out->n_packets]);
        if (status != DLS_SEMTECH_OK) {
            return status;
        }
        out->n_packets++;
    }
    return DLS_SEMTECH_OK;
}

/* A PUSH_DATA has packets, or the status of the gateway ("stat"), or the two. */
static enum dls_semtech_status read_push_data(const cJSON *root, struct dls_semtech_msg *out)
{
    const cJSON *stat = field(root, "stat");
    const cJSON *rxpk = field(root, "rxpk");
    if (stat != NULL && !cJSON_IsObject(stat)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    out->has_stat = stat != NULL;
    out->has_txnb = read_uint(field(stat, "txnb"), UINT32_MAX, &out->txnb) == DLS_SEMTECH_OK;
    if (!out->has_txnb) {
        out->txnb = 0; /* read_uint() writes the whole part of 1.5 */
    }
    if (rxpk != NULL) {
        return read_rxpk(rxpk, out);
    }
    return stat != NULL ? DLS_SEMTECH_OK : DLS_SEMTECH_MISSING_FIELD;
}

static enum dls_semtech_status read_pull_resp(const cJSON *root, struct dls_semtech_msg *out)
{
    static const field_reader readers[] = {read_order_time, read_ncrc,        read_frequency,
                                           read_modulation, read_coding_rate, read_payload};
    const cJSON *txpk = field(root, "txpk");
    if (txpk == NULL) {
        return DLS_SEMTECH_MISSING_FIELD;
    }
    out->n_packets = 1;
    return read_packet(txpk, readers, sizeof readers / sizeof readers[0], &out->packets[0]);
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

static enum dls_semtech_status read_tx_ack(const cJSON *root, struct dls_semtech_msg *out)
{
    const cJSON *ack = field(root, "txpk_ack");
    if (ack == NULL) {
        return DLS_SEMTECH_MISSING_FIELD;
    }
    if (!cJSON_IsObject(ack)) {
        return DLS_SEMTECH_WRONG_FIELD_TYPE;
    }
    enum dls_semtech_status status = read_tx_code(ack, "warn", &out->tx_warning, out->tx_warn);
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
    if (out->type == DLS_PUSH_DATA) {
        return read_push_data(root, out);
    }
    return out->type == DLS_PULL_RESP ? read_pull_resp(root, out) : read_tx_ack(root, out);
}

/* Parse the JSON text, read the fields, and free the tree. */
static enum dls_semtech_status decode_json(const char *text, size_t len,
                                           struct dls_semtech_msg *out)
{
    if (!text_is_clean(text, len)) {
        return DLS_SEMTECH_BAD_JSON;
    }
    cJSON_Hooks hooks = {.malloc_fn = allocate, .free_fn = free};
    cJSON_InitHooks(&hooks);
    no_memory = false;
    const char *end = NULL;
    cJSON *root = cJSON_ParseWithLengthOpts(text, len, &end, 0);
    if (root == NULL) {
        return no_memory ? DLS_SEMTECH_NO_MEMORY : DLS_SEMTECH_BAD_JSON;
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

/* A TX_ACK without text means "accepted". Only blanks and zero bytes are no text either. After a
 * JSON text, a zero byte is an error (decode_json). */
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
    static const char *const names[DLS_SEMTECH_STATUS_COUNT] = {
        [DLS_SEMTECH_OK] = "OK",
        [DLS_SEMTECH_SHORT] = "SHORT",
        [DLS_SEMTECH_BAD_VERSION] = "BAD_VERSION",
        [DLS_SEMTECH_BAD_TYPE] = "BAD_TYPE",
        [DLS_SEMTECH_BAD_JSON] = "BAD_JSON",
        [DLS_SEMTECH_MISSING_FIELD] = "MISSING_FIELD",
        [DLS_SEMTECH_WRONG_FIELD_TYPE] = "WRONG_FIELD_TYPE",
        [DLS_SEMTECH_BAD_VALUE] = "BAD_VALUE",
        [DLS_SEMTECH_TOO_MANY_PACKETS] = "TOO_MANY_PACKETS",
        [DLS_SEMTECH_NO_MEMORY] = "NO_MEMORY",
    };
    return (size_t)status < DLS_SEMTECH_STATUS_COUNT ? names[status] : "?";
}
