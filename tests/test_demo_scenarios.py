"""P3-08: the demo scenarios from DEMO.md, run end to end with real clients.

Each test starts a real server process and real CENRSClient objects (the same code the
menu uses), then checks the results the way we show them in the demo: in the log files.
The nodes match the demo marking scheme: publisher P1 (CampusSecurity), subscriber C1
(Alice, HALL/FIRE) and client C2 with both roles (Bob, ALL/FIRE).
"""
import contextlib, io, os, socket, threading, time, unittest

from client.client_app import CENRSClient
from shared.tcp import TCPConnection
from tests.helpers import SERVER, ServerTestCase


def free_tcp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class DemoTestCase(ServerTestCase):
    """Runs in a temporary folder, so logs/, shared_files/ and downloads/ are thrown away afterwards."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.folder)

        # the clients print alerts and log to the console; keep it for the checks below instead of the test output
        self.output = io.StringIO()
        quiet = contextlib.ExitStack()
        quiet.enter_context(contextlib.redirect_stdout(self.output))
        quiet.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.addCleanup(quiet.close)

    def client(self, name, role="SUBSCRIBER", tcp_port=0, file_error=None):
        """Start a client and register it, like menu option 1."""
        client = CENRSClient(server_port=SERVER[1], profile_path=f"{name}.json", file_error=file_error)
        self.addCleanup(self.close_client, client)
        client.start()
        client.register(name, role, tcp_port)
        self.wait_until(lambda: client.name == name, f"{name} was not registered")
        return client

    def subscribe(self, client, location="HALL", category="FIRE"):
        """Menu option 3."""
        client.subscribe(location, category)
        self.wait_until(lambda: (location, category) in client.subscriptions, f"{client.name} was not subscribed")

    def publish(self, publisher, *alert):
        """Menu option 6. The server handles each datagram on its own thread, so wait for ALERT_ACCEPTED
        before the next request, or an UPDATE_ALERT could be handled before the incident exists."""
        accepted = self.log(publisher).count("ALERT_ACCEPTED")
        publisher.publish_alert(*alert)
        self.wait_until(lambda: self.log(publisher).count("ALERT_ACCEPTED") > accepted, "alert was not accepted")

    def publisher(self, file_error=None):
        """P1."""
        return self.client("CampusSecurity", "PUBLISHER", free_tcp_port(), file_error)

    def c1(self):
        """C1: SUBSCRIBER, HALL/FIRE."""
        alice = self.client("Alice")
        self.subscribe(alice)
        return alice

    def c2(self):
        """C2: BOTH, ALL/FIRE (a wildcard subscription)."""
        bob = self.client("Bob", "BOTH", free_tcp_port())
        self.subscribe(bob, "ALL", "FIRE")
        return bob

    def close_client(self, client):
        if client.peer_file_server:
            client.peer_file_server.stop()
        client.sock.close()
        # an open log file would stop the temporary folder from being deleted on Windows
        for handler in client.log.handlers[:]:
            handler.close()
            client.log.removeHandler(handler)

    def log(self, client):
        with open(f"logs/client_{client.local_udp_port}.log") as f:
            return f.read()

    def wait_until(self, condition, message, timeout=5):
        # messages are handled on background threads, so give them a moment
        deadline = time.time() + timeout
        while not condition():
            self.assertLess(time.time(), deadline, message)
            time.sleep(0.05)


class TestPublishAndDistribution(DemoTestCase):
    """Scenario 2: only matching subscriptions receive an alert; a SUBSCRIBER can't publish."""

    def test_only_matching_clients_receive_the_alert(self):
        publisher, alice, bob = self.publisher(), self.c1(), self.c2()

        # a title and description with spaces; FIRE at EV matches Bob's ALL/FIRE but not Alice's HALL/FIRE
        self.publish(publisher, "FIRE", "EV", "WARNING", "Smoke in the EV lobby", "Use the south exit")
        self.wait_until(lambda: "INC001" in self.log(bob), "Bob got no ALERT")
        self.assertIn("'Title': 'Smoke in the EV lobby'", self.log(bob))

        time.sleep(0.3)  # give a wrong ALERT to Alice time to arrive, if there were one
        self.assertNotIn("INC001", self.log(alice))

    def test_subscriber_cannot_publish(self):
        alice = self.c1()
        alice.publish_alert("FIRE", "HALL", "WARNING", "Fake alarm", "Not allowed")

        # the client sends the request and the server refuses it, so the denial appears in both logs
        self.wait_until(lambda: "ALERT_DENIED" in self.log(alice), "no ALERT_DENIED")
        self.assertIn("Unauthorized_Role", self.log(alice))
        self.assertIn("Request denied: Unauthorized_Role", self.output.getvalue())


class TestClientNotAnswering(DemoTestCase):
    """Scenario 3: both clients ACK a CRITICAL alert; then C1 quits and never ACKs a CRITICAL update,
    while C2 is served normally."""

    server_args = ["--ack-timeout", "0.2"]

    def test_client_not_answering_becomes_unconfirmed(self):
        publisher, alice = self.publisher(), self.c1()
        self.c2()

        # every receiver ACKs the CRITICAL alert
        self.publish(publisher, "FIRE", "HALL", "CRITICAL", "Fire alarm", "Evacuate now")
        # checking server logs instead of polling state.json file to avoid PermissionError and crashes on Windows OS
        self.wait_until(lambda: ("INC001 v1 received and confirmed by Alice" in self.server_log()
                                 and "INC001 v1 received and confirmed by Bob" in self.server_log()),
                        "the CRITICAL alert was not ACKed by both clients")

        alice.sock.close()  # C1 quits without de-registering
        publisher.update_alert("INC001", "CRITICAL", "Fire spreading", "Stay away from the Hall building")

        # a CRITICAL update needs an ACK again; each client has its own timer
        self.wait_until(lambda: "INC001 v2 received and confirmed by Bob" in self.server_log(),
                        "Bob never confirmed the CRITICAL update")
        self.wait_until(lambda: "to Alice after 3 attempts" in self.server_log(),
                        "Alice never became UNCONFIRMED for the update")
        self.assertIn("ALERT_UPDATE", self.server_log())
        self.assertIn("to Alice (attempt 3/3)", self.server_log())
        self.assertNotIn("to Bob (attempt", self.server_log())


class TestCriticalAlertWithPacketLoss(DemoTestCase):
    """Scenario 4: every ALERT_ACK is lost, so the server resends 3 times and marks the delivery UNCONFIRMED."""

    server_args = ["--ack-timeout", "0.2", "--drop-rate", "1"]

    def test_critical_alert_resent_then_unconfirmed(self):
        publisher, alice = self.publisher(), self.c1()

        self.publish(publisher, "FIRE", "HALL", "CRITICAL", "Fire alarm", "Evacuate now")

        # waits of 0.2 s, 0.4 s and 0.8 s, then UNCONFIRMED
        self.wait_until(lambda: "to Alice after 3 attempts" in self.server_log(),
                        "delivery never became UNCONFIRMED")

        self.assertEqual(self.server_log().count("DROPPED ALERT_ACK"), 3)
        self.assertEqual(self.log(alice).count("ALERT_ACK"), 3)                # Alice ACKed every copy
        self.assertEqual(self.log(alice).count("Duplicate ALERT INC001"), 2)   # but showed it once
        self.assertEqual(self.output.getvalue().count("EMERGENCY ALERT"), 1)


class TestServerRestart(DemoTestCase):
    """Scenario 4: the server crashes and restarts; a client catches up with GET_ACTIVE_ALERTS."""

    def test_restart_then_get_active_alerts(self):
        publisher, alice = self.publisher(), self.c1()

        self.publish(publisher, "FIRE", "HALL", "WARNING", "Fire alarm", "Leave the building")  # INC001
        self.publish(publisher, "FIRE", "EV", "WARNING", "Fire alarm", "Leave the building")    # INC002, not Alice's subscription

        self.stop_server()
        self.start_server()

        # Alice keeps running and does not register again; option 10 catches her up
        records = alice.get_active_alerts()
        self.assertIsNotNone(records, "GET_ACTIVE_ALERTS failed")
        self.assertEqual([r["Incident_ID"] for r in records], ["INC001"])

        # the restarted server still knows Alice and the incident
        alice.status_report("INC001", "SAFE")
        self.wait_until(lambda: "STATUS_RECORDED" in self.log(alice), "restarted server did not accept the status report")


class TestUpdateThenClose(DemoTestCase):
    """Scenario 5: update, status reports, rejected requests, then close with ALL_CLEAR to both clients."""

    def test_update_status_report_and_close(self):
        publisher, alice, bob = self.publisher(), self.c1(), self.c2()

        self.publish(publisher, "FIRE", "HALL", "WARNING", "Smoke reported", "Avoid the 2nd floor")
        # the incident stays WARNING, so the ALL_CLEAR ACKs below can't come from a CRITICAL severity
        publisher.update_alert("INC001", "WARNING", "Smoke spreading", "Avoid the whole building")
        for subscriber in (alice, bob):
            self.wait_until(lambda: "ALERT_UPDATE" in self.log(subscriber), f"{subscriber.name} got no ALERT_UPDATE")

        # Bob also has the PUBLISHER role, but did not create INC001
        bob.update_alert("INC001", "INFO", "Not mine", "Should be refused")
        self.wait_until(lambda: "Not_Incident_Publisher" in self.log(bob), "update by another publisher was not refused")

        # the server keeps the latest status per client
        # (one at a time: the server handles each datagram on its own thread, so they could swap)
        alice.status_report("INC001", "SAFE")
        self.wait_until(lambda: self.log(alice).count("STATUS_RECORDED") == 1, "first status report not recorded")
        alice.status_report("INC001", "NEED_HELP")
        self.wait_until(lambda: self.log(alice).count("STATUS_RECORDED") == 2, "second status report not recorded")

        publisher.close_alert("INC001", "Fire out")
        for subscriber in (alice, bob):
            self.wait_until(lambda: "ALL_CLEAR" in self.log(subscriber), f"{subscriber.name} got no ALL_CLEAR")

        # ALL_CLEAR always needs an ACK, whatever the severity; both clients sent one
        self.wait_until(lambda: ("INC001 v3 received and confirmed by Alice" in self.server_log()
                                 and "INC001 v3 received and confirmed by Bob" in self.server_log()),
                        "ALL_CLEAR not confirmed by both clients")
        
        # one read after ACKs finished to ensure the saves are done
        saved = self.saved_full_state()
        self.assertEqual(saved["incidents"]["INC001"]["status"], "CLOSED")
        self.assertEqual(saved["status_reports"]["INC001"]["Alice"], "NEED_HELP")


class TestAttachments(DemoTestCase):
    """Scenarios 6 and 7: peer-to-peer downloads, bad files and an unavailable publisher."""

    def publish_with_map(self, file_error=None):
        os.makedirs("shared_files", exist_ok=True)
        with open("shared_files/map.txt", "w") as f:
            f.write("Exit by the east stairs")
        publisher = self.publisher(file_error)
        publisher.publish_alert("FIRE", "HALL", "WARNING", "Fire alarm", "Leave the building", "map.txt")
        self.wait_until(lambda: "INC001" in publisher.authorized_attachments, "alert was not accepted")
        return publisher

    def test_two_clients_download_at_once(self):
        publisher = self.publish_with_map()
        alice, bob = self.c1(), self.c2()

        threads = [threading.Thread(target=c.download_attachment, args=("INC001", "map.txt")) for c in (alice, bob)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        # the publisher's file server served both clients, each on its own connection
        # (the publisher logs each ATTACH_OK just after the subscriber sends it, so allow a moment)
        deadline = time.time() + 2
        while self.log(publisher).count("Subscriber confirmed: map.txt") < 2 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.log(publisher).count("Subscriber confirmed: map.txt"), 2)
        for client in (alice, bob):
            self.assertIn("ATTACH_OK", self.log(client))
        with open("downloads/map.txt") as f:
            self.assertEqual(f.read(), "Exit by the east stairs")

    def test_publisher_serves_others_while_a_transfer_is_open(self):
        """A first transfer is still open, so a publisher serving one connection at a time would be stuck on it.
        P1 still serves C2 on a second connection, and still handles UDP (a new publish)."""
        publisher = self.publish_with_map()
        bob = self.c2()

        # the first subscriber reads the ATTACH_DATA header, then doesn't reply yet: P1's thread waits for ATTACH_OK
        first = TCPConnection.connect("127.0.0.1", publisher.tcp_port, timeout=5)
        self.addCleanup(first.close)
        first.send_message("GET_ATTACHMENT", 1, {"Subscriber_Name": "Alice", "Incident_ID": "INC001", "File_Name": "map.txt"})
        self.assertEqual(first.recv_message()["type"], "ATTACH_DATA")

        started = time.time()
        bob.download_attachment("INC001", "map.txt")
        self.assertIn("ATTACH_OK", self.log(bob))
        # one connection at a time would make Bob wait for the first transfer's 10 s timeout
        self.assertLess(time.time() - started, 5)

        self.publish(publisher, "FIRE", "HALL", "INFO", "Drill over", "Back inside")  # UDP still works meanwhile

    def test_corrupt_file(self):
        """The publisher runs with --simulate-file-error corrupt."""
        self.publish_with_map("corrupt")
        alice = self.c1()

        alice.download_attachment("INC001", "map.txt")

        self.assertEqual(self.log(alice).count("Checksum_Mismatch"), 3)  # one ATTACH_ERROR per attempt
        self.assertIn("Attachment download failed after 3 attempts.", self.output.getvalue())
        self.assertFalse(os.path.exists("downloads/map.txt"))

    def test_incomplete_file(self):
        """The publisher runs with --simulate-file-error incomplete."""
        publisher = self.publish_with_map("incomplete")
        alice = self.c1()

        alice.download_attachment("INC001", "map.txt")

        self.assertIn("Attachment error: Incomplete_Transfer", self.output.getvalue())
        # the subscriber's ATTACH_ERROR reaches the publisher on the same connection, once per attempt
        self.wait_until(lambda: self.log(publisher).count("Subscriber reported error: Incomplete_Transfer") == 3,
                        "the publisher did not receive every ATTACH_ERROR")
        self.assertIn("Attachment download failed after 3 attempts.", self.output.getvalue())
        self.assertFalse(os.path.exists("downloads/map.txt"))

    def test_publisher_offline(self):
        """The publisher's program has stopped, but it is still registered: the client tries 3 times."""
        publisher = self.publish_with_map()
        alice = self.c1()
        publisher.peer_file_server.stop()

        alice.download_attachment("INC001", "map.txt")

        self.assertIn("ATTACH_INFO", self.log(alice))  # the server still gave out the endpoint
        for attempt in (1, 2, 3):
            self.assertIn(f"attempt {attempt}/3 failed", self.log(alice))
        self.assertIn("Attachment download failed after 3 attempts.", self.output.getvalue())
        self.assertFalse(os.path.exists("downloads/map.txt"))

    def test_publisher_deregistered(self):
        """The publisher has de-registered: the server refuses before any TCP connection."""
        publisher = self.publish_with_map()
        alice = self.c1()
        publisher.deregister()
        self.wait_until(lambda: publisher.name is None, "publisher was not de-registered")

        alice.download_attachment("INC001", "map.txt")

        self.assertIn("Attachment denied: Publisher_Unavailable", self.output.getvalue())
        self.assertNotIn("GET_ATTACHMENT", self.log(alice))


if __name__ == "__main__":
    unittest.main()
