/*
 * test_datagram.c - unit tests for the decoder of the network headers.
 */
#include "dls/datagram.h"
#include "unity.h"

#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#define CONTENT "\x02\xAB\xCD\x04"
#define CONTENT_LEN 4U

void setUp(void) {}
void tearDown(void) {}

static struct dls_datagram got;

/* A frame that a test can damage. ip and udp are the positions of the two headers. */
static struct {
    enum dls_link link;
    uint8_t bytes[256];
    size_t len;
    size_t ip;
    size_t udp;
} frame;

static void put16(size_t at, size_t value)
{
    frame.bytes[at] = (uint8_t)(value >> 8);
    frame.bytes[at + 1] = (uint8_t)value;
}

/* Write the link header, with the protocol at its position. Return its size. */
static size_t build_link(enum dls_link link, unsigned int protocol)
{
    static const struct {
        size_t size;
        size_t protocol_at;
    } links[] = {{14, 12}, {0, 0}, {16, 14}, {20, 0}};
    memset(&frame, 0, sizeof frame);
    frame.link = link;
    if (link != DLS_LINK_RAW) {
        put16(links[link].protocol_at, protocol);
    }
    return links[link].size;
}

/* Ports 40000 and 1700. The checksum is wrong on purpose: nobody checks it. */
static void build_udp(void)
{
    put16(frame.udp, 40000);
    put16(frame.udp + 2, 1700);
    put16(frame.udp + 4, 8 + CONTENT_LEN);
    put16(frame.udp + 6, 0xBAD1);
    memcpy(frame.bytes + frame.udp + 8, CONTENT, CONTENT_LEN);
    frame.len = frame.udp + 8 + CONTENT_LEN;
}

/* 10.1.2.3 to 172.16.5.4, with an IPv4 header of header_size bytes. */
static void build_ipv4(enum dls_link link, size_t header_size)
{
    static const uint8_t addresses[8] = {10, 1, 2, 3, 172, 16, 5, 4};
    frame.ip = build_link(link, 0x0800);
    frame.ip = link == DLS_LINK_RAW ? 0 : frame.ip;
    frame.udp = frame.ip + header_size;
    frame.bytes[frame.ip] = (uint8_t)(0x40 | header_size / 4);
    put16(frame.ip + 2, header_size + 8 + CONTENT_LEN);
    frame.bytes[frame.ip + 9] = 17;
    memcpy(frame.bytes + frame.ip + 12, addresses, sizeof addresses);
    memset(frame.bytes + frame.ip + 20, 0x01, header_size - 20); /* option "no operation" */
    build_udp();
}

/* The bytes of the two addresses are 0x10 to 0x1F, then 0x20 to 0x2F. */
static void build_ipv6(enum dls_link link)
{
    frame.ip = build_link(link, 0x86DD);
    frame.udp = frame.ip + 40;
    frame.bytes[frame.ip] = 0x60;
    put16(frame.ip + 4, 8 + CONTENT_LEN);
    frame.bytes[frame.ip + 6] = 17;
    for (size_t i = 0; i < 32; i++) {
        frame.bytes[frame.ip + 8 + i] = (uint8_t)(0x10 + i);
    }
    build_udp();
}

/*
 * Decode a heap copy of the exact size, so that the sanitizer sees a read
 * outside. The content is checked here, before the copy disappears.
 */
static enum dls_datagram_status decode(size_t captured, size_t wire)
{
    uint8_t *copy = malloc(captured > 0 ? captured : 1);
    TEST_ASSERT_NOT_NULL(copy);
    memcpy(copy, frame.bytes, captured);
    memset(&got, 0xEE, sizeof got);
    enum dls_datagram_status status = dls_datagram_decode(frame.link, copy, captured, wire, &got);
    if (status == DLS_DATAGRAM_OK) {
        TEST_ASSERT_EQUAL_PTR(copy + frame.udp + 8, got.content);
        TEST_ASSERT_TRUE(got.content_len <= captured - frame.udp - 8);
        TEST_ASSERT_EQUAL_INT(
            0, memcmp(frame.bytes + frame.udp + 8, got.content, got.content_len)); /* 0 bytes: OK */
    }
    got.content = NULL;
    free(copy);
    return status;
}

static enum dls_datagram_status decode_all(void)
{
    return decode(frame.len, frame.len);
}

static void check_ports_and_length(void)
{
    TEST_ASSERT_EQUAL_UINT16(40000, got.src_port);
    TEST_ASSERT_EQUAL_UINT16(1700, got.dst_port);
    TEST_ASSERT_EQUAL_size_t(CONTENT_LEN, got.content_len);
}

static void test_datagram_ipv4_link_types(void)
{
    static const uint8_t src[4] = {10, 1, 2, 3};
    static const uint8_t dst[4] = {172, 16, 5, 4};
    for (int link = 0; link < DLS_LINK_COUNT; link++) {
        build_ipv4((enum dls_link)link, 20);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DLS_DATAGRAM_OK, decode_all(), "link type");
        TEST_ASSERT_EQUAL_UINT8(4, got.ip_version);
        TEST_ASSERT_EQUAL_MEMORY(src, got.src, sizeof src);
        TEST_ASSERT_EQUAL_MEMORY(dst, got.dst, sizeof dst);
        check_ports_and_length();
    }
}

static void test_datagram_ipv6_link_types(void)
{
    for (int link = 0; link < DLS_LINK_COUNT; link++) {
        build_ipv6((enum dls_link)link);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DLS_DATAGRAM_OK, decode_all(), "link type");
        TEST_ASSERT_EQUAL_UINT8(6, got.ip_version);
        for (size_t i = 0; i < 16; i++) {
            TEST_ASSERT_EQUAL_HEX8(0x10 + i, got.src[i]);
            TEST_ASSERT_EQUAL_HEX8(0x20 + i, got.dst[i]);
        }
        check_ports_and_length();
    }
}

static void test_datagram_unknown_link(void)
{
    build_ipv4(DLS_LINK_ETHERNET, 20);
    frame.link = DLS_LINK_COUNT;
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_NOT_UDP, decode_all());
}

static void test_datagram_ipv4_options(void)
{
    for (size_t header_size = 20; header_size <= 60; header_size += 4) {
        build_ipv4(DLS_LINK_ETHERNET, header_size);
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_OK, decode_all());
        check_ports_and_length();
    }
}

/* Ethernet fills a short frame to 60 bytes. The padding is not content. */
static void test_datagram_padding(void)
{
    build_ipv4(DLS_LINK_ETHERNET, 20);
    TEST_ASSERT_EQUAL_size_t(46, frame.len);
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_OK, decode(60, 60));
    check_ports_and_length();
    /* The capture cut only the padding: the datagram is complete. */
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_OK, decode(46, 60));
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_OK, decode(50, 60));
    build_ipv6(DLS_LINK_ETHERNET);
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_OK, decode(frame.len + 5, frame.len + 5));
    check_ports_and_length();
}

static void check_each_cut(void)
{
    for (size_t cut = 0; cut < frame.len; cut++) {
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_TRUNCATED, decode(cut, frame.len));
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode(cut, cut));
        /* A damaged file can say that the capture is longer than the frame. */
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode(cut, 0));
    }
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_OK, decode(frame.len, 0));
}

static void test_datagram_cut(void)
{
    for (int link = 0; link < DLS_LINK_COUNT; link++) {
        build_ipv4((enum dls_link)link, 24);
        check_each_cut();
        build_ipv6((enum dls_link)link);
        check_each_cut();
    }
}

static void check_udp_length(size_t length, enum dls_datagram_status expected)
{
    put16(frame.udp + 4, length);
    TEST_ASSERT_EQUAL_INT(expected, decode_all());
    if (expected == DLS_DATAGRAM_OK) {
        TEST_ASSERT_EQUAL_size_t(length - 8, got.content_len);
    }
}

static void test_datagram_udp_length(void)
{
    for (int version = 4; version <= 6; version += 2) {
        if (version == 4) {
            build_ipv4(DLS_LINK_ETHERNET, 20);
        } else {
            build_ipv6(DLS_LINK_ETHERNET);
        }
        check_udp_length(0, DLS_DATAGRAM_BAD_HEADER);
        check_udp_length(7, DLS_DATAGRAM_BAD_HEADER);
        check_udp_length(8, DLS_DATAGRAM_OK);
        check_udp_length(8 + CONTENT_LEN - 1, DLS_DATAGRAM_OK);
        check_udp_length(8 + CONTENT_LEN, DLS_DATAGRAM_OK);
        check_udp_length(8 + CONTENT_LEN + 1, DLS_DATAGRAM_BAD_HEADER);
        check_udp_length(65535, DLS_DATAGRAM_BAD_HEADER);
    }
}

/* The bytes after the IP length are padding, also if the UDP length includes them. */
static void test_datagram_ipv4_length(void)
{
    build_ipv4(DLS_LINK_ETHERNET, 24);
    const size_t complete = 24 + 8 + CONTENT_LEN;
    for (size_t length = 0; length < complete; length++) {
        put16(frame.ip + 2, length);
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode_all());
    }
    put16(frame.ip + 2, complete + 1);
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode_all());
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_TRUNCATED, decode(frame.len, frame.len + 1));
}

static void test_datagram_ipv6_length(void)
{
    build_ipv6(DLS_LINK_ETHERNET);
    for (size_t length = 0; length < 8 + CONTENT_LEN; length++) {
        put16(frame.ip + 4, length);
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode_all());
    }
    put16(frame.ip + 4, 8 + CONTENT_LEN + 1);
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode_all());
}

static void test_datagram_ipv4_header_length(void)
{
    build_ipv4(DLS_LINK_ETHERNET, 20);
    for (unsigned int words = 0; words < 5; words++) {
        frame.bytes[frame.ip] = (uint8_t)(0x40 | words);
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode_all());
    }
    frame.bytes[frame.ip] = 0x4F; /* 60 bytes: more than the IP length */
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_BAD_HEADER, decode_all());
}

static void test_datagram_ip_version(void)
{
    for (int link = 0; link < DLS_LINK_COUNT; link++) {
        for (unsigned int version = 0; version < 16; version++) {
            build_ipv4((enum dls_link)link, 20);
            frame.bytes[frame.ip] = (uint8_t)(version << 4 | 5);
            if (version != 4 && version != 6) {
                TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_NOT_UDP, decode_all());
            }
        }
    }
    /* The link header says IPv4, the IP header says IPv6. */
    build_ipv6(DLS_LINK_ETHERNET);
    put16(12, 0x0800);
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_NOT_UDP, decode_all());
}

static void test_datagram_not_udp(void)
{
    static const unsigned int protocols[] = {0x0806, 0x8100, 0x0008, 0x0000}; /* ARP, VLAN */
    for (size_t i = 0; i < sizeof protocols / sizeof protocols[0]; i++) {
        build_ipv4(DLS_LINK_ETHERNET, 20);
        put16(12, protocols[i]);
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_NOT_UDP, decode_all());
    }
    build_ipv4(DLS_LINK_ETHERNET, 20);
    frame.bytes[frame.ip + 9] = 6; /* TCP */
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_NOT_UDP, decode_all());
    static const uint8_t next_headers[] = {0, 6, 43, 44, 60}; /* extension headers and TCP */
    for (size_t i = 0; i < sizeof next_headers; i++) {
        build_ipv6(DLS_LINK_ETHERNET);
        frame.bytes[frame.ip + 6] = next_headers[i];
        TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_NOT_UDP, decode_all());
    }
}

/* MF: more fragments. DF: do not fragment, which is not a fragment. */
static void test_datagram_fragments(void)
{
    static const struct {
        unsigned int flags;
        enum dls_datagram_status expected;
    } cases[] = {{0x0000, DLS_DATAGRAM_OK},       {0x4000, DLS_DATAGRAM_OK},
                 {0x8000, DLS_DATAGRAM_OK},       {0x2000, DLS_DATAGRAM_FRAGMENT},
                 {0x0001, DLS_DATAGRAM_FRAGMENT}, {0x1000, DLS_DATAGRAM_FRAGMENT},
                 {0x0100, DLS_DATAGRAM_FRAGMENT}, {0x3FFF, DLS_DATAGRAM_FRAGMENT}};
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        build_ipv4(DLS_LINK_ETHERNET, 20);
        put16(frame.ip + 6, cases[i].flags);
        TEST_ASSERT_EQUAL_INT(cases[i].expected, decode_all());
    }
    /* The UDP length of a first fragment is the length of the complete datagram. */
    build_ipv4(DLS_LINK_ETHERNET, 20);
    put16(frame.ip + 6, 0x2000);
    put16(frame.udp + 4, 5000);
    TEST_ASSERT_EQUAL_INT(DLS_DATAGRAM_FRAGMENT, decode_all());
}

static void test_datagram_status_names(void)
{
    TEST_ASSERT_EQUAL_STRING("OK", dls_datagram_status_name(DLS_DATAGRAM_OK));
    TEST_ASSERT_EQUAL_STRING("TRUNCATED", dls_datagram_status_name(DLS_DATAGRAM_TRUNCATED));
    TEST_ASSERT_EQUAL_STRING("NOT_UDP", dls_datagram_status_name(DLS_DATAGRAM_NOT_UDP));
    TEST_ASSERT_EQUAL_STRING("FRAGMENT", dls_datagram_status_name(DLS_DATAGRAM_FRAGMENT));
    TEST_ASSERT_EQUAL_STRING("BAD_HEADER", dls_datagram_status_name(DLS_DATAGRAM_BAD_HEADER));
    TEST_ASSERT_EQUAL_STRING("?", dls_datagram_status_name(DLS_DATAGRAM_STATUS_COUNT));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_datagram_ipv4_link_types);
    RUN_TEST(test_datagram_ipv6_link_types);
    RUN_TEST(test_datagram_unknown_link);
    RUN_TEST(test_datagram_ipv4_options);
    RUN_TEST(test_datagram_padding);
    RUN_TEST(test_datagram_cut);
    RUN_TEST(test_datagram_udp_length);
    RUN_TEST(test_datagram_ipv4_length);
    RUN_TEST(test_datagram_ipv6_length);
    RUN_TEST(test_datagram_ipv4_header_length);
    RUN_TEST(test_datagram_ip_version);
    RUN_TEST(test_datagram_not_udp);
    RUN_TEST(test_datagram_fragments);
    RUN_TEST(test_datagram_status_names);
    return UNITY_END();
}
