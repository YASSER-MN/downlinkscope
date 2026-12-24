/*
 * test_semtech.c - unit tests for the decoder of the Semtech UDP protocol.
 */
#include "dls/semtech.h"
#include "unity.h"

#include <stdlib.h>
#include <string.h>

void setUp(void) {}
void tearDown(void) {}

#define TEXT_MAX 60000U

static struct dls_semtech_msg msg;
static const uint8_t test_eui[8] = {0xD1, 0x5C, 0, 0, 0, 0, 0, 0x01};

/* Decode a heap copy of the exact size, so that the sanitizer sees a read outside. */
static enum dls_semtech_status decode(const uint8_t *bytes, size_t len)
{
    uint8_t *copy = malloc(len > 0 ? len : 1);
    TEST_ASSERT_NOT_NULL(copy);
    memcpy(copy, bytes, len);
    memset(&msg, 0xEE, sizeof msg);
    enum dls_semtech_status status = dls_semtech_decode(copy, len, &msg);
    free(copy);
    return status;
}

static size_t header_size(enum dls_semtech_type type)
{
    return type == DLS_PUSH_DATA || type == DLS_PULL_DATA || type == DLS_TX_ACK ? 12 : 4;
}

/* Decode a message with the token AB CD, the EUI d15c000000000001 and this text. */
static enum dls_semtech_status decode_bytes(enum dls_semtech_type type, const char *text,
                                            size_t text_len)
{
    static uint8_t bytes[12 + TEXT_MAX];
    size_t head = header_size(type);
    TEST_ASSERT_LESS_OR_EQUAL_size_t(TEXT_MAX, text_len);
    memset(bytes, 0, sizeof bytes);
    bytes[0] = 2;
    bytes[1] = 0xAB;
    bytes[2] = 0xCD;
    bytes[3] = (uint8_t)type;
    if (head == 12) {
        memcpy(bytes + 4, test_eui, sizeof test_eui);
    }
    memcpy(bytes + head, text, text_len);
    return decode(bytes, head + text_len);
}

static enum dls_semtech_status decode_text(enum dls_semtech_type type, const char *text)
{
    return decode_bytes(type, text, strlen(text));
}

static void check(enum dls_semtech_status expected, enum dls_semtech_type type, const char *text)
{
    TEST_ASSERT_EQUAL_INT_MESSAGE(expected, decode_text(type, text), text);
}

/* --- Header ------------------------------------------------------------- */

static void test_header_only_types(void)
{
    const uint8_t zero[8] = {0};
    check(DLS_SEMTECH_OK, DLS_PUSH_ACK, "");
    TEST_ASSERT_EQUAL_INT(DLS_PUSH_ACK, msg.type);
    TEST_ASSERT_EQUAL_HEX8(0xAB, msg.token[0]);
    TEST_ASSERT_EQUAL_HEX8(0xCD, msg.token[1]);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(zero, msg.eui, 8);
    check(DLS_SEMTECH_OK, DLS_PULL_ACK, "");
    TEST_ASSERT_EQUAL_INT(DLS_PULL_ACK, msg.type);
    check(DLS_SEMTECH_OK, DLS_PULL_DATA, "");
    TEST_ASSERT_EQUAL_INT(DLS_PULL_DATA, msg.type);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(test_eui, msg.eui, 8);
}

static void test_malformed_short(void)
{
    for (uint8_t type = 0; type <= 5; type++) {
        const uint8_t bytes[12] = {2, 0xAB, 0xCD, type};
        for (size_t len = 0; len < header_size((enum dls_semtech_type)type); len++) {
            TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_SHORT, decode(bytes, len));
        }
    }
}

static void test_malformed_header(void)
{
    uint8_t bytes[12] = {1, 0xAB, 0xCD, DLS_PULL_DATA};
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_VERSION, decode(bytes, sizeof bytes));
    bytes[0] = 3;
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_VERSION, decode(bytes, sizeof bytes));
    bytes[0] = 2;
    bytes[3] = 6;
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_TYPE, decode(bytes, sizeof bytes));
    bytes[3] = 0xFF;
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_TYPE, decode(bytes, sizeof bytes));
}

static void test_status_names(void)
{
    TEST_ASSERT_EQUAL_STRING("OK", dls_semtech_status_name(DLS_SEMTECH_OK));
    TEST_ASSERT_EQUAL_STRING("BAD_JSON", dls_semtech_status_name(DLS_SEMTECH_BAD_JSON));
    TEST_ASSERT_EQUAL_STRING("TOO_MANY_PACKETS",
                             dls_semtech_status_name(DLS_SEMTECH_TOO_MANY_PACKETS));
    enum dls_semtech_status damaged;
    memset(&damaged, 0x7F, sizeof damaged);
    TEST_ASSERT_EQUAL_STRING("?", dls_semtech_status_name(damaged));
}

/* --- TX_ACK ------------------------------------------------------------- */

static void check_accepted(const char *text, size_t text_len)
{
    TEST_ASSERT_EQUAL_INT_MESSAGE(DLS_SEMTECH_OK, decode_bytes(DLS_TX_ACK, text, text_len), text);
    TEST_ASSERT_EQUAL_INT(DLS_TX_ACK, msg.type);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(test_eui, msg.eui, 8);
    TEST_ASSERT_EQUAL_INT_MESSAGE(DLS_TX_ACCEPTED, msg.tx_result, text);
    TEST_ASSERT_EQUAL_INT_MESSAGE(DLS_TX_ACCEPTED, msg.tx_warning, text);
}

static void test_tx_ack_accepted_forms(void)
{
    const char *texts[] = {"{\"txpk_ack\":{\"error\":\"\"}}", "{\"txpk_ack\":{\"error\":\"NONE\"}}",
                           "{\"txpk_ack\":{}}"};
    check_accepted("", 0);
    check_accepted("\0", 1);
    check_accepted(" \t\r\n\0\0", 6);
    for (size_t i = 0; i < sizeof texts / sizeof texts[0]; i++) {
        check_accepted(texts[i], strlen(texts[i]));
    }
}

static void test_tx_ack_protocol_codes(void)
{
    const struct {
        const char *text;
        const char *code;
        enum dls_tx_result result;
    } cases[] = {
        {"{\"txpk_ack\":{\"error\":\"TOO_LATE\"}}", "TOO_LATE", DLS_TX_TOO_LATE},
        {"{\"txpk_ack\":{\"error\":\"TOO_EARLY\"}}", "TOO_EARLY", DLS_TX_TOO_EARLY},
        {"{\"txpk_ack\":{\"error\":\"COLLISION_PACKET\"}}", "COLLISION_PACKET",
         DLS_TX_COLLISION_PACKET},
        {"{\"txpk_ack\":{\"error\":\"COLLISION_BEACON\"}}", "COLLISION_BEACON",
         DLS_TX_COLLISION_BEACON},
        {"{\"txpk_ack\":{\"error\":\"TX_FREQ\"}}", "TX_FREQ", DLS_TX_FREQ},
        {"{\"txpk_ack\":{\"error\":\"TX_POWER\"}}", "TX_POWER", DLS_TX_POWER},
        {"{\"txpk_ack\":{\"error\":\"GPS_UNLOCKED\"}}", "GPS_UNLOCKED", DLS_TX_GPS_UNLOCKED},
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        check(DLS_SEMTECH_OK, DLS_TX_ACK, cases[i].text);
        TEST_ASSERT_EQUAL_INT_MESSAGE(cases[i].result, msg.tx_result, cases[i].code);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DLS_TX_ACCEPTED, msg.tx_warning, cases[i].code);
        TEST_ASSERT_EQUAL_STRING(cases[i].code, msg.tx_error);
    }
}

static void test_tx_ack_unknown_code(void)
{
    static char text[5100] = "{\"txpk_ack\":{\"error\":\"";
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"FOO\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_UNKNOWN, msg.tx_result);
    TEST_ASSERT_EQUAL_STRING("FOO", msg.tx_error);
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"too_late\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_UNKNOWN, msg.tx_result);

    size_t start = strlen(text);
    memset(text + start, 'A', 5000);
    memcpy(text + start + 5000, "\"}}", 4);
    check(DLS_SEMTECH_OK, DLS_TX_ACK, text);
    TEST_ASSERT_EQUAL_INT(DLS_TX_UNKNOWN, msg.tx_result);
    TEST_ASSERT_EQUAL_STRING("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", msg.tx_error); /* 31 */
}

/* sx1302_hal 2.1.0, send_tx_ack(): the order is in the queue, with a lower power. */
static void test_tx_ack_warning(void)
{
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"warn\":\"TX_POWER\",\"value\":27}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_ACCEPTED, msg.tx_result);
    TEST_ASSERT_EQUAL_INT(DLS_TX_POWER, msg.tx_warning);
    TEST_ASSERT_EQUAL_STRING("TX_POWER", msg.tx_error);

    check(DLS_SEMTECH_OK, DLS_TX_ACK,
          "{\"txpk_ack\":{\"warn\":\"TX_POWER\",\"error\":\"TOO_LATE\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_TOO_LATE, msg.tx_result);
    TEST_ASSERT_EQUAL_INT(DLS_TX_POWER, msg.tx_warning);
    TEST_ASSERT_EQUAL_STRING("TOO_LATE", msg.tx_error);
}

static void test_tx_ack_malformed(void)
{
    check(DLS_SEMTECH_MISSING_FIELD, DLS_TX_ACK, "{}");
    check(DLS_SEMTECH_MISSING_FIELD, DLS_TX_ACK, "{\"TXPK_ACK\":{\"error\":\"NONE\"}}");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_TX_ACK, "{\"txpk_ack\":\"NONE\"}");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":0}}");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":null}}");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_TX_ACK, "{\"txpk_ack\":{\"warn\":1}}");
}

/* --- JSON text ---------------------------------------------------------- */

/* The type TX_ACK without text is valid, so the cut starts after the first character. */
static void test_malformed_cut_tx_ack(void)
{
    const char *text = "{\"txpk_ack\":{\"error\":\"TOO_LATE\"}}";
    for (size_t len = 1; len < strlen(text); len++) {
        TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_JSON, decode_bytes(DLS_TX_ACK, text, len));
    }
}

static void test_malformed_text_after_end(void)
{
    check(DLS_SEMTECH_OK, DLS_TX_ACK, " {\"txpk_ack\":{}} \t\r\n");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{}}x");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{}} {}");
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_JSON,
                          decode_bytes(DLS_TX_ACK, "{\"txpk_ack\":{}}\0", 16));
}

static void test_malformed_root(void)
{
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_TX_ACK, "[]");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_TX_ACK, "null");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_TX_ACK, "12");
}

/* Without the nesting limit, the status would be WRONG_FIELD_TYPE. */
static void test_malformed_nesting(void)
{
    char text[300] = "{\"txpk_ack\":";
    size_t start = strlen(text);
    memset(text + start, '[', 100);
    memset(text + start + 100, ']', 100);
    text[start + 200] = '}';
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, text);
}

/* Two fields with the same name: the first one counts. */
static void test_malformed_duplicate_key(void)
{
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"TOO_LATE\",\"error\":\"NONE\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_TOO_LATE, msg.tx_result);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_header_only_types);
    RUN_TEST(test_malformed_short);
    RUN_TEST(test_malformed_header);
    RUN_TEST(test_status_names);
    RUN_TEST(test_tx_ack_accepted_forms);
    RUN_TEST(test_tx_ack_protocol_codes);
    RUN_TEST(test_tx_ack_unknown_code);
    RUN_TEST(test_tx_ack_warning);
    RUN_TEST(test_tx_ack_malformed);
    RUN_TEST(test_malformed_cut_tx_ack);
    RUN_TEST(test_malformed_text_after_end);
    RUN_TEST(test_malformed_root);
    RUN_TEST(test_malformed_nesting);
    RUN_TEST(test_malformed_duplicate_key);
    return UNITY_END();
}
