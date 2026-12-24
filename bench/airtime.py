"""airtime.py - time on air of an order, as the original gateway calculates it.

The rule is in docs/spec/SPEC.md, section 9 (loragw_aux.c of sx1302_hal). Only
whole numbers: the divisions of the original are integer divisions.
"""


def lora_airtime_us(sf: int, bw_khz: int, size: int, crc: bool, cr: int) -> int:
    """cr: 1 for 4/5 to 4 for 4/8."""
    symbol_us = 1000 * 2**sf // bw_khz
    low = 1 if sf in (11, 12) else 0
    bits = max(0, 8 * size - 4 * sf + 16 * crc + (8 if sf >= 7 else 0) + 20)
    bits_of_block = 4 * (sf - 2 * low)
    payload = (bits + bits_of_block - 1) // bits_of_block * (cr + 4)
    # In quarters of a symbol: preamble of 8, synchronisation of 4.25 or 6.25, header of 8.
    quarters = 4 * 8 + (17 if sf >= 7 else 25) + 4 * 8 + 4 * payload
    return quarters * symbol_us // 4


def airtime_us(txpk: dict) -> int:
    """txpk: the JSON object of a PULL_RESP."""
    crc = txpk.get("ncrc") is not True
    if txpk.get("modu") == "FSK":
        return (9 + txpk["size"] + 2 * crc) * 8 * 10**6 // txpk["datr"]
    sf, bw_khz = (int(part) for part in txpk["datr"][2:].split("BW"))
    cr = {"4/5": 1, "4/6": 2, "4/7": 3, "4/8": 4}.get(txpk.get("codr"), 1)
    return lora_airtime_us(sf, bw_khz, txpk["size"], crc, cr)
