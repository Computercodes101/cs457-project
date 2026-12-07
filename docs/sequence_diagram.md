```mermaid
sequenceDiagram
    autonumber
    actor C1 as Client 1
    participant S as Game Server
    actor C2 as Client 2

    Note over S: Server listening for connections

    par Player Connections
        C1->>S: CONNECT (0x01, Alias)
        S-->>C1: SESSION (0x0A, Player 1, Alias)
    and
        C2->>S: CONNECT (0x01, Alias)
        S-->>C2: SESSION (0x0A, Player 2, Alias)
    end

    Note over S: Lock game state<br/>Register players<br/>Unlock game state

    par Start Game
        S-->>C1: START (0x03, Player 1)
    and
        S-->>C2: START (0x03, Player 2)
    end

    Note over C1,C2: Players independently place their ships

    par Ship Setup
        C1->>S: SETUP (0x04, Ship Placements)
    and
        C2->>S: SETUP (0x04, Ship Placements)
    end

    Note over S: Validate ship placements<br/>Lock and update readiness<br/>Unlock game state

    opt Invalid Ship Placement
        S-->>C1: ERROR (0x09, Invalid Setup)
        C1->>S: SETUP (0x04, Corrected Placements)
    end

    Note over S: Both players ready<br/>Initialize active turn

    loop Until Victory, Intentional Disconnect, or Grace Expiry
        Note over C1,C2: Active player submits a guess

        alt Player 1 Turn
            C1->>S: GUESS (0x07, Coordinates)
        else Player 2 Turn
            C2->>S: GUESS (0x07, Coordinates)
        end

        Note over S: Acquire game state lock<br/>Validate turn and coordinates

        alt Invalid Guess
            S-->>C1: ERROR (0x09, If Client 1 submitted)
            S-->>C2: ERROR (0x09, If Client 2 submitted)
            Note over S: No state change
        else Valid Guess
            Note over S: Apply HIT or MISS<br/>Check for victory

            alt Game Continues
                Note over S: Update active player
                par Broadcast Turn Result
                    S-->>C1: TURN_END (0x05, Result, Coordinates, Next Turn)
                and
                    S-->>C2: TURN_END (0x05, Result, Coordinates, Next Turn)
                end
            else Victory
                par Broadcast Outcome
                    S-->>C1: END (0x08, Game Outcome)
                and
                    S-->>C2: END (0x08, Game Outcome)
                end
            end
        end

        Note over S: Release game state lock

        opt Client 1 Socket Drops Unexpectedly
            Note over S: Mark TEMPORARILY_DISCONNECTED and preserve game for 60 seconds
            S-->>C2: STATE_RESUME (0x0B, Paused State)
            Note over S: Reject SETUP and GUESS while paused
            alt Same Alias Returns Before Deadline
                C1->>S: CONNECT (0x01, Same Alias)
                Note over S: Attach new socket and cancel expiry timer
                S-->>C1: SESSION (0x0A, Original Player ID, Alias)
                S-->>C1: STATE_RESUME (0x0B, Private Fleet, Shots, Scores, Turn)
                S-->>C2: STATE_RESUME (0x0B, Private Fleet, Shots, Scores, Turn)
                Note over C1,C2: Continue from preserved turn when both connected
            else Grace Period Expires
                S-->>C2: ERROR (0x09, Code 4, Game Aborted)
                Note over S: Close sockets, cancel timers, and reset room
            end
        end
    end

    opt Client Disconnects
        C1->>S: DISCONNECT (0x02)
        Note over S: Abort immediately, notify peer, and clean up
    end
```

If both clients drop, each keeps its own 60-second deadline. The first returning client receives a paused STATE_RESUME until the other returns; expiry of either deadline aborts the match.
