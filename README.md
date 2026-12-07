# CS457 Battleship — Sprint 3

Python 3.9+.

Design documentation:

- [Statement of work](docs/sprint_0_sow.md)
- [Protocol and reconnection payloads](docs/sprint_1_protocol.md)
- [Game and connection state diagrams](docs/sprint_1_fsm.md)
- [Concurrency and session preservation](docs/sprint_2_concurrency.md)
- [Message sequence diagrams](docs/sequence_diagram.md)

Example usage with server and 2 clients:

```sh
python3 src/server.py -p 8080
python3 src/client.py -i localhost -p 8080 --alias alice
python3 src/client.py -i localhost -p 8080 --alias bob
```

After an unexpected socket drop, rerun the same client command with the same
`--alias` within 60 seconds. The alias accepts 1–64 letters, digits, underscores, 
or hyphens. If omitted, the client generates a random alias and prints it for use 
with `--alias` on reconnection. 

`quit`/`exit` or input EOF sends an intentional DISCONNECT and ends the game
immediately. Ctrl+C or an unexpected process/socket loss leaves the seat reserved
for reconnection. 

Run the tests and a real two-client demonstration on a single host: (including an unexpected
process exit and reconnection):

```sh
python3 -m unittest discover -s src -v
python3 src/demo.py
```
