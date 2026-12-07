# Server concurrency and shared state

## Threads and synchronization

The [server](../src/server.py) hosts one two-player game at a time. The main
thread accepts IPv4 TCP connections on `0.0.0.0`. Each accepted connection has
its own daemon reader thread and incremental message decoder. A returning
player gets a new thread and socket while retaining the existing game seat.

A shared `threading.RLock` protects registration, game transitions, fleets,
turn validation, response ordering, connection status, aliases, timers, and
cleanup. Timer callbacks acquire the same lock. The lock is reentrant because
handling a failed send can detach a socket and broadcast a paused snapshot
within an existing dispatch operation. Reads occur outside the lock. Sends
occur inside it with a one-second socket timeout, bounding each blocked send.
An idle recv timeout does not mark a player disconnected.

## Authoritative game state

[Game](../src/game.py) holds the phase, registered players, validated fleet
placements, first-ready player, active turn, and each player's guesses.
Ships are represented as `ships[player_id][ship_type][coordinate] = hit`.
Coordinates are packed integer bytes, not tuple keys. For example:

```python
# Player 1's length-two ship occupies A5 and B5; A5 has been hit.
ships = {1: {5: {0x40: True, 0x41: False}}}
```

The server validates and commits a full fleet atomically. The first accepted
fleet determines the first turn. An accepted guess marks a cell, records the
guess, changes the turn, checks victory, and creates ordered replies while
holding the lock. Invalid actions leave the board and active turn unchanged.
All 17 enemy ship cells must be hit to win. Hit totals and remaining ship
cells are derived from this state rather than maintained in a separate ledger.

## Session state and grace periods

The server maintains these mappings separately from the game phase:

| Mapping | Purpose |
| --- | --- |
| `clients` | Player ID to currently attached socket |
| `aliases` | Alias to reserved player ID, including disconnected players |
| `statuses` | Player ID to CONNECTED or TEMPORARILY_DISCONNECTED |
| `deadlines` | Disconnected player ID to monotonic grace deadline |
| `timers` | Disconnected player ID to daemon expiry timer |

On EOF or a socket error, the server removes and closes only that socket,
marks the player temporarily disconnected, sets a 60-second deadline using
`time.monotonic()`, and starts a `threading.Timer`. The game object, fleet hit
flags, guesses, readiness, first-ready player, and turn are retained. While
any deadline exists, SETUP and GUESS are rejected and gameplay is paused.

On reconnection, the server finds the reserved alias, rejects duplicate active
connections, attaches the new socket, cancels that player's timer, clears the
deadline, and broadcasts private STATE_RESUME snapshots. If another player
remains absent, the snapshots remain paused. Each returning player must beat
their own deadline. Registration also checks expired deadlines under the lock
in case a timer callback has been delayed.

Old reader threads may finish after a player has already reconnected. Socket
identity checks prevent those threads from detaching the replacement socket.
Expiry callbacks check both the game object and the captured player deadline,
so canceled or stale callbacks cannot abort a resumed or subsequent game.

## Ordered notifications and cleanup

Ordinary accepted shots send TURN_END to both clients. When a send fails,
the server completes the current reply batch before broadcasting a paused
STATE_RESUME. Snapshots include the recipient's fleet, incoming/outgoing shot
results, both scores, turn, phase, player statuses, and remaining grace times.
Enemy ship coordinates remain hidden until END.

The winning shot sends TURN_END followed by END, then cleans up. Intentional
DISCONNECT or grace expiry sends terminal ERROR code 4, then cleans up. Failed
terminal sends do not start another grace period. Cleanup cancels timers,
closes attached sockets, clears session mappings, and creates the next game
with an incremented ID (wrapping from 63 to 1). Server shutdown also cleans up.
Sessions are held in memory; server restart recovery is outside the scope.

The client uses separate daemon threads for socket reception and console input,
with a queue delivering both to its main event loop. A waiting input prompt
does not block disconnect or STATE_RESUME handling. Submitted fleets and shot
history are restored from the server; unsubmitted drafts exist only locally.

See the [sequence diagrams](sequence_diagram.md),
[FSM](sprint_1_fsm.md), and [protocol](sprint_1_protocol.md).
