## Transport Layer & Packet Framing Mechanism

**Transport Protocol:** TCP

**Serialization Format:** Structured JSON (or delimited text / binary - student choice)

**Framing Rule Requirement:** TCP is a continuous byte-stream protocol without built-in message boundaries. Multiple messages sent back-to-back may arrive in a single recv() chunk (coalescing), or a single message may be split across multiple chunks (fragmentation). Your protocol blueprint must explicitly define a deterministic framing rule to delimit message boundaries on the wire.


**Framing Rule:** Message fields are separated by ASCII Hex `1E`, and every complete message is terminated with ASCII Hex `1F`. Any printable ASCII character can be used within a field. `0x1B` acts as an escape byte, allowing `0x1E` and `0x1F` in fields if needed. Only unescaped `0x1E` separates fields; only unescaped `0x1F` ends a message. Unescape before interpreting fields. Receivers retain partial messages across reads and decode multiple messages from one read. Messages exceeding 4096 wire bytes, unknown actions, invalid escapes, and invalid headers cause ERROR and connection closure.<br> 
<sub>I've borrowed some of this from a joke protocol I made for a CSU DevNet project recently, called [TDLP](https://app.notion.com/p/TDLP-ToDo-List-Protocol-3f8c26680a4580d2b7a1d6146a9eae2b) (the basic format is [TLON](https://app.notion.com/p/TLON-3f8c26680a4580df8807f80b26a27c53))<sub>

### Schema Specification:

#### Header (6 bytes, 1 field):
- Action (1 byte)
	- Action this message is communicating
- Game ID + Player ID (1 byte)
	- A combo game-player id, where the first 6 bits are the game id, and the last 2 bits represents the player id. 
		- For the server, the player id is 0 (`b00`). 
		- Player id 3 (`b11`) can be used as a "spectator" id, allowing additional clients to view the state of the game without being able to modify it.
- Timestamp (Unsigned 4 byte int)
	- Time in seconds from the Unix Epoch

#### Payload Styles (Varies by action):
- Guess
	- Single, 1 byte field containing coordinates
	- `GUESS` action
- Start
	- 1 field, assigned Player_ID
	- `START` action
- Setup
	- 1 field per ship (default 5 ships)
		- Each field contains a full ship definition as described at the bottom of this page
	- `SETUP` action
- Turn End
	- 2 fields
		- 1: 2 bytes, indicating HIT or MISS and coordinates
			- 1: `b00000000` for MISS or `b00000001` for HIT
			- 2: Coordinates
		- 2: Player_ID of which player's turn it is now
	- `TURN_END` action
- Game End
	- 1 field for winning Player_ID, 1 field per winning player's ship, then repeated for the loosing player
		- 1: Winner's Player_ID
		- 2-6: Winner's ships, as a full ship definition (assuming default 5 ships)
		- 7: Looser's Player_ID
		- 8-12: Looser's ships, as a full ship definition (assuming default 5 ships)
	- `END` action
- Error
	- 2 fields for error id (1 byte) and error message (unspecified ASCII)
	- `ERROR` action
- Connect
	- 1 field containing the ASCII alias used to join or recover a session
	- Alias matches `[A-Za-z0-9_-]{1,64}`; the client accepts `-a` / `--alias` and generates and prints a random alias when omitted
	- CONNECT always uses zero game/player header IDs, including reconnection; no payload is also accepted with a server-generated alias
	- `CONNECT` action
- Session
	- 2 fields: assigned Player_ID (1 byte), then ASCII alias
	- The header supplies the Game_ID; subsequent requests must use the assigned IDs
	- `SESSION` action
- State Resume
	- 1 ASCII JSON field containing the recipient's authoritative state
	- `player`: recipient's Player_ID
	- `state`: preserved game phase; `turn`: active Player_ID or null before both fleets are ready
	- `paused`: true while any registered player is temporarily disconnected
	- `players`: Player_ID strings mapped to CONNECTED or TEMPORARILY_DISCONNECTED
	- `grace_remaining`: disconnected Player_ID strings mapped to remaining grace seconds
	- `ships`: recipient's five `[ship_id, start, end]` integer lists, or empty before accepted setup
	- `incoming` and `outgoing`: shot results as `[coordinate, hit_boolean]` pairs
	- `scores`: Player_ID strings mapped to `hits` and `remaining` ship cells (remaining is null before accepted setup)
	- Enemy ship positions are not included; JSON is escaped and framed like every other payload field
	- `STATE_RESUME` action
- No Payload
	- `DISCONNECT` action

#### Actions
| Action | Byte Representation | Direction | Purpose |
| --- | --- | --- | --- |
| CONNECT | `b00000001` | Client -> Server | Request to join or recover a game using an alias |
| DISCONNECT | `b00000010` | Client -> Server | Intentional disconnect |
| START | `b00000011` | Server -> Client | Game starting, server assigns player numbers and awaits client setup |
| SETUP | `b00000100` | Client -> Server | Client tells server of decided ship placements |
| TURN_END | `b00000101` | Server -> Clients | Server notifies clients of a HIT or MISS and coordinates, and specifies which player's turn it is now |
| GUESS | `b00000111` | Client -> Server | Client's guess for enemy ship position |
| END | `b00001000` | Server -> Clients | Server broadcasts game outcome |
| ERROR | `b00001001` | Server -> Client | Invalid move or malformed message |
| SESSION | `b00001010` | Server -> Client | Confirm assigned player ID and alias |
| STATE_RESUME | `b00001011` | Server -> Clients | Synchronize private state after a disconnect or reconnection |

**Coordinates:** A single byte, with bits 1-4 representing X and bits 5-8 representing Y. A classic battleship game uses a 10x10 board, and this will allow up to a 16x16 board. <br>
**Ship IDs:** A single byte, with bit 1-2 representing Player ID, and bits 3-5 representing the ship type. Padded to 1 full byte to suit TCP.
- A full ship definition can be represented in 3 bytes:
	- 1: Ship ID
	- 2: Start Coordinates
	- 3: End Coordiantes


**Connection Recovery:** Unexpected EOF, ConnectionResetError, BrokenPipeError, or another socket failure marks the player TEMPORARILY_DISCONNECTED and reserves their seat for 60 seconds from detection. The game phase, fleets, scores, readiness, and active turn remain unchanged. Connected peers receive STATE_RESUME with `paused: true`; SETUP and GUESS are rejected with ERROR code 2 while paused.

Rerunning the client with the same `--alias` sends CONNECT with that alias. Before the deadline, the server attaches the replacement socket, cancels the player's timer, and sends SESSION to the returning client followed by private STATE_RESUME messages to every connected client. An already-connected alias is rejected; unrelated aliases cannot take reserved seats. Aliases identify sessions and are not authenticated accounts. If both players disconnect, both must return before play resumes; expiry of either deadline aborts the room.

The client restores accepted placements and shot results from STATE_RESUME and displays both scores and the active turn. Unsubmitted partial placements exist only in the running client and must be reentered after restarting it. State is held in server memory and cannot survive a server restart. Expiry or explicit DISCONNECT sends ERROR code 4 to connected clients and clears the room. Error code 1 rejects a full room or duplicate active alias; error code 3 closes a malformed connection.
