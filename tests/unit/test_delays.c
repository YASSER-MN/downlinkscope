/*
 * test_delays.c - unit tests for the text of the option -d. The expected values
 * are calculated by hand from section 13 of docs/spec/SPEC.md.
 *
 * The messages go through the linker: the tests use its real result.
 */
#include "dls/delays.h"
#include "dls/lorawan.h"
#include "dls/report.h"
#include "unity.h"

#include <stdlib.h>
#include <string.h>

#define S INT64_C(1000000) /* one second in microseconds */
#define DEVICE 0x00D15000U

static struct dls_linker linker;
static struct dls_delays delays;
static struct dls_semtech_msg msg;
static char *text;
static uint8_t token;

static void restart(uint32_t rx1_delay_us)
{
    dls_linker_free(&linker);
    dls_delays_free(&delays);
    linker = (struct dls_linker){.lead_time_us = 42500, .rx1_delay_us = rx1_delay_us};
    token = 0;
}

void setUp(void)
{
    text = NULL;
    linker = (struct dls_linker){0};
    delays = (struct dls_delays){0};
    restart(S);
}

void tearDown(void)
{
    dls_linker_free(&linker);
    dls_delays_free(&delays);
    free(text);
}

/* --- Messages ----------------------------------------------------------- */

/* The gateway n has the address 10.0.1.n and the identifier d15c00000000000n. */
static void send_message(int64_t time_us, enum dls_semtech_type type, uint8_t gateway)
{
    bool to_server = type == DLS_PUSH_DATA || type == DLS_TX_ACK;
    struct dls_datagram datagram = {.ip_version = 4,
                                    .src = {10, 0, 1, gateway},
                                    .dst = {10, 0, 2, 1},
                                    .src_port = 1700,
                                    .dst_port = 1700};
    if (!to_server) {
        memcpy(datagram.src, "\x0A\0\x02\x01", 4);
        memcpy(datagram.dst, (uint8_t[4]){10, 0, 1, gateway}, 4);
    }
    msg.type = type;
    msg.token[0] = token;
    memcpy(msg.eui, "\xD1\x5C\0\0\0\0\0", 8);
    msg.eui[7] = gateway;
    TEST_ASSERT_TRUE(dls_linker_message(&linker, time_us, &datagram, &msg));
}

static void send_frame(int64_t time_us, enum dls_semtech_type type, uint8_t gateway, uint32_t tmst,
                       uint8_t f_cnt)
{
    uint8_t kind = type == DLS_PUSH_DATA ? DLS_LORAWAN_CONF_UP : DLS_LORAWAN_UNCONF_DOWN;
    msg.n_packets = 1;
    msg.packets[0] =
        (struct dls_packet){.has_tmst = true,
                            .tmst = tmst,
                            .sf = 7,
                            .bw_khz = 125,
                            .size = 12,
                            .payload_len = 12,
                            .payload = {(uint8_t)(kind << 5), DEVICE & 0xFF, (DEVICE >> 8) & 0xFF,
                                        DEVICE >> 16, 0, 0, f_cnt}};
    send_message(time_us, type, gateway);
}

/*
 * An uplink with the counter value time_us + gateway * 100 s, and its PUSH_ACK after
 * round_trip_us (none if it is below 0).
 */
static void uplink(int64_t time_us, uint8_t gateway, uint8_t f_cnt, int64_t round_trip_us)
{
    token++;
    send_frame(time_us, DLS_PUSH_DATA, gateway, (uint32_t)(time_us + gateway * (100 * S)), f_cnt);
    if (round_trip_us >= 0) {
        msg.n_packets = 0;
        send_message(time_us + round_trip_us, DLS_PUSH_ACK, gateway);
    }
}

/* An order for this uplink, lead_us after it, and the answer of the gateway. */
static void order(int64_t uplink_us, uint8_t gateway, int64_t lead_us, int64_t arrival_us,
                  bool accepted)
{
    token++;
    send_frame(uplink_us + arrival_us, DLS_PULL_RESP, gateway,
               (uint32_t)(uplink_us + gateway * (100 * S) + lead_us), 1);
    msg.n_packets = 0;
    msg.tx_result = accepted ? DLS_TX_ACCEPTED : DLS_TX_TOO_LATE;
    send_message(uplink_us + arrival_us + 10, DLS_TX_ACK, gateway);
}

static void finish(void)
{
    dls_linker_datagram(&linker, 1000 * S);
    TEST_ASSERT_TRUE(dls_linker_finish(&linker));
}

static void calculate(void)
{
    finish();
    TEST_ASSERT_TRUE(dls_delays_calculate(&linker, &delays));
}

static void write_delays(bool after_summary)
{
    size_t len = 0;
    free(text);
    text = NULL;
    FILE *out = open_memstream(&text, &len);
    TEST_ASSERT_NOT_NULL(out);
    TEST_ASSERT_TRUE(dls_report_delays(&linker, after_summary, out));
    int closed = fclose(out);
    TEST_ASSERT_EQUAL_INT(0, closed);
}

/* --- One gateway -------------------------------------------------------- */

static void test_delays_no_uplink(void)
{
    calculate();
    TEST_ASSERT_EQUAL_size_t(0, delays.n_gateways);
    write_delays(true);
    TEST_ASSERT_EQUAL_STRING("", text);
}

/* The complete text. S = 341.556 ms gives the limits of the example of the specification. */
static void test_delays_text(void)
{
    uplink(0, 1, 1, 580402);
    order(0, 1, S, 580402 + 341556, false);
    uplink(10 * S, 1, 2, 580403);
    order(10 * S, 1, 2 * S, 580403 + 341557, true); /* the first order can be one for RX2 */
    uplink(20 * S, 1, 3, 582013);
    finish();
    const char *expected =
        "Gateway d15c000000000001: 3 uplinks, 3 with a round trip, 2 with an order\n"
        "                           min        5 %       50 %       95 %        max\n"
        "  Round trip in ms     580.402    580.402    580.403    582.013    582.013\n"
        "  Server in ms         341.556    341.556    341.556    341.557    341.557\n"
        "  RX1 in time up to a round trip of 615.944 ms, RX2 up to 807.972 ms\n"
        "\n";
    write_delays(false);
    TEST_ASSERT_EQUAL_STRING(expected, text);
    write_delays(true);
    TEST_ASSERT_EQUAL_CHAR('\n', text[0]);
    TEST_ASSERT_EQUAL_STRING(expected, text + 1);
}

/* An order without a round trip counts in the first line, but gives no time of the server. */
static void test_delays_no_value(void)
{
    uplink(0, 1, 1, -1);
    order(0, 1, S, 500000, true);
    finish();
    write_delays(false);
    TEST_ASSERT_EQUAL_STRING(
        "Gateway d15c000000000001: 1 uplinks, 0 with a round trip, 1 with an order\n"
        "                           min        5 %       50 %       95 %        max\n"
        "  Round trip in ms           -          -          -          -          -\n"
        "  Server in ms               -          -          -          -          -\n"
        "  No time of the server: no limit\n"
        "\n",
        text);
}

/* The limits for this time of the server. */
static void expect_limits(uint32_t rx1_delay_us, int64_t server_us, int64_t rx1_us, int64_t rx2_us)
{
    restart(rx1_delay_us);
    uplink(0, 1, 1, 1000);
    order(0, 1, rx1_delay_us, 1000 + server_us, true);
    calculate();
    TEST_ASSERT_EQUAL_size_t(1, delays.n_gateways);
    TEST_ASSERT_EQUAL_INT64(server_us, delays.gateways[0].server.values_us[2]);
    TEST_ASSERT_EQUAL_INT64(rx1_us, delays.gateways[0].rx1_limit_us);
    TEST_ASSERT_EQUAL_INT64(rx2_us, delays.gateways[0].rx2_limit_us);
}

static void test_delays_limits(void)
{
    expect_limits(S, 341556, 615944, 807972);
    expect_limits(S, 341555, 615945, 807972);       /* 807972.5, rounded down */
    expect_limits(S, 957500, 0, 500000);            /* RX1 has no time for the link */
    expect_limits(S, 957501, 0, 499999);            /* below 0 for RX1 */
    expect_limits(S, 1957501, 0, 0);                /* below 0 for the two */
    expect_limits(S, -42500, S, S);                 /* the two are equal */
    expect_limits(S, -42502, S + 2, S + 2);         /* RX2 is not less than RX1 */
    expect_limits(5 * S, 341556, 4615944, 4615944); /* with R = 5 s, RX1 is the better one */
    expect_limits(5 * S, 4000000, 957500, 978750);
}

/* One block for each gateway, in the order of the EUI. */
static void test_delays_gateways(void)
{
    uplink(0, 3, 1, 300);
    uplink(10 * S, 1, 2, 100);
    uplink(20 * S, 3, 3, -1);
    uplink(30 * S, 2, 4, 200);
    calculate();
    TEST_ASSERT_EQUAL_size_t(3, delays.n_gateways);
    for (uint8_t i = 0; i < 3; i++) {
        TEST_ASSERT_EQUAL_UINT8(i + 1, delays.gateways[i].gateway[7]);
        TEST_ASSERT_EQUAL_size_t(i == 2 ? 2 : 1, delays.gateways[i].uplinks);
        TEST_ASSERT_EQUAL_size_t(1, delays.gateways[i].round_trip.count);
        TEST_ASSERT_EQUAL_INT64((i + 1) * 100, delays.gateways[i].round_trip.values_us[0]);
    }
    TEST_ASSERT_EQUAL_size_t(0, delays.frames);
}

/* --- Several gateways --------------------------------------------------- */

/*
 * One frame, received by the gateway 1 (round trip 1.000001 s) and 10 ms later by the
 * gateway 2 (round trip other_us). The first order of the gateway 1 is refused.
 */
static void two_gateways(int64_t lead_us, int64_t arrival_us, int64_t other_us)
{
    restart(S);
    uplink(0, 1, 1, 1000001);
    uplink(10000, 2, 1, other_us);
    order(0, 1, lead_us, arrival_us, false);
    calculate();
}

static void expect_frames(size_t frames, size_t lost, size_t in_time)
{
    TEST_ASSERT_EQUAL_size_t(frames, delays.frames);
    TEST_ASSERT_EQUAL_size_t(lost, delays.lost);
    TEST_ASSERT_EQUAL_size_t(in_time, delays.in_time);
}

/*
 * The order leaves the server at arrival - 500000: the half of 1000001 is rounded down.
 * For RX1 through the gateway 2: arrival - 500000 + 750000 - 10000 + 42500 < 1000000. The
 * round trip of the gateway 2 is 1.5 s, so RX2 is not possible.
 */
static void test_delays_other_gateway_rx1(void)
{
    two_gateways(S, 717499, 1500000);
    expect_frames(1, 1, 1);
    two_gateways(S, 717500, 1500000);
    expect_frames(1, 1, 0);
}

/* RX2 needs one more round trip: arrival - 500000 + 100 - 10000 + 200 + 42500 < 2000000. */
static void test_delays_other_gateway_rx2(void)
{
    two_gateways(S, 2467199, 200);
    expect_frames(1, 1, 1);
    two_gateways(S, 2467200, 200);
    expect_frames(1, 1, 0);
    two_gateways(S, 2467198, 201); /* the half of 201 is 100 */
    expect_frames(1, 1, 1);
    two_gateways(S, 2467199, 201);
    expect_frames(1, 1, 0);
}

/* An order for RX2: only its own lead of 2 s, and no more round trip. */
static void test_delays_other_gateway_only_rx2(void)
{
    two_gateways(2 * S, 2467399, 200);
    expect_frames(1, 1, 1);
    two_gateways(2 * S, 2467400, 200);
    expect_frames(1, 1, 0);
}

static void test_delays_other_gateway_no_round_trip(void)
{
    two_gateways(S, 1100000, -1);
    expect_frames(1, 1, 0);
    restart(S);
    uplink(0, 1, 1, -1);
    uplink(10000, 2, 1, 200);
    order(0, 1, S, 1100000, false);
    calculate();
    expect_frames(1, 1, 0);
}

/* Two copies of the same gateway are not a frame of several gateways. */
static void test_delays_same_gateway(void)
{
    uplink(0, 1, 1, 100);
    uplink(10, 1, 1, 100);
    order(0, 1, S, 1100000, false);
    calculate();
    TEST_ASSERT_EQUAL_INT(DLS_CLASS_COPY, linker.uplinks[1].class);
    expect_frames(0, 0, 0);
    TEST_ASSERT_EQUAL_size_t(0, delays.gateways[0].answers);
}

/* An open frame is in the first line, but not in "LOST". */
static void test_delays_open_frame(void)
{
    uplink(0, 1, 1, 100);
    uplink(10, 2, 1, 100);
    order(0, 1, S, 1100000, false);
    TEST_ASSERT_TRUE(dls_linker_finish(&linker));
    TEST_ASSERT_TRUE(linker.uplinks[0].open);
    TEST_ASSERT_TRUE(dls_delays_calculate(&linker, &delays));
    expect_frames(1, 0, 0);
    TEST_ASSERT_EQUAL_size_t(1, delays.gateways[0].answers);
}

/*
 * Three gateways: the gateway 3 has an uplink, but no answer. A frame without an order
 * counts only in the first number. One frame counts one time in "in time".
 */
static void test_delays_last_lines(void)
{
    uplink(0, 1, 1, 900000);
    uplink(10, 2, 1, 100);
    uplink(20, 3, 1, 100);
    order(0, 1, S, 1300000, false);
    uplink(100 * S, 1, 2, 100);
    uplink(100 * S + 10, 2, 2, 100);
    order(100 * S + 10, 2, S, 400000, true);
    uplink(200 * S, 1, 3, 100);
    uplink(200 * S + 10, 2, 3, 100);
    uplink(300 * S, 1, 4, 100);
    order(300 * S, 1, S, 1300000, false);
    finish();
    write_delays(false);
    const char *end = strstr(text, "Frames of");
    TEST_ASSERT_NOT_NULL(end);
    TEST_ASSERT_EQUAL_INT(0, memcmp(end - 2, "\n\n", 2)); /* one empty line before them */
    TEST_ASSERT_EQUAL_STRING("Frames of several gateways: 3, answer through d15c000000000001: 1, "
                             "d15c000000000002: 1, d15c000000000003: 0\n"
                             "LOST: 1, in time through another gateway: 1\n",
                             end);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_delays_no_uplink);
    RUN_TEST(test_delays_text);
    RUN_TEST(test_delays_no_value);
    RUN_TEST(test_delays_limits);
    RUN_TEST(test_delays_gateways);
    RUN_TEST(test_delays_other_gateway_rx1);
    RUN_TEST(test_delays_other_gateway_rx2);
    RUN_TEST(test_delays_other_gateway_only_rx2);
    RUN_TEST(test_delays_other_gateway_no_round_trip);
    RUN_TEST(test_delays_same_gateway);
    RUN_TEST(test_delays_open_frame);
    RUN_TEST(test_delays_last_lines);
    return UNITY_END();
}
