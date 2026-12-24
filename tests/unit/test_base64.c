/*
 * test_base64.c - unit tests for the base64 decoder.
 */
#include "dls/base64.h"
#include "unity.h"

#include <string.h>

void setUp(void) {}
void tearDown(void) {}

static uint8_t out[300];
static size_t out_len;

static enum dls_base64_status decode(const char *text, size_t out_size)
{
    memset(out, 0xEE, sizeof out);
    out_len = 999;
    return dls_base64_decode((const uint8_t *)text, strlen(text), out, out_size, &out_len);
}

static void check_ok(const char *text, const char *expected)
{
    TEST_ASSERT_EQUAL_INT_MESSAGE(DLS_BASE64_OK, decode(text, sizeof out), text);
    TEST_ASSERT_EQUAL_size_t_MESSAGE(strlen(expected), out_len, text);
    TEST_ASSERT_EQUAL_INT_MESSAGE(0, memcmp(expected, out, out_len), text);
}

static void check_error(enum dls_base64_status expected, const char *text)
{
    TEST_ASSERT_EQUAL_INT_MESSAGE(expected, decode(text, sizeof out), text);
    TEST_ASSERT_EQUAL_size_t_MESSAGE(0, out_len, text);
}

/* Test vectors of RFC 4648, section 10. */
static void test_base64_rfc4648(void)
{
    check_ok("", "");
    check_ok("Zg==", "f");
    check_ok("Zm8=", "fo");
    check_ok("Zm9v", "foo");
    check_ok("Zm9vYg==", "foob");
    check_ok("Zm9vYmE=", "fooba");
    check_ok("Zm9vYmFy", "foobar");
}

/* The same vectors without padding. */
static void test_base64_no_padding(void)
{
    check_ok("Zg", "f");
    check_ok("Zm8", "fo");
    check_ok("Zm9vYg", "foob");
    check_ok("Zm9vYmE", "fooba");
}

/* The 64 characters in order give the 6-bit values 0 to 63 in order. */
static void test_base64_complete_alphabet(void)
{
    const char *text = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    TEST_ASSERT_EQUAL_INT(DLS_BASE64_OK, decode(text, sizeof out));
    TEST_ASSERT_EQUAL_size_t(48, out_len);
    for (size_t i = 0; i < 64; i++) {
        size_t bit = i * 6;
        unsigned int pair = ((unsigned int)out[bit / 8] << 8) | out[bit / 8 + 1];
        TEST_ASSERT_EQUAL_UINT(i, (pair >> (10 - bit % 8)) & 0x3FU);
    }
}

/* "Zg" and "Zh" differ only in bits that carry no data. */
static void test_base64_unused_bits(void)
{
    check_ok("Zh==", "f");
    check_ok("Zm9=", "fo");
}

static void test_base64_errors(void)
{
    /* "-" and "_" are only in the alphabet for file names and URLs. */
    check_error(DLS_BASE64_BAD_CHAR, "-DS4");
    check_error(DLS_BASE64_BAD_CHAR, "ZDS_");
    check_error(DLS_BASE64_BAD_CHAR, "Zm 9");
    check_error(DLS_BASE64_BAD_CHAR, "Zm9\n");
    check_error(DLS_BASE64_BAD_CHAR, "Zm\x80\xFF");
    check_error(DLS_BASE64_BAD_LENGTH, "Z");
    check_error(DLS_BASE64_BAD_LENGTH, "Zm9vY");
}

static void test_base64_wrong_padding(void)
{
    check_error(DLS_BASE64_BAD_CHAR, "Zg==Zg==");
    check_error(DLS_BASE64_BAD_CHAR, "Z=g=");
    check_error(DLS_BASE64_BAD_LENGTH, "Zg=");
    check_error(DLS_BASE64_BAD_LENGTH, "Zg===");
    check_error(DLS_BASE64_BAD_LENGTH, "Zm8==");
    check_error(DLS_BASE64_BAD_LENGTH, "Zm9v=");
    check_error(DLS_BASE64_BAD_LENGTH, "Zm9v====");
    check_error(DLS_BASE64_BAD_LENGTH, "Z===");
    check_error(DLS_BASE64_BAD_LENGTH, "====");
}

static void test_base64_output_size(void)
{
    TEST_ASSERT_EQUAL_INT(DLS_BASE64_OK, decode("Zm9vYg==", 4));
    TEST_ASSERT_EQUAL_size_t(4, out_len);
    TEST_ASSERT_EQUAL_HEX8(0xEE, out[4]);
    TEST_ASSERT_EQUAL_INT(DLS_BASE64_NO_SPACE, decode("Zm9vYg==", 3));
    TEST_ASSERT_EQUAL_size_t(0, out_len);
    TEST_ASSERT_EQUAL_HEX8(0xEE, out[3]);
}

/* A NUL byte is not the end of the text: it is a bad character. */
static void test_base64_nul_byte(void)
{
    const uint8_t text[4] = {'Z', 'm', '\0', 'v'};
    out_len = 999;
    TEST_ASSERT_EQUAL_INT(DLS_BASE64_BAD_CHAR,
                          dls_base64_decode(text, sizeof text, out, sizeof out, &out_len));
    TEST_ASSERT_EQUAL_size_t(0, out_len);
}

/* The largest LoRaWAN payload: 340 characters give 255 bytes. */
static void test_base64_255_bytes(void)
{
    char text[341];
    memset(text, '/', 340);
    text[340] = '\0';
    TEST_ASSERT_EQUAL_INT(DLS_BASE64_OK, decode(text, 255));
    TEST_ASSERT_EQUAL_size_t(255, out_len);
    TEST_ASSERT_EACH_EQUAL_HEX8(0xFF, out, 255);
    TEST_ASSERT_EQUAL_HEX8(0xEE, out[255]);
    TEST_ASSERT_EQUAL_INT(DLS_BASE64_NO_SPACE, decode(text, 254));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_base64_rfc4648);
    RUN_TEST(test_base64_no_padding);
    RUN_TEST(test_base64_complete_alphabet);
    RUN_TEST(test_base64_unused_bits);
    RUN_TEST(test_base64_errors);
    RUN_TEST(test_base64_wrong_padding);
    RUN_TEST(test_base64_output_size);
    RUN_TEST(test_base64_nul_byte);
    RUN_TEST(test_base64_255_bytes);
    return UNITY_END();
}
