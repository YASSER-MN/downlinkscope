/*
 * test_semtech.c - unit tests for the decoder of the Semtech UDP protocol.
 */
#include "dls/semtech.h"
#include "unity.h"

#include <stdio.h>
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
    TEST_ASSERT_EQUAL_STRING("SHORT", dls_semtech_status_name(DLS_SEMTECH_SHORT));
    TEST_ASSERT_EQUAL_STRING("BAD_VERSION", dls_semtech_status_name(DLS_SEMTECH_BAD_VERSION));
    TEST_ASSERT_EQUAL_STRING("BAD_TYPE", dls_semtech_status_name(DLS_SEMTECH_BAD_TYPE));
    TEST_ASSERT_EQUAL_STRING("BAD_JSON", dls_semtech_status_name(DLS_SEMTECH_BAD_JSON));
    TEST_ASSERT_EQUAL_STRING("MISSING_FIELD", dls_semtech_status_name(DLS_SEMTECH_MISSING_FIELD));
    TEST_ASSERT_EQUAL_STRING("WRONG_FIELD_TYPE",
                             dls_semtech_status_name(DLS_SEMTECH_WRONG_FIELD_TYPE));
    TEST_ASSERT_EQUAL_STRING("BAD_VALUE", dls_semtech_status_name(DLS_SEMTECH_BAD_VALUE));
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
    TEST_ASSERT_EQUAL_STRING("TX_POWER", msg.tx_warn);
    TEST_ASSERT_EQUAL_STRING("", msg.tx_error);

    check(DLS_SEMTECH_OK, DLS_TX_ACK,
          "{\"txpk_ack\":{\"warn\":\"TX_POWER\",\"error\":\"TOO_LATE\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_TOO_LATE, msg.tx_result);
    TEST_ASSERT_EQUAL_INT(DLS_TX_POWER, msg.tx_warning);
    TEST_ASSERT_EQUAL_STRING("TOO_LATE", msg.tx_error);
    TEST_ASSERT_EQUAL_STRING("TX_POWER", msg.tx_warn);
    /* "NONE" is no refusal: the text of the warning stays. */
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"warn\":\"FOO\",\"error\":\"NONE\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_ACCEPTED, msg.tx_result);
    TEST_ASSERT_EQUAL_INT(DLS_TX_UNKNOWN, msg.tx_warning);
    TEST_ASSERT_EQUAL_STRING("FOO", msg.tx_warn);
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

/* --- Packets ------------------------------------------------------------ */

#define RX_PACKET                                                                                  \
    "{\"tmst\":100,\"stat\":1,\"freq\":868.1,\"modu\":\"LORA\",\"datr\":\"SF7BW125\","             \
    "\"codr\":\"4/5\",\"size\":3,\"data\":\"Zm9v\"}"
#define RX_TEXT "{\"rxpk\":[" RX_PACKET "]}"
#define TX_TEXT                                                                                    \
    "{\"txpk\":{\"imme\":false,\"tmst\":100,\"freq\":868.1,\"modu\":\"LORA\","                     \
    "\"datr\":\"SF7BW125\",\"codr\":\"4/5\",\"size\":3,\"data\":\"Zm9v\"}}"

/* Replace one part of a valid text, then decode it and compare the status. */
static void check_changed(enum dls_semtech_status expected, enum dls_semtech_type type,
                          const char *old, const char *new)
{
    static char text[2000];
    const char *valid = type == DLS_PULL_RESP ? TX_TEXT : RX_TEXT;
    const char *at = strstr(valid, old);
    TEST_ASSERT_NOT_NULL_MESSAGE(at, old);
    int len =
        snprintf(text, sizeof text, "%.*s%s%s", (int)(at - valid), valid, new, at + strlen(old));
    TEST_ASSERT_LESS_THAN_INT(sizeof text, len);
    check(expected, type, text);
}

/*
 * Example of the protocol document: Lora-net/packet_forwarder, PROTOCOL.TXT,
 * section 4. The first payload contains "-", which is not in the standard
 * alphabet, so this payload is malformed. The second packet is FSK. The third
 * payload has no padding.
 */
static void test_push_data_official_example(void)
{
    const uint8_t third[32] = {0xca, 0xc8, 0x11, 0x97, 0x8e, 0x76, 0xc4, 0xd2, 0xde, 0xa7, 0xd4,
                               0xb5, 0x35, 0x32, 0x20, 0xda, 0x5a, 0x26, 0x28, 0x3c, 0x54, 0x82,
                               0x7d, 0xc3, 0x27, 0xb0, 0xc4, 0xf9, 0xbd, 0x34, 0x02, 0xcb};
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA,
          "{\"rxpk\":[{\"time\":\"2013-03-31T16:21:17.528002Z\",\"tmst\":3512348611,\"chan\":2,"
          "\"rfch\":0,\"freq\":866.349812,\"stat\":1,\"modu\":\"LORA\",\"datr\":\"SF7BW125\","
          "\"codr\":\"4/6\",\"rssi\":-35,\"lsnr\":5.1,\"size\":32,"
          "\"data\":\"-DS4CGaDCdG+48eJNM3Vai-zDpsR71Pn9CPA9uCON84\"},"
          "{\"time\":\"2013-03-31T16:21:17.530974Z\",\"tmst\":3512348514,\"chan\":9,\"rfch\":1,"
          "\"freq\":869.1,\"stat\":1,\"modu\":\"FSK\",\"datr\":50000,\"rssi\":-75,\"size\":16,"
          "\"data\":\"VEVTVF9QQUNLRVRfMTIzNA==\"},"
          "{\"time\":\"2013-03-31T16:21:17.532038Z\",\"tmst\":3316387610,\"chan\":0,\"rfch\":0,"
          "\"freq\":863.00981,\"stat\":1,\"modu\":\"LORA\",\"datr\":\"SF10BW125\","
          "\"codr\":\"4/7\",\"rssi\":-38,\"lsnr\":5.5,\"size\":32,"
          "\"data\":\"ysgRl452xNLep9S1NTIg2lomKDxUgn3DJ7DE+b00Ass\"}]}");
    TEST_ASSERT_EQUAL_UINT16(3, msg.n_packets);

    const struct dls_packet *p = &msg.packets[0];
    TEST_ASSERT_TRUE(p->has_tmst);
    TEST_ASSERT_EQUAL_UINT32(3512348611U, p->tmst);
    TEST_ASSERT_EQUAL_UINT32(866349812U, p->freq_hz);
    TEST_ASSERT_EQUAL_INT(DLS_MODU_LORA, p->modu);
    TEST_ASSERT_EQUAL_UINT8(7, p->sf);
    TEST_ASSERT_EQUAL_UINT16(125, p->bw_khz);
    TEST_ASSERT_EQUAL_UINT8(6, p->cr);
    TEST_ASSERT_EQUAL_INT8(1, p->crc);
    TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_BAD_BASE64, p->payload_status);
    TEST_ASSERT_EQUAL_UINT8(32, p->size);
    TEST_ASSERT_EQUAL_UINT8(0, p->payload_len);

    p = &msg.packets[1];
    TEST_ASSERT_EQUAL_UINT32(3512348514U, p->tmst);
    TEST_ASSERT_EQUAL_UINT32(869100000U, p->freq_hz);
    TEST_ASSERT_EQUAL_INT(DLS_MODU_FSK, p->modu);
    TEST_ASSERT_EQUAL_UINT32(50000U, p->fsk_bps);
    TEST_ASSERT_EQUAL_UINT8(0, p->cr);
    TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_OK, p->payload_status);
    TEST_ASSERT_EQUAL_UINT8(16, p->payload_len);
    TEST_ASSERT_EQUAL_MEMORY("TEST_PACKET_1234", p->payload, 16);

    p = &msg.packets[2];
    TEST_ASSERT_EQUAL_UINT32(3316387610U, p->tmst);
    TEST_ASSERT_EQUAL_UINT32(863009810U, p->freq_hz);
    TEST_ASSERT_EQUAL_UINT8(10, p->sf);
    TEST_ASSERT_EQUAL_UINT8(7, p->cr);
    TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_OK, p->payload_status);
    TEST_ASSERT_EQUAL_UINT8(32, p->payload_len);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(third, p->payload, 32);
}

static void test_push_data_header(void)
{
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, RX_TEXT);
    TEST_ASSERT_EQUAL_INT(DLS_PUSH_DATA, msg.type);
    TEST_ASSERT_EQUAL_HEX8(0xAB, msg.token[0]);
    TEST_ASSERT_EQUAL_HEX8(0xCD, msg.token[1]);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(test_eui, msg.eui, 8);
    TEST_ASSERT_EQUAL_UINT16(1, msg.n_packets);
    TEST_ASSERT_EQUAL_MEMORY("foo", msg.packets[0].payload, 3);
}

static void test_push_data_tmst_limits(void)
{
    const struct {
        const char *text;
        uint32_t value;
    } valid[] = {{"\"tmst\":0,", 0U},
                 {"\"tmst\":2147483647,", 2147483647U},
                 {"\"tmst\":2147483648,", 2147483648U},
                 {"\"tmst\":4294967295,", 4294967295U}};
    const char *bad[] = {"\"tmst\":-1,", "\"tmst\":4294967296,", "\"tmst\":1.5,", "\"tmst\":1e300,",
                         "\"tmst\":1e999,"};
    for (size_t i = 0; i < sizeof valid / sizeof valid[0]; i++) {
        check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"tmst\":100,", valid[i].text);
        TEST_ASSERT_EQUAL_UINT32(valid[i].value, msg.packets[0].tmst);
        check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, "\"tmst\":100,", valid[i].text);
        TEST_ASSERT_TRUE(msg.packets[0].has_tmst);
        TEST_ASSERT_EQUAL_UINT32(valid[i].value, msg.packets[0].tmst);
    }
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"tmst\":100,", bad[i]);
        check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PULL_RESP, "\"tmst\":100,", bad[i]);
    }
    check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "\"tmst\":100,", "\"tmst\":\"12\",");
}

/* The unit is MHz. The largest value is 4294967295 Hz. */
static void test_push_data_frequency(void)
{
    const char *bad[] = {"\"freq\":0,", "\"freq\":-868.1,", "\"freq\":4294.967296,",
                         "\"freq\":1e300,", "\"freq\":0.0000001,"};
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"freq\":868.1,", "\"freq\":4294.967295,");
    TEST_ASSERT_EQUAL_UINT32(4294967295U, msg.packets[0].freq_hz);
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"freq\":868.1,", "\"freq\":0.000001,");
    TEST_ASSERT_EQUAL_UINT32(1U, msg.packets[0].freq_hz);
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"freq\":868.1,", bad[i]);
    }
}

static void test_push_data_datr(void)
{
    const char *bad[] = {"\"SF4BW125\"",  "\"SF13BW125\"", "\"SF7BW\"",     "\"SF7BW0\"",
                         "\"BW125\"",     "\"SFBW125\"",   "\"SF7BW125 \"", "\"SF7BW1250\"",
                         "\"SF-7BW125\"", "\"sf7bw125\"",  "\"\"",          "\"SX7BW125\"",
                         "\"SF7BX125\"",  "\"SF7XX125\""};
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"SF7BW125\"", "\"SF12BW500\"");
    TEST_ASSERT_EQUAL_UINT8(12, msg.packets[0].sf);
    TEST_ASSERT_EQUAL_UINT16(500, msg.packets[0].bw_khz);
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"SF7BW125\"", "\"SF5BW250\"");
    TEST_ASSERT_EQUAL_UINT8(5, msg.packets[0].sf);
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"SF7BW125\"", "\"SF9BW125\"");
    TEST_ASSERT_EQUAL_UINT8(9, msg.packets[0].sf);
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"SF7BW125\"", bad[i]);
    }
    /* The type of "datr" depends on the modulation. */
    check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "\"SF7BW125\"", "50000");
    check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "\"LORA\"", "\"FSK\"");
    check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"LORA\"", "\"AM\"");
    check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"LORA\",\"datr\":\"SF7BW125\"",
                  "\"FSK\",\"datr\":0");
}

static void test_push_data_coding_rate(void)
{
    const struct {
        const char *text;
        uint8_t cr;
    } cases[] = {
        {"\"codr\":\"4/5\",", 5}, {"\"codr\":\"4/6\",", 6}, {"\"codr\":\"2/3\",", 6},
        {"\"codr\":\"4/7\",", 7}, {"\"codr\":\"4/8\",", 8}, {"\"codr\":\"1/2\",", 8},
        {"\"codr\":\"OFF\",", 0}, {"\"codr\":\"?\",", 0},   {"", 0},
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"codr\":\"4/5\",", cases[i].text);
        TEST_ASSERT_EQUAL_UINT8_MESSAGE(cases[i].cr, msg.packets[0].cr, cases[i].text);
    }
}

static void test_push_data_crc(void)
{
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"stat\":1,", "\"stat\":-1,");
    TEST_ASSERT_EQUAL_INT8(-1, msg.packets[0].crc);
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"stat\":1,", "");
    TEST_ASSERT_EQUAL_INT8(0, msg.packets[0].crc);
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"stat\":1,", "\"stat\":0,");
    TEST_ASSERT_EQUAL_INT8(0, msg.packets[0].crc);
    check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "\"stat\":1,", "\"stat\":\"1\",");
    check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"stat\":1,", "\"stat\":2,");
    check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"stat\":1,", "\"stat\":-2,");
}

static void test_push_data_stat_only(void)
{
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, "{\"stat\":{\"rxnb\":2,\"ackr\":100.0}}");
    TEST_ASSERT_EQUAL_INT(DLS_PUSH_DATA, msg.type);
    TEST_ASSERT_EQUAL_UINT16(0, msg.n_packets);
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, "{\"rxpk\":[]}");
    TEST_ASSERT_EQUAL_UINT16(0, msg.n_packets);
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, "{\"rxpk\":[" RX_PACKET "],\"stat\":{\"rxnb\":2}}");
    TEST_ASSERT_EQUAL_UINT16(1, msg.n_packets);
    check(DLS_SEMTECH_MISSING_FIELD, DLS_PUSH_DATA, "{}");
}

/* A report with this text for "txnb", for example ",\"txnb\":5". */
static void check_txnb(const char *text, bool expected, uint32_t value)
{
    char body[200];
    snprintf(body, sizeof body, "{\"stat\":{\"rxnb\":2%s}}", text);
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, body);
    TEST_ASSERT_TRUE(msg.has_stat);
    TEST_ASSERT_EQUAL_INT(expected, msg.has_txnb);
    TEST_ASSERT_EQUAL_UINT32(value, msg.txnb);
}

/* A "txnb" that is not an integer of 32 bits is the same as no "txnb": the datagram is correct. */
static void test_stat_txnb(void)
{
    check_txnb(",\"txnb\":0", true, 0);
    check_txnb(",\"txnb\":4294967295", true, UINT32_MAX);
    check_txnb(",\"txnb\":2147483648", true, 2147483648U);
    check_txnb("", false, 0);
    check_txnb(",\"txnb\":4294967296", false, 0);
    check_txnb(",\"txnb\":-1", false, 0);
    check_txnb(",\"txnb\":1.5", false, 0);
    check_txnb(",\"txnb\":\"5\"", false, 0);
    check_txnb(",\"txnb\":null", false, 0);
}

/* A report can come with packets. Without "stat", there is no report. */
static void test_stat_with_packets(void)
{
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, "{\"rxpk\":[" RX_PACKET "],\"stat\":{\"txnb\":7}}");
    TEST_ASSERT_TRUE(msg.has_stat);
    TEST_ASSERT_EQUAL_UINT32(7, msg.txnb);
    TEST_ASSERT_EQUAL_UINT16(1, msg.n_packets);
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, "{\"rxpk\":[" RX_PACKET "],\"txnb\":7}");
    TEST_ASSERT_FALSE(msg.has_stat);
    TEST_ASSERT_FALSE(msg.has_txnb);
}

/* A text with n equal packets. */
static const char *many_packets(size_t n)
{
    static char text[TEXT_MAX];
    size_t len = 9;
    memcpy(text, "{\"rxpk\":[", len);
    for (size_t i = 0; i < n; i++) {
        text[len] = ',';
        size_t start = i == 0 ? len : len + 1;
        TEST_ASSERT_LESS_THAN_size_t(sizeof text, start + sizeof RX_PACKET + 2);
        memcpy(text + start, RX_PACKET, sizeof RX_PACKET - 1);
        len = start + sizeof RX_PACKET - 1;
    }
    memcpy(text + len, "]}", 3);
    return text;
}

static void test_push_data_capacity(void)
{
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_OK, decode_text(DLS_PUSH_DATA, many_packets(255)));
    TEST_ASSERT_EQUAL_UINT16(255, msg.n_packets);
    TEST_ASSERT_EQUAL_UINT32(100U, msg.packets[254].tmst);
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_TOO_MANY_PACKETS,
                          decode_text(DLS_PUSH_DATA, many_packets(256)));
}

/* The largest payload has 255 bytes: 340 characters. 342 characters are 256 bytes. */
static void test_push_data_largest_payload(void)
{
    char data[343];
    char field[400];
    memset(data, '/', sizeof data);
    data[340] = '\0';
    TEST_ASSERT_GREATER_THAN_INT(
        0, snprintf(field, sizeof field, "\"size\":255,\"data\":\"%s\"", data));
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"size\":3,\"data\":\"Zm9v\"", field);
    TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_OK, msg.packets[0].payload_status);
    TEST_ASSERT_EQUAL_UINT8(255, msg.packets[0].payload_len);
    TEST_ASSERT_EACH_EQUAL_HEX8(0xFF, msg.packets[0].payload, 255);

    data[340] = '/';
    data[342] = '\0';
    TEST_ASSERT_GREATER_THAN_INT(
        0, snprintf(field, sizeof field, "\"size\":255,\"data\":\"%s\"", data));
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"size\":3,\"data\":\"Zm9v\"", field);
    TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_BAD_SIZE, msg.packets[0].payload_status);
    TEST_ASSERT_EQUAL_UINT8(0, msg.packets[0].payload_len);
}

static size_t from_hex(const char *hex, uint8_t *out, size_t out_size)
{
    size_t len = strlen(hex) / 2;
    TEST_ASSERT_LESS_OR_EQUAL_size_t(out_size, len);
    for (size_t i = 0; i < len; i++) {
        const char digits[3] = {hex[2 * i], hex[2 * i + 1], '\0'};
        out[i] = (uint8_t)strtoul(digits, NULL, 16);
    }
    return len;
}

/*
 * Two real orders. Source: capture of the project bench, 24 December 2026,
 * ChirpStack 4.20.1 and Gateway Bridge 4.1.2.
 */
static void test_pull_resp_chirpstack_rx1(void)
{
    const uint8_t payload[12] = {0x60, 0, 0x50, 0xd1, 0, 0xa0, 0, 0, 0xe6, 0x7d, 0x81, 0x51};
    uint8_t bytes[400];
    size_t len = from_hex(
        "021f24037b227478706b223a7b22696d6d65223a66616c73652c2272666368223a302c22706f7765223a31362c"
        "22616e74223a302c22627264223a302c22746d7374223a313833333531333137312c2266726571223a3836382e"
        "312c226d6f6475223a224c4f5241222c2264617472223a225346374257313235222c22636f6472223a22342f35"
        "222c2269706f6c223a747275652c2273697a65223a31322c2264617461223a2259414251305143674141446d66"
        "594652227d7d",
        bytes, sizeof bytes);
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_OK, decode(bytes, len));
    TEST_ASSERT_EQUAL_INT(DLS_PULL_RESP, msg.type);
    TEST_ASSERT_EQUAL_HEX8(0x1f, msg.token[0]);
    TEST_ASSERT_EQUAL_HEX8(0x24, msg.token[1]);
    TEST_ASSERT_EQUAL_UINT16(1, msg.n_packets);
    const struct dls_packet *p = &msg.packets[0];
    TEST_ASSERT_FALSE(p->imme);
    TEST_ASSERT_TRUE(p->has_tmst);
    TEST_ASSERT_EQUAL_UINT32(1833513171U, p->tmst);
    TEST_ASSERT_EQUAL_UINT32(868100000U, p->freq_hz);
    TEST_ASSERT_EQUAL_INT(DLS_MODU_LORA, p->modu);
    TEST_ASSERT_EQUAL_UINT8(7, p->sf);
    TEST_ASSERT_EQUAL_UINT16(125, p->bw_khz);
    TEST_ASSERT_EQUAL_UINT8(5, p->cr);
    TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_OK, p->payload_status);
    TEST_ASSERT_EQUAL_UINT8(12, p->payload_len);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(payload, p->payload, 12);
}

static void test_pull_resp_chirpstack_rx2(void)
{
    const uint8_t payload[12] = {0x60, 0, 0x50, 0xd1, 0, 0xa0, 0x02, 0, 0x0f, 0x5f, 0x62, 0xfe};
    uint8_t bytes[400];
    size_t len = from_hex(
        "02dcec037b227478706b223a7b22696d6d65223a66616c73652c2272666368223a302c22706f7765223a32392c"
        "22616e74223a302c22627264223a302c22746d7374223a313836333539393936342c2266726571223a3836392e"
        "3532352c226d6f6475223a224c4f5241222c2264617472223a22534631324257313235222c22636f6472223a22"
        "342f35222c2269706f6c223a747275652c2273697a65223a31322c2264617461223a2259414251305143674167"
        "415058324c2b227d7d",
        bytes, sizeof bytes);
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_OK, decode(bytes, len));
    TEST_ASSERT_EQUAL_HEX8(0xdc, msg.token[0]);
    TEST_ASSERT_EQUAL_HEX8(0xec, msg.token[1]);
    const struct dls_packet *p = &msg.packets[0];
    TEST_ASSERT_EQUAL_UINT32(1863599964U, p->tmst);
    TEST_ASSERT_EQUAL_UINT32(869525000U, p->freq_hz);
    TEST_ASSERT_EQUAL_UINT8(12, p->sf);
    TEST_ASSERT_EQUAL_UINT8(12, p->payload_len);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(payload, p->payload, 12);
}

/* An order needs a time: immediately, a counter value, or a GPS time (tmms). */
static void test_pull_resp_imme(void)
{
    const char *old = "\"imme\":false,\"tmst\":100,";
    check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, old, "\"imme\":true,");
    TEST_ASSERT_TRUE(msg.packets[0].imme);
    TEST_ASSERT_FALSE(msg.packets[0].has_tmst);
    check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, old, "\"tmms\":1234567890123,");
    TEST_ASSERT_FALSE(msg.packets[0].imme);
    TEST_ASSERT_FALSE(msg.packets[0].has_tmst);
    check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, old, "\"tmst\":7,");
    TEST_ASSERT_FALSE(msg.packets[0].imme);
    TEST_ASSERT_EQUAL_UINT32(7U, msg.packets[0].tmst);
    /* A counter value is also read if the order has another time. */
    check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, old, "\"imme\":true,\"tmst\":7,");
    TEST_ASSERT_TRUE(msg.packets[0].imme);
    TEST_ASSERT_TRUE(msg.packets[0].has_tmst);
    TEST_ASSERT_EQUAL_UINT32(7U, msg.packets[0].tmst);
    check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, old, "\"tmms\":1234567890123,\"tmst\":7,");
    TEST_ASSERT_FALSE(msg.packets[0].imme);
    TEST_ASSERT_TRUE(msg.packets[0].has_tmst);
    TEST_ASSERT_EQUAL_UINT32(7U, msg.packets[0].tmst);
    check_changed(DLS_SEMTECH_MISSING_FIELD, DLS_PULL_RESP, old, "");
    check_changed(DLS_SEMTECH_MISSING_FIELD, DLS_PULL_RESP, old, "\"imme\":false,");
    check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PULL_RESP, old, "\"imme\":1,\"tmst\":7,");
    check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PULL_RESP, old, "\"tmms\":\"1\",");
}

static void test_ncrc_values(void)
{
    check(DLS_SEMTECH_OK, DLS_PULL_RESP, TX_TEXT);
    TEST_ASSERT_FALSE(msg.packets[0].ncrc);
    check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, "\"size\":3,", "\"ncrc\":false,\"size\":3,");
    TEST_ASSERT_FALSE(msg.packets[0].ncrc);
    check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, "\"size\":3,", "\"ncrc\":true,\"size\":3,");
    TEST_ASSERT_TRUE(msg.packets[0].ncrc);
    /* It is a field of an order only. */
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"size\":3,", "\"ncrc\":true,\"size\":3,");
    TEST_ASSERT_FALSE(msg.packets[0].ncrc);
}

static void test_ncrc_wrong_type(void)
{
    const char *wrong[] = {"\"ncrc\":1,\"size\":3,", "\"ncrc\":\"true\",\"size\":3,",
                           "\"ncrc\":null,\"size\":3,"};
    for (size_t i = 0; i < sizeof wrong / sizeof wrong[0]; i++) {
        check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PULL_RESP, "\"size\":3,", wrong[i]);
    }
}

static void test_malformed_size(void)
{
    const char *wrong[] = {"\"size\":2,", "\"size\":4,", "\"size\":0,"};
    for (size_t i = 0; i < sizeof wrong / sizeof wrong[0]; i++) {
        check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"size\":3,", wrong[i]);
        TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_BAD_SIZE, msg.packets[0].payload_status);
        TEST_ASSERT_EQUAL_UINT8(0, msg.packets[0].payload_len);
        check_changed(DLS_SEMTECH_OK, DLS_PULL_RESP, "\"size\":3,", wrong[i]);
        TEST_ASSERT_EQUAL_INT(DLS_PAYLOAD_BAD_SIZE, msg.packets[0].payload_status);
    }
    check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"size\":3,", "\"size\":256,");
    check_changed(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA, "\"size\":3,", "\"size\":-1,");
}

static void test_malformed_fields(void)
{
    const char *necessary[] = {"\"freq\":868.1,", "\"modu\":\"LORA\",", "\"datr\":\"SF7BW125\",",
                               "\"size\":3,", ",\"data\":\"Zm9v\""};
    const struct {
        const char *old;
        const char *new;
    } wrong[] = {{"868.1", "\"868.1\""},
                 {"\"LORA\"", "1"},
                 {"\"4/5\"", "5"},
                 {"\"size\":3", "\"size\":\"3\""},
                 {"\"Zm9v\"", "3"}};
    for (size_t i = 0; i < sizeof necessary / sizeof necessary[0]; i++) {
        check_changed(DLS_SEMTECH_MISSING_FIELD, DLS_PUSH_DATA, necessary[i], "");
        check_changed(DLS_SEMTECH_MISSING_FIELD, DLS_PULL_RESP, necessary[i], "");
    }
    for (size_t i = 0; i < sizeof wrong / sizeof wrong[0]; i++) {
        check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, wrong[i].old, wrong[i].new);
        check_changed(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PULL_RESP, wrong[i].old, wrong[i].new);
    }
    check_changed(DLS_SEMTECH_MISSING_FIELD, DLS_PUSH_DATA, "\"tmst\":100,", "");
}

static void test_malformed_containers(void)
{
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "{\"rxpk\":" RX_PACKET "}");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "{\"rxpk\":[1]}");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "{\"stat\":1}");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PUSH_DATA, "[" RX_PACKET "]");
    check(DLS_SEMTECH_WRONG_FIELD_TYPE, DLS_PULL_RESP, "{\"txpk\":[]}");
    check(DLS_SEMTECH_MISSING_FIELD, DLS_PULL_RESP, "{}");
}

/* One bad field refuses the complete datagram, as the ChirpStack bridge does. */
static void test_malformed_second_packet(void)
{
    check(DLS_SEMTECH_BAD_VALUE, DLS_PUSH_DATA,
          "{\"rxpk\":[" RX_PACKET ",{\"tmst\":-1,\"freq\":868.1,\"modu\":\"LORA\","
          "\"datr\":\"SF7BW125\",\"size\":3,\"data\":\"Zm9v\"}]}");
    check(DLS_SEMTECH_MISSING_FIELD, DLS_PUSH_DATA, "{\"rxpk\":[" RX_PACKET ",{}]}");
}

static void test_malformed_cut_packets(void)
{
    for (size_t len = 0; len < strlen(RX_TEXT); len++) {
        TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_JSON, decode_bytes(DLS_PUSH_DATA, RX_TEXT, len));
    }
    for (size_t len = 0; len < strlen(TX_TEXT); len++) {
        TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_JSON, decode_bytes(DLS_PULL_RESP, TX_TEXT, len));
    }
}

/* --- JSON text ---------------------------------------------------------- */

/*
 * The type TX_ACK without text is valid, so the cut starts after the first
 * character. The cut also falls inside the escape "\u005f".
 */
static void test_malformed_cut_tx_ack(void)
{
    const char *text = "{\"txpk_ack\":{\"error\":\"TOO\\u005fLATE\"}}";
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

/*
 * cJSON gives C strings, so a NUL in a JSON string would hide the text after
 * it: "\u0000TOO_LATE" would look like the empty text, which means accepted.
 */
static void test_malformed_nul_in_string(void)
{
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"\\u0000TOO_LATE\"}}");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"NONE\\uZZZZ\"}}");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"NONE\\u00\"}}");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"NONE\\uZ000\"}}");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"\\ud83d\"}}");
    /* An escaped backslash, then the NUL escape. */
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"\\\\\\u0000TOO_LATE\"}}");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\"txpk_ack\\u0000x\":{}}");
    const char raw[] = "{\"txpk_ack\":{\"error\":\"NONE\0TOO_LATE\"}}";
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_JSON, decode_bytes(DLS_TX_ACK, raw, sizeof raw - 1));
    check_changed(DLS_SEMTECH_BAD_JSON, DLS_PUSH_DATA, "\"Zm9v\"", "\"Zm9v\\u0000####\"");
    check_changed(DLS_SEMTECH_BAD_JSON, DLS_PUSH_DATA, "\"SF7BW125\"", "\"SF7BW125\\u0000junk\"");
}

/* Other escapes are valid. In the last text, the backslash is escaped, not the "u". */
static void test_tx_ack_escapes(void)
{
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"TOO\\u005fLATE\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_TOO_LATE, msg.tx_result);
    /* The "E" after the 4 digits is also a hexadecimal letter. */
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"TOO\\u005fEARLY\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_TOO_EARLY, msg.tx_result);
    /* Three zeros at the start, but not a NUL. */
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"\\u000aX\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_UNKNOWN, msg.tx_result);
    TEST_ASSERT_EQUAL_STRING("\nX", msg.tx_error);
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"\\\\u0000\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_UNKNOWN, msg.tx_result);
    TEST_ASSERT_EQUAL_STRING("\\u0000", msg.tx_error);
}

/* JSON permits only space, tab, CR and LF between two elements. */
static void test_malformed_control_bytes(void)
{
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "{\x01\"txpk_ack\":{}}");
    check(DLS_SEMTECH_BAD_JSON, DLS_TX_ACK, "\x1F{\"txpk_ack\":{}}");
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\r\n\t \"txpk_ack\" : {}}");
}

/* What the program accepts more than JSON: section 8 of the specification. A gateway can send a
 * text that is not UTF-8 in "desc". */
static void test_more_than_json(void)
{
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, "{\"stat\":{\"desc\":\"caf\xe9\",\"txnb\":7}}");
    TEST_ASSERT_EQUAL_UINT32(7, msg.txnb);
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"caf\xe9\tnoir\"}}");
    TEST_ASSERT_EQUAL_STRING("caf\xe9\tnoir", msg.tx_error);
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "\xef\xbb\xbf{\"txpk_ack\":{}}");
    check_txnb(",\"txnb\":01", true, 1);
    check_txnb(",\"txnb\":1.", true, 1);
    check_txnb(",\"txnb\":-.5", false, 0);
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
    /* 16 levels are permitted, 17 are not. The program does not read the field "x". */
    static const char open[] = "[[[[[[[[[[[[[[[[";
    static const char closed[] = "]]]]]]]]]]]]]]]]";
    snprintf(text, sizeof text, "{\"stat\":{},\"x\":%.15s%.15s}", open, closed);
    check(DLS_SEMTECH_OK, DLS_PUSH_DATA, text);
    snprintf(text, sizeof text, "{\"stat\":{},\"x\":%.16s%.16s}", open, closed);
    check(DLS_SEMTECH_BAD_JSON, DLS_PUSH_DATA, text);
}

/* Two fields with the same name: the first one counts. */
static void test_malformed_duplicate_key(void)
{
    check(DLS_SEMTECH_OK, DLS_TX_ACK, "{\"txpk_ack\":{\"error\":\"TOO_LATE\",\"error\":\"NONE\"}}");
    TEST_ASSERT_EQUAL_INT(DLS_TX_TOO_LATE, msg.tx_result);
    check_changed(DLS_SEMTECH_OK, DLS_PUSH_DATA, "\"tmst\":100,", "\"tmst\":5,\"tmst\":6,");
    TEST_ASSERT_EQUAL_UINT32(5U, msg.packets[0].tmst);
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
    RUN_TEST(test_push_data_official_example);
    RUN_TEST(test_push_data_header);
    RUN_TEST(test_push_data_tmst_limits);
    RUN_TEST(test_push_data_frequency);
    RUN_TEST(test_push_data_datr);
    RUN_TEST(test_push_data_coding_rate);
    RUN_TEST(test_push_data_crc);
    RUN_TEST(test_push_data_stat_only);
    RUN_TEST(test_stat_txnb);
    RUN_TEST(test_stat_with_packets);
    RUN_TEST(test_push_data_capacity);
    RUN_TEST(test_push_data_largest_payload);
    RUN_TEST(test_pull_resp_chirpstack_rx1);
    RUN_TEST(test_pull_resp_chirpstack_rx2);
    RUN_TEST(test_pull_resp_imme);
    RUN_TEST(test_ncrc_values);
    RUN_TEST(test_ncrc_wrong_type);
    RUN_TEST(test_malformed_size);
    RUN_TEST(test_malformed_fields);
    RUN_TEST(test_malformed_containers);
    RUN_TEST(test_malformed_second_packet);
    RUN_TEST(test_malformed_cut_packets);
    RUN_TEST(test_malformed_cut_tx_ack);
    RUN_TEST(test_malformed_text_after_end);
    RUN_TEST(test_malformed_nul_in_string);
    RUN_TEST(test_tx_ack_escapes);
    RUN_TEST(test_malformed_control_bytes);
    RUN_TEST(test_more_than_json);
    RUN_TEST(test_malformed_root);
    RUN_TEST(test_malformed_nesting);
    RUN_TEST(test_malformed_duplicate_key);
    return UNITY_END();
}
