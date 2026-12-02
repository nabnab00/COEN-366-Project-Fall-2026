"""P3-08: the demo scenarios from DEMO.md, run end to end with real clients.

Each test starts a real server process and real CENRSClient objects (the same code the
menu uses), then checks the results the way we show them in the demo: in the log files.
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

    def client(self, name, role="SUBSCRIBER", tcp_port=0):
        """Start a client and register it, like menu option 1."""
        client = CENRSClient(server_port=SERVER[1], profile_path=f"{name}.json")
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

    def publisher(self):
        return self.client("CampusSecurity", "PUBLISHER", free_tcp_port())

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


class TestCriticalAlertWithPacketLoss(DemoTestCase):
    """Scenario 1: every ALERT_ACK is lost, so the server resends 3 times and marks the delivery UNCONFIRMED."""

    server_args = ["--ack-timeout", "0.2", "--drop-rate", "1"]

    def test_critical_alert_resent_then_unconfirmed(self):
        publisher = self.publisher()
        alice = self.client("Alice")
        self.subscribe(alice)

        self.publish(publisher, "FIRE", "HALL", "CRITICAL", "Fire alarm", "Evacuate now")

        # waits of 0.2 s, 0.4 s and 0.8 s, then UNCONFIRMED
        self.wait_until(
            lambda: self.saved_full_state()["delivery_status"].get("INC001", {}).get("Alice", {}).get("status") == "UNCONFIRMED",
            "delivery never became UNCONFIRMED")

        self.assertEqual(self.server_log().count("DROPPED ALERT_ACK"), 3)
        self.assertEqual(self.log(alice).count("ALERT_ACK"), 3)                # Alice ACKed every copy
        self.assertEqual(self.log(alice).count("Duplicate ALERT INC001"), 2)   # but showed it once
        self.assertEqual(self.output.getvalue().count("EMERGENCY ALERT"), 1)


class TestServerRestart(DemoTestCase):
    """Scenario 2: the server crashes and restarts; a client catches up with GET_ACTIVE_ALERTS."""

    def test_restart_then_get_active_alerts(self):
        publisher = self.publisher()
        alice = self.client("Alice")
        self.subscribe(alice)

        self.publish(publisher, "FIRE", "HALL", "WARNING", "Fire alarm", "Leave the building")  # INC001
        self.publish(publisher, "FIRE", "EV", "WARNING", "Fire alarm", "Leave the building")    # INC002, not Alice's subscription

        self.stop_server()
        self.start_server()

        # Alice keeps running and does not register again; option 10 catches her up
        records = alice.get_active_alerts()
        self.assertEqual([r["Incident_ID"] for r in records], ["INC001"])

        # the restarted server still knows Alice and the incident
        alice.status_report("INC001", "SAFE")
        self.wait_until(lambda: "STATUS_RECORDED" in self.log(alice), "restarted server did not accept the status report")


class TestUpdateThenClose(DemoTestCase):
    """Scenario 3: publish, update, a status report, then close with ALL_CLEAR to both subscribers."""

    def test_update_status_report_and_close(self):
        publisher = self.publisher()
        alice, bob = self.client("Alice"), self.client("Bob")
        self.subscribe(alice)
        self.subscribe(bob, "ALL", "FIRE")  # wildcard subscription

        self.publish(publisher, "FIRE", "HALL", "WARNING", "Smoke reported", "Avoid the 2nd floor")
        publisher.update_alert("INC001", "CRITICAL", "Fire confirmed", "Evacuate now")
        for subscriber in (alice, bob):
            self.wait_until(lambda: "ALERT_UPDATE" in self.log(subscriber), f"{subscriber.name} got no ALERT_UPDATE")

        alice.status_report("INC001", "SAFE")
        self.wait_until(lambda: "STATUS_RECORDED" in self.log(alice), "status report not recorded")

        publisher.close_alert("INC001", "Fire out")
        for subscriber in (alice, bob):
            self.wait_until(lambda: "ALL_CLEAR" in self.log(subscriber), f"{subscriber.name} got no ALL_CLEAR")

        # ALL_CLEAR always needs an ACK; both subscribers sent one
        self.wait_until(lambda: all(
            self.saved_full_state()["delivery_status"]["INC001"][name] == {"version": 3, "status": "CONFIRMED"}
            for name in ("Alice", "Bob")), "ALL_CLEAR not confirmed by both subscribers")
        saved = self.saved_full_state()
        self.assertEqual(saved["incidents"]["INC001"]["status"], "CLOSED")
        self.assertEqual(saved["status_reports"]["INC001"]["Alice"], "SAFE")


class TestAttachments(DemoTestCase):
    """Scenarios 4 and 5: peer-to-peer attachment downloads, and an unavailable publisher."""

    def publish_with_map(self):
        os.makedirs("shared_files", exist_ok=True)
        with open("shared_files/map.txt", "w") as f:
            f.write("Exit by the east stairs")
        publisher = self.publisher()
        publisher.publish_alert("FIRE", "HALL", "WARNING", "Fire alarm", "Leave the building", "map.txt")
        self.wait_until(lambda: "INC001" in publisher.authorized_attachments, "alert was not accepted")
        return publisher

    def test_two_subscribers_download_at_once(self):
        publisher = self.publish_with_map()
        alice, bob = self.client("Alice"), self.client("Bob")

        threads = [threading.Thread(target=c.download_attachment, args=("INC001", "map.txt")) for c in (alice, bob)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        # the publisher's file server served both subscribers, each on its own connection
        self.assertEqual(self.log(publisher).count("Subscriber confirmed: map.txt"), 2)
        for subscriber in (alice, bob):
            self.assertIn("ATTACH_OK", self.log(subscriber))
        with open("downloads/map.txt") as f:
            self.assertEqual(f.read(), "Exit by the east stairs")

    def test_publisher_offline(self):
        """The publisher's program has stopped, but it is still registered: the subscriber tries 3 times."""
        publisher = self.publish_with_map()
        alice = self.client("Alice")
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
        alice = self.client("Alice")
        publisher.deregister()
        self.wait_until(lambda: publisher.name is None, "publisher was not de-registered")

        alice.download_attachment("INC001", "map.txt")

        self.assertIn("Attachment denied: Publisher_Unavailable", self.output.getvalue())
        self.assertNotIn("GET_ATTACHMENT", self.log(alice))


if __name__ == "__main__":
    unittest.main()
