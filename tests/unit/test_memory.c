/*
 * test_memory.c - the decoder, the linker, the reports and the alarms when there is no memory.
 *
 * reallocarray() of this file takes the place of the one of the C library. It fails one
 * time, at the first call, then at the second one in a new run, and so on. After each
 * failure: the function returns false, a report writes nothing, and dls_linker_free() is
 * enough. "make asan" also finds a block that nobody frees, or that is freed two times.
 */
#include "dls/alarm.h"
#include "dls/delays.h"
#include "dls/lorawan.h"
#include "dls/report.h"
#include "dls/txtime.h"
#include "unity.h"

#include <stdlib.h>
#include <string.h>

#define S INT64_C(1000000) /* one second in microseconds */

static size_t calls;
static size_t failing_call; /* 0: no call fails */

void *reallocarray(void *block, size_t count, size_t size)
{
    calls++;
    /* The program never asks for 0 bytes: such a call would fail here, and the tests with it. */
    if (calls == failing_call || count == 0 || size == 0 || count > SIZE_MAX / size) {
        return NULL;
    }
    return realloc(block, count * size);
}

static struct dls_linker linker;
static struct dls_semtech_msg msg;

void setUp(void)
{
    calls = 0;
    failing_call = 0;
}

void tearDown(void)
{
    dls_linker_free(&linker);
}

/* A message with n_packets frames of one device. The counter of the first one is tmst. */
static bool send_message(int64_t time_us, enum dls_semtech_type type, uint16_t n_packets,
                         uint32_t tmst)
{
    static const struct dls_datagram up = {.ip_version = 4, .src = {1}, .dst = {2}};
    static const struct dls_datagram down = {.ip_version = 4, .src = {2}, .dst = {1}};
    enum dls_lorawan_type frame =
        type == DLS_PULL_RESP ? DLS_LORAWAN_UNCONF_DOWN : DLS_LORAWAN_CONF_UP;
    msg = (struct dls_semtech_msg){.type = type, .tx_result = DLS_TX_ACCEPTED};
    msg.has_stat = msg.has_txnb = type == DLS_PUSH_DATA;
    msg.n_packets = n_packets;
    for (uint16_t i = 0; i < n_packets; i++) {
        msg.packets[i] = (struct dls_packet){.has_tmst = true,
                                             .tmst = tmst + i,
                                             .sf = 7,
                                             .bw_khz = 125,
                                             .size = 12,
                                             .payload_len = 12,
                                             .payload = {(uint8_t)(frame << 5), 0, 0x50, 0xD1}};
    }
    return dls_linker_message(&linker, time_us, type == DLS_PULL_RESP ? &down : &up, &msg);
}

/* Two reports with 510 uplinks, so that one array grows, then an order and its answer. */
static bool read_capture(void)
{
    linker = (struct dls_linker){.lead_time_us = 42500, .rx1_delay_us = S};
    return send_message(0, DLS_PUSH_DATA, 255, 100) && send_message(10, DLS_PUSH_DATA, 255, 5000) &&
           send_message(20, DLS_PULL_RESP, 1, 100 + S) && send_message(30, DLS_TX_ACK, 0, 0) &&
           dls_linker_finish(&linker);
}

static bool write_delays(const struct dls_linker *source, FILE *out)
{
    return dls_report_delays(source, false, out);
}

/* A report writes all its text, or it returns false and writes nothing. */
static bool write_text(bool (*write)(const struct dls_linker *, FILE *))
{
    char *text = NULL;
    size_t size = 0;
    FILE *out = open_memstream(&text, &size);
    TEST_ASSERT_NOT_NULL(out);
    bool success = write(&linker, out);
    int closed = fclose(out);
    TEST_ASSERT_EQUAL_INT(0, closed);
    free(text);
    TEST_ASSERT_EQUAL_INT(success, size > 0);
    return success;
}

static bool complete_run(void)
{
    return read_capture() && write_text(dls_report_summary) && write_text(write_delays);
}

static void test_memory_each_call(void)
{
    TEST_ASSERT_TRUE(complete_run());
    TEST_ASSERT_EQUAL_INT(DLS_CLASS_RX1, linker.uplinks[0].class);
    size_t total = calls;
    /* 4 arrays, one of them grows, 2 for the copies, the busy radio, 3 blocks for -s and 3 for -d.
     */
    TEST_ASSERT_EQUAL_size_t(14, total);
    for (size_t call = 1; call <= total; call++) {
        dls_linker_free(&linker);
        calls = 0;
        failing_call = call;
        TEST_ASSERT_FALSE_MESSAGE(complete_run(), "a run without memory is a success");
    }
}

/* false: there is nothing to free. */
static void test_memory_delays(void)
{
    TEST_ASSERT_TRUE(read_capture());
    for (size_t call = 1; call <= 3; call++) {
        struct dls_delays delays;
        calls = 0;
        failing_call = call;
        TEST_ASSERT_FALSE(dls_delays_calculate(&linker, &delays));
        TEST_ASSERT_NULL(delays.gateways);
        TEST_ASSERT_EQUAL_size_t(0, delays.n_gateways);
    }
}

static void test_memory_alarms(void)
{
    struct dls_alarms alarms;
    failing_call = 1;
    TEST_ASSERT_FALSE(dls_alarms_init(&alarms));
    TEST_ASSERT_NULL(alarms.tables);
}

static void test_memory_txtime(void)
{
    TEST_ASSERT_TRUE(read_capture());
    for (size_t call = 1; call <= 2; call++) {
        struct dls_txtime txtime;
        calls = 0;
        failing_call = call;
        TEST_ASSERT_FALSE(dls_txtime_calculate(&linker, &txtime));
        TEST_ASSERT_NULL(txtime.alarms);
        TEST_ASSERT_EQUAL_size_t(0, txtime.n_alarms);
    }
}

/* No memory is not a bad text: a correct datagram must not count as a malformed one. */
static void test_memory_json(void)
{
    static const char datagram[] = "\x02\xAB\x01\x05\xD1\x5C\0\0\0\0\0\x01"
                                   "{\"txpk_ack\":{\"error\":\"TOO_LATE\"}}";
    static const char wrong[] = "\x02\xAB\x01\x05\xD1\x5C\0\0\0\0\0\x01"
                                "{\"txpk_ack\":{\"error\":TOO_LATE}}";
    const uint8_t *bytes = (const uint8_t *)datagram;
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_OK, dls_semtech_decode(bytes, sizeof datagram - 1, &msg));
    size_t total = calls;
    TEST_ASSERT_GREATER_THAN_size_t(4, total); /* 3 objects, 2 names, 1 text */
    for (size_t call = 1; call <= total; call++) {
        calls = 0;
        failing_call = call;
        TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_NO_MEMORY,
                              dls_semtech_decode(bytes, sizeof datagram - 1, &msg));
    }
    failing_call = 0;
    TEST_ASSERT_EQUAL_INT(DLS_SEMTECH_BAD_JSON,
                          dls_semtech_decode((const uint8_t *)wrong, sizeof wrong - 1, &msg));
    TEST_ASSERT_EQUAL_STRING("NO_MEMORY", dls_semtech_status_name(DLS_SEMTECH_NO_MEMORY));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_memory_json);
    RUN_TEST(test_memory_each_call);
    RUN_TEST(test_memory_delays);
    RUN_TEST(test_memory_alarms);
    RUN_TEST(test_memory_txtime);
    return UNITY_END();
}
