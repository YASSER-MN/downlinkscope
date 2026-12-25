/*
 * test_stat.c - unit tests for the text "Orders that the gateway transmitted". The
 * expected values are calculated by hand from section 11 of docs/spec/SPEC.md.
 */
#include "dls/lorawan.h"
#include "dls/report.h"
#include "unity.h"

#include <stdlib.h>
#include <string.h>

#define S INT64_C(1000000) /* one second in microseconds */
#define DEVICE 0x00D15000U
#define TITLE "Orders that the gateway transmitted (txnb)\n"
#define NAMES "  gateway             reports     period_s  accepted      txnb  difference\n"

static struct dls_linker linker;
static struct dls_semtech_msg msg;
static char *text;

void setUp(void)
{
    text = NULL;
    linker = (struct dls_linker){.lead_time_us = 42500, .rx1_delay_us = 1000000};
}

void tearDown(void)
{
    dls_linker_free(&linker);
    free(text);
}

/* --- Messages ----------------------------------------------------------- */

/* All the gateways have the same address. Their identifiers are d15c00000000000n. */
static void send_message(int64_t time_us, enum dls_semtech_type type, uint8_t gateway)
{
    static const struct dls_datagram up = {.ip_version = 4, .src = {1}, .dst = {2}};
    static const struct dls_datagram down = {.ip_version = 4, .src = {2}, .dst = {1}};
    msg.type = type;
    memcpy(msg.eui, "\xD1\x5C\0\0\0\0\0", 8);
    msg.eui[7] = gateway;
    TEST_ASSERT_TRUE(
        dls_linker_message(&linker, time_us, type == DLS_PULL_RESP ? &down : &up, &msg));
    msg.has_stat = false;
    msg.has_txnb = false;
    msg.n_packets = 0;
}

static void report(int64_t time_us, uint8_t gateway, uint32_t txnb)
{
    msg.has_stat = true;
    msg.has_txnb = true;
    msg.txnb = txnb;
    send_message(time_us, DLS_PUSH_DATA, gateway);
}

static void set_frame(enum dls_lorawan_type type, uint32_t tmst)
{
    msg.n_packets = 1;
    msg.packets[0] = (struct dls_packet){.has_tmst = true,
                                         .tmst = tmst,
                                         .sf = 7,
                                         .bw_khz = 125,
                                         .size = 12,
                                         .payload_len = 12,
                                         .payload = {(uint8_t)(type << 5), 0, 0x50, 0xD1}};
}

static void uplink(int64_t time_us, uint8_t gateway)
{
    set_frame(DLS_LORAWAN_CONF_UP, (uint32_t)time_us);
    send_message(time_us, DLS_PUSH_DATA, gateway);
}

/* An order for the counter value start_us, 100 ms after "time_us", and its answer 1 ms later. */
static void order(int64_t time_us, int64_t start_us, uint8_t gateway, bool accepted)
{
    set_frame(DLS_LORAWAN_UNCONF_DOWN, (uint32_t)start_us);
    send_message(time_us, DLS_PULL_RESP, gateway);
    msg.tx_result = accepted ? DLS_TX_ACCEPTED : DLS_TX_TOO_LATE;
    send_message(time_us + 1000, DLS_TX_ACK, gateway);
}

/* An uplink with an accepted order for RX1: the gateway takes it at time_us + 965 ms. */
static void exchange(int64_t time_us, uint8_t gateway)
{
    uplink(time_us, gateway);
    order(time_us + 100000, time_us + S, gateway, true);
}

/* The text after the line "Not used", with its line end. */
static const char *summary_end(void)
{
    size_t len = 0;
    FILE *out = open_memstream(&text, &len);
    TEST_ASSERT_NOT_NULL(out);
    dls_linker_datagram(&linker, 1000 * S);
    TEST_ASSERT_TRUE(dls_linker_finish(&linker));
    TEST_ASSERT_TRUE(dls_report_summary(&linker, out));
    int closed = fclose(out);
    TEST_ASSERT_EQUAL_INT(0, closed);
    const char *line = strstr(text, "Not used: ");
    TEST_ASSERT_NOT_NULL(line);
    return strchr(line, '\n');
}

/* --- Tests -------------------------------------------------------------- */

/* No report, one report, or one report for each gateway: nothing to compare. */
static void test_stat_no_line(void)
{
    exchange(0, 1);
    report(10 * S, 1, 1);
    report(20 * S, 2, 1);
    TEST_ASSERT_EQUAL_STRING("\n", summary_end());
}

static void test_stat_text(void)
{
    report(0, 1, 77); /* the first number is not in the sum */
    exchange(5 * S, 1);
    exchange(10 * S, 1);
    exchange(15 * S, 1);
    report(30 * S, 1, 2);
    report(60 * S + 12345, 1, 0);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000001          3    60.012345         3         2           1\n",
        summary_end());
}

/* After the first report, and up to the last one: 965 ms after the uplink. */
static void test_stat_limits_of_the_period(void)
{
    exchange(0, 1);     /* at the first report: no */
    exchange(5 * S, 1); /* at the last report: yes */
    report(965000, 1, 0);
    report(5 * S + 965000, 1, 0);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000001          2     5.000000         1         0           1\n",
        summary_end());
}

static void test_stat_beside_the_limits(void)
{
    exchange(1, 1);         /* 1 us after the first report: yes */
    exchange(5 * S + 1, 1); /* 1 us after the last report: no */
    report(965000, 1, 0);
    report(5 * S + 965000, 1, 0);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000001          2     5.000000         1         0           1\n",
        summary_end());
}

/* An order for RX2 starts 1 s later. A refused order does not count. */
static void test_stat_windows(void)
{
    uplink(0, 1);
    order(100000, S, 1, false);
    order(200000, 2 * S, 1, true); /* the gateway takes it at 1.965 s */
    report(1964999, 1, 0);
    report(1965000, 1, 1);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000001          2     0.000001         1         1           0\n",
        summary_end());
}

/*
 * Without an uplink, the time of the TX_ACK counts. All the accepted orders of one
 * window count. The difference can be negative.
 */
static void test_stat_all_the_orders(void)
{
    uplink(0, 1);
    order(100000, S, 1, true);
    order(200000, S, 1, true);
    order(400000, 7, 1, true); /* no uplink: accepted at 0.401 s, outside */
    report(401000, 1, 0);
    order(600000, 7, 1, true); /* accepted at 0.601 s */
    report(2 * S, 1, UINT32_MAX);
    report(3 * S, 1, UINT32_MAX);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000001          3     2.599000         38589934590 -8589934587\n",
        summary_end());
}

/* One line for each gateway, in the order of the EUI. The EUI of the TX_ACK counts. */
static void test_stat_gateways(void)
{
    report(0, 2, 0);
    report(0, 1, 0);
    report(0, 3, 0);
    exchange(S, 2);
    exchange(5 * S, 4); /* a gateway without a report */
    uplink(10 * S, 4);
    order(10 * S + 100000, 11 * S, 1, true); /* the uplink came from another gateway */
    report(20 * S, 1, 0);
    report(20 * S, 2, 1);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000001          2    20.000000         1         0           1\n"
        "  d15c000000000002          2    20.000000         1         1           0\n",
        summary_end());
}

/* One report without a txnb: the sum is too small, so the gateway has no line. */
static void test_stat_without_txnb(void)
{
    report(0, 1, 0);
    report(0, 2, 0);
    msg.has_stat = true;
    send_message(10 * S, DLS_PUSH_DATA, 1);
    report(20 * S, 1, 0);
    report(20 * S, 2, 0);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000002          2    20.000000         0         0           0\n",
        summary_end());
}

/* "First" and "last" are positions in the capture: the period can be negative. */
static void test_stat_clock_goes_back(void)
{
    report(20 * S, 1, 0);
    exchange(5 * S, 1);
    report(10 * S, 1, 1);
    TEST_ASSERT_EQUAL_STRING(
        "\n\n" TITLE NAMES
        "  d15c000000000001          2   -10.000000         0         1          -1\n",
        summary_end());
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_stat_no_line);
    RUN_TEST(test_stat_text);
    RUN_TEST(test_stat_limits_of_the_period);
    RUN_TEST(test_stat_beside_the_limits);
    RUN_TEST(test_stat_windows);
    RUN_TEST(test_stat_all_the_orders);
    RUN_TEST(test_stat_gateways);
    RUN_TEST(test_stat_without_txnb);
    RUN_TEST(test_stat_clock_goes_back);
    return UNITY_END();
}
