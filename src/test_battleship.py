import contextlib
import io
import json
import os
import socket
import struct
import threading
import unittest
from unittest.mock import patch

from src import client
from src.game import Game, PlayerStatus, State, fleet_cells
from src.protocol import Action, Decoder, Message, ProtocolError, coordinate, encode
from src.server import Server


class Peer:
    """Real TCP peer retaining all coalesced messages, not just the first."""

    def __init__(self, server, alias):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.connect(listener.getsockname())
            connection, address = listener.accept()
        self.server_socket = connection
        self.socket.settimeout(3)
        self.decoder = Decoder()
        self.pending = []
        self.thread = threading.Thread(target=server.serve_client,
                                       args=(connection, address), daemon=True)
        self.thread.start()
        self.socket.sendall(encode(Message(Action.CONNECT, fields=(alias.encode(),))))

    def receive(self, action):
        while True:
            if not self.pending:
                data = self.socket.recv(4096)
                if not data:
                    raise AssertionError(f"Connection closed before {action}")
                self.pending.extend(self.decoder.feed(data))
                continue
            message = self.pending.pop(0)
            if message.action == action:
                return message

    def send(self, action, game, player, fields=()):
        self.socket.sendall(encode(Message(action, game, player, tuple(fields))))

    def state(self):
        return json.loads(self.receive(Action.STATE_RESUME).fields[0])

    def close(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.socket.close()


def fleet(player):
    return tuple(
        bytes([kind << 2 | player, (kind - 1) << 4, (kind - 1) << 4 | (length - 1)])
        for kind, length in enumerate((5, 4, 3, 3, 2), 1)
    )


class ProtocolTests(unittest.TestCase):
    def test_all_byte_values_fragmented_and_coalesced(self):
        message = Message(Action.SETUP, 7, 2, (bytes(range(256)), b""), 0x1B1E1F00)
        wire = encode(message)
        decoder = Decoder()
        result = []
        for value in wire:
            result.extend(decoder.feed(bytes([value])))
        self.assertEqual(result, [message])
        self.assertEqual(Decoder().feed(wire * 3), [message] * 3)

    def test_bad_framing(self):
        for wire in (b"bad\x1f", b"\x1b\x00", b"x" * 4097):
            with self.assertRaises(ProtocolError):
                Decoder().feed(wire)

    def test_coordinate(self):
        self.assertEqual(coordinate("J10"), 0x99)
        for value in ("K1", "A0", "A11", "bad"):
            with self.assertRaises(ValueError):
                coordinate(value)


class GameTests(unittest.TestCase):
    def setUp(self):
        self.game = Game()
        self.game.join(1)
        self.game.join(2)

    def setup_fleets(self):
        for player in (2, 1):
            self.game.handle(player, Message(Action.SETUP, 1, player, fleet(player)))

    def test_validation_and_first_ready(self):
        bad = list(fleet(1))
        bad[1] = bytes([9, 0, 3])
        with self.assertRaises(ValueError):
            fleet_cells(bad, 1)
        self.setup_fleets()
        self.assertEqual(self.game.turn, 2)
        with self.assertRaises(ValueError):
            self.game.handle(1, Message(Action.GUESS, 1, 1, (b"\x00",)))
        self.game.handle(2, Message(Action.GUESS, 1, 2, (b"\x99",)))
        self.game.handle(1, Message(Action.GUESS, 1, 1, (b"\x99",)))
        with self.assertRaises(ValueError):
            self.game.handle(2, Message(Action.GUESS, 1, 2, (b"\x99",)))
        self.assertEqual(self.game.state, State.PLAYER_TURN)
        self.assertEqual(self.game.turn, 2)

    def test_victory_reveals_fleets(self):
        self.setup_fleets()
        targets = [cell for ship in self.game.ships[1].values() for cell in ship]
        for index, target in enumerate(targets):
            replies = self.game.handle(
                2, Message(Action.GUESS, 1, 2, (bytes([target]),))
            )
            if index < len(targets) - 1:
                self.game.handle(
                    1,
                    Message(
                        Action.GUESS,
                        1,
                        1,
                        (bytes([0x50 + (index // 10) * 16 + index % 10]),),
                    ),
                )
        self.assertEqual(self.game.state, State.GAME_OVER)
        self.assertEqual(replies[-1][1].action, Action.END)
        self.assertEqual(
            replies[-1][1].fields, (b"\x02", *fleet(2), b"\x01", *fleet(1))
        )


class ReconnectionTests(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.peers = []

    def tearDown(self):
        with self.server.lock:
            self.server.cleanup()
        for peer in self.peers:
            peer.close()
            peer.thread.join(3)
            self.assertFalse(peer.thread.is_alive())

    def connect(self, alias):
        peer = Peer(self.server, alias)
        self.peers.append(peer)
        return peer

    def pair(self, setup=True):
        first = self.connect("alice")
        self.assertEqual(first.receive(Action.SESSION).fields[0], b"\x01")
        second = self.connect("bob")
        self.assertEqual(second.receive(Action.SESSION).fields[0], b"\x02")
        first.receive(Action.START)
        second.receive(Action.START)
        if setup:
            first.send(Action.SETUP, 1, 1, fleet(1))
            # An invalid request on the same socket confirms setup committed.
            first.send(Action.GUESS, 1, 1, (b"\x00",))
            first.receive(Action.ERROR)
            second.send(Action.SETUP, 1, 2, fleet(2))
            first.receive(Action.TURN_END)
            second.receive(Action.TURN_END)
        return first, second

    def test_drop_preserves_boards_scores_turn_and_resumes_both_clients(self):
        first, second = self.pair()
        by_id = {1: first, 2: second}
        for cell in (0x00, 0x99):
            active = self.server.game.turn
            by_id[active].send(Action.GUESS, 1, active, (bytes([cell]),))
            first.receive(Action.TURN_END)
            second.receive(Action.TURN_END)
        original = self.server.game
        before = original.snapshot(1, self.server.statuses, {})
        first.close()
        paused = second.state()
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["players"]["1"], "TEMPORARILY_DISCONNECTED")
        self.assertIs(self.server.game, original)
        self.assertEqual(self.server.statuses[1], PlayerStatus.TEMPORARILY_DISCONNECTED)
        second.send(Action.GUESS, 1, 2, (b"\x98",))
        self.assertIn(b"paused", second.receive(Action.ERROR).fields[1])
        stranger = self.connect("stranger")
        self.assertIn(b"retain their seats", stranger.receive(Action.ERROR).fields[1])
        first = self.connect("alice")
        first.receive(Action.SESSION)
        resumed = first.state()
        other = second.state()
        self.assertFalse(resumed["paused"])
        for key in ("ships", "incoming", "outgoing", "scores", "turn", "state"):
            self.assertEqual(resumed[key], before[key])
        self.assertEqual(resumed["scores"], other["scores"])
        self.assertEqual(other["ships"], [list(ship) for ship in fleet(2)])
        restored_client = client.Client(None, "alice")
        restored_client.player = 1
        with contextlib.redirect_stdout(io.StringIO()):
            restored_client.handle_message(Message(
                Action.STATE_RESUME, 1, fields=(json.dumps(resumed).encode(),)))
        self.assertEqual(restored_client.placements, list(fleet(1)))
        self.assertEqual(len(restored_client.incoming), 1)
        self.assertEqual(len(restored_client.outgoing), 1)
        self.assertEqual(restored_client.phase,
                         "turn" if original.turn == 1 else "waiting")
        by_id[1] = first
        active = original.turn
        by_id[active].send(Action.GUESS, 1, active, (b"\x98",))
        self.assertEqual(first.receive(Action.TURN_END).fields,
                         second.receive(Action.TURN_END).fields)
        self.assertIs(self.server.game, original)

    def test_both_players_drop_and_return(self):
        first, second = self.pair()
        original = self.server.game
        first.close()
        second.state()
        second.close()
        second.thread.join(3)
        first = self.connect("alice")
        first.receive(Action.SESSION)
        self.assertTrue(first.state()["paused"])
        second = self.connect("bob")
        second.receive(Action.SESSION)
        self.assertFalse(first.state()["paused"])
        self.assertFalse(second.state()["paused"])
        self.assertIs(self.server.game, original)

    def test_setup_restored_and_partial_local_placement_preserved(self):
        first, second = self.pair(setup=False)
        first.send(Action.SETUP, 1, 1, fleet(1))
        first.close()
        first.thread.join(3)
        paused = second.state()
        self.assertTrue(paused["paused"])
        partial_client = client.Client(None, "bob")
        partial_client.player = 2
        partial_client.placements = [fleet(2)[0]]
        partial_client.ships = {1: {cell: False for cell in range(5)}}
        with contextlib.redirect_stdout(io.StringIO()):
            partial_client.handle_message(Message(
                Action.STATE_RESUME, 1, fields=(json.dumps(paused).encode(),)))
        self.assertEqual(partial_client.placements, [fleet(2)[0]])
        self.assertEqual(partial_client.phase, "paused")
        first = self.connect("alice")
        first.receive(Action.SESSION)
        resumed = first.state()
        self.assertEqual(resumed["ships"], [list(ship) for ship in fleet(1)])
        self.assertEqual(resumed["state"], "WAITING_FOR_SETUP")
        second.state()
        second.send(Action.SETUP, 1, 2, fleet(2))
        self.assertEqual(first.receive(Action.TURN_END).fields[1], b"\x01")
        second.receive(Action.TURN_END)

    def test_grace_expiry_aborts_and_clears_sessions(self):
        self.server.grace_period = 0.2
        first, second = self.pair()
        first.close()
        self.assertTrue(second.state()["paused"])
        error = second.receive(Action.ERROR)
        self.assertIn(b"grace period expired", error.fields[1])
        second.thread.join(3)
        with self.server.lock:
            self.assertEqual(self.server.game.id, 2)
            self.assertEqual(self.server.game.state, State.WAITING_FOR_PLAYERS)
            self.assertFalse(self.server.aliases)
            self.assertFalse(self.server.clients)
            self.assertFalse(self.server.timers)
        fresh = self.connect("new")
        self.assertEqual(fresh.receive(Action.SESSION).game, 2)

    def test_duplicate_active_alias_and_stale_callbacks(self):
        first, second = self.pair()
        duplicate = self.connect("alice")
        self.assertIn(b"already connected", duplicate.receive(Action.ERROR).fields[1])
        first.close()
        second.state()
        original = self.server.game
        old_deadline = self.server.deadlines[1]
        old_socket = first.server_socket
        first = self.connect("alice")
        first.receive(Action.SESSION)
        first.state()
        second.state()
        with self.server.lock:
            self.server.mark_disconnected(1, old_socket)
            self.server.expire(original, 1, old_deadline)
        self.assertIs(self.server.clients[1], first.server_socket)
        self.assertFalse(self.server.deadlines)

    def test_broken_pipe_preserves_match(self):
        first, second = self.pair()
        original = self.server.game
        real_send = self.server.send

        def broken(connection, message):
            if connection is first.server_socket:
                raise BrokenPipeError("simulated dropped socket")
            real_send(connection, message)

        with self.server.lock, patch.object(self.server, "send", side_effect=broken):
            self.server.dispatch([(1, original.message(Action.TURN_END, (b"", b"\x01")))])
        self.assertTrue(second.state()["paused"])
        self.assertIs(self.server.game, original)
        self.assertEqual(self.server.statuses[1], PlayerStatus.TEMPORARILY_DISCONNECTED)

    def test_connection_reset_preserves_match(self):
        first, second = self.pair()
        original = self.server.game
        # Abortive TCP close generates a real reset rather than an orderly FIN.
        layout = "hh" if os.name == "nt" else "ii"
        first.socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                                struct.pack(layout, 1, 0))
        first.socket.close()
        state = second.state()
        self.assertTrue(state["paused"])
        self.assertIs(self.server.game, original)
        self.assertEqual(self.server.statuses[1], PlayerStatus.TEMPORARILY_DISCONNECTED)

    def test_resume_on_opponents_turn_and_complete_game(self):
        first, second = self.pair()
        first.send(Action.GUESS, 1, 1, (b"\x00",))
        first.receive(Action.TURN_END)
        second.receive(Action.TURN_END)
        self.assertEqual(self.server.game.turn, 2)
        first.close()
        second.state()
        first = self.connect("alice")
        first.receive(Action.SESSION)
        state = first.state()
        second.state()
        self.assertEqual(state["turn"], 2)
        second.send(Action.GUESS, 1, 2, (b"\x99",))
        first.receive(Action.TURN_END)
        second.receive(Action.TURN_END)
        targets = [cell for ship in self.server.game.ships[2].values()
                   for cell in ship if cell != 0]
        for index, cell in enumerate(targets):
            first.send(Action.GUESS, 1, 1, (bytes([cell]),))
            first.receive(Action.TURN_END)
            second.receive(Action.TURN_END)
            if index < len(targets) - 1:
                miss = 0x50 + (index // 10) * 16 + index % 10
                second.send(Action.GUESS, 1, 2, (bytes([miss]),))
                first.receive(Action.TURN_END)
                second.receive(Action.TURN_END)
        self.assertEqual(first.receive(Action.END).fields[0], b"\x01")
        self.assertEqual(second.receive(Action.END).fields[0], b"\x01")
        first.thread.join(3)
        second.thread.join(3)
        self.assertEqual(self.server.game.id, 2)
        self.assertFalse(self.server.aliases)

    def test_lobby_drop_restores_same_seat(self):
        first = self.connect("alice")
        first.receive(Action.SESSION)
        first.close()
        first.thread.join(3)
        first = self.connect("alice")
        self.assertEqual(first.receive(Action.SESSION).fields[0], b"\x01")
        state = first.state()
        self.assertEqual(state["state"], "WAITING_FOR_PLAYERS")
        self.assertFalse(state["paused"])
        second = self.connect("bob")
        second.receive(Action.SESSION)
        first.receive(Action.START)
        second.receive(Action.START)

    def test_uncommitted_setup_can_be_retried_after_pause(self):
        self.pair(setup=False)
        state = self.server.game.snapshot(1, self.server.statuses, {})
        receiver = client.Client(None, "alice")
        receiver.player = 1
        receiver.placements = list(fleet(1))
        with patch.object(receiver, "send") as send, \
                contextlib.redirect_stdout(io.StringIO()):
            receiver.handle_message(Message(Action.STATE_RESUME, 1,
                                            fields=(json.dumps(state).encode(),)))
        send.assert_called_once_with(Action.SETUP, list(fleet(1)))
        self.assertEqual(receiver.phase, "ready")

    def test_largest_snapshot_fits_framing_limit(self):
        self.pair()
        with self.server.lock:
            for player in (1, 2):
                self.server.game.guesses[player] = {
                    row << 4 | col for row in range(10) for col in range(10)
                }
            state = self.server.game.snapshot(1, self.server.statuses, {})
        message = Message(Action.STATE_RESUME, 1, fields=(
            json.dumps(state, separators=(",", ":")).encode(),), timestamp=1)
        self.assertEqual(Decoder().feed(encode(message)), [message])

    def test_intentional_quit_aborts_without_grace(self):
        first, second = self.pair()
        first.send(Action.DISCONNECT, 1, 1)
        self.assertIn(b"intentionally", second.receive(Action.ERROR).fields[1])
        first.thread.join(3)
        second.thread.join(3)
        self.assertFalse(self.server.deadlines)
        self.assertEqual(self.server.game.id, 2)


class NetworkTests(unittest.TestCase):
    def test_dns_failure_is_friendly(self):
        output = io.StringIO()
        with (
            patch("sys.argv", ["client.py", "-i", "bad.invalid", "-p", "8080"]),
            patch("socket.gethostbyname", side_effect=socket.gaierror("DNS failed")),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(client.main(), 1)
        self.assertIn("ip dns server", output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())


if __name__ == "__main__":
    unittest.main()
