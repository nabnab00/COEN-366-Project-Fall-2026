import contextlib, io, json, logging, os, socket, subprocess, sys, tempfile, time, unittest, threading
from shared.protocol import ProtocolMessage
from server.emergency_server import EmergencyServer
from client.client_app import CENRSClient
from tests.helpers import REPO, SERVER, ServerTestCase


class TestUnknownMessageType(ServerTestCase):
    """an unknown message type is logged and the server keeps running."""

    def test_unknown_type_is_logged_and_server_keeps_running(self):
        client = self.new_client()
        self.send(client, "FOO", 1, {})
        self.assertEqual(self.register(client, "Alice")["type"], "REGISTERED")

        # each message is handled on its own thread, so wait (up to 2s) for the warning
        log_file = os.path.join(self.folder, "logs", "server.log")
        deadline = time.time() + 2
        while "Unknown message type" not in self.read(log_file):
            self.assertLess(time.time(), deadline, "no warning logged for the unknown message type")
            time.sleep(0.05)

    def read(self, path):
        with open(path) as f:
            return f.read()


class TestClientProfileReload(unittest.TestCase):
    """a restarted client finds the profile it saved in profiles/."""

    def test_client_restores_saved_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "profiles"))
            with open(os.path.join(folder, "profiles", "6123.json"), "w") as f:
                # same IP as now (the server is local), so the client restores instead of re-registering
                json.dump({"name": "Alice", "role": "SUBSCRIBER", "ip": "127.0.0.1", "udp_port": 6123, "subscriptions": []}, f)

            result = subprocess.run(
                [sys.executable, "-m", "client.client_app", "6123", "--server-port", "5999"],
                cwd=folder, env={**os.environ, "PYTHONPATH": REPO},
                input="q\n", capture_output=True, text=True, timeout=5,
            )
            self.assertIn("Restored Alice on UDP port 6123", result.stdout)

    def test_moved_client_with_no_server_says_to_restart(self):
        # the profile was saved at another IP, and no server answers the Replace REGISTER
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "profiles"))
            with open(os.path.join(folder, "profiles", "6124.json"), "w") as f:
                json.dump({"name": "Alice", "role": "SUBSCRIBER", "ip": "10.9.9.9", "udp_port": 6124, "subscriptions": []}, f)

            result = subprocess.run(
                [sys.executable, "-m", "client.client_app", "6124", "--server-port", "5999"],
                cwd=folder, env={**os.environ, "PYTHONPATH": REPO},
                input="q\n", capture_output=True, text=True, timeout=10,
            )
            self.assertIn("Could not update Alice's registration", result.stdout)
            self.assertIn("restart this client", result.stdout)
            # the saved profile is kept, so the restart can retry
            with open(os.path.join(folder, "profiles", "6124.json")) as f:
                self.assertEqual(json.load(f)["ip"], "10.9.9.9")


class TestHandlerCrash(unittest.TestCase):
    """if a handler crashes before any reply, the client gets a Server_Error denial.
    If ALERT_ACCEPTED (etc.) was already sent, distribution is the server's problem, so second denial is not sent."""

    def make_server(self, dispatch):
        server = EmergencyServer.__new__(EmergencyServer)  # no socket or state file needed
        server.log = logging.getLogger("test_handler_crash")
        server.log.disabled = True # the crash traceback is expected, keep the test output clean
        server.drop_rate = 0.0
        server._handle_context = threading.local()
        server.dispatch = dispatch
        sent = []

        def send_response(addr, msg_type, rq, payload=None):
            server._mark_request_replied(addr, rq)
            sent.append((msg_type, rq, payload))

        server.send_response = send_response
        return server, sent

    def handle(self, msg_type):
        server, sent = self.make_server(lambda msg, addr: 1 / 0)
        server.handle_client(ProtocolMessage.encode(msg_type, 7, {}), ("127.0.0.1", 6000))
        return sent

    def test_crash_sends_denial(self):
        self.assertEqual(self.handle("STATUS_REPORT"), [("STATUS_REJECTED", 7, {"Reason": "Server_Error"})])

    def test_crash_on_alert_ack_sends_nothing(self):
        self.assertEqual(self.handle("ALERT_ACK"), [])

    def test_crash_after_success_reply_sends_no_denial(self):
        """If PUBLISH_ALERT already sent ALERT_ACCEPTED, a crash while distributing must not send a second denial."""
        def dispatch(msg, addr):
            server.send_response(addr, "ALERT_ACCEPTED", msg["rq"], {"Incident_ID": "INC001"})
            raise RuntimeError("distribute failed after accept")

        server, sent = self.make_server(dispatch)
        server.handle_client(ProtocolMessage.encode("PUBLISH_ALERT", 7, {}), ("127.0.0.1", 6000))
        self.assertEqual(sent, [("ALERT_ACCEPTED", 7, {"Incident_ID": "INC001"})])


class TestMalformedDatagram(ServerTestCase):
    """a datagram that is not a valid message gets no reply, is logged, and the server keeps running."""

    def test_malformed_datagrams_are_ignored(self):
        client = self.new_client()
        client.sendto(b"not json", SERVER)
        client.sendto(b'{"type": "REGISTER", "data": {}}', SERVER) # no rq
        client.sendto(b"\xff\xfe", SERVER) # not UTF-8

        # the first reply is for the REGISTER, so the three bad datagrams got no reply
        self.assertEqual(self.register(client, "Alice")["type"], "REGISTERED")

        log_file = os.path.join(self.folder, "logs", "server.log")
        deadline = time.time() + 2
        while self.read(log_file).count("Error:") < 3:
            self.assertLess(time.time(), deadline, "not every malformed datagram was logged")
            time.sleep(0.05)

    def read(self, path):
        with open(path) as f:
            return f.read()


class TestClientDuplicateAlert(unittest.TestCase):
    """a client that receives the same ALERT or ALL_CLEAR twice ACKs both copies but shows it once"""

    def close_log(self, client):
        # an open log file would stop the temporary folder from being deleted on Windows
        for handler in client.log.handlers[:]:
            handler.close()
            client.log.removeHandler(handler)

    def test_duplicate_all_clear_is_acked_but_shown_once(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())

        # the client writes logs/ in the current folder
        os.chdir(folder.name)

        # stands in for the server, collects ACKs
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) 
        server.bind(("127.0.0.1", 0))
        server.settimeout(1)
        self.addCleanup(server.close)

        all_clear = {"type": "ALL_CLEAR", "rq": 9, "data": {"Incident_ID": "INC001", "Version": 2, "Message": "Resolved"}}
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()): # keep the client's console log quiet
            client = CENRSClient(server_port=server.getsockname()[1])
            self.addCleanup(client.sock.close)
            self.addCleanup(self.close_log, client)
            client.name = "Alice"
            # first copy
            client.handle_incoming_message(all_clear)
            # retransmitted copy
            client.handle_incoming_message(all_clear)

        acks = [ProtocolMessage.decode(server.recvfrom(4096)[0]) for _ in range(2)]
        self.assertEqual([ack["type"] for ack in acks], ["ALERT_ACK", "ALERT_ACK"])
        self.assertEqual(acks[0]["data"], {"Incident_ID": "INC001", "Version": 2, "Name": "Alice"})
        self.assertEqual(output.getvalue().count("ALL CLEAR"), 1)
        for handler in client.log.handlers:
            handler.flush()
        with open(os.path.join(folder.name, "logs", f"client_{client.local_udp_port}.log")) as f:
            self.assertIn("Duplicate ALL_CLEAR INC001 v2", f.read())

    def test_duplicate_alert_is_acked_but_shown_once(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())

        # the client writes logs/ in the current folder
        os.chdir(folder.name)

        # stands in for the server, collects ACKs
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) 
        server.bind(("127.0.0.1", 0))
        server.settimeout(1)
        self.addCleanup(server.close)

        alert = {"type": "ALERT", "rq": 10, "data": {
            "Incident_ID": "INC102", "Version": 1, "Category": "FIRE", "Location": "HALL",
            "Severity": "CRITICAL", "Title": "Fire_Alarm", "Description": "Evacuate", "Attachment": "NONE",
        }}
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()): # keep the client's console log quiet
            client = CENRSClient(server_port=server.getsockname()[1])
            self.addCleanup(client.sock.close)
            self.addCleanup(self.close_log, client)
            client.name = "Alice"
            # first copy
            client.handle_incoming_message(alert)
            # retransmitted copy
            client.handle_incoming_message(alert)

        acks = [ProtocolMessage.decode(server.recvfrom(4096)[0]) for _ in range(2)]
        self.assertEqual([ack["type"] for ack in acks], ["ALERT_ACK", "ALERT_ACK"])
        self.assertEqual(acks[0]["data"], {"Incident_ID": "INC102", "Version": 1, "Name": "Alice"})
        self.assertEqual(output.getvalue().count("EMERGENCY ALERT"), 1)
        for handler in client.log.handlers:
            handler.flush()
        with open(os.path.join(folder.name, "logs", f"client_{client.local_udp_port}.log")) as f:
            self.assertIn("Duplicate ALERT INC102 v1", f.read())
