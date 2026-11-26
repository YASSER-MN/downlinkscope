# Lab notebook

One entry for each work day. Each entry gives what was done, the result
with its numbers, and the defects found with their cause.

## 2026-11-26: project skeleton and test bench

### Environment

| Item | Value |
|---|---|
| Bench host | Debian 13.8 in an LXC system container on Proxmox VE, kernel 7.0.2-2-pve, 4 CPUs, 12 GB |
| Docker Engine, Compose | 29.9.2, v5.6.1 |
| Python | 3.13 |
| User account | directory account (large user and group numbers) |

Container images in use (`bench/bench.sh versions`):

| Image | Digest |
|---|---|
| `chirpstack/chirpstack:4.20.1` | `sha256:4ab3485f13f8413159458d9e29286dea35ca0d3ca13168d4660963c8208d3601` |
| `chirpstack/chirpstack-gateway-bridge:4.1.2` | `sha256:cc820a195e739fa653c6d7fd403abe73b9b0c79b5dd4ab0f4bf9c6443470121b` |
| `eclipse-mosquitto:2` | `sha256:fa12172a051310efe5bcb7a6a11b77bd5faacb82cbacd7742aa758bf024fd8e4` |
| `postgres:14-alpine` | `sha256:e7d9e6aac7fe3232f7661da103aebc0ce38b04105b46af5e9edd5ef6bc343f20` |
| `redis:7-alpine` | `sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe` |

### Results

| Test | Setting | Result |
|---|---|---|
| Delay of the bench network (`netns.sh verify`, 20 pings) | 100 ms in each direction | round trip min 200.072, avg 200.102, max 200.308 ms, mdev 0.064 ms, 0 packets dropped |
| ChirpStack cold start after `bench.sh reset` | health checks on PostgreSQL and Redis | the two services are healthy in 2.6 s, web interface ready 2 s later |
| Semtech UDP probe from the gateway namespace | delay 0 ms | `PULL_ACK` in 0.3 ms, `PUSH_ACK` in 0.2 to 1.1 ms |
| Provisioning, first run | 1 device | application, device profile, gateway and device created |
| Provisioning, second run | 1 device | all objects exist, 0 created |

### Defects found on the bench host

Each of these defects was invisible in the unit tests and in the lint. A
run on the bench host found each of them.

**1. The first packet had twice the delay.** `netns.sh verify` failed:
average 210.105 ms, maximum 400.209 ms, for a setting of 100 ms. Cause:
the first packet started an ARP exchange, and the ARP messages crossed the
delayed link. Fix: permanent neighbour entries on the four interfaces, and
one unmeasured ping before the measurement (commit `b507c99`). Control
test: 0 ARP frames with the fix, 1 for each link without it.

**2. ChirpStack stopped at the first start.** Log: `Applying schema
migrations`, then `error connecting to server`. Cause: at the first start
PostgreSQL creates its data directory, and ChirpStack started before the
database was ready. The upstream Compose file hides this with an automatic
restart, which the bench does not use. Fix: health checks on PostgreSQL
and Redis, and ChirpStack waits for them (commit `13ea985`). The `up`
command now reports a stopped container immediately (commit `0e9b581`).

**3. `netns.sh exec` could not change to the calling user.** Error:
`sudo: unable to set runas group vector: Invalid argument`. The same error
occurs without a network namespace, so the namespace is not the cause.
`setpriv --init-groups` sets the same user and the same groups without
error. The container maps only two ranges of group numbers (0 to 65535 and
800000000 to 899999999). The exact group number that `sudo` asks for is
not identified. Fix: `setpriv` and not a second `sudo` (commit `2dc5b55`).

### Other notes

- The load average of the bench host includes the load of the Proxmox
  host. It is not a measure of the load of the container.
- The `netem` counters show a small number of extra packets. They are
  IPv6 automatic messages. The capture filter `udp port 1700` removes them.
- The Python libraries are fixed in `bench/requirements.lock` (commit
  `f531885`).
