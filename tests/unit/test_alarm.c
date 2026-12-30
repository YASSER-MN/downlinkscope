/*
 * test_alarm.c - unit tests for the repeated frames and the bursts of join requests: one
 * test for each rule of section 12 of docs/spec/SPEC.md. The values are calculated by hand.
 */
#include "dls/alarm.h"
#include "unity.h"

#define S INT64_C(1000000) /* one second in microseconds */
#define DEVICE 0x00D15000U

static struct dls_alarms alarms;
static uint8_t gateway[8];

/* The gateway d15c00000000NNNN. */
static void use_gateway(unsigned int number)
{
    static const uint8_t start[6] = {0xD1, 0x5C};
    for (size_t i = 0; i < 6; i++) {
        gateway[i] = start[i];
    }
    gateway[6] = (uint8_t)(number >> 8);
    gateway[7] = (uint8_t)number;
}

void setUp(void)
{
    use_gateway(1);
    TEST_ASSERT_TRUE(dls_alarms_init(&alarms));
}

void tearDown(void)
{
    dls_alarms_free(&alarms);
}

/* --- Frames ------------------------------------------------------------- */

static struct dls_alarm send_frame(int64_t time_us, uint32_t dev_addr, uint16_t f_cnt, uint8_t mic)
{
    struct dls_lorawan_frame frame = {.type = DLS_LORAWAN_CONF_UP,
                                      .is_data = true,
                                      .dev_addr = dev_addr,
                                      .f_cnt = f_cnt,
                                      .mic = {1, 2, 3, mic}};
    return dls_alarms_frame(&alarms, time_us, gateway, &frame);
}

static void expect_no_alarm(int64_t time_us, uint32_t dev_addr, uint16_t f_cnt, uint8_t mic)
{
    struct dls_alarm alarm = send_frame(time_us, dev_addr, f_cnt, mic);
    TEST_ASSERT_EQUAL_INT(DLS_ALARM_NONE, alarm.kind);
}

static void expect_replay(int64_t time_us, uint32_t dev_addr, uint16_t f_cnt, uint8_t mic,
                          int64_t first_us, uint16_t newest)
{
    struct dls_alarm alarm = send_frame(time_us, dev_addr, f_cnt, mic);
    TEST_ASSERT_EQUAL_INT(DLS_ALARM_REPLAY, alarm.kind);
    TEST_ASSERT_EQUAL_HEX32(dev_addr, alarm.dev_addr);
    TEST_ASSERT_EQUAL_UINT16(f_cnt, alarm.f_cnt);
    TEST_ASSERT_EQUAL_INT64(first_us, alarm.first_us);
    TEST_ASSERT_EQUAL_UINT16(newest, alarm.newest_f_cnt);
}

static bool join(int64_t time_us)
{
    struct dls_lorawan_frame frame = {.type = DLS_LORAWAN_JOIN_REQUEST};
    struct dls_alarm alarm = dls_alarms_frame(&alarms, time_us, gateway, &frame);
    TEST_ASSERT_TRUE(alarm.kind == DLS_ALARM_NONE || alarm.kind == DLS_ALARM_JOIN_BURST);
    return alarm.kind == DLS_ALARM_JOIN_BURST;
}

/* --- Repeated frames ---------------------------------------------------- */

/* An older frame comes again. It does not change the list: the newest frame stays normal. */
static void test_replay(void)
{
    expect_no_alarm(1 * S, DEVICE, 4, 0);
    expect_no_alarm(2 * S, DEVICE, 5, 0);
    expect_no_alarm(3 * S, DEVICE, 9, 0);
    expect_replay(10 * S, DEVICE, 4, 0, 1 * S, 9);
    expect_no_alarm(11 * S, DEVICE, 9, 0);
    expect_replay(12 * S, DEVICE, 4, 0, 1 * S, 9);
    expect_replay(13 * S, DEVICE, 5, 0, 2 * S, 9);
    TEST_ASSERT_EQUAL_UINT64(3, alarms.replays);
    TEST_ASSERT_EQUAL_UINT64(0, alarms.bursts);
}

/* A device without an answer repeats its newest frame, also after a long time. */
static void test_alarm_newest_frame_again(void)
{
    expect_no_alarm(0, DEVICE, 4, 0);
    expect_no_alarm(2 * S, DEVICE, 4, 0);
    expect_no_alarm(100000 * S, DEVICE, 4, 0);
    TEST_ASSERT_EQUAL_UINT64(0, alarms.replays);
}

/* The address, the counter and the MIC decide together. */
static void test_alarm_other_frame(void)
{
    expect_no_alarm(1 * S, DEVICE, 4, 0);
    expect_no_alarm(2 * S, DEVICE, 4, 1);     /* another MIC: the newest one now */
    expect_no_alarm(3 * S, DEVICE, 3, 1);     /* the same MIC with another counter */
    expect_no_alarm(4 * S, DEVICE + 1, 4, 0); /* another device */
    expect_replay(5 * S, DEVICE, 4, 0, 1 * S, 3);
    expect_replay(6 * S, DEVICE, 4, 1, 2 * S, 3);
    expect_no_alarm(7 * S, DEVICE + 1, 4, 0);
}

/* A smaller counter is not a replay if the frame is new. */
static void test_alarm_counter_returns_to_0(void)
{
    expect_no_alarm(1 * S, DEVICE, 65535, 0);
    expect_no_alarm(2 * S, DEVICE, 0, 0);
    expect_no_alarm(3 * S, DEVICE, 1, 0);
    expect_replay(4 * S, DEVICE, 65535, 0, 1 * S, 1);
    expect_replay(5 * S, DEVICE, 0, 0, 2 * S, 1);
}

/* The list has 64 frames. The program does not know a frame that is not in it: it is new. */
static void test_alarm_64_frames(void)
{
    for (uint16_t i = 0; i < 64; i++) {
        expect_no_alarm(i, DEVICE, i, 0);
    }
    expect_replay(100, DEVICE, 0, 0, 0, 63);
    expect_no_alarm(101, DEVICE, 64, 0); /* the frame 0 leaves the list */
    expect_replay(102, DEVICE, 1, 0, 1, 64);
    expect_no_alarm(103, DEVICE, 0, 0); /* the newest one now, and the frame 1 leaves */
    expect_no_alarm(104, DEVICE, 0, 0);
    expect_replay(105, DEVICE, 2, 0, 2, 0);
    expect_no_alarm(106, DEVICE, 1, 0);
}

/* The copy of another gateway is normal, but not after the next frame of the device. */
static void test_alarm_copy_of_a_gateway(void)
{
    expect_no_alarm(1 * S, DEVICE, 4, 0);
    use_gateway(2);
    expect_no_alarm(1 * S + 1000, DEVICE, 4, 0);
    use_gateway(1);
    expect_no_alarm(3 * S, DEVICE, 5, 0);
    use_gateway(2);
    expect_replay(3 * S + 1, DEVICE, 4, 0, 1 * S, 5);
}

/* The position in the capture decides, and not the time. */
static void test_alarm_clock_goes_back(void)
{
    expect_no_alarm(10 * S, DEVICE, 4, 0);
    expect_no_alarm(5 * S, DEVICE, 5, 0);
    expect_replay(1 * S, DEVICE, 4, 0, 10 * S, 5);
}

/* Only uplink data and join requests count. An unconfirmed uplink is like a confirmed one. */
static void test_alarm_types(void)
{
    struct dls_lorawan_frame frame = {.is_data = true, .dev_addr = DEVICE};
    for (int type = DLS_LORAWAN_JOIN_ACCEPT; type <= DLS_LORAWAN_PROPRIETARY; type++) {
        bool is_uplink = type == DLS_LORAWAN_UNCONF_UP || type == DLS_LORAWAN_CONF_UP;
        frame.type = (enum dls_lorawan_type)type;
        for (uint16_t i = 0; i < 20; i++) {
            frame.f_cnt = i % 2;
            frame.mic[0] = (uint8_t)type;
            struct dls_alarm alarm = dls_alarms_frame(&alarms, i, gateway, &frame);
            TEST_ASSERT_EQUAL_INT(
                is_uplink && i >= 2 && i % 2 == 0 ? DLS_ALARM_REPLAY : DLS_ALARM_NONE, alarm.kind);
        }
    }
}

/* The device whose last frame is the oldest leaves. A normal repetition is a last frame too. */
static void test_alarm_4097_devices(void)
{
    for (uint32_t i = 0; i < 4096; i++) {
        expect_no_alarm(i, i, 1, 0);
        expect_no_alarm(i, i, 2, 0);
    }
    expect_no_alarm(5000, 0, 2, 0);
    expect_no_alarm(5001, 4096, 1, 0); /* the device 1 leaves */
    expect_replay(5002, 0, 1, 0, 0, 2);
    expect_replay(5003, 4095, 1, 0, 4095, 2);
    expect_replay(5004, 2, 1, 0, 2, 2); /* a replay is a last frame too */
    expect_no_alarm(5005, 1, 1, 0);     /* new again, and the device 3 leaves */
    expect_replay(5006, 2, 1, 0, 2, 2);
    expect_no_alarm(5007, 3, 1, 0);
}

/* --- Bursts of join requests -------------------------------------------- */

/* Nine join requests, one each second, then the tenth one. */
static bool tenth_join(int64_t time_us)
{
    for (int64_t i = 0; i < 9; i++) {
        TEST_ASSERT_FALSE(join(i * S));
    }
    return join(time_us);
}

static void test_alarm_burst_in_time(void)
{
    TEST_ASSERT_TRUE(tenth_join(9999999));
    TEST_ASSERT_EQUAL_UINT64(1, alarms.bursts);
}

static void test_alarm_burst_too_slow(void)
{
    TEST_ASSERT_FALSE(tenth_join(10 * S));
    TEST_ASSERT_TRUE(join(10 * S + 999999)); /* the first one is at 1 s now */
}

/* One alarm for a burst, whatever its length. */
static void test_alarm_two_bursts(void)
{
    TEST_ASSERT_TRUE(tenth_join(9 * S));
    for (int64_t i = 10; i < 30; i++) {
        TEST_ASSERT_FALSE(join(i * S));
    }
    TEST_ASSERT_FALSE(join(31 * S)); /* the last 10 need exactly 10 s: the burst is over */
    TEST_ASSERT_TRUE(join(31 * S + 1));
    for (int64_t i = 0; i < 9; i++) {
        TEST_ASSERT_FALSE(join(100 * S + i));
    }
    TEST_ASSERT_TRUE(join(100 * S + 9));
    TEST_ASSERT_EQUAL_UINT64(3, alarms.bursts);
}

static void test_alarm_burst_gateways(void)
{
    for (int64_t i = 0; i < 18; i++) {
        use_gateway(1 + (unsigned int)(i % 2));
        TEST_ASSERT_FALSE(join(i));
    }
    use_gateway(1);
    TEST_ASSERT_TRUE(join(18));
    use_gateway(2);
    TEST_ASSERT_TRUE(join(19));
}

/* The smallest and the largest of the 10 times decide, and not the first one and the last one. */
static void test_alarm_burst_clock_goes_back(void)
{
    TEST_ASSERT_FALSE(tenth_join(-2 * S)); /* from -2 s to 8 s */
    tearDown();
    setUp();
    TEST_ASSERT_TRUE(tenth_join(-2 * S + 1));
    tearDown();
    setUp();
    TEST_ASSERT_FALSE(tenth_join(-100 * S));
    for (int64_t i = 1; i < 9; i++) {
        TEST_ASSERT_FALSE(join(-100 * S + i));
    }
    TEST_ASSERT_TRUE(join(-100 * S + 9)); /* 10 join requests with the new time */
}

static void test_alarm_257_gateways(void)
{
    for (unsigned int i = 0; i < 9 * 256; i++) {
        use_gateway(i % 256);
        TEST_ASSERT_FALSE(join(i));
    }
    use_gateway(256); /* the gateway 0 leaves */
    TEST_ASSERT_FALSE(join(3000));
    use_gateway(1);
    TEST_ASSERT_TRUE(join(3001));
    use_gateway(0); /* new again, and the gateway 2 leaves */
    TEST_ASSERT_FALSE(join(3002));
    use_gateway(2);
    TEST_ASSERT_FALSE(join(3003));
    use_gateway(4);
    TEST_ASSERT_TRUE(join(3004));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_replay);
    RUN_TEST(test_alarm_newest_frame_again);
    RUN_TEST(test_alarm_other_frame);
    RUN_TEST(test_alarm_counter_returns_to_0);
    RUN_TEST(test_alarm_64_frames);
    RUN_TEST(test_alarm_copy_of_a_gateway);
    RUN_TEST(test_alarm_clock_goes_back);
    RUN_TEST(test_alarm_types);
    RUN_TEST(test_alarm_4097_devices);
    RUN_TEST(test_alarm_burst_in_time);
    RUN_TEST(test_alarm_burst_too_slow);
    RUN_TEST(test_alarm_two_bursts);
    RUN_TEST(test_alarm_burst_gateways);
    RUN_TEST(test_alarm_burst_clock_goes_back);
    RUN_TEST(test_alarm_257_gateways);
    return UNITY_END();
}
