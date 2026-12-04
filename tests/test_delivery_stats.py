import contextlib, io, os, tempfile, time, unittest

from server.delivery_stats import handle_get_delivery_stats
from server.retransmission import RetransmissionManager
from server.server_state import ServerState
from shared.constants import DeliveryStatus
from shared.tcp import TCPConnection
from tests.helpers import ServerTestCase, SERVER

PUB_ADDR = ("127.0.0.1", 40000)


class TestDeliveryStatsHandler(unittest.TestCase):
    """Calls handle_get_delivery_stats directly and collects what it would send."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old_cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, old_cwd)
        self.state = ServerState("state.json")
        self.state.users["Sec"] = {"role": "PUBLISHER", "ip": "127.0.0.1", "udp_port": 6001,
                                   "tcp_port": 7001, "subscriptions": set()}
        self.state.users["Alice"] = {"role": "SUBSCRIBER", "ip": "127.0.0.1", "udp_port": 6002,
                                     "tcp_port": 0, "subscriptions": {("HALL", "FIRE")}}
        self.state.users["Bob"] = {"role": "BOTH", "ip": "127.0.0.1", "udp_port": 6003,
                                   "tcp_port": 7003, "subscriptions": set()}
        self.sent = []
        self.retransmitter = RetransmissionManager(resend=lambda *a: None, base_timeout=60.0)
        self.addCleanup(self.retransmitter.stop)

    def incident(self, publisher="Sec", severity="CRITICAL", title="Fire"):
        with self.state.lock:
            return self.state.create_incident(publisher, "FIRE", "HALL", severity, title, "Details")

    def get(self, name="Sec", incident_id=None, addr=PUB_ADDR):
        data = {"Name": name}
        if incident_id is not None:
            data["Incident_ID"] = incident_id
        handle_get_delivery_stats(
            self.state,
            {"type": "GET_DELIVERY_STATS", "rq": 40, "data": data},
            addr,
            lambda t, rq, p: self.sent.append((t, rq, p)),
            retransmitter=self.retransmitter,
        )
        return self.sent

    def test_publisher_sees_delivery_rows_and_summary(self):
        inc = self.incident()
        with self.state.lock:
            self.state.record_delivery(inc.incident_id, 1, "Alice", DeliveryStatus.CONFIRMED.value)
            self.state.record_delivery(inc.incident_id, 1, "Carol", DeliveryStatus.PENDING.value)
            self.state.status_reports[inc.incident_id] = {"Alice": "SAFE"}
        self.retransmitter.track(9, ("127.0.0.1", 6004), "ALERT",
                                 {"Incident_ID": inc.incident_id, "Version": 1}, name="Carol")

        sent = self.get()
        self.assertEqual(sent[0], ("DELIVERY_STATS", 40, {"Number_Incidents": 1}))
        record = sent[1][2]
        self.assertEqual(record["Incident_ID"], "INC001")
        self.assertEqual(record["Summary"], {"CONFIRMED": 1, "PENDING": 1, "UNCONFIRMED": 0})
        by_name = {row["Name"]: row for row in record["Recipients"]}
        self.assertEqual(by_name["Alice"]["Status"], "CONFIRMED")
        self.assertEqual(by_name["Alice"]["User_Status"], "SAFE")
        self.assertIsNone(by_name["Alice"]["Attempts"])
        self.assertEqual(by_name["Carol"]["Status"], "PENDING")
        self.assertEqual(by_name["Carol"]["Attempts"], 1)

    def test_filter_by_incident_id(self):
        first = self.incident(title="One")
        second = self.incident(title="Two")
        with self.state.lock:
            self.state.record_delivery(first.incident_id, 1, "Alice", DeliveryStatus.CONFIRMED.value)
            self.state.record_delivery(second.incident_id, 1, "Alice", DeliveryStatus.UNCONFIRMED.value)
        sent = self.get(incident_id="INC002")
        self.assertEqual(sent[0][2], {"Number_Incidents": 1})
        self.assertEqual(sent[1][2]["Incident_ID"], "INC002")
        self.assertEqual(sent[1][2]["Summary"]["UNCONFIRMED"], 1)

    def test_info_incident_has_empty_recipients(self):
        self.incident(severity="INFO", title="Notice")
        sent = self.get()
        self.assertEqual(sent[1][2]["Recipients"], [])
        self.assertEqual(sent[1][2]["Summary"], {"CONFIRMED": 0, "PENDING": 0, "UNCONFIRMED": 0})

    def test_other_publisher_incidents_hidden(self):
        self.incident(publisher="Bob", title="Bob's")
        self.incident(publisher="Sec", title="Mine")
        sent = self.get("Sec")
        self.assertEqual(sent[0][2], {"Number_Incidents": 1})
        self.assertEqual(sent[1][2]["Title"], "Mine")

    def test_denials(self):
        self.incident()
        cases = [
            ("Nobody", None, PUB_ADDR, "Not_Registered"),
            ("Sec", None, ("10.0.0.9", 40000), "Endpoint_Mismatch"),
            ("Alice", None, ("127.0.0.1", 40001), "Unauthorized_Role"),
            ("", None, PUB_ADDR, "Malformed_Request"),
            (None, None, PUB_ADDR, "Malformed_Request"),
            ("Sec", "INC999", PUB_ADDR, "Unknown_Incident"),
            ("Sec", "", PUB_ADDR, "Malformed_Request"),
            ("Bob", "INC001", ("127.0.0.1", 40002), "Not_Incident_Publisher"),
        ]
        for name, incident_id, addr, reason in cases:
            self.sent.clear()
            with self.subTest(reason=reason, name=name, incident_id=incident_id):
                self.assertEqual(self.get(name, incident_id, addr),
                                 [("DELIVERY_STATS_DENIED", 40, {"Reason": reason})])


class TestDeliveryStatsOverTCP(ServerTestCase):
    """End-to-end: CRITICAL delivery is recorded, then queried over TCP."""

    server_args = ["--ack-timeout", "0.2"]

    def setUp(self):
        super().setUp()
        self.publisher = self.new_client()
        self.register(self.publisher, "Sec", "PUBLISHER", tcp_port=7001)
        self.alice = self.new_client()
        self.register(self.alice, "Alice")
        self.subscribe(self.alice, "Alice", "HALL", "FIRE")
        self.bob = self.new_client()
        self.register(self.bob, "Bob")
        self.subscribe(self.bob, "Bob", "HALL", "FIRE")

    def fetch(self, name, incident_id=None):
        payload = {"Name": name}
        if incident_id is not None:
            payload["Incident_ID"] = incident_id
        with TCPConnection.connect(*SERVER, timeout=2.0) as tcp:
            tcp.send_message("GET_DELIVERY_STATS", 40, payload)
            header = tcp.recv_message()
            if header["type"] != "DELIVERY_STATS":
                return header, []
            records = [tcp.recv_message() for _ in range(header["data"].get("Number_Incidents", 0))]
        return header, records

    def test_confirmed_and_unconfirmed_over_tcp(self):
        self.request(self.publisher, "PUBLISH_ALERT", 10, {
            "Category": "FIRE", "Location": "HALL", "Severity": "CRITICAL",
            "Title": "Fire alarm", "Description": "Evacuate", "Attachment": "NONE"})
        # Alice ACKs; Bob does not (socket stays silent)
        alert = self.receive(self.alice)
        self.assertEqual(alert["type"], "ALERT")
        self.send(self.alice, "ALERT_ACK", alert["rq"], {
            "Incident_ID": "INC001", "Version": 1, "Name": "Alice"})
        self.receive(self.bob)  # consume Bob's ALERT so the socket buffer is empty
        deadline = time.time() + 3
        while time.time() < deadline:
            state = self.saved_full_state()["delivery_status"].get("INC001", {})
            if state.get("Alice", {}).get("status") == "CONFIRMED" and state.get("Bob", {}).get("status") == "UNCONFIRMED":
                break
            time.sleep(0.05)
        else:
            self.fail(f"expected Alice CONFIRMED and Bob UNCONFIRMED, got {self.saved_full_state().get('delivery_status')}")

        header, records = self.fetch("Sec", "INC001")
        self.assertEqual(header["type"], "DELIVERY_STATS")
        self.assertEqual(header["data"], {"Number_Incidents": 1})
        summary = records[0]["data"]["Summary"]
        self.assertEqual(summary["CONFIRMED"], 1)
        self.assertEqual(summary["UNCONFIRMED"], 1)
        by_name = {row["Name"]: row for row in records[0]["data"]["Recipients"]}
        self.assertEqual(by_name["Alice"]["Status"], "CONFIRMED")
        self.assertEqual(by_name["Bob"]["Status"], "UNCONFIRMED")

    def test_subscriber_denied_over_tcp(self):
        header, _ = self.fetch("Alice")
        self.assertEqual(header, {"type": "DELIVERY_STATS_DENIED", "rq": 40,
                                  "data": {"Reason": "Unauthorized_Role"}})

    def test_client_get_delivery_stats(self):
        from client.client_app import CENRSClient
        self.request(self.publisher, "PUBLISH_ALERT", 11, {
            "Category": "FIRE", "Location": "HALL", "Severity": "CRITICAL",
            "Title": "Drill", "Description": "Stay calm", "Attachment": "NONE"})
        for sock, name in ((self.alice, "Alice"), (self.bob, "Bob")):
            alert = self.receive(sock)
            self.send(sock, "ALERT_ACK", alert["rq"], {
                "Incident_ID": alert["data"]["Incident_ID"], "Version": 1, "Name": name})

        old_cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, old_cwd)
        client = CENRSClient(server_port=SERVER[1])
        self.addCleanup(client.sock.close)

        def close_client_log():
            for handler in client.log.handlers[:]:
                handler.close()
                client.log.removeHandler(handler)
        self.addCleanup(close_client_log)
        client.name = "Sec"

        with contextlib.redirect_stdout(io.StringIO()) as out:
            records = client.get_delivery_stats("INC001")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["Summary"]["CONFIRMED"], 2)
        self.assertIn("DELIVERY", out.getvalue())

        client.name = "Alice"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertIsNone(client.get_delivery_stats())
        self.assertIn("Unauthorized_Role", out.getvalue())


if __name__ == "__main__":
    unittest.main()
