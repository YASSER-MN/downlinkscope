/*
 * test_display.c - unit tests for the text of -v: what the reference captures
 * of tests/golden/ do not contain.
 */
#include "dls/display.h"
#include "dls/lorawan.h"
#include "unity.h"

#include <stdlib.h>
#include <string.h>

static struct dls_display display;
static struct dls_semtech_msg msg;
static struct dls_datagram datagram;
static char *text;
static size_t text_len;
static struct dls_alarms alarms;
static size_t seen; /* length of the text that a test already compared */

void setUp(void)
{
    text = NULL;
    seen = 0;
    memset(&msg, 0, sizeof msg);
    display = (struct dls_display){.out = open_memstream(&text, &text_len)};
    TEST_ASSERT_NOT_NULL(display.out);
    datagram = (struct dls_datagram){.ip_version = 4,
                                     .src = {10, 0, 0, 1},
                                     .dst = {10, 0, 0, 2},
                                     .src_port = 1,
                                     .dst_port = 1700};
    msg.type = DLS_PULL_ACK;
    msg.token[0] = 0xAB;
    msg.token[1] = 0x0D;
}

void tearDown(void)
{
    fclose(display.out);
    free(text);
    dls_alarms_free(&alarms);
}

/* Compare the text since the last call. */
static void expect(const char *expected)
{
    TEST_ASSERT_EQUAL_INT(0, fflush(display.out));
    TEST_ASSERT_EQUAL_STRING(expected, text + seen);
    seen = text_len;
}

static void show(int64_t time_us)
{
    dls_display_message(&display, time_us, &datagram, DLS_SEMTECH_OK, &msg);
}

static void expect_last_line(const uint64_t *dropped, const char *expected)
{
    dls_display_last_line(&display, dropped, display.out);
    expect(expected);
}

#define END " PULL_ACK  10.0.0.1:1 > 10.0.0.2:1700 token=ab0d\n"

static void test_display_time(void)
{
    const int64_t first = 1798117200999999;
    show(first);
    expect("   0.000000" END);
    show(first + 1);
    expect("   0.000001" END);
    show(first - 1);
    expect("  -0.000001" END);
    show(first - 1000000);
    expect("  -1.000000" END);
    show(first - 12345678901);
    expect("-12345.678901" END);
    show(first + 9999999999);
    expect("9999.999999" END);
    show(first + 10000000000);
    expect("10000.000000" END);
}

/* The first datagram gives the time 0, also if it is malformed. */
static void test_display_first_is_malformed(void)
{
    dls_display_bad_frame(&display, 5000000, DLS_DATAGRAM_NOT_UDP, 60);
    expect("   0.000000 MALFORMED error=NOT_UDP bytes=60\n");
    show(5000001);
    expect("   0.000001" END);
}

static void test_display_ipv6(void)
{
    datagram.ip_version = 6;
    memcpy(datagram.src, "\x20\x01\x0D\xB8\0\0\0\0\0\0\0\0\0\0\0\x02", 16);
    memset(datagram.dst, 0xFF, 16);
    show(0);
    expect("   0.000000 PULL_ACK  [2001:db8::2]:1 > [ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff]:1700 "
           "token=ab0d\n");
}

static void test_display_unknown_warning(void)
{
    msg.type = DLS_TX_ACK;
    msg.tx_warning = DLS_TX_UNKNOWN;
    memcpy(msg.tx_error, "NONE", 5);
    memcpy(msg.tx_warn, "a \"\\\x7F\xE9~", 8);
    show(0);
    expect("   0.000000 TX_ACK    10.0.0.1:1 > 10.0.0.2:1700 token=ab0d gw=0000000000000000 "
           "result=ACCEPTED warning=UNKNOWN text=\"a \\x22\\x5c\\x7f\\xe9~\"\n");
    /* The text belongs to the one that is not known. If the two are not known: the refusal. */
    msg.tx_result = DLS_TX_TOO_LATE;
    memcpy(msg.tx_error, "TOO_LATE", 9);
    memcpy(msg.tx_warn, "W", 2);
    show(0);
    expect("   0.000000 TX_ACK    10.0.0.1:1 > 10.0.0.2:1700 token=ab0d gw=0000000000000000 "
           "result=TOO_LATE warning=UNKNOWN text=\"W\"\n");
    msg.tx_result = DLS_TX_UNKNOWN;
    memcpy(msg.tx_error, "E", 2);
    show(0);
    expect("   0.000000 TX_ACK    10.0.0.1:1 > 10.0.0.2:1700 token=ab0d gw=0000000000000000 "
           "result=UNKNOWN warning=UNKNOWN text=\"E\"\n");
}

/* The largest values of an order, and a packet of 0 bytes: too short for LoRaWAN. */
static void test_display_largest_values(void)
{
    msg.type = DLS_PULL_RESP;
    msg.n_packets = 1;
    msg.packets[0] = (struct dls_packet){.has_tmst = true,
                                         .imme = true,
                                         .tmst = UINT32_MAX,
                                         .freq_hz = UINT32_MAX,
                                         .modu = DLS_MODU_FSK,
                                         .cr = 8,
                                         .fsk_bps = UINT32_MAX};
    show(0);
    expect("   0.000000 PULL_RESP 10.0.0.1:1 > 10.0.0.2:1700 token=ab0d tmst=4294967295 imme=1 "
           "freq=4294.967295 datr=FSK4294967295 codr=4/8 size=0 lorawan=SHORT\n");
    expect_last_line(NULL, "downlinkscope: 1 datagrams, 0 malformed; 1 packets, 1 malformed "
                           "(LORAWAN_SHORT 1)\n");
}

/* "ncrc=1" is between "codr" and "size", and only there if it is true. */
static void test_display_ncrc(void)
{
    msg.type = DLS_PULL_RESP;
    msg.n_packets = 1;
    msg.packets[0] =
        (struct dls_packet){.ncrc = true, .freq_hz = 868100000, .sf = 7, .bw_khz = 125};
    show(0);
    expect("   0.000000 PULL_RESP 10.0.0.1:1 > 10.0.0.2:1700 token=ab0d tmst=none freq=868.100000 "
           "datr=SF7BW125 codr=? ncrc=1 size=0 lorawan=SHORT\n");
    msg.packets[0].ncrc = false;
    show(0);
    expect("   0.000000 PULL_RESP 10.0.0.1:1 > 10.0.0.2:1700 token=ab0d tmst=none freq=868.100000 "
           "datr=SF7BW125 codr=? size=0 lorawan=SHORT\n");
}

static void test_display_last_line(void)
{
    uint64_t dropped = 0;
    expect_last_line(NULL, "downlinkscope: 0 datagrams, 0 malformed; 0 packets, 0 malformed\n");
    expect_last_line(&dropped, "downlinkscope: 0 datagrams, 0 malformed; 0 packets, 0 malformed; "
                               "0 dropped by the kernel\n");
    dropped = UINT64_MAX;
    display.datagrams = UINT64_MAX;
    display.bad_messages[DLS_SEMTECH_TOO_MANY_PACKETS] = UINT64_MAX;
    display.packets = UINT64_MAX;
    display.bad_packets[DLS_PACKET_BAD_SIZE] = UINT64_MAX;
    expect_last_line(
        &dropped, "downlinkscope: 18446744073709551615 datagrams, 18446744073709551615 malformed "
                  "(TOO_MANY_PACKETS 18446744073709551615); 18446744073709551615 packets, "
                  "18446744073709551615 malformed (BAD_SIZE 18446744073709551615); "
                  "18446744073709551615 dropped by the kernel\n");
}

/* Without a FILE, the counters are the same and nothing is written. */
static void test_display_count_only(void)
{
    struct dls_display quiet = {.out = NULL};
    dls_display_bad_frame(&quiet, 0, DLS_DATAGRAM_FRAGMENT, 60);
    dls_display_message(&quiet, 0, &datagram, DLS_SEMTECH_SHORT, &msg);
    msg.type = DLS_PUSH_DATA;
    msg.n_packets = 2;
    msg.packets[0].payload_status = DLS_PAYLOAD_BAD_BASE64;
    dls_display_message(&quiet, 0, &datagram, DLS_SEMTECH_OK, &msg);
    dls_display_last_line(&quiet, NULL, display.out);
    expect("downlinkscope: 3 datagrams, 2 malformed (FRAGMENT 1, SHORT 1); 2 packets, 2 malformed "
           "(BAD_BASE64 1, LORAWAN_SHORT 1)\n");
}

/* --- Alarms ------------------------------------------------------------- */

static void use_alarms(void)
{
    TEST_ASSERT_TRUE(dls_alarms_init(&alarms));
    display.alarms = &alarms;
    display.alarm_out = display.out;
    msg.type = DLS_PUSH_DATA;
    memcpy(msg.eui, "\xD1\x5C\0\0\0\0\0\2", 8);
}

static void add_frame(enum dls_lorawan_type type, uint8_t f_cnt)
{
    msg.packets[msg.n_packets++] =
        (struct dls_packet){.freq_hz = 868100000,
                            .sf = 7,
                            .bw_khz = 125,
                            .size = 12,
                            .payload_len = 12,
                            .payload = {(uint8_t)(type << 5), 1, 0x50, 0xD1, 0, 0, f_cnt}};
}

#define PACKET(TIME, F_CNT)                                                                        \
    TIME " PUSH_DATA 10.0.0.1:1 > 10.0.0.2:1700 token=ab0d gw=d15c000000000002 tmst=none "         \
         "freq=868.100000 datr=SF7BW125 codr=? crc=none size=12 lorawan=CONFIRMED_UP "             \
         "addr=00d15001 fcnt=" F_CNT " ack=0 port=none\n"
#define REPLAY(TIME, FIRST)                                                                        \
    TIME " ALARM REPLAY gw=d15c000000000002 addr=00d15001 fcnt=4 first=" FIRST " newest=9\n"

/* The alarm comes directly after its packet, and before the next packet of the same message. */
static void test_display_replay(void)
{
    use_alarms();
    add_frame(DLS_LORAWAN_CONF_UP, 4);
    show(5000000);
    expect(PACKET("   0.000000", "4"));
    msg.n_packets = 0;
    add_frame(DLS_LORAWAN_CONF_UP, 9);
    add_frame(DLS_LORAWAN_CONF_UP, 4);
    add_frame(DLS_LORAWAN_CONF_UP, 9);
    show(111750000);
    expect(PACKET(" 106.750000", "9") PACKET(" 106.750000", "4") REPLAY(" 106.750000", "0.000000")
               PACKET(" 106.750000", "9"));
}

/* Without -v, only the alarms. "first" can be negative. */
static void test_display_only_alarms(void)
{
    use_alarms();
    display.out = NULL;
    dls_display_bad_frame(&display, 7000000, DLS_DATAGRAM_NOT_UDP, 60);
    add_frame(DLS_LORAWAN_CONF_UP, 4);
    show(5500000);
    msg.packets[0].payload[6] = 9;
    show(6000000);
    msg.packets[0].payload[6] = 4;
    show(8000000);
    display.out = display.alarm_out;
    expect(REPLAY("   1.000000", "-1.500000"));
}

/* An order, a packet with a bad CRC and a malformed packet give no alarm. */
static void test_display_not_checked(void)
{
    use_alarms();
    add_frame(DLS_LORAWAN_CONF_UP, 4);
    add_frame(DLS_LORAWAN_CONF_UP, 9);
    show(0);
    msg.n_packets = 1;
    msg.packets[0].crc = -1;
    show(1);
    msg.packets[0].crc = 1;
    msg.packets[0].payload_status = DLS_PAYLOAD_BAD_SIZE;
    show(2);
    msg.packets[0].payload_status = DLS_PAYLOAD_OK;
    msg.type = DLS_PULL_RESP;
    show(3);
    TEST_ASSERT_EQUAL_UINT64(0, alarms.replays);
    msg.type = DLS_PUSH_DATA;
    show(4);
    TEST_ASSERT_EQUAL_UINT64(1, alarms.replays);
}

static void test_display_join_burst(void)
{
    use_alarms();
    display.out = NULL;
    for (int i = 0; i < 12; i++) {
        add_frame(DLS_LORAWAN_JOIN_REQUEST, 0);
    }
    show(0);
    display.out = display.alarm_out;
    expect("   0.000000 ALARM JOIN_BURST gw=d15c000000000002 joins=10 window=10s\n");
}

/* Milliseconds: a half is rounded up. */
static void test_display_tx_time(void)
{
    struct dls_tx_alarm lines[] = {
        {3600107000, {0xD1, 0x5C, 0, 0, 0, 0, 0, 2}, DLS_BAND_869, 360381500},
        {3600107001, {0xD1, 0x5C, 0, 0, 0, 0, 0, 3}, DLS_BAND_868, 36000499},
        {3600107002, {0}, DLS_BAND_865, 36999500},
    };
    use_alarms();
    display.started = true;
    dls_display_tx_time(&display, &(struct dls_txtime){.alarms = lines, .n_alarms = 3});
    expect("3600.107000 ALARM TX_TIME gw=d15c000000000002 band=869.4-869.65 used=360.382s "
           "limit=360s\n"
           "3600.107001 ALARM TX_TIME gw=d15c000000000003 band=868.0-868.6 used=36.000s "
           "limit=36s\n"
           "3600.107002 ALARM TX_TIME gw=0000000000000000 band=865.0-868.0 used=37.000s "
           "limit=36s\n");
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_display_time);
    RUN_TEST(test_display_first_is_malformed);
    RUN_TEST(test_display_ipv6);
    RUN_TEST(test_display_unknown_warning);
    RUN_TEST(test_display_largest_values);
    RUN_TEST(test_display_ncrc);
    RUN_TEST(test_display_last_line);
    RUN_TEST(test_display_count_only);
    RUN_TEST(test_display_replay);
    RUN_TEST(test_display_only_alarms);
    RUN_TEST(test_display_not_checked);
    RUN_TEST(test_display_join_burst);
    RUN_TEST(test_display_tx_time);
    return UNITY_END();
}
