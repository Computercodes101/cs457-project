```mermaid
stateDiagram-v2
    direction TB

    [*] --> INIT

    INIT --> WAITING_FOR_PLAYERS: Server started and listening

    WAITING_FOR_PLAYERS --> WAITING_FOR_PLAYERS: CONNECT / Waiting for second player
    WAITING_FOR_PLAYERS --> GAME_START: 2 clients connected

    GAME_START --> WAITING_FOR_SETUP: Broadcast START / Assign player numbers

    WAITING_FOR_SETUP --> WAITING_FOR_SETUP: SETUP / First player ready
    WAITING_FOR_SETUP --> PLAYER_TURN: Both players submitted valid SETUP

    WAITING_FOR_SETUP --> WAITING_FOR_SETUP: Invalid SETUP / Send ERROR

    PLAYER_TURN --> EVALUATE_GUESS: Active player sends GUESS
    PLAYER_TURN --> PLAYER_TURN: Invalid action / Send ERROR

    EVALUATE_GUESS --> PLAYER_TURN: HIT or MISS / Broadcast TURN_END
    EVALUATE_GUESS --> PLAYER_TURN: Invalid GUESS / Send ERROR
    EVALUATE_GUESS --> GAME_OVER: All enemy ships sunk

    GAME_OVER --> CLEANUP: Broadcast END / Final results
    CLEANUP --> WAITING_FOR_PLAYERS: Reset game state

    WAITING_FOR_PLAYERS --> CLEANUP: DISCONNECT or grace expiry / Abort game
    WAITING_FOR_SETUP --> CLEANUP: DISCONNECT or grace expiry / Abort game
    PLAYER_TURN --> CLEANUP: DISCONNECT or grace expiry / Abort game
    EVALUATE_GUESS --> CLEANUP: DISCONNECT / Abort game

    WAITING_FOR_PLAYERS --> WAITING_FOR_PLAYERS: Socket loss or recovery / Preserve phase
    WAITING_FOR_SETUP --> WAITING_FOR_SETUP: Socket loss or recovery / Preserve phase
    PLAYER_TURN --> PLAYER_TURN: Socket loss or recovery / Preserve turn
```

Connection recovery tracks each player's CONNECTED or TEMPORARILY_DISCONNECTED status separately from the game phase. Unexpected socket loss preserves the fleet, shots, scores, setup readiness, and active turn for a 60-second grace period. SETUP and GUESS are rejected while any player is disconnected.

CONNECT with the same alias before its deadline reattaches the socket and cancels that player's timer. The returning client receives SESSION, then every connected client receives its own STATE_RESUME. Play resumes when both players are connected. If either deadline expires, the game is aborted and cleaned up. Explicit DISCONNECT (including quit or input EOF) aborts immediately; state does not survive a server restart.
