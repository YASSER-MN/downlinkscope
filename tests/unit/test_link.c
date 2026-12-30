/*
 * test_link.c - unit tests for the linker: one test for each rule of section 9
 * of docs/spec/SPEC.md. The expected values are calculated by hand.
 */
#include "dls/link.h"
#include "dls/lorawan.h"
#include "dls/tmst.h"
#include "unity.h"

#include <string.h>
#include <unistd.h>

#define S INT64_C(1000000) /* one second in microseconds */
#define M 42500
#define DEVICE 0x00D15000U
#define OTHER_DEVICE 0x00D15001U

static struct dls_linker linker;
static struct dls_semtech_msg msg;
static uint16_t gateway_port;
static uint8_t server_byte;  /* last byte of the address of the server */
static uint8_t gateway_byte; /* last byte of the identifier of the gateway */
static uint8_t gateway_host; /* last byte of the address of the gateway */
static uint16_t server_port;
static size_t address_len; /* 4 or 16 */

static void restart(uint32_t rx1_delay_us)
{
    dls_linker_free(&linker);
    linker = (struct dls_linker){.lead_time_us = M, .rx1_delay_us = rx1_delay_us};
}

void setUp(void)
{
    gateway_port = 40000;
    server_byte = 2;
    gateway_byte = 1;
    gateway_host = 1;
    server_port = 1700;
    address_len = 4;
    linker = (struct dls_linker){0};
    restart(S);
}

void tearDown(void)
{
    dls_linker_free(&linker);
}

/* --- Messages ----------------------------------------------------------- */

/* A packet of 12 bytes: type, address, control, counter 0x0102, integrity code. */
static struct dls_packet make_packet(enum dls_lorawan_type type, uint32_t dev_addr, uint32_t tmst)
{
    return (struct dls_packet){.has_tmst = true,
                               .tmst = tmst,
                               .freq_hz = 868100000,
                               .sf = 7,
                               .bw_khz = 125,
                               .cr = 5,
                               .crc = 1,
                               .size = 12,
                               .payload_len = 12,
                               .payload = {(uint8_t)(type << 5), (uint8_t)dev_addr,
                                           (uint8_t)(dev_addr >> 8), (uint8_t)(dev_addr >> 16),
                                           (uint8_t)(dev_addr >> 24), 0, 0x02, 0x01}};
}

/* Send msg.packets, or the answer in msg. The direction comes from the type. */
static void send_message(int64_t time_us, enum dls_semtech_type type, uint8_t token)
{
    struct dls_datagram datagram = {.ip_version = address_len == 16 ? 6 : 4};
    bool to_server = type != DLS_PULL_RESP;
    uint8_t gateway[16] = {10};
    uint8_t server[16] = {10};
    gateway[address_len - 1] = gateway_host;
    server[address_len - 1] = server_byte;
    memcpy(datagram.src, to_server ? gateway : server, 16);
    memcpy(datagram.dst, to_server ? server : gateway, 16);
    datagram.src_port = to_server ? gateway_port : server_port;
    datagram.dst_port = to_server ? server_port : gateway_port;
    msg.type = type;
    msg.token[0] = 0xAB;
    msg.token[1] = token;
    memcpy(msg.eui, "\xD1\x5C\0\0\0\0\0", 8);
    msg.eui[7] = gateway_byte;
    TEST_ASSERT_TRUE(dls_linker_message(&linker, time_us, &datagram, &msg));
}

static void send_packet(int64_t time_us, enum dls_semtech_type type, uint8_t token,
                        const struct dls_packet *packet)
{
    msg.n_packets = 1;
    msg.packets[0] = *packet;
    send_message(time_us, type, token);
}

static void uplink(int64_t time_us, uint32_t dev_addr, uint32_t tmst)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_CONF_UP, dev_addr, tmst);
    send_packet(time_us, DLS_PUSH_DATA, 0, &packet);
}

static void order(int64_t time_us, uint32_t dev_addr, uint32_t tmst, uint8_t token)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_UNCONF_DOWN, dev_addr, tmst);
    send_packet(time_us, DLS_PULL_RESP, token, &packet);
}

static void answer(int64_t time_us, uint8_t token, enum dls_tx_result result)
{
    msg.n_packets = 0;
    msg.tx_result = result;
    msg.tx_warning = DLS_TX_ACCEPTED;
    memcpy(msg.tx_error, result == DLS_TX_ACCEPTED ? "\0\0\0\0" : "TEXT", 5);
    send_message(time_us, DLS_TX_ACK, token);
}

/* The last datagram of the capture, then the end. */
static void finish_at(int64_t time_us)
{
    dls_linker_datagram(&linker, time_us);
    TEST_ASSERT_TRUE(dls_linker_finish(&linker));
}

static void expect_uplink_of(size_t index, uint32_t expected)
{
    TEST_ASSERT_LESS_THAN_size_t(linker.n_orders, index);
    TEST_ASSERT_EQUAL_UINT32(expected, linker.orders[index].uplink);
}

static void expect_no_answer(size_t index)
{
    TEST_ASSERT_LESS_THAN_size_t(linker.n_orders, index);
    TEST_ASSERT_FALSE(linker.orders[index].answered);
}

static void expect_answer(size_t index, enum dls_tx_result result)
{
    TEST_ASSERT_LESS_THAN_size_t(linker.n_orders, index);
    TEST_ASSERT_TRUE(linker.orders[index].answered);
    TEST_ASSERT_EQUAL_INT(result, linker.orders[index].result);
}

static void expect_class(size_t index, enum dls_class class, bool open)
{
    TEST_ASSERT_LESS_THAN_size_t(linker.n_uplinks, index);
    TEST_ASSERT_EQUAL_INT(class, linker.uplinks[index].class);
    TEST_ASSERT_EQUAL_INT(open, linker.uplinks[index].open);
}

/* --- Uplinks ------------------------------------------------------------ */

static void test_link_uplink_kinds(void)
{
    for (int type = DLS_LORAWAN_JOIN_ACCEPT; type <= DLS_LORAWAN_PROPRIETARY; type++) {
        struct dls_packet packet = make_packet((enum dls_lorawan_type)type, DEVICE, 100);
        send_packet(type, DLS_PUSH_DATA, 0, &packet);
    }
    TEST_ASSERT_EQUAL_size_t(2, linker.n_uplinks);
    TEST_ASSERT_EQUAL_UINT64(5, linker.not_uplink);
    TEST_ASSERT_FALSE(linker.uplinks[0].confirmed);
    const struct dls_uplink *up = &linker.uplinks[1];
    TEST_ASSERT_TRUE(up->confirmed);
    TEST_ASSERT_EQUAL_INT64(DLS_LORAWAN_CONF_UP, up->time_us);
    TEST_ASSERT_EQUAL_HEX8_ARRAY("\xD1\x5C\0\0\0\0\0\x01", up->gateway, 8);
    TEST_ASSERT_EQUAL_HEX32(DEVICE, up->dev_addr);
    TEST_ASSERT_EQUAL_UINT32(100, up->tmst);
    TEST_ASSERT_EQUAL_UINT32(868100000, up->freq_hz);
    TEST_ASSERT_EQUAL_UINT8(7, up->sf);
    TEST_ASSERT_EQUAL_UINT16(125, up->bw_khz);
    TEST_ASSERT_EQUAL_UINT8(12, up->size);
    TEST_ASSERT_EQUAL_HEX16(0x0102, up->f_cnt);
}

/* Each packet of one message counts, in its order. The arrays grow. */
static void test_link_many_packets(void)
{
    msg.n_packets = DLS_SEMTECH_MAX_PACKETS;
    for (uint32_t i = 0; i < DLS_SEMTECH_MAX_PACKETS; i++) {
        msg.packets[i] = make_packet(DLS_LORAWAN_UNCONF_UP, DEVICE, i);
    }
    send_message(0, DLS_PUSH_DATA, 0);
    TEST_ASSERT_EQUAL_size_t(255, linker.n_uplinks);
    TEST_ASSERT_EQUAL_UINT32(0, linker.uplinks[0].tmst);
    TEST_ASSERT_EQUAL_UINT32(254, linker.uplinks[254].tmst);
}

/* Only a bad CRC refuses an uplink, and such a packet counts only as a bad CRC. */
static void test_link_bad_crc(void)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_CONF_UP, DEVICE, 100);
    packet.crc = -1;
    send_packet(0, DLS_PUSH_DATA, 0, &packet);
    packet = make_packet(DLS_LORAWAN_JOIN_REQUEST, DEVICE, 100);
    packet.crc = -1;
    send_packet(0, DLS_PUSH_DATA, 0, &packet);
    TEST_ASSERT_EQUAL_size_t(0, linker.n_uplinks);
    TEST_ASSERT_EQUAL_UINT64(2, linker.bad_crc);
    TEST_ASSERT_EQUAL_UINT64(0, linker.not_uplink);
    packet = make_packet(DLS_LORAWAN_CONF_UP, DEVICE, 100);
    packet.crc = 0;
    send_packet(0, DLS_PUSH_DATA, 0, &packet);
    TEST_ASSERT_EQUAL_size_t(1, linker.n_uplinks);
}

static void test_link_join_request(void)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_JOIN_REQUEST, DEVICE, 100);
    send_packet(0, DLS_PUSH_DATA, 0, &packet);
    TEST_ASSERT_EQUAL_size_t(0, linker.n_uplinks);
    TEST_ASSERT_EQUAL_UINT64(1, linker.not_uplink);
}

/* --- Orders ------------------------------------------------------------- */

static void test_link_windows(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    order(20, DEVICE, 100 + 2 * S, 2);
    expect_uplink_of(0, 0);
    expect_uplink_of(1, 0);
    TEST_ASSERT_EQUAL_INT(DLS_WINDOW_RX1, linker.orders[0].window);
    TEST_ASSERT_EQUAL_INT(DLS_WINDOW_RX2, linker.orders[1].window);
    TEST_ASSERT_EQUAL_UINT64(0, linker.orders_without_uplink);

    restart(5 * S);
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    order(20, DEVICE, 100 + 5 * S, 2);
    order(30, DEVICE, 100 + 6 * S, 3);
    expect_uplink_of(0, DLS_NO_INDEX);
    TEST_ASSERT_EQUAL_INT(DLS_WINDOW_RX1, linker.orders[1].window);
    TEST_ASSERT_EQUAL_INT(DLS_WINDOW_RX2, linker.orders[2].window);
}

static void test_link_other_address(void)
{
    uplink(0, DEVICE, 100);
    order(10, OTHER_DEVICE, 100 + S, 1);
    expect_uplink_of(0, DLS_NO_INDEX);
    TEST_ASSERT_EQUAL_UINT64(1, linker.orders_without_uplink);
}

static void test_link_one_us_beside(void)
{
    const uint32_t beside[] = {S - 1, S + 1, 2 * S - 1, 2 * S + 1, 0};
    uplink(0, DEVICE, 100);
    for (size_t i = 0; i < sizeof beside / sizeof beside[0]; i++) {
        order(10, DEVICE, 100 + beside[i], 1);
        expect_uplink_of(i, DLS_NO_INDEX);
    }
}

/* The gateway ignores "tmst" with "imme". An order can also have no "tmst". */
static void test_link_immediate(void)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_UNCONF_DOWN, DEVICE, S);
    uplink(0, DEVICE, 0);
    packet.imme = true;
    send_packet(10, DLS_PULL_RESP, 1, &packet);
    packet.imme = false;
    packet.has_tmst = false;
    send_packet(20, DLS_PULL_RESP, 1, &packet);
    expect_uplink_of(0, DLS_NO_INDEX);
    expect_uplink_of(1, DLS_NO_INDEX);
}

/* An order with a payload that is not correct is an order, without an uplink. */
static void test_link_bad_payload(void)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_UNCONF_DOWN, DEVICE, S);
    uplink(0, DEVICE, 0);
    packet.payload_status = DLS_PAYLOAD_BAD_SIZE;
    packet.payload_len = 0;
    send_packet(10, DLS_PULL_RESP, 1, &packet);
    packet = make_packet(DLS_LORAWAN_UNCONF_DOWN, DEVICE, S);
    packet.payload_len = 11;
    send_packet(20, DLS_PULL_RESP, 2, &packet);
    TEST_ASSERT_EQUAL_size_t(2, linker.n_orders);
    expect_uplink_of(0, DLS_NO_INDEX);
    expect_uplink_of(1, DLS_NO_INDEX);
    answer(30, 2, DLS_TX_TOO_LATE);
    expect_answer(1, DLS_TX_TOO_LATE);
}

/* Only a data frame that goes down. */
static void test_link_order_types(void)
{
    uplink(0, DEVICE, 0);
    for (int type = 0; type <= DLS_LORAWAN_PROPRIETARY; type++) {
        struct dls_packet packet = make_packet((enum dls_lorawan_type)type, DEVICE, S);
        send_packet(10, DLS_PULL_RESP, 1, &packet);
        bool down = type == DLS_LORAWAN_UNCONF_DOWN || type == DLS_LORAWAN_CONF_DOWN;
        expect_uplink_of((size_t)type, down ? 0 : DLS_NO_INDEX);
    }
}

static void test_link_order_before_uplink(void)
{
    order(5, DEVICE, 100 + S, 1);
    uplink(0, DEVICE, 100);
    finish_at(10 * S);
    expect_uplink_of(0, DLS_NO_INDEX);
    expect_class(0, DLS_CLASS_NO_ORDER, false);
}

/* The value can be RX2 of the first uplink or RX1 of the second one: the last uplink counts. */
static void test_link_two_uplinks_1s_apart(void)
{
    uplink(0, DEVICE, 100);
    uplink(S, DEVICE, 100 + S);
    order(S + 10, DEVICE, 100 + 2 * S, 1);
    expect_uplink_of(0, 1);
    TEST_ASSERT_EQUAL_INT(DLS_WINDOW_RX1, linker.orders[0].window);
}

static void test_link_limit_2_31(void)
{
    const int64_t limit = INT64_C(1) << 31;
    uplink(7, DEVICE, 100);
    order(7 + limit, DEVICE, 100 + S, 1);
    order(7 + limit + 1, DEVICE, 100 + S, 1);
    expect_uplink_of(0, 0);
    expect_uplink_of(1, DLS_NO_INDEX);
}

/* The clock goes back one hour: the uplink before this moment is still found. */
static void test_link_clock_goes_back(void)
{
    const int64_t hour = INT64_C(3600) * S;
    uplink(hour, DEVICE, 100);
    uplink(0, OTHER_DEVICE, 500);
    order(hour + 10, DEVICE, 100 + S, 1);
    order(20, DEVICE, 100 + S, 2);
    expect_uplink_of(0, 0);
    expect_uplink_of(1, 0);
    TEST_ASSERT_EQUAL_INT64(20 - hour, dls_order_arrival(&linker, &linker.orders[1]));
    answer(hour + 30, 1, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_ACCEPTED);
}

/* The clock goes back, then returns: the uplink of this moment is too old, the one before it is
 * not. */
static void test_link_clock_goes_back_and_returns(void)
{
    const int64_t limit = INT64_C(1) << 31;
    uplink(limit, OTHER_DEVICE, 500);
    uplink(0, DEVICE, 100);
    order(limit + 1, DEVICE, 100 + S, 1);
    order(limit + 2, OTHER_DEVICE, 500 + S, 2);
    expect_uplink_of(0, DLS_NO_INDEX);
    expect_uplink_of(1, 0);
}

/* The counter returns to zero between the uplink and its order. */
static void test_link_wrap_order(void)
{
    uplink(0, DEVICE, UINT32_MAX - 499999);
    order(10, DEVICE, 500000, 1);
    order(20, DEVICE, 500000 + S, 1);
    expect_uplink_of(0, 0);
    expect_uplink_of(1, 0);
    TEST_ASSERT_EQUAL_INT(DLS_WINDOW_RX1, linker.orders[0].window);
    TEST_ASSERT_EQUAL_INT(DLS_WINDOW_RX2, linker.orders[1].window);
}

/* The counter has the same value again after 2^32 us. */
static void test_link_wrap_same_value(void)
{
    const int64_t turn = INT64_C(1) << 32;
    uplink(0, DEVICE, 100);
    order(turn + 10, DEVICE, 100 + S, 1);
    expect_uplink_of(0, DLS_NO_INDEX);
    uplink(turn + 20, DEVICE, 100);
    order(turn + 30, DEVICE, 100 + S, 2);
    expect_uplink_of(1, 1);
}

/* The two arrays grow at 256 and at 512 elements, and the old elements stay. */
static void test_link_arrays_grow(void)
{
    const uint32_t checked[] = {0, 255, 256, 511, 512, 599};
    for (uint32_t i = 0; i < 600; i++) {
        uplink(i, DEVICE + i, 100 + i);
    }
    for (uint32_t i = 0; i < 600; i++) {
        order(1000 + i, DEVICE + i, 100 + i + S, 1);
    }
    TEST_ASSERT_EQUAL_size_t(600, linker.n_uplinks);
    TEST_ASSERT_EQUAL_size_t(600, linker.n_orders);
    for (size_t i = 0; i < sizeof checked / sizeof checked[0]; i++) {
        uint32_t n = checked[i];
        TEST_ASSERT_EQUAL_INT64(n, linker.uplinks[n].time_us);
        TEST_ASSERT_EQUAL_HEX32(DEVICE + n, linker.uplinks[n].dev_addr);
        TEST_ASSERT_EQUAL_UINT32(100 + n, linker.uplinks[n].tmst);
        TEST_ASSERT_EQUAL_INT64(1000 + n, linker.orders[n].time_us);
        expect_uplink_of(n, n);
    }
}

/* --- Answers ------------------------------------------------------------ */

static void test_link_same_token_rx1_rx2(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 5);
    answer(20, 5, DLS_TX_TOO_EARLY);
    order(30, DEVICE, 100 + 2 * S, 5);
    expect_no_answer(1);
    answer(40, 5, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_TOO_EARLY);
    expect_answer(1, DLS_TX_ACCEPTED);
    TEST_ASSERT_EQUAL_STRING("TEXT", linker.orders[0].text);
}

/* The oldest order gets the first answer. */
static void test_link_same_token_two_devices(void)
{
    uplink(0, DEVICE, 100);
    uplink(1, OTHER_DEVICE, 100);
    order(10, DEVICE, 100 + S, 5);
    order(11, OTHER_DEVICE, 100 + S, 5);
    answer(20, 5, DLS_TX_TOO_LATE);
    expect_answer(0, DLS_TX_TOO_LATE);
    expect_no_answer(1);
    answer(21, 5, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_TOO_LATE);
    expect_answer(1, DLS_TX_ACCEPTED);
}

/* The limit of this rule (section 9): an order without an answer, then the same token again in
 * less than 10 s. The first order gets the answer of the second one. */
static void test_link_same_token_after_a_lost_answer(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 5);
    uplink(5 * S, DEVICE, 100 + 5 * S);
    order(5 * S + 10, DEVICE, 100 + 6 * S, 5);
    answer(5 * S + 20, 5, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_ACCEPTED);
    expect_no_answer(1);
}

/* An answer that the network doubles: the second one has no order. */
static void test_link_doubled_answer(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 5);
    answer(20, 5, DLS_TX_TOO_LATE);
    answer(20, 5, DLS_TX_TOO_LATE);
    expect_answer(0, DLS_TX_TOO_LATE);
    TEST_ASSERT_EQUAL_UINT64(1, linker.answers_without_order);
}

/*
 * Only the older orders between the same two addresses are closed: a later answer
 * with the token of a closed order belongs to a newer order, or to none.
 */
static void test_link_answer_closes_older(void)
{
    order(1, DEVICE, 1, 1);
    gateway_port = 40001;
    order(2, DEVICE, 2, 2);
    gateway_port = 40000;
    order(3, DEVICE, 3, 3);
    order(4, DEVICE, 4, 4);
    order(5, DEVICE, 5, 1);
    answer(10, 4, DLS_TX_ACCEPTED);
    expect_no_answer(0);
    expect_no_answer(1);
    expect_no_answer(2);
    expect_answer(3, DLS_TX_ACCEPTED);
    expect_no_answer(4);
    answer(11, 3, DLS_TX_ACCEPTED);
    expect_no_answer(2);
    TEST_ASSERT_EQUAL_UINT64(1, linker.answers_without_order);
    answer(12, 1, DLS_TX_TOO_LATE);
    expect_no_answer(0);
    expect_answer(4, DLS_TX_TOO_LATE);
    answer(13, 1, DLS_TX_TOO_LATE);
    expect_no_answer(0);
    TEST_ASSERT_EQUAL_UINT64(2, linker.answers_without_order);
    gateway_port = 40001;
    answer(14, 2, DLS_TX_TOO_EARLY);
    expect_answer(1, DLS_TX_TOO_EARLY);
}

/* Also an order that is older than 10 s is closed. The clock then goes back. */
static void test_link_answer_closes_very_old(void)
{
    order(0, DEVICE, 1, 1);
    order(20 * S, DEVICE, 2, 2);
    answer(20 * S, 2, DLS_TX_ACCEPTED);
    expect_no_answer(0);
    answer(1, 1, DLS_TX_ACCEPTED);
    expect_no_answer(0);
    TEST_ASSERT_EQUAL_UINT64(1, linker.answers_without_order);
}

static void test_link_answer_10s_limit(void)
{
    order(7, DEVICE, 1, 1);
    answer(7 + 10 * S + 1, 1, DLS_TX_ACCEPTED);
    expect_no_answer(0);
    TEST_ASSERT_EQUAL_UINT64(1, linker.answers_without_order);
    answer(7 + 10 * S, 1, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_ACCEPTED);
}

/* The same limit if the clock goes back, then returns. */
static void test_link_answer_10s_limit_clock_goes_back(void)
{
    order(100 * S, OTHER_DEVICE, 1, 2);
    order(90 * S, DEVICE, 1, 1);
    answer(100 * S + 1, 1, DLS_TX_ACCEPTED);
    expect_no_answer(1);
    answer(100 * S + 1, 2, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_ACCEPTED);
}

static void test_link_answer_other_address(void)
{
    order(0, DEVICE, 1, 1);
    gateway_port = 40001;
    answer(10, 1, DLS_TX_ACCEPTED);
    gateway_port = 40000;
    server_byte = 3;
    answer(20, 1, DLS_TX_ACCEPTED);
    server_byte = 2;
    expect_no_answer(0);
    TEST_ASSERT_EQUAL_UINT64(2, linker.answers_without_order);
    answer(30, 1, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_ACCEPTED);
}

/* Two gateways with the same port and the same token: each one gets its own answer. */
static void test_link_answer_two_gateway_addresses(void)
{
    order(0, DEVICE, 1, 1);
    gateway_host = 3;
    order(1, OTHER_DEVICE, 1, 1);
    answer(10, 1, DLS_TX_ACCEPTED);
    expect_no_answer(0);
    expect_answer(1, DLS_TX_ACCEPTED);
    gateway_host = 1;
    answer(20, 1, DLS_TX_TOO_LATE);
    expect_answer(0, DLS_TX_TOO_LATE);
}

static void test_link_answer_other_server_port(void)
{
    order(0, DEVICE, 1, 1);
    server_port = 1701;
    answer(10, 1, DLS_TX_ACCEPTED);
    expect_no_answer(0);
    TEST_ASSERT_EQUAL_UINT64(1, linker.answers_without_order);
}

/* All the 16 bytes of an IPv6 address count, on the two sides. */
static void test_link_answer_ipv6(void)
{
    address_len = 16;
    order(0, DEVICE, 1, 1);
    gateway_host = 3;
    answer(10, 1, DLS_TX_ACCEPTED);
    gateway_host = 1;
    server_byte = 3;
    answer(20, 1, DLS_TX_ACCEPTED);
    server_byte = 2;
    expect_no_answer(0);
    answer(30, 1, DLS_TX_TOO_LATE);
    expect_answer(0, DLS_TX_TOO_LATE);
}

/* Another token, a second answer, and an answer before each order. */
static void test_link_answer_without_order(void)
{
    answer(0, 1, DLS_TX_ACCEPTED);
    order(1, DEVICE, 1, 1);
    answer(2, 2, DLS_TX_TOO_LATE);
    expect_no_answer(0);
    answer(3, 1, DLS_TX_ACCEPTED);
    answer(4, 1, DLS_TX_TOO_LATE);
    expect_answer(0, DLS_TX_ACCEPTED);
    TEST_ASSERT_EQUAL_UINT64(3, linker.answers_without_order);
}

/* --- Several orders for one window -------------------------------------- */

/* Two orders for RX1 with these answers. The result is the index of the one that counts. */
static uint32_t counting_order(enum dls_tx_result first, enum dls_tx_result second, bool after_both)
{
    restart(S);
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    if (!after_both) {
        answer(20, 1, first);
    }
    order(30, DEVICE, 100 + S, 2);
    if (after_both) {
        answer(35, 1, first);
    }
    answer(40, 2, second);
    finish_at(10 * S);
    TEST_ASSERT_EQUAL_UINT32(DLS_NO_INDEX, linker.uplinks[0].order[DLS_WINDOW_RX2]);
    return linker.uplinks[0].order[DLS_WINDOW_RX1];
}

static void test_link_first_accepted_counts(void)
{
    TEST_ASSERT_EQUAL_UINT32(0, counting_order(DLS_TX_ACCEPTED, DLS_TX_TOO_LATE, false));
    TEST_ASSERT_EQUAL_UINT32(0, counting_order(DLS_TX_ACCEPTED, DLS_TX_ACCEPTED, false));
    expect_class(0, DLS_CLASS_RX1, false);
}

static void test_link_second_accepted_counts(void)
{
    TEST_ASSERT_EQUAL_UINT32(1, counting_order(DLS_TX_TOO_LATE, DLS_TX_ACCEPTED, false));
    expect_class(0, DLS_CLASS_RX1, false);
}

static void test_link_answers_after_two_orders(void)
{
    TEST_ASSERT_EQUAL_UINT32(0, counting_order(DLS_TX_ACCEPTED, DLS_TX_ACCEPTED, true));
    TEST_ASSERT_EQUAL_UINT32(0, counting_order(DLS_TX_ACCEPTED, DLS_TX_TOO_LATE, true));
    TEST_ASSERT_EQUAL_UINT32(1, counting_order(DLS_TX_TOO_LATE, DLS_TX_ACCEPTED, true));
}

static void test_link_last_refused_counts(void)
{
    TEST_ASSERT_EQUAL_UINT32(1, counting_order(DLS_TX_TOO_LATE, DLS_TX_TOO_EARLY, false));
    expect_class(0, DLS_CLASS_LOST, false);
}

/* The clock goes back: "first" and "last" are positions in the capture, not times. */
static void test_link_position_not_time(void)
{
    uplink(100, DEVICE, 100);
    uplink(50, DEVICE, 100);
    order(200, DEVICE, 100 + S, 1);
    expect_uplink_of(0, 1);
    answer(210, 1, DLS_TX_ACCEPTED);
    order(150, DEVICE, 100 + S, 2);
    answer(160, 2, DLS_TX_ACCEPTED);
    finish_at(10 * S);
    expect_uplink_of(1, 1);
    TEST_ASSERT_EQUAL_UINT32(0, linker.uplinks[1].order[DLS_WINDOW_RX1]);
}

/* --- A wrong value of R ------------------------------------------------- */

static void expect_other_lead(unsigned seconds, uint64_t orders)
{
    struct dls_lead lead = dls_linker_other_lead(&linker);
    TEST_ASSERT_EQUAL_UINT(seconds, lead.seconds);
    TEST_ASSERT_EQUAL_UINT64(orders, lead.orders);
}

/* An order that comes 5 s after an uplink, and R is 1 s: the count shows it. */
static void test_other_lead(void)
{
    uplink(0, DEVICE, UINT32_MAX);
    expect_other_lead(0, 0);
    order(10, DEVICE, 5 * S - 1, 1);
    order(20, DEVICE, 5 * S - 1, 1);
    order(30, DEVICE, 6 * S - 1, 1);
    order(40, DEVICE, 16 * S - 1, 1);
    TEST_ASSERT_EQUAL_UINT64(2, linker.other_leads[5]);
    TEST_ASSERT_EQUAL_UINT64(1, linker.other_leads[6]);
    TEST_ASSERT_EQUAL_UINT64(1, linker.other_leads[16]);
    expect_other_lead(5, 2);
    TEST_ASSERT_EQUAL_UINT64(4, linker.orders_without_uplink);
}

/* All the orders come R + 1 s after an uplink: R is one second too short, or RX1 is not in use. The
 * orders of the window after them are then the other lead of the first rule. One order for RX1 is
 * enough: R is correct. */
static void test_other_lead_one_second(void)
{
    restart(4 * S);
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + 5 * S, 1);
    order(20, DEVICE, 100 + 6 * S, 1);
    order(30, DEVICE, 100 + 6 * S, 1);
    expect_other_lead(5, 1);
    order(40, DEVICE, 100 + 5 * S, 1);
    expect_other_lead(5, 2);
    order(50, DEVICE, 100 + 4 * S, 1);
    expect_other_lead(6, 2);
}

/* Not a sign of a wrong R: the correct lead, another device, 17 s, 0 s, before the uplink, one
 * microsecond more. */
static void test_other_lead_nothing(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    order(10, DEVICE, 100 + 2 * S, 1);
    order(20, OTHER_DEVICE, 100 + 5 * S, 1);
    order(20, DEVICE, 100 + 17 * S, 1);
    order(20, DEVICE, 100, 1);
    order(20, DEVICE, (uint32_t)(100 - 5 * S), 1);
    order(20, DEVICE, 101 + 5 * S, 1);
    expect_other_lead(0, 0);
    TEST_ASSERT_EQUAL_UINT64(5, linker.other_leads[0]);
}

/* The last uplink of the device counts, and an older one with the correct lead comes first. */
static void test_other_lead_last_uplink(void)
{
    uplink(0, DEVICE, 100);
    uplink(4 * S, DEVICE, 100 + 4 * S);
    order(5 * S, DEVICE, 100 + 9 * S, 1);
    expect_other_lead(5, 1);
    order(5 * S, DEVICE, 100 + S, 1);
    expect_uplink_of(1, 0);
    TEST_ASSERT_EQUAL_UINT64(1, linker.other_leads[5]);
}

/* "The last uplink that gives a whole number of seconds": with two gateways, a newer uplink of the
 * same device often gives none. */
static void test_other_lead_older_uplink(void)
{
    uplink(0, DEVICE, 100);
    uplink(50, DEVICE, 777);
    order(100, DEVICE, 100 + 5 * S, 1);
    expect_other_lead(5, 1);
}

/* --- The longest list --------------------------------------------------- */

static bool add_push(void)
{
    static const struct dls_datagram datagram = {.ip_version = 4};
    msg.type = DLS_PUSH_DATA;
    msg.n_packets = 0;
    return dls_linker_message(&linker, 5, &datagram, &msg);
}

/* The linker refuses one more message, and all that it has stays valid. */
static void test_limit_of_the_lists(void)
{
    uplink(0, DEVICE, 100);
    for (uint32_t i = 1; i < DLS_MAX_ELEMENTS; i++) {
        if (!add_push()) {
            TEST_FAIL_MESSAGE("the list ends too early");
        }
    }
    TEST_ASSERT_TRUE(dls_linker_is_full(&linker));
    TEST_ASSERT_FALSE(add_push());
    TEST_ASSERT_EQUAL_size_t(DLS_MAX_ELEMENTS, linker.n_pushes);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_NO_ORDER, false);
}

/* --- Margin ------------------------------------------------------------- */

static int64_t margin_of(uint32_t tmst, uint32_t lead, int64_t arrival)
{
    restart(S);
    uplink(5, DEVICE, tmst);
    order(5 + arrival, DEVICE, tmst + lead, 1);
    expect_uplink_of(0, 0);
    TEST_ASSERT_EQUAL_INT64(arrival, dls_order_arrival(&linker, &linker.orders[0]));
    return dls_order_margin(&linker, &linker.orders[0]);
}

static void test_margin_values(void)
{
    TEST_ASSERT_EQUAL_INT64(657500, margin_of(100, S, 300000));
    TEST_ASSERT_EQUAL_INT64(-142500, margin_of(100, S, 1100000));
    TEST_ASSERT_EQUAL_INT64(657500, margin_of(100, 2 * S, 1300000));
}

static void test_margin_zero(void)
{
    TEST_ASSERT_EQUAL_INT64(0, margin_of(100, S, 957500));
    TEST_ASSERT_EQUAL_INT64(1, margin_of(100, S, 957499));
    TEST_ASSERT_EQUAL_INT64(-1, margin_of(100, S, 957501));
}

static void test_margin_wrap(void)
{
    TEST_ASSERT_EQUAL_INT64(657500, margin_of(UINT32_MAX, S, 300000));
    TEST_ASSERT_EQUAL_INT64(657500, margin_of(UINT32_MAX - S, 2 * S, 1300000));
}

/* R = 5 s and m = 200 ms: 5000 - 200 - 300 ms for RX1, 6000 - 200 - 1400 ms for RX2. */
static void test_margin_other_parameters(void)
{
    restart(5 * S);
    linker.lead_time_us = 200000;
    uplink(0, DEVICE, 100);
    order(300000, DEVICE, 100 + 5 * S, 1);
    order(1400000, DEVICE, 100 + 6 * S, 2);
    TEST_ASSERT_EQUAL_INT64(4500000, dls_order_margin(&linker, &linker.orders[0]));
    TEST_ASSERT_EQUAL_INT64(4400000, dls_order_margin(&linker, &linker.orders[1]));
}

/* --- Classes ------------------------------------------------------------ */

/* One uplink at 0, with an answer for RX1 and an answer for RX2. */
static void exchange(enum dls_tx_result rx1, enum dls_tx_result rx2)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    answer(20, 1, rx1);
    order(30, DEVICE, 100 + 2 * S, 1);
    answer(40, 1, rx2);
}

static void test_class_four(void)
{
    exchange(DLS_TX_ACCEPTED, DLS_TX_TOO_LATE);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_RX1, false);

    restart(S);
    exchange(DLS_TX_TOO_EARLY, DLS_TX_ACCEPTED);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_RX2, false);

    restart(S);
    exchange(DLS_TX_TOO_EARLY, DLS_TX_TOO_LATE);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_LOST, false);

    restart(S);
    uplink(0, DEVICE, 100);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_NO_ORDER, false);
    TEST_ASSERT_EQUAL_UINT32(DLS_NO_INDEX, linker.uplinks[0].order[DLS_WINDOW_RX1]);
}

static void test_class_two_accepted(void)
{
    exchange(DLS_TX_ACCEPTED, DLS_TX_ACCEPTED);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_RX1, false);
}

static void test_class_unconfirmed(void)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_UNCONF_UP, DEVICE, 100);
    send_packet(0, DLS_PUSH_DATA, 0, &packet);
    order(10, DEVICE, 100 + S, 1);
    answer(20, 1, DLS_TX_ACCEPTED);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_RX1, false);
    TEST_ASSERT_FALSE(linker.uplinks[0].confirmed);
}

static void test_class_no_answer(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    finish_at(10 * S);
    TEST_ASSERT_FALSE(dls_order_accepted(&linker.orders[0]));
    expect_class(0, DLS_CLASS_LOST, false);
}

static void test_class_warning(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    msg.n_packets = 0;
    msg.tx_result = DLS_TX_ACCEPTED;
    msg.tx_warning = DLS_TX_POWER;
    memcpy(msg.tx_error, "NONE", 5);
    memcpy(msg.tx_warn, "TX_POWER", 9);
    send_message(20, DLS_TX_ACK, 1);
    finish_at(10 * S);
    expect_class(0, DLS_CLASS_RX1, false);
    TEST_ASSERT_EQUAL_INT(DLS_TX_POWER, linker.orders[0].warning);
    TEST_ASSERT_EQUAL_STRING("TX_POWER", linker.orders[0].text);

    /* A refusal with a warning: the text of the refusal. */
    order(30, DEVICE, 100 + S, 2);
    msg.n_packets = 0;
    msg.tx_result = DLS_TX_TOO_LATE;
    memcpy(msg.tx_error, "TOO_LATE", 9);
    send_message(40, DLS_TX_ACK, 2);
    expect_answer(1, DLS_TX_TOO_LATE);
    TEST_ASSERT_EQUAL_STRING("TOO_LATE", linker.orders[1].text);
}

/* An order for RX1 that is refused, or an order for RX2 without an answer: LOST is not final. */
static void test_class_open_lost(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    answer(20, 1, DLS_TX_TOO_LATE);
    finish_at(30);
    expect_class(0, DLS_CLASS_LOST, true);

    restart(S);
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + 2 * S, 1);
    finish_at(30);
    expect_class(0, DLS_CLASS_LOST, true);
}

static void test_class_open_no_order(void)
{
    uplink(0, DEVICE, 100);
    finish_at(10);
    expect_class(0, DLS_CLASS_NO_ORDER, true);
}

/* The limit is R + 1 s. The largest time after the uplink counts, and not the last one. */
static void test_class_open_limit(void)
{
    uplink(7, DEVICE, 100);
    finish_at(7 + 2 * S - 1);
    expect_class(0, DLS_CLASS_NO_ORDER, true);

    restart(S);
    uplink(7, DEVICE, 100);
    finish_at(7 + 2 * S);
    expect_class(0, DLS_CLASS_NO_ORDER, false);

    restart(5 * S);
    uplink(7, DEVICE, 100);
    finish_at(7 + 6 * S - 1);
    expect_class(0, DLS_CLASS_NO_ORDER, true);

    restart(S);
    uplink(7, DEVICE, 100);
    dls_linker_datagram(&linker, 7 + 2 * S);
    finish_at(8);
    expect_class(0, DLS_CLASS_NO_ORDER, false);

    restart(S);
    uplink(7, DEVICE, 100);
    dls_linker_datagram(&linker, 7 + 2 * S - 1);
    finish_at(8);
    expect_class(0, DLS_CLASS_NO_ORDER, true);
}

/* The clock goes back by 1000 s: the uplinks before are complete, and only the last one is open. */
static void test_class_clock_goes_back(void)
{
    for (int64_t i = 0; i < 4; i++) {
        uplink(i * 10 * S, DEVICE, (uint32_t)i);
    }
    dls_linker_datagram(&linker, 31 * S);
    uplink(-969 * S, OTHER_DEVICE, 5);
    uplink(-900 * S, OTHER_DEVICE, 6);
    finish_at(-899 * S);
    for (size_t i = 0; i < 3; i++) {
        expect_class(i, DLS_CLASS_NO_ORDER, false);
    }
    expect_class(3, DLS_CLASS_NO_ORDER, true); /* only 1 s after it is in the capture */
    expect_class(4, DLS_CLASS_NO_ORDER, false);
    expect_class(5, DLS_CLASS_NO_ORDER, true);
}

/* A later uplink with a larger time also ends the window of the uplinks before it. */
static void test_class_later_uplink(void)
{
    uplink(0, DEVICE, 100);
    uplink(2 * S, OTHER_DEVICE, 100);
    finish_at(5);
    expect_class(0, DLS_CLASS_NO_ORDER, false);
    expect_class(1, DLS_CLASS_NO_ORDER, true);
}

/* The class RX1 or RX2 does not change any more, and a refused order for RX2 is the end. */
static void test_class_final_before_limit(void)
{
    uplink(0, DEVICE, 100);
    order(10, DEVICE, 100 + S, 1);
    answer(20, 1, DLS_TX_ACCEPTED);
    finish_at(30);
    expect_class(0, DLS_CLASS_RX1, false);

    restart(S);
    exchange(DLS_TX_TOO_LATE, DLS_TX_ACCEPTED);
    finish_at(50);
    expect_class(0, DLS_CLASS_RX2, false);
}

static void test_class_rx2_refused_closes(void)
{
    exchange(DLS_TX_TOO_LATE, DLS_TX_TOO_LATE);
    finish_at(50);
    expect_class(0, DLS_CLASS_LOST, false);
}

/* The first order for RX2 is refused, but the one that counts has no answer: still open. */
static void test_class_open_second_rx2(void)
{
    exchange(DLS_TX_TOO_LATE, DLS_TX_TOO_LATE);
    order(45, DEVICE, 100 + 2 * S, 2);
    finish_at(50);
    expect_class(0, DLS_CLASS_LOST, true);
}

/* --- Busy radio --------------------------------------------------------- */

#define SF7_TIME 41216 /* time on air of the orders of this file: SF7BW125, 12 bytes */

/* An uplink with an accepted order for RX1, which starts at time_us + 1 s. */
static void transmit(int64_t time_us, uint32_t dev_addr)
{
    uint32_t tmst = (uint32_t)time_us;
    uplink(time_us, dev_addr, tmst);
    order(time_us + 10, dev_addr, tmst + (uint32_t)S, 1);
    answer(time_us + 20, 1, DLS_TX_ACCEPTED);
}

static void expect_busy(size_t index, bool busy)
{
    TEST_ASSERT_LESS_THAN_size_t(linker.n_orders, index);
    TEST_ASSERT_TRUE(dls_order_accepted(&linker.orders[index]));
    TEST_ASSERT_EQUAL_INT(busy, linker.orders[index].radio_busy);
}

/* The gateway takes the order 35 ms before its start. The end of the first one is not busy. */
static void test_busy_limit_35ms(void)
{
    transmit(0, DEVICE);
    transmit(SF7_TIME + 35000, OTHER_DEVICE);
    finish_at(10 * S);
    expect_busy(0, false);
    expect_busy(1, false);

    restart(S);
    transmit(0, DEVICE);
    transmit(SF7_TIME + 35000 - 1, OTHER_DEVICE);
    finish_at(10 * S);
    expect_busy(0, false);
    expect_busy(1, true);
    expect_class(1, DLS_CLASS_RX1, false);
}

/* The second order is dropped, so the third one meets only the end of the first one. */
static void test_busy_chain(void)
{
    transmit(0, DEVICE);
    transmit(50000, OTHER_DEVICE);
    transmit(80000, DEVICE);
    transmit(81000, OTHER_DEVICE);
    finish_at(10 * S);
    expect_busy(0, false);
    expect_busy(1, true);
    expect_busy(2, false);
    expect_busy(3, true);
}

/* With the same start, the order that was captured first is transmitted, also with a later time. */
static void test_busy_same_start(void)
{
    uplink(0, DEVICE, 100);
    uplink(0, OTHER_DEVICE, 100);
    order(11, OTHER_DEVICE, 100 + S, 1);
    order(10, DEVICE, 100 + S, 2);
    answer(20, 1, DLS_TX_ACCEPTED);
    answer(21, 2, DLS_TX_ACCEPTED);
    finish_at(10 * S);
    expect_uplink_of(0, 1);
    expect_busy(0, false);
    expect_busy(1, true);
}

/* The start counts, not the capture of the order: RX2 of the first uplink comes last. */
static void test_busy_sorted_by_start(void)
{
    uplink(0, DEVICE, 0);
    order(10, DEVICE, 2 * S, 1);
    answer(20, 1, DLS_TX_ACCEPTED);
    transmit(S - 1000, OTHER_DEVICE);
    finish_at(10 * S);
    expect_busy(0, true);
    expect_busy(1, false);
}

static void test_busy_two_gateways(void)
{
    transmit(0, DEVICE);
    gateway_byte = 2;
    transmit(30, OTHER_DEVICE);
    transmit(60, DEVICE);
    gateway_byte = 1;
    transmit(90, OTHER_DEVICE);
    finish_at(10 * S);
    expect_busy(0, false);
    expect_busy(1, false);
    expect_busy(2, true);
    expect_busy(3, true);
}

/* A refused order, and an order that does not count, do not use the radio. */
static void test_busy_other_orders(void)
{
    uplink(0, DEVICE, 0);
    order(10, DEVICE, S, 1);
    answer(20, 1, DLS_TX_TOO_LATE);
    transmit(1000, OTHER_DEVICE);
    order(1100, OTHER_DEVICE, 1000 + S, 2);
    answer(1200, 2, DLS_TX_ACCEPTED);
    finish_at(10 * S);
    TEST_ASSERT_FALSE(linker.orders[0].radio_busy);
    expect_busy(1, false);
    expect_busy(2, false);
}

/* The order for RX1 lasts 1.155 s, and the gateway accepted the order for RX2 too. */
static void test_busy_same_uplink(void)
{
    uplink(0, DEVICE, 0);
    struct dls_packet packet = make_packet(DLS_LORAWAN_UNCONF_DOWN, DEVICE, S);
    packet.sf = 12;
    send_packet(10, DLS_PULL_RESP, 1, &packet);
    answer(20, 1, DLS_TX_ACCEPTED);
    order(30, DEVICE, 2 * S, 1);
    answer(40, 1, DLS_TX_ACCEPTED);
    finish_at(10 * S);
    TEST_ASSERT_EQUAL_INT64(1155072, linker.orders[0].airtime_us);
    expect_class(0, DLS_CLASS_RX1, false);
    expect_busy(0, false);
    expect_busy(1, true);
}

/* --- Round trip and reports --------------------------------------------- */

static void push_ack(int64_t time_us, uint8_t token)
{
    msg.n_packets = 0;
    msg.type = DLS_PUSH_ACK;
    struct dls_datagram datagram = {.ip_version = address_len == 16 ? 6 : 4,
                                    .src = {10},
                                    .dst = {10},
                                    .src_port = server_port,
                                    .dst_port = gateway_port};
    datagram.src[address_len - 1] = server_byte;
    datagram.dst[address_len - 1] = gateway_host;
    msg.token[0] = 0xAB;
    msg.token[1] = token;
    memset(msg.eui, 0, sizeof msg.eui);
    TEST_ASSERT_TRUE(dls_linker_message(&linker, time_us, &datagram, &msg));
}

static void uplink_with_token(int64_t time_us, uint8_t token)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_CONF_UP, DEVICE, (uint32_t)time_us);
    send_packet(time_us, DLS_PUSH_DATA, token, &packet);
}

static void expect_round_trip(size_t index, int64_t expected_us)
{
    int64_t round_trip_us = -7;
    TEST_ASSERT_LESS_THAN_size_t(linker.n_uplinks, index);
    TEST_ASSERT_TRUE(dls_uplink_round_trip(&linker, &linker.uplinks[index], &round_trip_us));
    TEST_ASSERT_EQUAL_INT64(expected_us, round_trip_us);
}

static void expect_no_round_trip(size_t index)
{
    int64_t round_trip_us = 0;
    TEST_ASSERT_LESS_THAN_size_t(linker.n_uplinks, index);
    TEST_ASSERT_FALSE(dls_uplink_round_trip(&linker, &linker.uplinks[index], &round_trip_us));
}

static void test_delays_round_trip(void)
{
    uplink_with_token(100, 1);
    uplink_with_token(200, 2);
    push_ack(5201, 2);
    expect_no_round_trip(0);
    expect_round_trip(1, 5001);
    push_ack(5300, 1);
    push_ack(5400, 1); /* the second PUSH_ACK finds no PUSH_DATA */
    expect_round_trip(0, 5200);
    expect_round_trip(1, 5001);
}

/* The last PUSH_DATA without a PUSH_ACK, not the oldest one. */
static void test_delays_same_token(void)
{
    uplink_with_token(100, 1);
    uplink_with_token(300, 1);
    push_ack(1000, 1);
    expect_no_round_trip(0);
    expect_round_trip(1, 700);
    push_ack(1300, 1);
    expect_round_trip(0, 1200);
}

static void test_delays_limit_10s(void)
{
    uplink_with_token(7, 1);
    push_ack(7 + 10 * S + 1, 1);
    expect_no_round_trip(0);
    push_ack(7 + 10 * S, 1);
    expect_round_trip(0, 10 * S);
}

/* The clock goes back: a negative round trip, and an older PUSH_DATA is still found. */
static void test_delays_clock_goes_back(void)
{
    uplink_with_token(100 * S, 1);
    uplink_with_token(50 * S, 2);
    push_ack(50 * S - 5, 1);
    expect_round_trip(0, -50 * S - 5);
    push_ack(50 * S + 5, 2);
    expect_round_trip(1, 5);
}

/* The clock goes back, then returns: this PUSH_DATA is too old, the one before it is not. */
static void test_delays_limit_10s_clock_goes_back(void)
{
    uplink_with_token(100 * S, 2);
    uplink_with_token(90 * S, 1);
    push_ack(100 * S + 1, 1);
    push_ack(100 * S + 1, 2);
    expect_round_trip(0, 1);
    expect_no_round_trip(1);
}

static void test_delays_addresses(void)
{
    uplink_with_token(0, 1);
    gateway_port = 40001;
    push_ack(10, 1);
    gateway_port = 40000;
    gateway_host = 9;
    push_ack(20, 1);
    gateway_host = 1;
    server_byte = 9;
    push_ack(30, 1);
    server_byte = 2;
    server_port = 1701;
    push_ack(40, 1);
    server_port = 1700;
    expect_no_round_trip(0);
    push_ack(50, 1);
    expect_round_trip(0, 50);

    address_len = 16;
    uplink_with_token(100, 1);
    server_byte = 9;
    push_ack(110, 1);
    expect_no_round_trip(1);
    server_byte = 2;
    push_ack(120, 1);
    expect_round_trip(1, 20);
}

/* A PUSH_DATA without an uplink takes its PUSH_ACK too. Two uplinks can have one datagram. */
static void test_delays_datagrams(void)
{
    msg.packets[0] = make_packet(DLS_LORAWAN_CONF_UP, DEVICE, 1);
    msg.packets[1] = make_packet(DLS_LORAWAN_CONF_UP, OTHER_DEVICE, 1);
    msg.n_packets = 2;
    send_message(0, DLS_PUSH_DATA, 1);
    msg.n_packets = 0;
    send_message(100, DLS_PUSH_DATA, 1); /* only a report */
    push_ack(500, 1);
    expect_no_round_trip(0);
    push_ack(600, 1);
    expect_round_trip(0, 600);
    expect_round_trip(1, 600);
}

/* The first order in the capture, for RX1 or for RX2, also if it does not count. */
static void test_delays_first_order(void)
{
    uplink(0, DEVICE, 100);
    uplink(10, OTHER_DEVICE, 100);
    uplink(20, OTHER_DEVICE + 1, 100);
    order(30, OTHER_DEVICE, 100 + 2 * S, 1);
    order(40, DEVICE, 100 + S, 2);
    order(50, DEVICE, 100 + S, 3);
    order(60, OTHER_DEVICE, 100 + S, 4);
    finish_at(10 * S);
    TEST_ASSERT_EQUAL_UINT32(1, linker.uplinks[0].first_order);
    TEST_ASSERT_EQUAL_UINT32(2, linker.uplinks[0].order[DLS_WINDOW_RX1]);
    TEST_ASSERT_EQUAL_UINT32(0, linker.uplinks[1].first_order);
    TEST_ASSERT_EQUAL_UINT32(DLS_NO_INDEX, linker.uplinks[2].first_order);
}

/* The reports, in the order of the capture. A PUSH_DATA without "stat" is not a report. */
static void test_stat_reports(void)
{
    uplink(0, DEVICE, 100);
    msg.has_stat = true;
    msg.has_txnb = true;
    msg.txnb = UINT32_MAX;
    gateway_byte = 2;
    uplink(10, DEVICE, 100); /* together with a packet */
    msg.has_txnb = false;
    msg.txnb = 0;
    msg.n_packets = 0;
    gateway_byte = 1;
    send_message(20, DLS_PUSH_DATA, 0);
    TEST_ASSERT_EQUAL_size_t(2, linker.n_reports);
    TEST_ASSERT_EQUAL_INT64(10, linker.reports[0].time_us);
    TEST_ASSERT_EQUAL_HEX8(2, linker.reports[0].gateway[7]);
    TEST_ASSERT_TRUE(linker.reports[0].has_txnb);
    TEST_ASSERT_EQUAL_UINT32(UINT32_MAX, linker.reports[0].txnb);
    TEST_ASSERT_EQUAL_INT64(20, linker.reports[1].time_us);
    TEST_ASSERT_EQUAL_HEX8_ARRAY("\xD1\x5C\0\0\0\0\0\x01", linker.reports[1].gateway, 8);
    TEST_ASSERT_FALSE(linker.reports[1].has_txnb);
    msg.has_stat = false;
}

/* The answer gives its time and its gateway to the order. */
static void test_stat_answer(void)
{
    order(10, DEVICE, 100, 1);
    gateway_byte = 3;
    answer(25, 1, DLS_TX_ACCEPTED);
    expect_answer(0, DLS_TX_ACCEPTED);
    TEST_ASSERT_EQUAL_INT64(25, linker.orders[0].answer_us);
    TEST_ASSERT_EQUAL_HEX8_ARRAY("\xD1\x5C\0\0\0\0\0\x03", linker.orders[0].answer_gateway, 8);
}

/* --- Copies of a frame -------------------------------------------------- */

/* One reception of a frame of DEVICE. The last byte of its MIC is "mic". */
static void receive(int64_t time_us, uint8_t gateway, uint32_t tmst, uint8_t mic)
{
    struct dls_packet packet = make_packet(DLS_LORAWAN_CONF_UP, DEVICE, tmst);
    packet.payload[11] = mic;
    gateway_byte = gateway;
    send_packet(time_us, DLS_PUSH_DATA, 0, &packet);
}

/* The classes of the uplinks: '1' RX1, '2' RX2, 'L' LOST, '-' NO_ORDER, 'c' COPY. */
static void expect_classes(const char *expected)
{
    static const char letters[DLS_CLASS_COUNT] = {
        [DLS_CLASS_RX1] = '1',      [DLS_CLASS_RX2] = '2',  [DLS_CLASS_LOST] = 'L',
        [DLS_CLASS_NO_ORDER] = '-', [DLS_CLASS_COPY] = 'c',
    };
    char found[20] = "";
    TEST_ASSERT_EQUAL_size_t(strlen(expected), linker.n_uplinks);
    for (size_t i = 0; i < linker.n_uplinks; i++) {
        found[i] = letters[linker.uplinks[i].class];
    }
    TEST_ASSERT_EQUAL_STRING(expected, found);
}

static void test_copy_time_limit(void)
{
    receive(0, 1, 100, 0);
    receive(2 * S - 1, 2, 5, 0);
    receive(2 * S, 3, 7, 0);
    finish_at(20 * S);
    expect_classes("-c-");

    restart(5 * S);
    receive(0, 1, 100, 0);
    receive(6 * S - 1, 2, 5, 0);
    receive(6 * S, 3, 7, 0);
    finish_at(20 * S);
    expect_classes("-c-");
}

/* The same address, the same counter and the same MIC are necessary. */
static void test_copy_other_frame(void)
{
    receive(0, 1, 100, 0);
    receive(10, 2, 100, 1);
    struct dls_packet packet = make_packet(DLS_LORAWAN_CONF_UP, DEVICE, 100);
    packet.payload[6]++;
    send_packet(20, DLS_PUSH_DATA, 0, &packet);
    packet = make_packet(DLS_LORAWAN_CONF_UP, OTHER_DEVICE, 100);
    send_packet(30, DLS_PUSH_DATA, 0, &packet);
    receive(40, 3, 100, 0);
    finish_at(20 * S);
    expect_classes("----c");
}

/* The same gateway: less than 100 ms between the two values of its counter. */
static void test_copy_same_gateway(void)
{
    receive(0, 1, 50000, 0);
    receive(10, 1, 50000 + 99999, 0);
    receive(20, 1, 50000U - 99999U, 0); /* across the return to 0 */
    receive(30, 1, 50000 + 100000, 0);
    finish_at(20 * S);
    expect_classes("-cc-");

    restart(S);
    receive(0, 1, 50000, 0);
    receive(10, 1, 50000U - 100000U, 0);
    finish_at(20 * S);
    expect_classes("--");
}

/* The first copy of the same gateway counts, and not the last one or another gateway. */
static void test_copy_first_of_the_gateway(void)
{
    receive(0, 2, 900000, 0);
    receive(10, 1, 100, 0);
    receive(20, 1, 60100, 0);
    receive(30, 1, 120100, 0);
    finish_at(20 * S);
    expect_classes("-cc-");
}

/* Between two copies, their gateway receives another frame: it is not the first copy of this
 * gateway. */
static void test_copy_other_frame_between(void)
{
    receive(0, 1, 100, 0);
    receive(10, 2, 100, 1);
    receive(200000, 3, 7, 0);
    receive(200010, 2, 200100, 0);
    finish_at(20 * S);
    expect_classes("--cc");
}

/* A repetition is a new frame, and a later copy belongs to it. */
static void test_copy_of_repetition(void)
{
    receive(0, 1, 100, 0);
    receive(S, 1, 100 + S, 0);
    receive(S + 50, 2, 7, 0);
    order(S + 100, DEVICE, 100 + 2 * S, 1); /* RX1 of the second uplink */
    answer(S + 110, 1, DLS_TX_ACCEPTED);
    finish_at(20 * S);
    expect_classes("-1c");
    TEST_ASSERT_EQUAL_UINT32(1, linker.uplinks[1].frame);
    TEST_ASSERT_EQUAL_UINT32(1, linker.uplinks[2].frame);
}

/* The time starts at the first copy, and not at the last one. */
static void test_copy_chain(void)
{
    receive(0, 1, 100, 0);
    receive(3 * S / 2, 2, 7, 0);
    receive(5 * S / 2, 3, 9, 0);
    finish_at(20 * S);
    expect_classes("-c-");
}

static void test_copy_clock_goes_back(void)
{
    receive(100 * S, 1, 100, 0);
    receive(10 * S, 2, 7, 0);
    receive(20 * S, 3, 9, 0);
    finish_at(200 * S);
    expect_classes("-cc");
}

/* The copy with the best class keeps it: refused, accepted for RX2, accepted for RX1. */
static void test_copy_best_class(void)
{
    const uint32_t tmst[4] = {100, 5 * S, 9 * S, 13 * S};
    for (uint8_t i = 0; i < 4; i++) {
        receive(INT64_C(10) * i, (uint8_t)(i + 1), tmst[i], 0);
    }
    order(100, DEVICE, tmst[1] + S, 1);
    answer(200, 1, DLS_TX_TOO_LATE);
    finish_at(20 * S);
    expect_classes("cLcc");

    restart(S);
    for (uint8_t i = 0; i < 4; i++) {
        receive(INT64_C(10) * i, (uint8_t)(i + 1), tmst[i], 0);
    }
    order(100, DEVICE, tmst[0] + S, 1);
    answer(200, 1, DLS_TX_TOO_LATE);
    order(300, DEVICE, tmst[2] + 2 * S, 2);
    answer(400, 2, DLS_TX_ACCEPTED);
    finish_at(20 * S);
    expect_classes("cc2c");
    for (size_t i = 0; i < 4; i++) {
        TEST_ASSERT_EQUAL_UINT32(0, linker.uplinks[i].frame);
        TEST_ASSERT_EQUAL_UINT32(2, linker.uplinks[i].keeper);
    }

    restart(S);
    for (uint8_t i = 0; i < 4; i++) {
        receive(INT64_C(10) * i, (uint8_t)(i + 1), tmst[i], 0);
    }
    order(100, DEVICE, tmst[2] + 2 * S, 1);
    answer(200, 1, DLS_TX_ACCEPTED);
    order(300, DEVICE, tmst[3] + S, 2);
    answer(400, 2, DLS_TX_ACCEPTED);
    order(500, DEVICE, tmst[1] + S, 3);
    answer(600, 3, DLS_TX_ACCEPTED);
    finish_at(20 * S);
    expect_classes("c1cc"); /* two times RX1: the first copy */
}

/* The rule changes only the class: "open" and the busy radio stay. */
static void test_copy_other_fields(void)
{
    receive(0, 1, 100, 0);
    receive(30, 2, 5 * S, 0);
    order(100, DEVICE, 100 + S, 1);
    gateway_byte = 1;
    answer(200, 1, DLS_TX_ACCEPTED);
    finish_at(S);
    expect_class(0, DLS_CLASS_RX1, false);
    expect_class(1, DLS_CLASS_COPY, true);
}

/* One reception, from any gateway and any device. */
static void receive_any(uint32_t gateway, uint32_t dev_addr, uint32_t tmst)
{
    static const struct dls_datagram datagram = {.ip_version = 4};
    msg.type = DLS_PUSH_DATA;
    msg.n_packets = 1;
    msg.packets[0] = make_packet(DLS_LORAWAN_CONF_UP, dev_addr, tmst);
    memcpy(msg.eui, &gateway, sizeof gateway);
    if (!dls_linker_message(&linker, 0, &datagram, &msg)) {
        TEST_FAIL_MESSAGE("the linker refuses an uplink");
    }
}

/*
 * 300,000 uplinks at the same time, a burst that a sender can invent: the end takes less than a
 * second. A search in the list for each uplink needs 45,000,000,000 steps, and SIGALRM ends it.
 * First as many frames as possible, each one from two gateways. Then one frame from all the
 * gateways.
 */
static void test_copy_many(void)
{
    enum { HALF = 150000, ALL = 2 * HALF };
    alarm(30);
    for (uint32_t i = 0; i < ALL; i++) {
        receive_any(i / HALF, i % HALF, i);
    }
    finish_at(20 * S);
    for (uint32_t i = 0; i < ALL; i++) {
        if (linker.uplinks[i].frame != i % HALF) {
            TEST_FAIL_MESSAGE("a copy has the wrong frame");
        }
    }

    restart(S);
    for (uint32_t i = 0; i < ALL; i++) {
        receive_any(i % HALF, DEVICE, i < HALF ? 100 : 100 + 50000);
    }
    receive_any(HALF - 1, DEVICE, 100 + 100000); /* the device repeats its frame */
    finish_at(20 * S);
    for (uint32_t i = 0; i < ALL; i++) {
        if (linker.uplinks[i].frame != 0) {
            TEST_FAIL_MESSAGE("a copy has the wrong frame");
        }
    }
    TEST_ASSERT_EQUAL_UINT32(ALL, linker.uplinks[ALL].frame);
    alarm(0);
}

/* A second call of dls_linker_finish() changes nothing. */
static void test_copy_finish_again(void)
{
    receive(0, 1, 100, 0);
    receive(30, 2, 5 * S, 0);
    receive(3 * S, 1, 100 + 3 * S, 1);
    order(3 * S + 10, DEVICE, 100 + 5 * S, 1);
    answer(3 * S + 20, 1, DLS_TX_ACCEPTED);
    finish_at(4 * S);
    expect_classes("-c2");
    TEST_ASSERT_TRUE(dls_linker_finish(&linker));
    expect_classes("-c2");
    expect_class(0, DLS_CLASS_NO_ORDER, false);
    TEST_ASSERT_FALSE(linker.orders[0].radio_busy);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_link_uplink_kinds);
    RUN_TEST(test_link_many_packets);
    RUN_TEST(test_link_bad_crc);
    RUN_TEST(test_link_join_request);
    RUN_TEST(test_link_windows);
    RUN_TEST(test_link_other_address);
    RUN_TEST(test_link_one_us_beside);
    RUN_TEST(test_link_immediate);
    RUN_TEST(test_link_bad_payload);
    RUN_TEST(test_link_order_types);
    RUN_TEST(test_link_order_before_uplink);
    RUN_TEST(test_link_two_uplinks_1s_apart);
    RUN_TEST(test_link_limit_2_31);
    RUN_TEST(test_link_clock_goes_back);
    RUN_TEST(test_link_clock_goes_back_and_returns);
    RUN_TEST(test_link_wrap_order);
    RUN_TEST(test_link_wrap_same_value);
    RUN_TEST(test_link_arrays_grow);
    RUN_TEST(test_link_same_token_rx1_rx2);
    RUN_TEST(test_link_same_token_two_devices);
    RUN_TEST(test_link_same_token_after_a_lost_answer);
    RUN_TEST(test_link_doubled_answer);
    RUN_TEST(test_link_answer_closes_older);
    RUN_TEST(test_link_answer_closes_very_old);
    RUN_TEST(test_link_answer_10s_limit);
    RUN_TEST(test_link_answer_10s_limit_clock_goes_back);
    RUN_TEST(test_link_answer_other_address);
    RUN_TEST(test_link_answer_two_gateway_addresses);
    RUN_TEST(test_link_answer_other_server_port);
    RUN_TEST(test_link_answer_ipv6);
    RUN_TEST(test_link_answer_without_order);
    RUN_TEST(test_link_position_not_time);
    RUN_TEST(test_margin_other_parameters);
    RUN_TEST(test_other_lead);
    RUN_TEST(test_other_lead_one_second);
    RUN_TEST(test_other_lead_nothing);
    RUN_TEST(test_other_lead_last_uplink);
    RUN_TEST(test_other_lead_older_uplink);
    RUN_TEST(test_limit_of_the_lists);
    RUN_TEST(test_class_clock_goes_back);
    RUN_TEST(test_class_later_uplink);
    RUN_TEST(test_class_open_second_rx2);
    RUN_TEST(test_link_first_accepted_counts);
    RUN_TEST(test_link_second_accepted_counts);
    RUN_TEST(test_link_answers_after_two_orders);
    RUN_TEST(test_link_last_refused_counts);
    RUN_TEST(test_margin_values);
    RUN_TEST(test_margin_zero);
    RUN_TEST(test_margin_wrap);
    RUN_TEST(test_class_four);
    RUN_TEST(test_class_two_accepted);
    RUN_TEST(test_class_unconfirmed);
    RUN_TEST(test_class_no_answer);
    RUN_TEST(test_class_warning);
    RUN_TEST(test_class_open_lost);
    RUN_TEST(test_class_open_no_order);
    RUN_TEST(test_class_open_limit);
    RUN_TEST(test_class_final_before_limit);
    RUN_TEST(test_class_rx2_refused_closes);
    RUN_TEST(test_busy_limit_35ms);
    RUN_TEST(test_busy_chain);
    RUN_TEST(test_busy_same_start);
    RUN_TEST(test_busy_sorted_by_start);
    RUN_TEST(test_busy_two_gateways);
    RUN_TEST(test_busy_other_orders);
    RUN_TEST(test_busy_same_uplink);
    RUN_TEST(test_delays_round_trip);
    RUN_TEST(test_delays_same_token);
    RUN_TEST(test_delays_limit_10s);
    RUN_TEST(test_delays_clock_goes_back);
    RUN_TEST(test_delays_limit_10s_clock_goes_back);
    RUN_TEST(test_delays_addresses);
    RUN_TEST(test_delays_datagrams);
    RUN_TEST(test_delays_first_order);
    RUN_TEST(test_stat_reports);
    RUN_TEST(test_stat_answer);
    RUN_TEST(test_copy_time_limit);
    RUN_TEST(test_copy_other_frame);
    RUN_TEST(test_copy_same_gateway);
    RUN_TEST(test_copy_first_of_the_gateway);
    RUN_TEST(test_copy_other_frame_between);
    RUN_TEST(test_copy_of_repetition);
    RUN_TEST(test_copy_chain);
    RUN_TEST(test_copy_clock_goes_back);
    RUN_TEST(test_copy_best_class);
    RUN_TEST(test_copy_other_fields);
    RUN_TEST(test_copy_many);
    RUN_TEST(test_copy_finish_again);
    return UNITY_END();
}
