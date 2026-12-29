/*
 * test_text.c - unit tests for the small parts of the texts.
 */
#include "dls/text.h"
#include "unity.h"

#include <stdlib.h>

void setUp(void) {}
void tearDown(void) {}

static void expect_decimal(const char *expected, int64_t value, int decimals)
{
    char text[DLS_NUMBER_TEXT];
    TEST_ASSERT_EQUAL_STRING(expected, dls_text_decimal(text, value, decimals));
}

static void test_text_decimal(void)
{
    expect_decimal("0.000", 0, 3);
    expect_decimal("0.001", 1, 3);
    expect_decimal("-0.001", -1, 3);
    expect_decimal("42.500", 42500, 3);
    expect_decimal("-1.500", -1500, 3);
    expect_decimal("0.000001", 1, 6);
    expect_decimal("868.100000", 868100000, 6);
    expect_decimal("-12345.678901", -12345678901, 6);
    expect_decimal("9223372036854775.807", INT64_MAX, 3);
    expect_decimal("-9223372036854775.808", INT64_MIN, 3);
    expect_decimal("-9223372036854.775808", INT64_MIN, 6);
}

static void test_text_gateway(void)
{
    char *text = NULL;
    size_t size = 0;
    FILE *out = open_memstream(&text, &size);
    TEST_ASSERT_NOT_NULL(out);
    dls_text_gateway(out, (const uint8_t *)"\xD1\x5C\x00\x0A\xFF\x7F\x80\x01");
    TEST_ASSERT_EQUAL_INT(0, fclose(out));
    TEST_ASSERT_EQUAL_STRING("d15c000aff7f8001", text);
    free(text);
}

static void expect_digits(bool found, uint32_t value, const char *rest, const char *text)
{
    uint32_t result = 99;
    const char *at = text;
    TEST_ASSERT_EQUAL_INT_MESSAGE(found, dls_text_read_digits(&at, 3, &result), text);
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(value, result, text);
    TEST_ASSERT_EQUAL_STRING(rest, at);
}

/* No sign, no space, and not more digits than the caller wants. */
static void test_text_digits(void)
{
    expect_digits(true, 7, "", "7");
    expect_digits(true, 7, "BW", "007BW");
    expect_digits(true, 123, "45", "12345");
    expect_digits(false, 0, "", "");
    expect_digits(false, 0, "-1", "-1");
    expect_digits(false, 0, " 1", " 1");
    expect_digits(false, 0, "/:", "/:"); /* the characters before 0 and after 9 */
    uint32_t largest = 0;
    const char *nine = "9999999999";
    TEST_ASSERT_TRUE(dls_text_read_digits(&nine, 9, &largest));
    TEST_ASSERT_EQUAL_UINT32(999999999, largest);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_text_decimal);
    RUN_TEST(test_text_gateway);
    RUN_TEST(test_text_digits);
    return UNITY_END();
}
