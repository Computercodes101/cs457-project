# Game and connection state machines

These diagrams describe [game.py](../src/game.py) and
[server.py](../src/server.py). Game phase and player connection status are
separate: a temporary disconnect preserves the current game phase, board,
shot history, setup readiness, first-ready player, and active turn.

## Game phase

```mermaid
stateDiagram-v2
    direction TB
    [*] --> INIT
    INIT --> WAITING_FOR_PLAYERS: Initialize game
    WAITING_FOR_PLAYERS --> WAITING_FOR_PLAYERS: CONNECT and SESSION for first seat
    WAITING_FOR_PLAYERS --> GAME_START: Both seats registered
    GAME_START --> WAITING_FOR_SETUP: Send START to both players
    WAITING_FOR_SETUP --> WAITING_FOR_SETUP: First valid SETUP
    WAITING_FOR_SETUP --> WAITING_FOR_SETUP: Invalid SETUP sends ERROR
    WAITING_FOR_SETUP --> PLAYER_TURN: Both fleets valid, announce first turn
    PLAYER_TURN --> PLAYER_TURN: Wrong turn or invalid action sends ERROR
    PLAYER_TURN --> EVALUATE_GUESS: Active player sends GUESS
    EVALUATE_GUESS --> PLAYER_TURN: Invalid coordinate or repeat sends ERROR
    EVALUATE_GUESS --> PLAYER_TURN: Hit or miss, send TURN_END
    EVALUATE_GUESS --> GAME_OVER: All enemy ship cells hit
    GAME_OVER --> CLEANUP: Send final TURN_END then END
    WAITING_FOR_PLAYERS --> CLEANUP: Intentional DISCONNECT or grace expiry
    WAITING_FOR_SETUP --> CLEANUP: Intentional DISCONNECT or grace expiry
    PLAYER_TURN --> CLEANUP: Intentional DISCONNECT or grace expiry
    CLEANUP --> WAITING_FOR_PLAYERS: Clear sessions and create next game
```

The first player whose valid SETUP is committed goes first. The initial
TURN_END has an empty result field and the first player's ID. Every valid
shot passes the turn, including a hit. Invalid requests do not consume a turn.
The final shot broadcasts TURN_END before END reveals both fleets.

## Per-player connection status

```mermaid
stateDiagram-v2
    direction TB
    [*] --> CONNECTED: CONNECT accepted, send SESSION
    CONNECTED --> TEMPORARILY_DISCONNECTED: EOF, reset, or failed socket send
    TEMPORARILY_DISCONNECTED --> CONNECTED: Same alias returns before deadline
    TEMPORARILY_DISCONNECTED --> [*]: Grace expires, abort game
    CONNECTED --> [*]: Intentional DISCONNECT or completed game
```

An unexpected drop detaches only the failed socket and starts a 60-second
grace period. The server broadcasts STATE_RESUME to connected peers with
`paused: true` and the disconnected player's status. While any player is
temporarily disconnected, SETUP and GUESS are rejected with ERROR; the
underlying game phase and turn remain unchanged.

Reconnecting with the same alias attaches a new socket to the reserved seat,
cancels that player's timer, and sends SESSION followed by a private
STATE_RESUME to each connected player. Play resumes only when no disconnected
players remain. If both drop, each keeps their own deadline; expiry of either
aborts the match. Disconnection during the lobby or ship setup follows the
same preservation rules.

`quit`, `exit`, and input EOF send an explicit DISCONNECT, which immediately
aborts the game. Grace expiry also sends ERROR code 4, closes remaining
sockets, cancels timers, and clears all state. Server shutdown cleans up the
room. State is held in memory and does not survive a server restart.

See the [protocol](sprint_1_protocol.md),
[concurrency design](sprint_2_concurrency.md), and
[message sequences](sequence_diagram.md).
