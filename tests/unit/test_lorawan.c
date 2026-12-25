/*
 * test_lorawan.c - unit tests for the LoRaWAN header decoder.
 */
#include "dls/lorawan.h"
#include "unity.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void setUp(void) {}
void tearDown(void) {}

static struct dls_lorawan_frame frame;

/* Decode a heap copy of the exact size, so that the sanitizer sees a read outside. */
static enum dls_lorawan_status decode(const uint8_t *bytes, size_t len)
{
    uint8_t *copy = malloc(len > 0 ? len : 1);
    TEST_ASSERT_NOT_NULL(copy);
    memcpy(copy, bytes, len);
    memset(&frame, 0xEE, sizeof frame);
    enum dls_lorawan_status status = dls_lorawan_decode(copy, len, &frame);
    free(copy);
    return status;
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
 * The frame of tests/vectors/lorawan_frame.txt. The expected DevAddr and FCnt
 * are in the file. "make test" starts the tests in the root of the repository.
 */
static void test_lorawan_vector_file(void)
{
    FILE *file = fopen("tests/vectors/lorawan_frame.txt", "r");
    TEST_ASSERT_NOT_NULL(file);
    char line[512];
    char *found = NULL;
    do {
        found = fgets(line, sizeof line, file);
    } while (found != NULL && line[0] == '#');
    fclose(file);
    TEST_ASSERT_NOT_NULL(found);

    /* Fields: phy_payload nwk_s_key app_s_key dev_addr f_cnt mic */
    const char *fields[6] = {0};
    char *next = line;
    for (size_t i = 0; i < 6; i++) {
        fields[i] = strtok_r(next, " \n", &next);
        TEST_ASSERT_NOT_NULL(fields[i]);
    }
    uint8_t bytes[64];
    size_t len = from_hex(fields[0], bytes, sizeof bytes);

    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, len));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_UNCONF_UP, frame.type);
    TEST_ASSERT_TRUE(frame.is_data);
    TEST_ASSERT_EQUAL_HEX32(strtoul(fields[3], NULL, 16), frame.dev_addr);
    TEST_ASSERT_EQUAL_UINT16(strtoul(fields[4], NULL, 10), frame.f_cnt);
    TEST_ASSERT_FALSE(frame.ack);
    TEST_ASSERT_EQUAL_UINT8(0, frame.f_opts_len);
    TEST_ASSERT_TRUE(frame.has_f_port);
    TEST_ASSERT_EQUAL_UINT8(1, frame.f_port);
    uint8_t mic[4];
    TEST_ASSERT_EQUAL_size_t(4, from_hex(fields[5], mic, sizeof mic));
    TEST_ASSERT_EQUAL_HEX8_ARRAY(mic, frame.mic, 4);
}

/*
 * An answer with only an ACK. Source: capture of the project bench, 24
 * December 2026, ChirpStack 4.20.1.
 */
static void test_lorawan_ack_12_bytes(void)
{
    uint8_t bytes[12];
    TEST_ASSERT_EQUAL_size_t(12, from_hex("600050d100a002000f5f62fe", bytes, sizeof bytes));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, sizeof bytes));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_UNCONF_DOWN, frame.type);
    TEST_ASSERT_TRUE(frame.is_data);
    TEST_ASSERT_EQUAL_HEX32(0x00D15000U, frame.dev_addr);
    TEST_ASSERT_TRUE(frame.ack);
    TEST_ASSERT_EQUAL_UINT16(2, frame.f_cnt);
    TEST_ASSERT_EQUAL_UINT8(0, frame.f_opts_len);
    TEST_ASSERT_FALSE(frame.has_f_port);
    TEST_ASSERT_EQUAL_HEX8_ARRAY("\x0F\x5F\x62\xFE", frame.mic, 4);
}

/* Each byte of DevAddr and FCnt is different: a wrong byte order is visible. */
static void test_lorawan_byte_order(void)
{
    const uint8_t bytes[12] = {0x80, 0x04, 0x03, 0x02, 0x01, 0x00, 0xCD, 0xAB};
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, sizeof bytes));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_CONF_UP, frame.type);
    TEST_ASSERT_EQUAL_HEX32(0x01020304U, frame.dev_addr);
    TEST_ASSERT_EQUAL_HEX16(0xABCDU, frame.f_cnt);
}

/* The ACK is bit 5 of FCtrl. The bits 4, 6 and 7 have another meaning. */
static void test_lorawan_ack_bit(void)
{
    uint8_t bytes[12] = {0xA0};
    bytes[5] = 0x20;
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, sizeof bytes));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_CONF_DOWN, frame.type);
    TEST_ASSERT_TRUE(frame.ack);
    bytes[5] = 0xD0;
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, sizeof bytes));
    TEST_ASSERT_FALSE(frame.ack);
    TEST_ASSERT_EQUAL_UINT8(0, frame.f_opts_len);
}

static void test_lorawan_join_request(void)
{
    uint8_t bytes[23]; /* MHDR, JoinEUI, DevEUI, DevNonce, MIC */
    memset(bytes, 0xFF, sizeof bytes);
    bytes[0] = 0x00;
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, sizeof bytes));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_JOIN_REQUEST, frame.type);
    TEST_ASSERT_FALSE(frame.is_data);
    TEST_ASSERT_EQUAL_HEX32(0, frame.dev_addr);
    TEST_ASSERT_FALSE(frame.ack);
    TEST_ASSERT_FALSE(frame.has_f_port);
    TEST_ASSERT_EQUAL_HEX8_ARRAY("\0\0\0\0", frame.mic, 4);
}

/* Data frames need 12 bytes, the other types need 5 (MHDR and MIC). */
static void test_lorawan_short(void)
{
    for (unsigned int type = 0; type < 8; type++) {
        bool is_data = type >= 2 && type <= 5;
        size_t minimum = is_data ? 12 : 5;
        const uint8_t bytes[12] = {(uint8_t)(type << 5)};
        for (size_t len = 0; len < minimum; len++) {
            TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_SHORT, decode(bytes, len));
        }
        TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, minimum));
        TEST_ASSERT_EQUAL_UINT(type, frame.type);
        TEST_ASSERT_EQUAL_INT(is_data, frame.is_data);
    }
}

/* 15 bytes of options need 27 bytes. With 28 bytes, there is a port. */
static void test_lorawan_options(void)
{
    uint8_t bytes[28] = {0x60};
    bytes[5] = 0x0F;
    bytes[23] = 0x2A;
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_BAD_OPTIONS, decode(bytes, 12));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_BAD_OPTIONS, decode(bytes, 26));
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, 27));
    TEST_ASSERT_EQUAL_UINT8(15, frame.f_opts_len);
    TEST_ASSERT_FALSE(frame.has_f_port);
    TEST_ASSERT_EQUAL_INT(DLS_LORAWAN_OK, decode(bytes, 28));
    TEST_ASSERT_TRUE(frame.has_f_port);
    TEST_ASSERT_EQUAL_UINT8(0x2A, frame.f_port);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_lorawan_vector_file);
    RUN_TEST(test_lorawan_ack_12_bytes);
    RUN_TEST(test_lorawan_byte_order);
    RUN_TEST(test_lorawan_ack_bit);
    RUN_TEST(test_lorawan_join_request);
    RUN_TEST(test_lorawan_short);
    RUN_TEST(test_lorawan_options);
    return UNITY_END();
}
