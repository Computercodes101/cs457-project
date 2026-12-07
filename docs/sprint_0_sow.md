# CS 457 Battleship Statement of Work

**Student Name:** Ryan Kispert

**Original Date:** 2026-09-20

**Course:** CS 457 - Computer Networks

**Target Server Domain:** `server.kispert.edu`

## 1. Game selection and scope (Sprint 0)

The application is a self-contained Python 3 console game using only the
standard library. Source code is in `src/`. This document summarizes the
implemented game and reconnection behavior; detailed specifications are linked
below. Section 5 retains the original network deployment plan; Sprint 4
artifacts record the later lab configuration.

- **Game:** Battleship, with two players on separate CML client nodes.
- **Rules:** Players secretly place five straight, non-overlapping ships of
  lengths 5, 4, 3, 3, and 2 on a 10-by-10 board. The first player whose valid
  fleet is committed goes first. Players alternate shots, including after hits.
- **Victory:** Hit all 17 enemy ship cells. There is no draw condition.
- **Disconnects:** Unexpected socket loss reserves the seat and pauses the
  match for 60 seconds. The same `--alias` restores the accepted fleet,
  shot history, scores, and turn. If either disconnected player's deadline
  expires, the game is aborted. Intentional `quit`/`exit` or input EOF aborts
  immediately. In-memory sessions do not survive a server restart.

## 2. Protocol and FSM (Sprint 1)

### Transport and message format

IPv4 TCP carries a six-byte binary header followed by action-specific fields.
Unescaped `0x1E` separates fields; `0x1F` terminates messages. Within every field,
escape `0x1B`, `0x1E`, and `0x1F` as `0x1B` followed by the original byte XOR
`0x20`. STATE_RESUME contains one ASCII JSON field inside this framing.

Implemented actions are CONNECT, DISCONNECT, SESSION, START, SETUP, TURN_END,
GUESS, END, ERROR, and STATE_RESUME. CONNECT supplies the alias; SESSION confirms
the player and game assignment. START requests setup, TURN_END synchronizes
shot results and next turn, and END reveals both fleets. STATE_RESUME restores
private fleet and shot state, both scores, phase, turn, and connection/grace
information without exposing the enemy fleet.

See the [protocol specification](sprint_1_protocol.md) for exact action codes,
payloads, byte ordering, escaping, and handshake rules.

### State machines

The game phase follows INIT, WAITING_FOR_PLAYERS, GAME_START,
WAITING_FOR_SETUP, PLAYER_TURN, EVALUATE_GUESS, GAME_OVER, and CLEANUP.
Per-player CONNECTED/TEMPORARILY_DISCONNECTED status pauses play without
overwriting the game phase. See the [FSM diagrams](sprint_1_fsm.md).

## 3. Concurrency and synchronization (Sprint 2)

The main server thread accepts connections; each socket has a daemon reader
thread. Daemon timers enforce reconnection deadlines. A shared `threading.RLock`
protects registration, game changes, ordered notifications, socket replacement,
deadlines, and cleanup. Old socket threads and timer callbacks check the
current socket, game object, and captured deadline before changing a session.

The server validates game/player identity, active turn, board bounds, and
duplicate guesses. While any player is temporarily disconnected, SETUP and
GUESS are rejected. TURN_END communicates hit/miss and next turn; private
STATE_RESUME snapshots synchronize clients after a drop or return. Hit totals
and surviving ship cells are derived from authoritative state.

See the [concurrency design](sprint_2_concurrency.md) and
[message sequence diagrams](sequence_diagram.md).

## 4. Implementation and verification (Sprint 3)

The Python 3 client and server provide CLI parsing, explicit DNS error handling,
framed TCP messages, console boards, authoritative game rules, and alias-based
reconnection. AI-assisted changes are constrained by the protocol, FSM, and
concurrency specifications and verified against those documents.

Standard-library tests cover framing, game rules, DNS errors, TCP disconnect
and reset recovery, setup and turn restoration, grace expiry, stale callbacks,
and victory after reconnection. The process-based demo kills a client,
reconnects it with the same alias, and continues gameplay. See the
[README](../README.md) for run, test, and demo commands. The earlier
[Sprint 3 gameplay log](sprint3_gameplay.log) records the original gameplay demo.

## 5. CML network deployment plan (Sprints 4 and 5)

The following is the original deployment plan. See
[the Sprint 4 topology](sprint_4_topology.yaml),
[network report](sprint_4_network_report.pdf), and
[DNS capture](sprint_4_dns_lookup.pcap) for lab artifacts.

### 5.1 Subnets and routers

- **Subnet A (Client 1):** `192.168.10.0/24`, interface `Gi0/1` on R1.
- **Subnet B (Client 2):** `192.168.11.0/24`, interface `Gi0/2` on R1.
- **Subnet C (server):** `192.168.20.0/24`, interface `Gi0/1` on R2.
- **Router backbone:** `10.0.0.0/30`, interface `Gi0/0` on both R1 and R2.

### 5.2 DHCP and DNS

- R1 `CLIENT1_POOL`: leases `192.168.10.10` through `192.168.10.50`, gateway
  `192.168.10.1`, DNS `10.0.0.2`.
- R1 `CLIENT2_POOL`: leases `192.168.11.10` through `192.168.11.50`, gateway
  `192.168.11.1`, DNS `10.0.0.2`.
- R2 authoritative DNS: `ip dns server` and a static
  `server.kispert.edu` mapping to `192.168.20.100`.

### 5.3 Deployment and capture

Deploy the server to Subnet C at `192.168.20.100`, and clients to Subnets A and
B. Configure R1 DHCP pools and R2 `ip host server.kispert.edu 192.168.20.100`.
Capture DHCP DORA and DNS query/response traffic during lab verification.
