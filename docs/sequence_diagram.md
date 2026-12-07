# Battleship message sequences

The server serializes state changes and ordered sends under a shared lock.
Player sockets have independent reader threads. These diagrams show an example
ordering; either player may connect or finish valid setup first.

## Registration and fleet setup

```mermaid
sequenceDiagram
    autonumber
    actor C1 as Client 1
    participant S as Server
    actor C2 as Client 2
    C1->>S: CONNECT with alias alice
    S-->>C1: SESSION with player 1 and alias
    Note over C1: Wait for second player
    C2->>S: CONNECT with alias bob
    S-->>C2: SESSION with player 2 and alias
    S-->>C1: START with player 1
    S-->>C2: START with player 2
    C1->>S: SETUP with five ships
    alt Invalid fleet
        S-->>C1: ERROR code 2
        C1->>S: SETUP with corrected fleet
    end
    Note over S: Commit first valid fleet and remember first-ready player
    C2->>S: SETUP with five valid ships
    Note over S: Both fleets ready, set active turn
    S-->>C1: TURN_END with empty result and first player
    S-->>C2: TURN_END with empty result and first player
```

## Turn processing and victory

Active and Other refer to roles for the current turn, not fixed player IDs.

```mermaid
sequenceDiagram
    autonumber
    actor A as Active player
    participant S as Server
    actor O as Other player
    A->>S: GUESS with coordinate
    Note over S: Acquire shared lock and validate request
    alt Invalid guess, wrong turn, or game paused
        S-->>A: ERROR code 2
        Note over S: Board and active turn unchanged
    else Valid guess
        Note over S: Record shot, apply hit or miss, and switch turn
        S-->>A: TURN_END with result and next player
        S-->>O: TURN_END with result and next player
        alt All enemy ship cells hit
            S-->>A: END with winner and both fleets
            S-->>O: END with winner and both fleets
            Note over S: Cleanup and create next game
        else Enemy ships remain
            Note over O: Your Turn
            Note over A: Waiting for other player
        end
    end
    Note over S: Release shared lock
```

## Unexpected disconnect and reconnection

```mermaid
sequenceDiagram
    autonumber
    actor C1 as Client 1
    participant S as Server
    actor C2 as Client 2
    Note over C1,S: Client 1 socket drops unexpectedly
    Note over S: Detach socket and mark TEMPORARILY_DISCONNECTED
    Note over S: Preserve phase, fleets, scores, and turn for 60 seconds
    S-->>C2: STATE_RESUME with paused true
    opt Client 2 submits a move while paused
        C2->>S: GUESS
        S-->>C2: ERROR code 2, game paused
    end
    alt Client 1 returns before its deadline
        C1->>S: CONNECT with the same alias alice
        Note over S: Attach replacement socket and cancel expiry timer
        S-->>C1: SESSION with original player ID and alias
        S-->>C1: STATE_RESUME with private fleet and shot history
        S-->>C2: STATE_RESUME with private fleet and shot history
        Note over C1,C2: Restore scores and active turn, continue play
    else Grace period expires
        S-->>C2: ERROR code 4, game aborted
        Note over S: Close sockets, cancel timers, and reset room
    end
```

The successful branch assumes Client 2 stays connected. If both drop, each has
a separate deadline; the first returning client's snapshot remains paused
until the other returns. Expiry of either deadline aborts the match. An explicit
DISCONNECT ends the match immediately and skips the grace period.

Action IDs and exact payload layouts are in the
[protocol specification](sprint_1_protocol.md).
