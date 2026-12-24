/*
 * test_airtime.c - unit tests for the time on air.
 *
 * The values of the table come from the original function of Semtech
 * (loragw_aux.c). The other values are calculated by hand from section 9 of
 * docs/spec/SPEC.md.
 */
#include "dls/airtime.h"
#include "unity.h"

void setUp(void) {}
void tearDown(void) {}

static struct dls_packet lora(uint8_t sf, uint16_t bw_khz, uint8_t size, bool ncrc)
{
    return (struct dls_packet){.sf = sf, .bw_khz = bw_khz, .cr = 5, .size = size, .ncrc = ncrc};
}

static void test_airtime_table(void)
{
    static const struct {
        uint8_t sf;
        uint16_t bw_khz;
        uint8_t size;
        bool ncrc;
        int64_t time_us;
    } rows[] = {
        {7, 125, 12, false, 41216},    {7, 125, 13, false, 46336},
        {7, 125, 13, true, 41216},     {7, 125, 31, false, 71936},
        {9, 125, 12, false, 144384},   {10, 125, 51, false, 616448},
        {11, 125, 12, false, 577536},  {12, 125, 12, false, 1155072},
        {12, 125, 31, false, 1810432}, {12, 500, 255, false, 2254848},
        {6, 125, 12, false, 24192},    {5, 500, 0, true, 1424},
    };
    for (size_t i = 0; i < sizeof rows / sizeof rows[0]; i++) {
        struct dls_packet packet = lora(rows[i].sf, rows[i].bw_khz, rows[i].size, rows[i].ncrc);
        TEST_ASSERT_EQUAL_INT64(rows[i].time_us, dls_airtime_us(&packet));
    }
}

static void test_airtime_fsk(void)
{
    struct dls_packet packet = {.modu = DLS_MODU_FSK, .fsk_bps = 50000, .size = 12};
    TEST_ASSERT_EQUAL_INT64(3680, dls_airtime_us(&packet));
    packet.ncrc = true;
    TEST_ASSERT_EQUAL_INT64(3360, dls_airtime_us(&packet));
    packet.fsk_bps = 48000; /* 21 bytes: 168 000 000 / 48 000 */
    TEST_ASSERT_EQUAL_INT64(3500, dls_airtime_us(&packet));
    packet.fsk_bps = 90000; /* 1866.67: the division gives the whole part */
    TEST_ASSERT_EQUAL_INT64(1866, dls_airtime_us(&packet));
}

/* SF7, 12 bytes: 4 blocks of cr + 4 symbols. A rate that is not known is 4/5. */
static void test_airtime_coding_rates(void)
{
    static const int64_t expected[] = {
        [0] = 41216, [5] = 41216, [6] = 45312, [7] = 49408, [8] = 53504};
    struct dls_packet packet = lora(7, 125, 12, false);
    packet.cr = 0;
    TEST_ASSERT_EQUAL_INT64(expected[0], dls_airtime_us(&packet));
    for (uint8_t cr = 5; cr <= 8; cr++) {
        packet.cr = cr;
        TEST_ASSERT_EQUAL_INT64(expected[cr], dls_airtime_us(&packet));
    }
}

/*
 * SF11, 16 bytes: 128 / 36 gives 4 blocks, and 3 without the low data rate rule.
 * SF6, 13 bytes: 116 / 24 gives 5 blocks, and 6 with the 8 bits of SF7 and above.
 */
static void test_airtime_rules_of_the_spreading_factor(void)
{
    struct dls_packet packet = lora(11, 125, 16, false);
    TEST_ASSERT_EQUAL_INT64(659456, dls_airtime_us(&packet));
    packet = lora(6, 125, 13, false);
    TEST_ASSERT_EQUAL_INT64(24192, dls_airtime_us(&packet));
}

/* 128000 / 203 is 630.5, and 161 * 630 / 4 is 25357.5. */
static void test_airtime_whole_numbers(void)
{
    struct dls_packet packet = lora(7, 203, 12, false);
    TEST_ASSERT_EQUAL_INT64(25357, dls_airtime_us(&packet));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_airtime_table);
    RUN_TEST(test_airtime_fsk);
    RUN_TEST(test_airtime_coding_rates);
    RUN_TEST(test_airtime_rules_of_the_spreading_factor);
    RUN_TEST(test_airtime_whole_numbers);
    return UNITY_END();
}
