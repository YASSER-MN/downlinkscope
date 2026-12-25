"""event_bytes.py - lines of the file of 'bench.sh events', for the tests: protobuf messages of ChirpStack."""

EUI = "d15c000000000001"


def field(number, content):
    """A protobuf field: a whole number below 2^28 or 2^32, or bytes."""

    def varint(value):
        groups = [value >> shift & 0x7F for shift in range(0, max(value.bit_length(), 1), 7)]
        return bytes([group | 0x80 for group in groups[:-1]] + groups[-1:])

    if isinstance(content, int):
        return varint(number << 3) + varint(content)
    return varint(number << 3 | 2) + varint(len(content)) + content


def down(downlink_id, tmst, seconds=(1, 2), gateway=EUI):
    """An order that ChirpStack gives to the bridge, one item for each window."""
    items = b""
    for delay in seconds:
        timing = field(2, field(1, field(1, delay)))
        items += field(5, field(1, b"\x60payload") + field(3, field(6, timing) + field(7, tmst.to_bytes(4, "big"))))
    content = field(3, downlink_id) + items + field(7, gateway.encode())
    return f"1766600000.000000000 eu868/gateway/{gateway}/command/down {content.hex()}\n"


def ack(downlink_id, *statuses, gateway=EUI):
    """The answer that ChirpStack gets from the bridge, one status for each window."""
    # The value 0 (IGNORED) is not in the bytes.
    items = b"".join(field(5, field(1, status) if status else b"") for status in statuses)
    content = field(2, downlink_id) + items + field(6, gateway.encode())
    return f"1766600000.100000000 eu868/gateway/{gateway}/event/ack {content.hex()}\n"
