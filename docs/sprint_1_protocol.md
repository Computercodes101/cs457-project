# Battleship wire protocol

The implementation in [protocol.py](../src/protocol.py) uses IPv4 TCP
(`AF_INET`, `SOCK_STREAM`). Messages have a fixed binary header and delimited
fields. STATE_RESUME carries JSON inside one field; ordinary gameplay messages
use binary payloads.

## Framing and byte escaping

A message is an escaped header followed by zero or more escaped payload fields.
Unescaped `0x1E` separates fields; unescaped `0x1F` ends the message. Escape
**every field, including the header**, before adding separators:

| Original byte | Wire bytes |
| --- | --- |
| `0x1B` | `0x1B 0x3B` |
| `0x1E` | `0x1B 0x3E` |
| `0x1F` | `0x1B 0x3F` |

The second escape byte is the original XOR `0x20`. Other bytes pass through
unchanged. An empty payload field still has a separating `0x1E`; a message
with no payload has no field separator. Receivers retain partial messages and
escape state across recv calls and decode multiple messages from one read.
The 4096-byte limit includes escaped bytes, separators, and the terminator.
An oversized frame, unknown action, invalid escape, or non-six-byte header
causes ERROR code 3 and connection closure when the error can be reported.

## Header

The unescaped header is six bytes, packed as network-byte-order `!BBI`:

| Field | Size | Meaning |
| --- | --- | --- |
| Action | 1 byte | Action code below |
| Combined identity | 1 byte | `(game_id << 2) OR player_id` |
| Timestamp | 4 bytes | Unsigned Unix epoch seconds, big endian |

Player IDs are 1 and 2; server headers use player 0. Player 3 is reserved;
spectators are not implemented. Game IDs cycle from 1 to 63 after cleanup.
CONNECT always uses game/player IDs 0, including reconnection. SESSION supplies
the assigned IDs; subsequent client requests must match that connection.
Timestamps are metadata, not reconnection credentials or grace-period clocks.

## Actions and payloads

| Action | Code | Direction | Payload fields, in order |
| --- | --- | --- | --- |
| CONNECT | `0x01` | Client to server | One ASCII alias; zero fields accepted for a generated alias |
| DISCONNECT | `0x02` | Client to server | None; intentional leave aborts the game |
| START | `0x03` | Server to each client | Assigned player ID, one byte |
| SETUP | `0x04` | Client to server | Five fields, each a three-byte ship definition |
| TURN_END | `0x05` | Server to both | Result `[hit_flag, coordinate]`; next-player ID, one byte |
| GUESS | `0x07` | Client to server | Coordinate, one byte |
| END | `0x08` | Server to both | Winner ID; five winning ships; loser ID; five losing ships |
| ERROR | `0x09` | Server to client | Error code, one byte; ASCII description |
| SESSION | `0x0A` | Server to connecting client | Assigned player ID, one byte; ASCII alias |
| STATE_RESUME | `0x0B` | Server to each connected client | One ASCII JSON snapshot field |

Hit flag 0 means MISS; 1 means HIT. The first TURN_END has an **empty result
field** and announces the first-ready player. Later TURN_ENDs describe the
other player relative to the next-player ID. The final shot sends TURN_END
and then END. END has twelve payload fields and reveals both fleets.

## Coordinates and ships

Coordinates are zero-based: X is the low nibble and Y the high nibble.
`coordinate = (y << 4) OR x`. A1 is `0x00`, J10 is `0x99`; only the 10-by-10
board is accepted even though the format can encode larger coordinates.

A ship definition is `[ship_id, start_coordinate, end_coordinate]`.
`ship_id = (ship_type << 2) OR player_id`. Types 1 through 5 have lengths
5, 4, 3, 3, and 2. Ships must be straight, in bounds, non-overlapping, and
include each type exactly once. Either endpoint order is accepted.

## Connection and reconnection handshake

1. CONNECT supplies an alias matching `[A-Za-z0-9_-]{1,64}`. The CLI accepts
   `-a`/`--alias`; when omitted it generates and prints a random alias.
2. A new alias takes a free seat and receives SESSION immediately. When both
   seats are registered, START requests fleet setup from both players.
3. If an alias owns a temporarily disconnected seat and its grace period has
   not expired, the server reattaches the new socket, cancels the timer, and
   sends SESSION followed by STATE_RESUME to every connected client.
4. An already-connected alias is rejected. A different alias cannot take a
   reserved seat. An alias is a session identifier, not an authenticated account.

Unexpected EOF, ConnectionResetError, BrokenPipeError, or another socket failure
starts a 60-second grace period when detected by the server. The game is paused
without altering its phase or turn. A peer receives a paused STATE_RESUME;
the dropped connection cannot receive notifications until it reconnects. Both
players must be connected before SETUP or GUESS is accepted. Expiry of either
player's deadline aborts the room. Expired sessions cannot resume; subsequent
connections can join a new game. Explicit DISCONNECT aborts immediately.

## STATE_RESUME schema

Each recipient receives their own snapshot. Enemy fleet coordinates are absent.

| JSON key | Value |
| --- | --- |
| `player` | Recipient's player ID, 1 or 2 |
| `state` | Preserved FSM phase: WAITING_FOR_PLAYERS, WAITING_FOR_SETUP, or PLAYER_TURN |
| `turn` | Active player ID, or null before both fleets are ready |
| `paused` | True while any registered player is temporarily disconnected |
| `players` | Player ID strings mapped to CONNECTED or TEMPORARILY_DISCONNECTED |
| `grace_remaining` | Disconnected player ID strings mapped to remaining seconds |
| `ships` | Recipient's five `[ship_id, start, end]` integer lists; empty before accepted setup |
| `incoming` | Opponent's shots at the recipient as `[coordinate, hit_boolean]` pairs |
| `outgoing` | Recipient's shots as `[coordinate, hit_boolean]` pairs |
| `scores` | Player ID strings mapped to `hits` and `remaining` ship cells; remaining is null before setup |

Snapshots use the same framing and escaping as other messages. The client
replaces committed local state, renders both boards and scores, and selects
the correct setup, paused, waiting, or active-turn prompt. Submitted fleets
are restored without another SETUP. Unsubmitted partial placements remain
only in a running client; a restarted client must enter them again. A full
local fleet whose SETUP was rejected during a pause is resubmitted after
reconnection when the server still needs it. No history of accepted moves
must be replayed by the client.

## Errors

| Code | Meaning | Client behavior |
| --- | --- | --- |
| 1 | Room full, reserved seats, or alias already connected | Exit; retry later with the correct alias |
| 2 | Invalid setup, action, identity, turn, coordinate, repeat shot, or paused game | Keep connection; correct the request or wait |
| 3 | Malformed protocol | Exit; server closes this socket |
| 4 | Intentional leave or grace-period expiry | Exit; room is aborted and cleared |

Closing an established socket after a protocol error also invokes temporary
disconnect handling; it does not allow a malformed client to delete a match.
Transport failures may prevent delivery of ERROR itself.

See the [FSM](sprint_1_fsm.md) and [sequences](sequence_diagram.md).
