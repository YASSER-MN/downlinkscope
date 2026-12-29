/*
 * test_tmst.c - unit tests for the tmst counter arithmetic, and for times.
 */
#include "dls/tmst.h"
#include "unity.h"

void setUp(void) {}
void tearDown(void) {}

static void test_diff_without_wrap(void)
{
    TEST_ASSERT_EQUAL_INT32(1000000, dls_tmst_diff(3000000U, 2000000U));
    TEST_ASSERT_EQUAL_INT32(-1000000, dls_tmst_diff(2000000U, 3000000U));
    TEST_ASSERT_EQUAL_INT32(0, dls_tmst_diff(42U, 42U));
}

static void test_diff_across_wrap(void)
{
    /* Uplink 0.5 s before the wrap, order 0.5 s after it: 1 s later. */
    uint32_t up = UINT32_MAX - 499999U;
    uint32_t order = 500000U;
    TEST_ASSERT_EQUAL_INT32(1000000, dls_tmst_diff(order, up));
    TEST_ASSERT_EQUAL_INT32(-1000000, dls_tmst_diff(up, order));
}

static void test_diff_limits(void)
{
    TEST_ASSERT_EQUAL_INT32(INT32_MAX, dls_tmst_diff((uint32_t)INT32_MAX, 0U));
    TEST_ASSERT_EQUAL_INT32(INT32_MIN, dls_tmst_diff(0x80000000U, 0U));
    TEST_ASSERT_EQUAL_INT32(-1, dls_tmst_diff(0U, 1U));
}

static void test_larger(void)
{
    TEST_ASSERT_EQUAL_INT64(2, dls_larger(1, 2));
    TEST_ASSERT_EQUAL_INT64(2, dls_larger(2, 1));
    TEST_ASSERT_EQUAL_INT64(-1, dls_larger(INT64_MIN, -1));
}

/* The conversion of a negative number to 32 bits is defined in C: modulo 2^32. */
static void test_diff_of_each_offset(void)
{
    const uint32_t bases[] = {0U, 1U, 123456789U, 0x7FFFFFFFU, 0x80000000U, UINT32_MAX};
    const int32_t offsets[] = {0, 1, -1, 1000000, -2000000, INT32_MAX, INT32_MIN};
    for (size_t i = 0; i < sizeof bases / sizeof bases[0]; i++) {
        for (size_t j = 0; j < sizeof offsets / sizeof offsets[0]; j++) {
            uint32_t later = bases[i] + (uint32_t)offsets[j];
            TEST_ASSERT_EQUAL_INT32(offsets[j], dls_tmst_diff(later, bases[i]));
        }
    }
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_diff_without_wrap);
    RUN_TEST(test_diff_across_wrap);
    RUN_TEST(test_diff_limits);
    RUN_TEST(test_larger);
    RUN_TEST(test_diff_of_each_offset);
    return UNITY_END();
}
