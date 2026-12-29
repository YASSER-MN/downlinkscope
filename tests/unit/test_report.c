/*
 * test_report.c - unit tests for the CSV file and the indicators. The expected
 * texts are written by hand from sections 10 and 11 of docs/spec/SPEC.md.
 *
 * The tests fill the arrays of the linker themselves: the rules of the linker
 * have their own tests.
 */
#include "dls/report.h"
#include "unity.h"

#include <stdlib.h>
#include <string.h>

#define MAX_ITEMS 2000

static struct dls_uplink uplinks[MAX_ITEMS];
static struct dls_order orders[MAX_ITEMS];
static struct dls_linker linker;
static char *text;

void setUp(void)
{
    text = NULL;
    linker = (struct dls_linker){.lead_time_us = 42500,
                                 .rx1_delay_us = 1000000,
                                 .first_us = 1000000000,
                                 .uplinks = uplinks,
                                 .orders = orders};
}

void tearDown(void)
{
    free(text);
}

/* --- Data --------------------------------------------------------------- */

/* The uplink of the first line of smoke-d380.pcap. */
static struct dls_uplink *add_uplink(enum dls_class class)
{
    struct dls_uplink *uplink = &uplinks[linker.n_uplinks++];
    *uplink = (struct dls_uplink){.time_us = 1005507461,
                                  .gateway = {0xD1, 0x5C, 0, 0, 0, 0, 0, 1},
                                  .dev_addr = 0x00D15000,
                                  .tmst = 1861599964,
                                  .freq_hz = 868100000,
                                  .sf = 7,
                                  .bw_khz = 125,
                                  .size = 21,
                                  .confirmed = true,
                                  .class = class,
                                  .order = {DLS_NO_INDEX, DLS_NO_INDEX}};
    return uplink;
}

/* An order of the last uplink. */
static struct dls_order *add_order(enum dls_window window, int64_t arrival_us,
                                   enum dls_tx_result result, const char *answer)
{
    uint32_t uplink = (uint32_t)linker.n_uplinks - 1;
    struct dls_order *order = &orders[linker.n_orders];
    *order = (struct dls_order){.time_us = uplinks[uplink].time_us + arrival_us,
                                .uplink = uplink,
                                .window = window,
                                .answered = true,
                                .result = result};
    memcpy(order->text, answer, strlen(answer));
    uplinks[uplink].order[window] = (uint32_t)linker.n_orders++;
    return order;
}

/* --- Output ------------------------------------------------------------- */

static void write_report(bool csv)
{
    size_t len = 0;
    free(text);
    text = NULL;
    FILE *out = open_memstream(&text, &len);
    TEST_ASSERT_NOT_NULL(out);
    if (csv) {
        dls_report_csv(&linker, out);
    } else {
        TEST_ASSERT_TRUE(dls_report_summary(&linker, out));
    }
    int closed = fclose(out);
    TEST_ASSERT_EQUAL_INT(0, closed);
}

static void expect_part(const char *part)
{
    if (strstr(text, part) == NULL) {
        printf("expected:\n%s\nin:\n%s\n", part, text);
        TEST_FAIL_MESSAGE("the text does not contain the expected part");
    }
}

#define COLUMNS                                                                                    \
    "time_s,gateway,dev_addr,f_cnt,confirmed,tmst,freq_mhz,datr,size,class,complete,"              \
    "rx1_arrival_ms,rx1_margin_ms,rx1_answer,rx2_arrival_ms,rx2_margin_ms,rx2_answer,radio_busy,"  \
    "m_ms,rx1_delay_s\n"

/* --- CSV file ----------------------------------------------------------- */

static void test_report_csv_line(void)
{
    add_uplink(DLS_CLASS_RX2);
    add_order(DLS_WINDOW_RX1, 1101160, DLS_TX_TOO_EARLY, "TOO_EARLY");
    add_order(DLS_WINDOW_RX2, 1863535, DLS_TX_ACCEPTED, "");
    write_report(true);
    TEST_ASSERT_EQUAL_STRING(
        COLUMNS "5.507461,d15c000000000001,00d15000,0,1,1861599964,868.100000,SF7BW125,21,RX2,1,"
                "1101.160,-143.660,TOO_EARLY,1863.535,93.965,NONE,0,42.500,1\n",
        text);
}

static void test_report_csv_no_uplink(void)
{
    write_report(true);
    TEST_ASSERT_EQUAL_STRING(COLUMNS, text);
}

static void test_report_csv_empty_columns(void)
{
    add_uplink(DLS_CLASS_NO_ORDER)->open = true;
    add_uplink(DLS_CLASS_LOST);
    add_order(DLS_WINDOW_RX2, 1000000, DLS_TX_TOO_LATE, "TOO_LATE");
    write_report(true);
    expect_part(",21,NO_ORDER,0,,,,,,,0,42.500,1\n");
    expect_part(",21,LOST,1,,,,1000.000,957.500,TOO_LATE,0,42.500,1\n");
}

/* Other forms: FSK, not confirmed, the largest numbers, R = 15 s, m = 0.001 ms. */
static void test_report_csv_other_forms(void)
{
    linker.lead_time_us = 1;
    linker.rx1_delay_us = 15000000;
    struct dls_uplink *uplink = add_uplink(DLS_CLASS_NO_ORDER);
    uplink->time_us = linker.first_us;
    uplink->dev_addr = 0xFFFFFFFF;
    uplink->f_cnt = 65535;
    uplink->confirmed = false;
    uplink->tmst = UINT32_MAX;
    uplink->freq_hz = 7;
    uplink->modu = DLS_MODU_FSK;
    uplink->fsk_bps = 50000;
    uplink->size = 255;
    write_report(true);
    TEST_ASSERT_EQUAL_STRING(
        COLUMNS "0.000000,d15c000000000001,ffffffff,65535,0,4294967295,0.000007,FSK50000,255,"
                "NO_ORDER,1,,,,,,,0,0.001,15\n",
        text);
}

static void test_report_negative_values(void)
{
    add_uplink(DLS_CLASS_LOST)->time_us = linker.first_us - 1;
    add_order(DLS_WINDOW_RX1, 957501, DLS_TX_TOO_LATE, "TOO_LATE");
    add_order(DLS_WINDOW_RX2, -500, DLS_TX_TOO_LATE, "TOO_LATE");
    write_report(true);
    expect_part("\n-0.000001,d15c");
    expect_part(",957.501,-0.001,TOO_LATE,-0.500,1958.000,TOO_LATE,");
}

/* Only the order that gives the class counts. */
static void test_report_csv_radio_busy(void)
{
    add_uplink(DLS_CLASS_RX2);
    add_order(DLS_WINDOW_RX2, 957500, DLS_TX_ACCEPTED, "")->radio_busy = true;
    write_report(true);
    expect_part(",957.500,1000.000,NONE,1,42.500,1\n");
    uplinks[0].class = DLS_CLASS_RX1;
    add_order(DLS_WINDOW_RX1, 957500, DLS_TX_ACCEPTED, "");
    write_report(true);
    expect_part(",957.500,1000.000,NONE,0,42.500,1\n");
}

/* The answer in the CSV file for this order. */
static void expect_answer(const struct dls_order *order, const char *expected)
{
    char part[256];
    linker.n_uplinks = 0;
    linker.n_orders = 0;
    add_uplink(DLS_CLASS_LOST);
    struct dls_order *copy = add_order(DLS_WINDOW_RX1, 957500, order->result, order->text);
    copy->answered = order->answered;
    copy->warning = order->warning;
    snprintf(part, sizeof part, ",957.500,0.000,%s,,,,0,", expected);
    write_report(true);
    expect_part(part);
}

static void test_report_answer_text(void)
{
    struct dls_order order = {.answered = false};
    expect_answer(&order, "NO_TX_ACK");
    order.answered = true;
    expect_answer(&order, "NONE");
    order = (struct dls_order){
        .answered = true, .result = DLS_TX_COLLISION_PACKET, .text = "COLLISION_PACKET"};
    expect_answer(&order, "COLLISION_PACKET");
    order = (struct dls_order){
        .answered = true, .result = DLS_TX_UNKNOWN, .text = "=a,\"\x01\n\\-\xC3\xA9 _.9Zz:"};
    expect_answer(&order, "\\x3da\\x2c\\x22\\x01\\x0a\\x5c\\x2d\\xc3\\xa9 _.9Zz\\x3a");
    /* A gateway that really sends this text does not look like a gateway without an answer. */
    order = (struct dls_order){.answered = true, .result = DLS_TX_UNKNOWN, .text = "NO_TX_ACK"};
    expect_answer(&order, "\\x4eO_TX_ACK");
    order = (struct dls_order){.answered = true, .result = DLS_TX_UNKNOWN, .text = "NO_TX_ACK."};
    expect_answer(&order, "NO_TX_ACK.");
}

static void test_report_unknown_warning(void)
{
    struct dls_order order = {.answered = true, .warning = DLS_TX_POWER, .text = "TX_POWER"};
    expect_answer(&order, "warn:TX_POWER");
    order = (struct dls_order){.answered = true, .warning = DLS_TX_UNKNOWN, .text = "a,b"};
    expect_answer(&order, "warn:a\\x2cb");
}

/* --- Indicators --------------------------------------------------------- */

static void test_report_summary_empty(void)
{
    linker.rx1_delay_us = 5000000;
    linker.lead_time_us = 32500;
    write_report(false);
    TEST_ASSERT_EQUAL_STRING(
        "Uplinks: 0, confirmed: 0, open at the end: 0\n"
        "\n"
        "Confirmed uplinks (R = 5 s, m = 32.500 ms)\n"
        "  RX1                          0      - %\n"
        "  RX2                          0      - %\n"
        "  LOST                         0      - %\n"
        "  NO_ORDER                     0      - %\n"
        "\n"
        "Answers to the orders\n"
        "  NONE                         0\n"
        "  NONE with a warning          0\n"
        "  TOO_LATE                     0\n"
        "  TOO_EARLY                    0\n"
        "  COLLISION_PACKET             0\n"
        "  COLLISION_BEACON             0\n"
        "  TX_FREQ                      0\n"
        "  TX_POWER                     0\n"
        "  GPS_UNLOCKED                 0\n"
        "  another text                 0\n"
        "  no TX_ACK                    0\n"
        "\n"
        "Margin of the orders in ms\n"
        "          orders        min        5 %       50 %       95 %        max\n"
        "  RX1          0          -          -          -          -          -\n"
        "  RX2          0          -          -          -          -          -\n"
        "\n"
        "Sign of the margin equal to the answer: 0 of 0\n"
        "Accepted orders with a busy radio: 0\n"
        "Not used: 0 packets with a bad CRC, 0 packets that are not uplink data, "
        "0 orders without an uplink, 0 TX_ACK without an order\n",
        text);
}

/* These confirmed uplinks: n_rx1 of the class RX1, then n_lost of the class LOST. */
static void expect_rates(size_t n_rx1, size_t n_lost, const char *rx1, const char *lost)
{
    linker.n_uplinks = 0;
    for (size_t i = 0; i < n_rx1 + n_lost; i++) {
        add_uplink(i < n_rx1 ? DLS_CLASS_RX1 : DLS_CLASS_LOST);
    }
    write_report(false);
    expect_part(rx1);
    expect_part(lost);
}

static void test_report_rates(void)
{
    expect_rates(1, 2, "  RX1                          1   33.3 %\n",
                 "  LOST                         2   66.7 %\n");
    expect_rates(1, 1999, "  RX1                          1    0.1 %\n",
                 "  LOST                      1999  100.0 %\n");
    expect_rates(0, 3, "  RX1                          0    0.0 %\n",
                 "  LOST                         3  100.0 %\n");
}

/* The rates count only the confirmed uplinks that are not open. */
static void test_report_open_uplinks(void)
{
    add_uplink(DLS_CLASS_RX1);
    add_uplink(DLS_CLASS_LOST)->open = true;
    add_uplink(DLS_CLASS_NO_ORDER)->open = true;
    struct dls_uplink *uplink = add_uplink(DLS_CLASS_NO_ORDER);
    uplink->open = true;
    uplink->confirmed = false;
    add_uplink(DLS_CLASS_RX2)->confirmed = false;
    write_report(false);
    expect_part("Uplinks: 5, confirmed: 3, open at the end: 2\n");
    expect_part("  RX1                          1  100.0 %\n"
                "  RX2                          0    0.0 %\n"
                "  LOST                         0    0.0 %\n"
                "  NO_ORDER                     0    0.0 %\n");
}

/* n uplinks with an order for RX1. The margins are n, n - 1, ... 1 ms. */
static void expect_positions(size_t n, const char *expected)
{
    linker.n_uplinks = 0;
    linker.n_orders = 0;
    for (size_t i = 0; i < n; i++) {
        add_uplink(DLS_CLASS_RX1);
        add_order(DLS_WINDOW_RX1, 957500 - 1000 * (int64_t)(n - i), DLS_TX_ACCEPTED, "");
    }
    write_report(false);
    expect_part(expected);
}

static void test_report_positions(void)
{
    expect_positions(1,
                     "  RX1          1      1.000      1.000      1.000      1.000      1.000\n");
    expect_positions(2,
                     "  RX1          2      1.000      1.000      1.000      2.000      2.000\n");
    expect_positions(20,
                     "  RX1         20      1.000      1.000     10.000     19.000     20.000\n");
    expect_positions(21,
                     "  RX1         21      1.000      2.000     11.000     20.000     21.000\n");
    expect_positions(100,
                     "  RX1        100      1.000      5.000     50.000     95.000    100.000\n");
}

/* Orders of open uplinks and of uplinks without a confirmation have a margin too. */
static void test_report_margin_of_all_uplinks(void)
{
    add_uplink(DLS_CLASS_LOST)->open = true;
    add_order(DLS_WINDOW_RX2, 1957501, DLS_TX_TOO_LATE, "TOO_LATE");
    add_uplink(DLS_CLASS_RX2)->confirmed = false;
    add_order(DLS_WINDOW_RX2, 957500, DLS_TX_ACCEPTED, "");
    write_report(false);
    expect_part("  RX1          0          -          -          -          -          -\n"
                "  RX2          2     -0.001     -0.001     -0.001   1000.000   1000.000\n");
}

/* All the orders count, also those that belong to no uplink. */
static void test_report_answers(void)
{
    add_uplink(DLS_CLASS_LOST);
    for (int result = DLS_TX_ACCEPTED; result <= DLS_TX_UNKNOWN; result++) {
        for (int i = 0; i <= result; i++) {
            add_order(DLS_WINDOW_RX1, 0, (enum dls_tx_result)result, "")->uplink = DLS_NO_INDEX;
        }
    }
    uplinks[0].order[DLS_WINDOW_RX1] = DLS_NO_INDEX;
    for (int i = 0; i < 10; i++) {
        add_order(DLS_WINDOW_RX1, 0, DLS_TX_ACCEPTED, "x")->warning = DLS_TX_UNKNOWN;
    }
    add_order(DLS_WINDOW_RX1, 0, DLS_TX_ACCEPTED, "")->answered = false;
    add_order(DLS_WINDOW_RX1, 0, DLS_TX_TOO_LATE, "")->answered = false;
    write_report(false);
    expect_part("  NONE                         1\n"
                "  NONE with a warning         10\n"
                "  TOO_LATE                     2\n"
                "  TOO_EARLY                    3\n"
                "  COLLISION_PACKET             4\n"
                "  COLLISION_BEACON             5\n"
                "  TX_FREQ                      6\n"
                "  TX_POWER                     7\n"
                "  GPS_UNLOCKED                 8\n"
                "  another text                 9\n"
                "  no TX_ACK                    2\n");
}

static void add_signed(int64_t margin_us, enum dls_tx_result result)
{
    add_uplink(DLS_CLASS_LOST);
    add_order(DLS_WINDOW_RX1, 957500 - margin_us, result, "");
}

static void test_report_sign(void)
{
    add_signed(1, DLS_TX_ACCEPTED);   /* equal */
    add_signed(0, DLS_TX_ACCEPTED);   /* not equal */
    add_signed(-1, DLS_TX_ACCEPTED);  /* not equal */
    add_signed(0, DLS_TX_TOO_LATE);   /* equal */
    add_signed(-1, DLS_TX_TOO_EARLY); /* equal */
    add_signed(1, DLS_TX_TOO_EARLY);  /* not equal */
    add_signed(1, DLS_TX_ACCEPTED);   /* equal, with a warning */
    orders[linker.n_orders - 1].warning = DLS_TX_POWER;
    add_signed(-1, DLS_TX_COLLISION_PACKET); /* the next three do not count */
    add_signed(-1, DLS_TX_UNKNOWN);
    add_signed(-1, DLS_TX_TOO_LATE);
    orders[linker.n_orders - 1].answered = false;
    write_report(false);
    expect_part("Sign of the margin equal to the answer: 4 of 7\n");
}

/* A margin of 0 is too late: a refused order agrees with it, an accepted one does not. */
static void test_report_sign_of_zero(void)
{
    add_signed(0, DLS_TX_TOO_LATE);
    write_report(false);
    expect_part("Sign of the margin equal to the answer: 1 of 1\n");
    linker.n_uplinks = 0;
    linker.n_orders = 0;
    add_signed(0, DLS_TX_ACCEPTED);
    write_report(false);
    expect_part("Sign of the margin equal to the answer: 0 of 1\n");
}

/* The orders for the two windows of one uplink are two orders. */
static void test_report_busy_orders(void)
{
    add_uplink(DLS_CLASS_RX1);
    add_order(DLS_WINDOW_RX1, 0, DLS_TX_ACCEPTED, "")->radio_busy = true;
    add_order(DLS_WINDOW_RX2, 0, DLS_TX_ACCEPTED, "")->radio_busy = true;
    write_report(false);
    expect_part("Accepted orders with a busy radio: 2\n");
}

static void test_report_not_used(void)
{
    linker.bad_crc = 1;
    linker.not_uplink = 2;
    linker.orders_without_uplink = 3;
    linker.answers_without_order = UINT64_MAX;
    write_report(false);
    expect_part("Not used: 1 packets with a bad CRC, 2 packets that are not uplink data, "
                "3 orders without an uplink, 18446744073709551615 TX_ACK without an order\n");
}

/* --- Copies of a frame -------------------------------------------------- */

/* The other columns of a copy: "complete" and "radio_busy" do not use the class COPY. */
static void test_copy_csv(void)
{
    add_uplink(DLS_CLASS_COPY);
    add_order(DLS_WINDOW_RX2, 957500, DLS_TX_ACCEPTED, "")->radio_busy = true;
    add_uplink(DLS_CLASS_COPY)->open = true;
    write_report(true);
    expect_part(",21,COPY,1,,,,957.500,1000.000,NONE,1,42.500,1\n");
    expect_part(",21,COPY,0,,,,,,,0,42.500,1\n");
    uplinks[0].order[DLS_WINDOW_RX2] = DLS_NO_INDEX;
    add_uplink(DLS_CLASS_COPY);
    add_order(DLS_WINDOW_RX1, 957500, DLS_TX_ACCEPTED, ""); /* RX1 gives the class of section 9 */
    add_order(DLS_WINDOW_RX2, 957500, DLS_TX_ACCEPTED, "")->radio_busy = true;
    write_report(true);
    expect_part(",957.500,0.000,NONE,957.500,1000.000,NONE,0,42.500,1\n");
}

/* The indicators count frames. The line COPY counts the confirmed copies, also the open ones. */
static void test_copy_summary(void)
{
    add_uplink(DLS_CLASS_RX1);
    add_uplink(DLS_CLASS_COPY);
    add_uplink(DLS_CLASS_COPY)->open = true;
    add_uplink(DLS_CLASS_COPY)->confirmed = false;
    write_report(false);
    expect_part("Uplinks: 4, confirmed: 1, open at the end: 0\n");
    expect_part("  RX1                          1  100.0 %\n"
                "  RX2                          0    0.0 %\n"
                "  LOST                         0    0.0 %\n"
                "  NO_ORDER                     0    0.0 %\n"
                "  COPY                         2\n"
                "\n"
                "Answers to the orders\n");
}

static void test_copy_not_confirmed(void)
{
    add_uplink(DLS_CLASS_RX1)->confirmed = false;
    add_uplink(DLS_CLASS_COPY)->confirmed = false;
    write_report(false);
    expect_part("  NO_ORDER                     0      - %\n\nAnswers");
}

/* The example of section 12. The highest values are rounded to milliseconds. */
static void test_report_alarms(void)
{
    struct dls_alarms alarms = {.replays = 1};
    struct dls_txtime txtime = {.highest_us = {0, 30911500, 213688499}};
    char *block = NULL;
    size_t size = 0;
    FILE *out = open_memstream(&block, &size);
    TEST_ASSERT_NOT_NULL(out);
    dls_report_alarms(&alarms, &txtime, out);
    alarms = (struct dls_alarms){.bursts = 23};
    txtime = (struct dls_txtime){.n_alarms = 4, .highest_us = {3600000000, 1, 0}};
    dls_report_alarms(&alarms, &txtime, out);
    int closed = fclose(out);
    TEST_ASSERT_EQUAL_INT(0, closed);
    TEST_ASSERT_EQUAL_STRING("\nAlarms: REPLAY 1, JOIN_BURST 0, TX_TIME 0\n"
                             "Highest transmit time in one hour\n"
                             "  865.0-868.0 MHz      0.000 s of  36 s\n"
                             "  868.0-868.6 MHz     30.912 s of  36 s\n"
                             "  869.4-869.65 MHz   213.688 s of 360 s\n"
                             "\nAlarms: REPLAY 0, JOIN_BURST 23, TX_TIME 4\n"
                             "Highest transmit time in one hour\n"
                             "  865.0-868.0 MHz   3600.000 s of  36 s\n"
                             "  868.0-868.6 MHz      0.000 s of  36 s\n"
                             "  869.4-869.65 MHz     0.000 s of 360 s\n",
                             block);
    free(block);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_report_csv_line);
    RUN_TEST(test_report_csv_no_uplink);
    RUN_TEST(test_report_csv_empty_columns);
    RUN_TEST(test_report_csv_other_forms);
    RUN_TEST(test_report_negative_values);
    RUN_TEST(test_report_csv_radio_busy);
    RUN_TEST(test_report_answer_text);
    RUN_TEST(test_report_unknown_warning);
    RUN_TEST(test_report_summary_empty);
    RUN_TEST(test_report_rates);
    RUN_TEST(test_report_open_uplinks);
    RUN_TEST(test_report_positions);
    RUN_TEST(test_report_margin_of_all_uplinks);
    RUN_TEST(test_report_answers);
    RUN_TEST(test_report_sign);
    RUN_TEST(test_report_sign_of_zero);
    RUN_TEST(test_report_busy_orders);
    RUN_TEST(test_report_not_used);
    RUN_TEST(test_copy_csv);
    RUN_TEST(test_copy_summary);
    RUN_TEST(test_copy_not_confirmed);
    RUN_TEST(test_report_alarms);
    return UNITY_END();
}
