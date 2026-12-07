## Server Concurrency Architecture 

### Server Concurrency Model

The server will use multi-threading with a dedicated thread per client. The main thread will only be used to accept client connections. Shared memory structures will be used between threads for each game that are locked to prevent race conditions when modified.

### Sequence Diagram

Due to the size of the sequence diagram, it has been placed in [sequence_diagram.md](sequence_diagram.md).

### Round State

Battleship doesn't have a traditional leaderboard or score, it lasts until a player is eliminated. Each player will have a dictionary with each shipid as a key, with another dictionary containing each coordinate the ship takes up as keys and a boolean for if it has been hit as a value.

Example structure:
```python
player_1_state = {
	1: {
		(0, 0): False, 
		(0, 1): False
	}
}
```
(Ships are classified by a number)

Once all of a player's ship's coordinates have been hit, the player has lost and their opponent has won. The `END` message will be broadcast containing each player's ship positions as specified in [sprint_1_protocol.md](sprint_1_protocol.md).

Separately, the game will track all of each player's guesses and which player's turn it is, only accepting actions if it is that player's turn.

Connection recovery uses the same shared `threading.RLock` for game state, aliases, player connection statuses, socket replacement, deadlines, and cleanup. Unexpected EOF or a socket error detaches only the failed socket, marks its player TEMPORARILY_DISCONNECTED, and starts a daemon timer for a 60-second monotonic grace period. The existing game object, ship hit flags, guesses, setup readiness, first-ready player, and active turn are retained. SETUP and GUESS are rejected while any player is temporarily disconnected.

A returning connection supplies the same alias; the server attaches its new socket to the reserved seat, cancels that player's timer, and sends SESSION followed by private STATE_RESUME snapshots to every connected client. Each snapshot includes its recipient's fleet, incoming/outgoing shots, both scores, active turn, phase, player statuses, and remaining grace periods. Enemy ship coordinates remain hidden. If both players disconnect, both must return before gameplay resumes.

Old socket threads check socket identity before detaching a player. Timer callbacks hold the lock and check the captured game object and deadline, preventing stale callbacks from aborting a resumed or later game. Registration also checks expired deadlines under the lock. Failed gameplay sends preserve the match and announce its paused state after the current reply batch; failed terminal sends do not start another grace period.

Expiry of either disconnected player's deadline or an explicit DISCONNECT sends ERROR code 4, closes remaining sockets, cancels timers, and resets the room. State is in memory only and does not survive a server restart. Submitted fleets are restored from snapshots; unsubmitted local placements must be entered again if the client process restarts.
