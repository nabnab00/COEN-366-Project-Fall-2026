"""P3-08: the demo scenarios from DEMO.md, run end to end with real clients.

Each test starts a real server process and real CENRSClient objects (the same code the
menu uses), then checks the results the way we show them in the demo: in the log files.
The nodes match the demo marking scheme: publisher P1 (CampusSecurity), subscriber C1
(Alice, HALL/FIRE) and client C2 with both roles (Bob, ALL/FIRE).
"""
import contextlib, io, os, socket, threading, time, unittest

from client.client_app import CENRSClient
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

    def delivery(self, incident_id, name):
        return self.saved_full_state()["delivery_status"].get(incident_id, {}).get(name, {}).get("status")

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
    """Scenario 3: C1 has quit, so its ACK never comes; C2 is served normally meanwhile."""

    server_args = ["--ack-timeout", "0.2"]

    def test_client_not_answering_becomes_unconfirmed(self):
        publisher, alice = self.publisher(), self.c1()
        self.c2()
        alice.sock.close()  # C1 quits without de-registering

        self.publish(publisher, "FIRE", "HALL", "CRITICAL", "Fire alarm", "Evacuate now")

        # each subscriber has its own timer: Bob's ACK confirms his delivery straight away
        self.wait_until(lambda: self.delivery("INC001", "Bob") == "CONFIRMED", "Bob's ACK was not recorded")
        # Alice's copies go unanswered: 3 transmissions, then UNCONFIRMED
        self.wait_until(lambda: self.delivery("INC001", "Alice") == "UNCONFIRMED", "Alice never became UNCONFIRMED")
        self.assertIn("[RETRANSMIT] ALERT rq=1 to Alice (attempt 3/3)", self.server_log())
        self.assertNotIn("to Bob (attempt", self.server_log())


class TestCriticalAlertWithPacketLoss(DemoTestCase):
    """Scenario 4: every ALERT_ACK is lost, so the server resends 3 times and marks the delivery UNCONFIRMED."""

    server_args = ["--ack-timeout", "0.2", "--drop-rate", "1"]

    def test_critical_alert_resent_then_unconfirmed(self):
        publisher, alice = self.publisher(), self.c1()

        self.publish(publisher, "FIRE", "HALL", "CRITICAL", "Fire alarm", "Evacuate now")

        # waits of 0.2 s, 0.4 s and 0.8 s, then UNCONFIRMED
        self.wait_until(lambda: self.delivery("INC001", "Alice") == "UNCONFIRMED", "delivery never became UNCONFIRMED")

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
        publisher.update_alert("INC001", "CRITICAL", "Fire confirmed", "Evacuate now")
        for subscriber in (alice, bob):
            self.wait_until(lambda: "ALERT_UPDATE" in self.log(subscriber), f"{subscriber.name} got no ALERT_UPDATE")

        # Bob also has the PUBLISHER role, but did not create INC001
        bob.update_alert("INC001", "INFO", "Not mine", "Should be refused")
        self.wait_until(lambda: "Not_Incident_Publisher" in self.log(bob), "update by another publisher was not refused")

        # the server keeps the latest status per client
        alice.status_report("INC001", "SAFE")
        alice.status_report("INC001", "NEED_HELP")
        self.wait_until(lambda: self.log(alice).count("STATUS_RECORDED") == 2, "status reports not recorded")

        publisher.close_alert("INC001", "Fire out")
        for subscriber in (alice, bob):
            self.wait_until(lambda: "ALL_CLEAR" in self.log(subscriber), f"{subscriber.name} got no ALL_CLEAR")

        # ALL_CLEAR always needs an ACK; both clients sent one
        self.wait_until(lambda: all(
            self.saved_full_state()["delivery_status"]["INC001"][name] == {"version": 3, "status": "CONFIRMED"}
            for name in ("Alice", "Bob")), "ALL_CLEAR not confirmed by both clients")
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
        self.assertEqual(self.log(publisher).count("Subscriber confirmed: map.txt"), 2)
        for client in (alice, bob):
            self.assertIn("ATTACH_OK", self.log(client))
        with open("downloads/map.txt") as f:
            self.assertEqual(f.read(), "Exit by the east stairs")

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
        self.publish_with_map("incomplete")
        alice = self.c1()

        alice.download_attachment("INC001", "map.txt")

        self.assertIn("Attachment error: Incomplete_Transfer", self.output.getvalue())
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
