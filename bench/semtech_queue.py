"""semtech_queue.py - the queue of the Semtech gateway, for the simulated gateway and for load.py.

The decisions come from the original code of sx1302_hal 2.1.0 (third_party/semtech).
'make bench-lib' compiles it into build/libgateway.so. This module gives it the values
of an order and translates its answers. All the times are the counter of the gateway:
microseconds, modulo 2^32. The original code writes each refusal on the standard output.
"""

import ctypes
import pathlib

LIBRARY = pathlib.Path(__file__).resolve().parents[1] / "build/libgateway.so"
# enum jit_error_e, with the text that send_tx_ack() of lora_pkt_fwd.c puts in the TX_ACK.
# A full queue (3) and a collision (5) have the same text. 0 has no text in the TX_ACK.
ANSWERS = {
    0: "NONE", 1: "TOO_LATE", 2: "TOO_EARLY", 3: "COLLISION_PACKET", 5: "COLLISION_PACKET", 6: "COLLISION_BEACON",
}  # fmt: skip
# thread_jit() looks at the queue each 10 ms.
LOOK_PERIOD_US = 10_000


class SemtechQueue:
    def __init__(self, library: pathlib.Path = LIBRARY) -> None:
        if not library.exists():
            raise FileNotFoundError(f"no {library}: run 'make bench-lib' first")
        self._library = ctypes.CDLL(str(library))
        self._library.dls_queue_size.restype = ctypes.c_size_t
        self._library.dls_queue_take.restype = ctypes.c_bool
        self._memory = ctypes.create_string_buffer(self._library.dls_queue_size())
        self._library.dls_queue_init(self._memory)

    def order(self, now: int, start: int, spreading_factor: int, size: int, crc: bool = True) -> str:
        """An order from the server, with a transmission at the time start. NONE: it is in the queue."""
        code = self._library.dls_queue_order(
            self._memory,
            ctypes.c_uint32(now),
            ctypes.c_uint32(start),
            ctypes.c_uint8(spreading_factor),
            ctypes.c_uint16(size),
            ctypes.c_bool(not crc),
        )
        return ANSWERS[code]

    def take(self, now: int) -> int | None:
        """The start of the order that the gateway gives to its radio at this moment. It leaves the queue."""
        start = ctypes.c_uint32()
        if self._library.dls_queue_take(self._memory, ctypes.c_uint32(now), ctypes.byref(start)):
            return start.value
        return None
