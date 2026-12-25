/*
 * test_txtime.c - unit tests for the transmit time of a gateway in one hour:
 * one test for each rule of section 12 of docs/spec/SPEC.md. The values are
 * calculated by hand.
 */
#include "dls/lorawan.h"
#include "dls/txtime.h"
#include "unity.h"

#include <string.h>

#define S INT64_C(1000000) /* one second in microseconds */
#define RX1_HZ 868100000U
#define RX2_HZ 869525000U
#define OTHER_HZ 867100000U

static struct dls_linker linker;
static struct dls_txtime txtime;
static struct dls_semtech_msg msg;
static uint8_t gateway; /* last byte of the identifier */

static void restart(void)
{
    dls_txtime_free(&txtime);
    dls_linker_free(&linker);
    linker = (struct dls_linker){.lead_time_us = 42500, .rx1_delay_us = 1000000};
}

void setUp(void)
{
    gateway = 1;
    restart();
}

void tearDown(void)
{
    dls_txtime_free(&txtime);
    dls_linker_free(&linker);
}

/* --- Messages ----------------------------------------------------------- */

static void send_message(int64_t time_us, enum dls_semtech_type type)
{
    static const struct dls_datagram up = {.ip_version = 4, .src = {1}, .dst = {2}};
    static const struct dls_datagram down = {.ip_version = 4, .src = {2}, .dst = {1}};
    msg.type = type;
    memcpy(msg.eui, "\xD1\x5C\0\0\0\0\0", 8);
    msg.eui[7] = gateway;
    TEST_ASSERT_TRUE(
        dls_linker_message(&linker, time_us, type == DLS_PULL_RESP ? &down : &up, &msg));
    msg.n_packets = 0;
}

static void set_frame(enum dls_lorawan_type type, uint32_t tmst, uint32_t freq_hz)
{
    msg.n_packets = 1;
    msg.packets[0] = (struct dls_packet){.has_tmst = true,
                                         .tmst = tmst,
                                         .freq_hz = freq_hz,
                                         .sf = 7,
                                         .bw_khz = 125,
                                         .size = 12,
                                         .payload_len = 12,
                                         .payload = {(uint8_t)(type << 5), 0, 0x50, 0xD1}};
}

/* An order for RX1 with its answer. Its transmission starts at start_us. */
static void order(int64_t start_us, uint32_t freq_hz, int64_t airtime_us, enum dls_tx_result result)
{
    int64_t uplink_us = start_us - S;
    set_frame(DLS_LORAWAN_CONF_UP, (uint32_t)uplink_us, 868300000);
    send_message(uplink_us, DLS_PUSH_DATA);
    set_frame(DLS_LORAWAN_UNCONF_DOWN, (uint32_t)start_us, freq_hz);
    send_message(uplink_us + 100000, DLS_PULL_RESP);
    linker.orders[linker.n_orders - 1].airtime_us = airtime_us;
    msg.tx_result = result;
    send_message(uplink_us + 101000, DLS_TX_ACK);
}

static void transmit(int64_t start_us, uint32_t freq_hz, int64_t airtime_us)
{
    order(start_us, freq_hz, airtime_us, DLS_TX_ACCEPTED);
}

static void calculate(size_t n_alarms)
{
    TEST_ASSERT_TRUE(dls_linker_finish(&linker));
    TEST_ASSERT_TRUE(dls_txtime_calculate(&linker, &txtime));
    TEST_ASSERT_EQUAL_size_t(n_alarms, txtime.n_alarms);
}

static void expect_alarm(size_t index, int64_t time_us, uint8_t last_byte, enum dls_band band,
                         int64_t used_us)
{
    const struct dls_tx_alarm *alarm = &txtime.alarms[index];
    TEST_ASSERT_EQUAL_INT64(time_us, alarm->time_us);
    TEST_ASSERT_EQUAL_HEX8(0xD1, alarm->gateway[0]);
    TEST_ASSERT_EQUAL_HEX8(last_byte, alarm->gateway[7]);
    TEST_ASSERT_EQUAL_INT(band, alarm->band);
    TEST_ASSERT_EQUAL_INT64(used_us, alarm->used_us);
}

static void expect_highest(int64_t band_865, int64_t band_868, int64_t band_869)
{
    TEST_ASSERT_EQUAL_INT64(band_865, txtime.highest_us[DLS_BAND_865]);
    TEST_ASSERT_EQUAL_INT64(band_868, txtime.highest_us[DLS_BAND_868]);
    TEST_ASSERT_EQUAL_INT64(band_869, txtime.highest_us[DLS_BAND_869]);
}

/* --- The limit ---------------------------------------------------------- */

/* The sum is equal to the limit: no alarm. 1 us more: one alarm, at the end of
 * this one. */
static void test_txtime(void)
{
    transmit(100 * S, RX1_HZ, 12 * S);
    transmit(200 * S, RX1_HZ, 12 * S);
    transmit(300 * S, RX1_HZ, 12 * S);
    calculate(0);
    expect_highest(0, 36 * S, 0);

    restart();
    transmit(100 * S, RX1_HZ, 12 * S);
    transmit(200 * S, RX1_HZ, 12 * S);
    transmit(300 * S, RX1_HZ, 12 * S + 1);
    calculate(1);
    expect_alarm(0, 312 * S + 1, 1, DLS_BAND_868, 36 * S + 1);
    expect_highest(0, 36 * S + 1, 0);
}

static void test_txtime_limit_of_each_band(void)
{
    TEST_ASSERT_EQUAL_STRING("865.0-868.0", dls_band_name(DLS_BAND_865));
    TEST_ASSERT_EQUAL_STRING("868.0-868.6", dls_band_name(DLS_BAND_868));
    TEST_ASSERT_EQUAL_STRING("869.4-869.65", dls_band_name(DLS_BAND_869));
    TEST_ASSERT_EQUAL_INT64(36 * S, dls_band_limit_us(DLS_BAND_865));
    TEST_ASSERT_EQUAL_INT64(36 * S, dls_band_limit_us(DLS_BAND_868));
    TEST_ASSERT_EQUAL_INT64(360 * S, dls_band_limit_us(DLS_BAND_869));
    /* The bands have separate sums. */
    transmit(100 * S, OTHER_HZ, 30 * S);
    transmit(200 * S, RX1_HZ, 31 * S);
    transmit(300 * S, RX2_HZ, 360 * S);
    calculate(0);
    expect_highest(30 * S, 31 * S, 360 * S);

    restart();
    transmit(100 * S, OTHER_HZ, 36 * S + 1);
    transmit(200 * S, RX1_HZ, 36 * S + 1);
    transmit(300 * S, RX2_HZ, 360 * S + 1);
    calculate(3);
    expect_alarm(0, 136 * S + 1, 1, DLS_BAND_865, 36 * S + 1);
    expect_alarm(1, 236 * S + 1, 1, DLS_BAND_868, 36 * S + 1);
    expect_alarm(2, 660 * S + 1, 1, DLS_BAND_869, 360 * S + 1);
}

static void expect_band(uint32_t freq_hz, enum dls_band band)
{
    restart();
    transmit(100 * S, freq_hz, S);
    calculate(0);
    expect_highest(band == DLS_BAND_865 ? S : 0, band == DLS_BAND_868 ? S : 0,
                   band == DLS_BAND_869 ? S : 0);
}

static void test_txtime_edges_of_the_bands(void)
{
    expect_band(864999999, DLS_BAND_COUNT);
    expect_band(865000000, DLS_BAND_865);
    expect_band(867999999, DLS_BAND_865);
    expect_band(868000000, DLS_BAND_868);
    expect_band(868600000, DLS_BAND_868);
    expect_band(868600001, DLS_BAND_COUNT);
    expect_band(869399999, DLS_BAND_COUNT);
    expect_band(869400000, DLS_BAND_869);
    expect_band(869650000, DLS_BAND_869);
    expect_band(869650001, DLS_BAND_COUNT);
}

/* --- One hour ----------------------------------------------------------- */

/* The first one starts exactly 3600 s before the end of the second one: it does
 * not count. */
static void test_txtime_one_hour(void)
{
    transmit(10 * S, RX1_HZ, 30 * S);
    transmit(3600 * S, RX1_HZ, 10 * S);
    calculate(0);
    expect_highest(0, 30 * S, 0);

    restart();
    transmit(10 * S + 1, RX1_HZ, 30 * S);
    transmit(3600 * S, RX1_HZ, 10 * S);
    calculate(1);
    expect_alarm(0, 3610 * S, 1, DLS_BAND_868, 40 * S);
}

/* No alarm while the sum stays above the limit. Below it, then above it again:
 * a second one. */
static void test_txtime_two_alarms(void)
{
    transmit(10 * S, RX1_HZ, 30 * S);
    transmit(100 * S, RX1_HZ, 10 * S);  /* 40 s: alarm */
    transmit(200 * S, RX1_HZ, 10 * S);  /* 50 s */
    transmit(3750 * S, RX1_HZ, 10 * S); /* 20 s: the two first ones are too old */
    transmit(3770 * S, RX1_HZ, 17 * S); /* 37 s: alarm */
    calculate(2);
    expect_alarm(0, 110 * S, 1, DLS_BAND_868, 40 * S);
    expect_alarm(1, 3787 * S, 1, DLS_BAND_868, 37 * S);
    expect_highest(0, 50 * S, 0);
}

/* A transmission of another band that is too old changes nothing. */
static void test_txtime_other_band_between(void)
{
    transmit(10 * S, RX1_HZ, 20 * S);
    transmit(50 * S, RX2_HZ, 100 * S);
    transmit(200 * S, 868900000, 5 * S); /* in no band */
    transmit(300 * S, RX1_HZ, 10 * S);
    transmit(3800 * S, RX1_HZ, 10 * S); /* only the one of 300 s counts too */
    calculate(0);
    expect_highest(0, 30 * S, 100 * S);
}

/* --- What counts -------------------------------------------------------- */

static void test_txtime_gateways(void)
{
    transmit(100 * S, RX1_HZ, 30 * S);
    gateway = 2;
    transmit(100 * S, RX1_HZ, 31 * S);
    calculate(0);
    expect_highest(0, 31 * S, 0);

    /* The lines: by time, and with the same time by gateway. */
    restart();
    for (uint8_t i = 3; i > 0; i--) {
        gateway = i;
        transmit((i == 1 ? 500 : 400) * S, RX1_HZ, 37 * S);
    }
    calculate(3);
    expect_alarm(0, 437 * S, 2, DLS_BAND_868, 37 * S);
    expect_alarm(1, 437 * S, 3, DLS_BAND_868, 37 * S);
    expect_alarm(2, 537 * S, 1, DLS_BAND_868, 37 * S);
}

/* The gateway transmits neither an order that met a busy radio, nor a refused
 * one. */
static void test_txtime_not_transmitted(void)
{
    transmit(100 * S, RX1_HZ, 30 * S);
    transmit(120 * S, RX1_HZ, 20 * S);
    order(200 * S, RX1_HZ, 25 * S, DLS_TX_TOO_EARLY);
    calculate(0);
    TEST_ASSERT_TRUE(linker.orders[1].radio_busy);
    expect_highest(0, 30 * S, 0);
}

/* An order for RX2 starts one second later. Only one order of each window
 * counts. */
static void test_txtime_window(void)
{
    order(100 * S, RX1_HZ, 5 * S, DLS_TX_TOO_EARLY);
    set_frame(DLS_LORAWAN_UNCONF_DOWN, (uint32_t)(101 * S), RX2_HZ);
    send_message(100 * S, DLS_PULL_RESP);
    linker.orders[1].airtime_us = 361 * S;
    msg.tx_result = DLS_TX_ACCEPTED;
    send_message(100 * S + 1, DLS_TX_ACK);
    set_frame(DLS_LORAWAN_UNCONF_DOWN, (uint32_t)(101 * S), RX2_HZ);
    send_message(100 * S + 2, DLS_PULL_RESP);
    send_message(100 * S + 3, DLS_TX_ACK);
    set_frame(DLS_LORAWAN_UNCONF_DOWN, 7, RX2_HZ); /* no uplink */
    send_message(100 * S + 4, DLS_PULL_RESP);
    send_message(100 * S + 5, DLS_TX_ACK);
    calculate(1);
    expect_alarm(0, 462 * S, 1, DLS_BAND_869, 361 * S);
    expect_highest(0, 0, 361 * S);
}

/* The start decides, and not the position in the capture. */
static void test_txtime_clock_goes_back(void)
{
    transmit(200 * S, RX1_HZ, 10 * S);
    transmit(100 * S, RX1_HZ, 30 * S);
    calculate(1);
    expect_alarm(0, 210 * S, 1, DLS_BAND_868, 40 * S);
}

static void test_txtime_no_order(void)
{
    calculate(0);
    expect_highest(0, 0, 0);
    set_frame(DLS_LORAWAN_CONF_UP, 0, 868300000);
    send_message(0, DLS_PUSH_DATA);
    calculate(0);
    expect_highest(0, 0, 0);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_txtime);
    RUN_TEST(test_txtime_limit_of_each_band);
    RUN_TEST(test_txtime_edges_of_the_bands);
    RUN_TEST(test_txtime_one_hour);
    RUN_TEST(test_txtime_two_alarms);
    RUN_TEST(test_txtime_other_band_between);
    RUN_TEST(test_txtime_gateways);
    RUN_TEST(test_txtime_not_transmitted);
    RUN_TEST(test_txtime_window);
    RUN_TEST(test_txtime_clock_goes_back);
    RUN_TEST(test_txtime_no_order);
    return UNITY_END();
}
