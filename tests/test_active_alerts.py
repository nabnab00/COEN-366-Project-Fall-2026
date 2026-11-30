import contextlib, io, os, tempfile, unittest

from server.active_alerts import handle_get_active_alerts
from server.server_state import ServerState
from shared.tcp import TCPConnection
from tests.helpers import ServerTestCase, SERVER

ALICE_ADDR = ("127.0.0.1", 40000)  # TCP source address; only the IP is checked


class TestActiveAlertsHandler(unittest.TestCase):
    """Calls handle_get_active_alerts directly and collects what it would send."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old_cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, old_cwd)
        self.state = ServerState("state.json")
        self.state.users["Alice"] = {"role": "SUBSCRIBER", "ip": "127.0.0.1", "udp_port": 6002,
                                     "tcp_port": 0, "subscriptions": {("HALL", "FIRE"), ("ALL", "POWER")}}
        self.state.users["Sec"] = {"role": "PUBLISHER", "ip": "127.0.0.1", "udp_port": 6001,
                                   "tcp_port": 7001, "subscriptions": set()}
        self.sent = []

    def incident(self, category, location, severity="WARNING", title="Title"):
        with self.state.lock:
            return self.state.create_incident("Sec", category, location, severity, title, "Details", "map.pdf")

    def get(self, name="Alice", addr=ALICE_ADDR):
        handle_get_active_alerts(self.state, {"type": "GET_ACTIVE_ALERTS", "rq": 22, "data": {"Name": name}},
                                 addr, lambda t, rq, p: self.sent.append((t, rq, p)))
        return self.sent

    def test_matching_active_incidents_in_order(self):
        self.incident("FIRE", "HALL", "CRITICAL", "Fire Alarm")
        self.incident("WEATHER", "HALL")            # not subscribed
        self.incident("POWER", "EV", "INFO", "Outage")  # matches ALL/POWER
        sent = self.get()
        self.assertEqual(sent[0], ("ACTIVE_ALERTS", 22, {"Number_Alerts": 2}))
        self.assertEqual([p["Incident_ID"] for _, _, p in sent[1:]], ["INC001", "INC003"])
        self.assertEqual(sent[1], ("ACTIVE_ALERT", 22, {
            "Incident_ID": "INC001", "Version": 1, "Category": "FIRE", "Location": "HALL",
            "Severity": "CRITICAL", "Title": "Fire Alarm", "Description": "Details",
            "Attachment": "map.pdf", "Status": "ACTIVE"}))

    def test_closed_incidents_left_out_and_latest_version_sent(self):
        closed = self.incident("FIRE", "HALL")
        updated = self.incident("FIRE", "HALL")
        with self.state.lock:
            closed.close()
            updated.apply_update("CRITICAL", "Spreading", "Stay away")
        sent = self.get()
        self.assertEqual(sent[0][2], {"Number_Alerts": 1})
        self.assertEqual((sent[1][2]["Incident_ID"], sent[1][2]["Version"], sent[1][2]["Title"]),
                         ("INC002", 2, "Spreading"))

    def test_no_matches(self):
        self.incident("WEATHER", "SGW")
        self.assertEqual(self.get(), [("ACTIVE_ALERTS", 22, {"Number_Alerts": 0})])

    def test_publisher_without_subscriptions_gets_none(self):
        self.incident("FIRE", "HALL")
        self.assertEqual(self.get("Sec"), [("ACTIVE_ALERTS", 22, {"Number_Alerts": 0})])

    def test_denials(self):
        for name, addr, reason in (("Bob", ALICE_ADDR, "Not_Registered"),
                                   ("Alice", ("10.0.0.9", 40000), "Endpoint_Mismatch"),
                                   ("", ALICE_ADDR, "Malformed_Request"),
                                   (None, ALICE_ADDR, "Malformed_Request")):
            self.sent.clear()
            with self.subTest(reason=reason):
                self.assertEqual(self.get(name, addr), [("ACTIVE_ALERTS_DENIED", 22, {"Reason": reason})])


class TestActiveAlertsOverTCP(ServerTestCase):
    """End-to-end: incidents are created over UDP, then fetched over TCP."""

    def setUp(self):
        super().setUp()
        self.publisher = self.new_client()
        self.register(self.publisher, "Sec", "PUBLISHER", tcp_port=7001)
        self.alice = self.new_client()
        self.register(self.alice, "Alice")
        self.subscribe(self.alice, "Alice", "HALL", "FIRE")
        for rq, (category, location) in enumerate([("FIRE", "HALL"), ("POWER", "EV"), ("FIRE", "HALL")], start=10):
            self.request(self.publisher, "PUBLISH_ALERT", rq, {
                "Category": category, "Location": location, "Severity": "INFO",
                "Title": f"Alert {rq}", "Description": "Details", "Attachment": "NONE"})
        self.request(self.publisher, "CLOSE_ALERT", 20, {"Incident_ID": "INC003", "Reason": "Done"})

    def fetch(self, name):
        with TCPConnection.connect(*SERVER, timeout=2.0) as tcp:
            tcp.send_message("GET_ACTIVE_ALERTS", 22, {"Name": name})
            header = tcp.recv_message()
            records = [tcp.recv_message() for _ in range(header["data"].get("Number_Alerts", 0))]
        return header, records

    def test_returns_matching_active_incidents(self):
        header, records = self.fetch("Alice")
        self.assertEqual(header, {"type": "ACTIVE_ALERTS", "rq": 22, "data": {"Number_Alerts": 1}})
        self.assertEqual(records[0]["type"], "ACTIVE_ALERT")
        self.assertEqual(records[0]["rq"], 22)
        self.assertEqual((records[0]["data"]["Incident_ID"], records[0]["data"]["Status"]), ("INC001", "ACTIVE"))

    def test_unregistered_name_denied(self):
        header, _ = self.fetch("Bob")
        self.assertEqual(header, {"type": "ACTIVE_ALERTS_DENIED", "rq": 22, "data": {"Reason": "Not_Registered"}})

    def test_client_get_active_alerts(self):
        from client.client_app import CENRSClient  # client writes logs/ in the current folder
        old_cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, old_cwd)
        client = CENRSClient(server_port=SERVER[1])
        self.addCleanup(client.sock.close)
        # close log handlers so Windows can delete the temp folder
        def close_client_log():
            for handler in client.log.handlers[:]:
                handler.close()
                client.log.removeHandler(handler)
        self.addCleanup(close_client_log)
        client.name = "Alice"  # registered above from the same IP

        with contextlib.redirect_stdout(io.StringIO()) as out:
            records = client.get_active_alerts()
        self.assertEqual([r["Incident_ID"] for r in records], ["INC001"])
        self.assertIn(("INC001", 1), client.seen_alerts)  # a late UDP copy won't be shown again
        self.assertIn("ACTIVE ALERT", out.getvalue())

        client.name = "Nobody"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertIsNone(client.get_active_alerts())
        self.assertIn("Not_Registered", out.getvalue())


if __name__ == "__main__":
    unittest.main()