"""Thread-per-client server with bounded, in-memory reconnection sessions."""

import argparse
import json
import re
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.game import Game, PlayerStatus, State
from src.protocol import Action, Decoder, ProtocolError, encode, port


class Server:
    def __init__(self, grace_period=60):
        self.lock = threading.RLock()
        self.clients = {}
        self.aliases = {}
        self.statuses = {}
        self.deadlines = {}
        self.timers = {}
        self.grace_period = grace_period
        self.game = Game()

    @staticmethod
    def close(connection):
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        connection.close()

    def send(self, connection, message):
        connection.sendall(encode(message))

    def error(self, connection, code, text):
        self.send(
            connection,
            self.game.message(Action.ERROR, (bytes([code]), text.encode("ascii"))),
        )

    def dispatch(self, replies, terminal=False):
        disconnected = False
        for target, message in replies:
            for player, connection in list(self.clients.items()):
                if target in (0, player):
                    try:
                        self.send(connection, message)
                    except OSError:
                        if terminal:
                            self.close(connection)
                        else:
                            self.mark_disconnected(player, connection, notify=False)
                            disconnected = True
        if disconnected:
            # Finish ordered gameplay messages before sending a paused snapshot.
            self.broadcast_state()

    def broadcast_state(self):
        remaining = {
            str(p): max(0, deadline - time.monotonic())
            for p, deadline in self.deadlines.items()
        }
        for player in list(self.clients):
            state = self.game.snapshot(player, self.statuses, remaining)
            payload = json.dumps(state, separators=(",", ":")).encode("ascii")
            self.dispatch(
                [(player, self.game.message(Action.STATE_RESUME, (payload,)))]
            )

    def mark_disconnected(self, player, connection, notify=True):
        """Caller holds the lock; stale socket threads cannot detach a new peer."""
        if self.clients.get(player) is not connection:
            return
        del self.clients[player]
        self.close(connection)
        self.statuses[player] = PlayerStatus.TEMPORARILY_DISCONNECTED
        deadline = time.monotonic() + self.grace_period
        self.deadlines[player] = deadline
        timer = threading.Timer(
            self.grace_period, self.expire, args=(self.game, player, deadline)
        )
        timer.daemon = True
        self.timers[player] = timer
        timer.start()
        print(
            f"[SESSION] Player {player} temporarily disconnected; "
            f"holding game for {self.grace_period:g}s",
            flush=True,
        )
        if notify:
            self.broadcast_state()

    def expire(self, session, player, deadline):
        with self.lock:
            if (
                session is self.game
                and self.deadlines.get(player) == deadline
                and time.monotonic() >= deadline
            ):
                self.abort("Reconnection grace period expired; game aborted")

    def cleanup(self):
        self.game.transition(State.CLEANUP)
        for timer in self.timers.values():
            timer.cancel()
        for connection in self.clients.values():
            self.close(connection)
        self.clients.clear()
        self.aliases.clear()
        self.statuses.clear()
        self.deadlines.clear()
        self.timers.clear()
        self.game = Game(self.game.id % 63 + 1)

    def abort(self, reason):
        self.dispatch(
            [(0, self.game.message(Action.ERROR, (b"\x04", reason.encode("ascii"))))],
            terminal=True,
        )
        self.cleanup()

    def register(self, connection, message):
        if (
            message.action != Action.CONNECT
            or message.player
            or message.game
            or len(message.fields) > 1
        ):
            raise ProtocolError("First message must be CONNECT with zero IDs")
        try:
            alias = (
                message.fields[0].decode("ascii")
                if message.fields
                else secrets.token_hex(16)
            )
        except UnicodeDecodeError as exc:
            raise ProtocolError("Alias must be ASCII") from exc
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", alias):
            raise ProtocolError("Alias must contain 1-64 letters, digits, _ or -")
        # Enforce expiry even if its timer has not acquired the lock yet.
        if any(time.monotonic() >= d for d in self.deadlines.values()):
            self.abort("Reconnection grace period expired; game aborted")
        returning = alias in self.aliases
        if returning:
            player = self.aliases[alias]
            if player in self.clients:
                self.error(
                    connection,
                    1,
                    "Alias is already connected; try again after disconnect",
                )
                return None
            self.timers.pop(player).cancel()
            del self.deadlines[player]
        else:
            if len(self.aliases) >= 2:
                self.error(
                    connection,
                    1,
                    "Server full; disconnected players retain their seats",
                )
                return None
            player = next(p for p in (1, 2) if p not in self.aliases.values())
            self.aliases[alias] = player
        self.clients[player] = connection
        self.statuses[player] = PlayerStatus.CONNECTED
        self.dispatch(
            [
                (
                    player,
                    self.game.message(
                        Action.SESSION, (bytes([player]), alias.encode("ascii"))
                    ),
                )
            ]
        )
        if returning:
            self.broadcast_state()
        else:
            self.dispatch(self.game.join(player))
            if self.deadlines:
                self.broadcast_state()
        return player

    def serve_client(self, connection, address):
        decoder = Decoder()
        player = None
        session = None
        connection.settimeout(1)
        print(f"[CONNECT] {address}", flush=True)
        try:
            while True:
                try:
                    data = connection.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                for message in decoder.feed(data):
                    with self.lock:
                        if player is None:
                            player = self.register(connection, message)
                            if player is None:
                                return
                            session = self.game
                        elif (
                            session is not self.game
                            or self.clients.get(player) is not connection
                        ):
                            return
                        elif message.action == Action.DISCONNECT:
                            if (
                                message.fields
                                or message.game != session.id
                                or message.player != player
                            ):
                                raise ProtocolError("Invalid DISCONNECT")
                            self.abort(
                                "Opponent disconnected intentionally; game aborted"
                            )
                            return
                        else:
                            try:
                                if self.deadlines:
                                    raise ValueError(
                                        "Game paused; waiting for reconnection"
                                    )
                                replies = self.game.handle(player, message)
                                self.dispatch(
                                    replies,
                                    terminal=(self.game.state == State.GAME_OVER),
                                )
                            except ValueError as exc:
                                self.error(connection, 2, str(exc))
                            if self.game.state == State.GAME_OVER:
                                self.cleanup()
                                return
        except ProtocolError as exc:
            with self.lock:
                try:
                    self.error(connection, 3, str(exc))
                except OSError:
                    pass
        except OSError:
            # Includes ConnectionResetError and BrokenPipeError.
            pass
        finally:
            with self.lock:
                if session is self.game:
                    self.mark_disconnected(player, connection)
            self.close(connection)

    def run(self, listening_port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("0.0.0.0", listening_port))
            listener.listen()
            print(f"Listening on 0.0.0.0:{listener.getsockname()[1]}", flush=True)
            try:
                while True:
                    connection, address = listener.accept()
                    threading.Thread(
                        target=self.serve_client,
                        args=(connection, address),
                        daemon=True,
                    ).start()
            finally:
                with self.lock:
                    self.cleanup()


def main():
    parser = argparse.ArgumentParser(description="Host a two-player Battleship game")
    parser.add_argument("-p", required=True, type=port, help="Listening TCP port")
    args = parser.parse_args()
    try:
        Server().run(args.p)
    except KeyboardInterrupt:
        print("\nServer stopped.")
    except OSError as exc:
        print(f"[ERROR] Server network error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
