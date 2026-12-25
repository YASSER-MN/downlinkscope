#!/usr/bin/env python3
"""full_rtt.py - a copy of The Things Stack that compares the remaining time with the complete round trip (experiment E19).

The scheduler of the version 3.37.0 has this line at two places (pkg/gatewayserver/scheduling/scheduler.go, lines 323
and 406, functions ScheduleAt and ScheduleAnytime):

    minScheduleTime = np/2 + QueueDelay        np: 90th percentile of the round trips

E19 measures what happens with "np + QueueDelay". A complete build of the server needs some gigabytes, so this program
changes the official program: it takes away the instructions of the division by 2, and nothing else. The change of the
source code that gives the same result is in full-rtt.patch.

Usage: bench/tts/full_rtt.py OFFICIAL NEW      (two paths of the program ttn-lw-stack, linux/amd64)
Exit code: 1 if the instructions are not there exactly one time. Then the version is another one.
"""

import hashlib
import pathlib
import sys

# Of each place: the instructions of the official program, and those of the copy. RDI has the value np, and the add
# that follows adds QueueDelay.
PLACES = (
    # ScheduleAt: mov %rdi,%rcx ; shr $63,%rdi ; add %rdi,%rcx ; sar $1,%rcx ; add QueueDelay,%rcx
    ("4889f9 48c1ef3f 4801f9 48d1f9 48030d", "4889f9 90909090 909090 909090 48030d"),
    # ScheduleAnytime: mov %rdi,%rcx ; shr $63,%rdi ; lea (%rcx,%rdi,1),%rdx ; sar $1,%rdx ; add QueueDelay,%rdx
    ("4889f9 48c1ef3f 488d1439 48d1fa 480315", "4889f9 4889ca90 90909090 909090 480315"),
)


def change(program: bytes) -> bytes:
    for old, new in PLACES:
        before, after = bytes.fromhex(old), bytes.fromhex(new)
        if program.count(before) != 1 or len(before) != len(after):
            raise ValueError(f"the instructions '{old}' are {program.count(before)} times in the program, and not one time")
        program = program.replace(before, after)
    return program


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    official = pathlib.Path(sys.argv[1]).read_bytes()
    try:
        copy = change(official)
    except ValueError as exc:
        print(f"full_rtt.py: error: {exc}", file=sys.stderr)
        return 1
    target = pathlib.Path(sys.argv[2])
    target.write_bytes(copy)
    target.chmod(0o755)
    changed = sum(left != right for left, right in zip(official, copy, strict=True))
    print(f"official program: sha256 {hashlib.sha256(official).hexdigest()}")
    print(f"changed copy:     sha256 {hashlib.sha256(copy).hexdigest()}, {changed} bytes are different")
    return 0


if __name__ == "__main__":
    sys.exit(main())
