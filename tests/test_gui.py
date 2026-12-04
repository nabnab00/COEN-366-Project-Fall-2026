import contextlib, gc, io, os, socket, tempfile, unittest

from client.client_app import CENRSClient

try:
    import tkinter as tk
    from client import gui
except ImportError:  # Python built without Tkinter
    tk = None


class ClientTestCase(unittest.TestCase):
    """A CENRSClient that is never started; messages are fed in directly."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old_cwd = os.getcwd()
        os.chdir(tmp.name)  # the client writes logs/ and profiles/ here
        self.addCleanup(os.chdir, old_cwd)
        self.sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # stands in for the server; absorbs what is sent
        self.sink.bind(("127.0.0.1", 0))
        self.addCleanup(self.sink.close)
        self.client = CENRSClient(server_port=self.sink.getsockname()[1], profile_path="gui_test.json")
        self.addCleanup(self.client.sock.close)

        def close_client_log():
            for handler in self.client.log.handlers[:]:
                handler.close()
                self.client.log.removeHandler(handler)
        self.addCleanup(close_client_log)
        self.out = io.StringIO()

    def feed(self, msg_type, rq, data):
        with contextlib.redirect_stdout(self.out):
            self.client.handle_incoming_message({"type": msg_type, "rq": rq, "data": data})


class TestListeners(ClientTestCase):
    """client.listeners: how the GUI hears about server messages."""

    def test_listener_gets_message_and_matching_request(self):
        heard = []
        self.client.listeners.append(lambda msg, request: heard.append((msg["type"], request, self.client.name)))
        with contextlib.redirect_stdout(self.out):
            self.client.register("Alice", "SUBSCRIBER")
        self.feed("REGISTERED", 1, {"Location_List": [], "Category_List": []})
        msg_type, request, name_after = heard[0]
        self.assertEqual(msg_type, "REGISTERED")
        self.assertEqual(request[0], "REGISTER")
        self.assertEqual(request[1]["Name"], "Alice")
        self.assertEqual(name_after, "Alice")  # the client's own handler runs first

    def test_alerts_have_no_request(self):
        heard = []
        self.client.listeners.append(lambda msg, request: heard.append(request))
        self.client.name = "Alice"
        self.feed("ALERT", 40, {"Incident_ID": "INC001", "Version": 1, "Severity": "INFO"})
        self.assertEqual(heard, [None])

    def test_broken_listener_does_not_stop_others(self):
        heard = []
        self.client.listeners.append(lambda msg, request: 1 / 0)
        self.client.listeners.append(lambda msg, request: heard.append(msg["type"]))
        self.feed("SOMETHING_ELSE", 1, {})
        self.assertEqual(heard, ["SOMETHING_ELSE"])


@unittest.skipIf(tk is None, "Tkinter is not installed")
class TestRestoreProfile(ClientTestCase):
    def test_publisher_shares_its_files_again_after_restart(self):
        self.client._start_peer_file_server = lambda: None  # no TCP listener in this test
        gui.restore_profile(self.client, {"name": "Facilities", "role": "PUBLISHER", "udp_port": 6001, "tcp_port": 7001,
                                          "subscriptions": [], "attachments": {"INC004": "floorplan.pdf"}})
        self.assertEqual((self.client.name, self.client.role, self.client.tcp_port), ("Facilities", "PUBLISHER", 7001))
        self.assertEqual(self.client.authorized_attachments, {"INC004": "floorplan.pdf"})
        self.client.save_profile()  # saving again keeps the attachment
        with open(self.client.profile_path) as f:
            self.assertEqual(__import__("json").load(f)["attachments"], {"INC004": "floorplan.pdf"})


@unittest.skipIf(tk is None, "Tkinter is not installed")
class TestGUI(ClientTestCase):
    """The GUI reacting to server messages (no server needed)."""

    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display available")
        self.root.withdraw()
        self.addCleanup(self._drop_tk)  # runs after root.destroy (cleanups run last-in, first-out)
        self.addCleanup(self.root.destroy)
        self.client.name, self.client.role = "Alice", "BOTH"
        self.app = gui.CENRSApp(self.root, self.client, "127.0.0.1:5999")
        self.app.refresh_active = lambda: None  # no TCP in these tests
        self.app.refresh_delivery = lambda: None

    def _drop_tk(self):
        # free Tk objects now, on the main thread: if a later test's thread garbage-collects them,
        # Tcl aborts with "async handler deleted by the wrong thread"
        self.app = self.root = None
        gc.collect()

    def deliver(self, msg_type, rq, data):
        self.feed(msg_type, rq, data)
        self.app.poll()

    def cards(self):
        return [c for c in self.app.feed.inner.pack_slaves() if c is not self.app.feed_empty]

    def visible_pages(self):
        return [key for key, (item, *_) in self.app.nav_items.items() if item.winfo_manager()]

    def test_pages_by_role(self):
        self.assertEqual(self.visible_pages(), ["feed", "active", "subs", "publish", "delivery", "activity"])  # BOTH
        self.client.role = "SUBSCRIBER"
        self.app.show_dashboard()
        self.assertEqual(self.visible_pages(), ["feed", "active", "subs"])
        self.client.role = "PUBLISHER"  # cannot subscribe or receive alerts
        self.app.show_dashboard()
        self.assertEqual(self.visible_pages(), ["publish", "delivery", "activity"])
        self.assertEqual(self.app.page, "publish")
        self.assertTrue(self.app.pub_role_note.winfo_manager())
        self.client.role = "BOTH"
        self.app.show_dashboard()
        self.assertEqual(self.visible_pages(), ["feed", "active", "subs", "publish", "delivery", "activity"])
        self.assertFalse(self.app.pub_role_note.winfo_manager())

    def test_restored_client_opens_dashboard(self):
        self.assertTrue(self.app.dashboard.winfo_manager())
        self.assertFalse(self.app.register_screen.winfo_manager())

    def test_alerts_newest_first_and_duplicates_skipped(self):
        alert = {"Incident_ID": "INC001", "Version": 1, "Category": "FIRE", "Location": "HALL",
                 "Severity": "CRITICAL", "Title": "Fire", "Description": "Evacuate", "Attachment": "NONE"}
        self.deliver("ALERT", 40, alert)
        self.deliver("ALERT", 40, alert)  # retransmitted copy
        self.deliver("ALL_CLEAR", 41, {"Incident_ID": "INC001", "Version": 2, "Message": "Over"})
        self.assertEqual(len(self.cards()), 2)
        newest = self.cards()[0].winfo_children()[1].winfo_children()[0].winfo_children()[0]
        self.assertIn("ALL CLEAR", newest.cget("text"))
        self.assertNotIn("INC001", self.app.alert_actions)  # status buttons removed once cleared

    def test_cards_use_plain_wording(self):
        def card_text():
            texts = []
            def walk(w):
                if isinstance(w, tk.Label):
                    texts.append(w.cget("text"))
                for child in w.winfo_children():
                    walk(child)
            walk(self.app.feed.inner)
            return " ".join(texts)
        self.deliver("ALERT", 40, {"Incident_ID": "INC001", "Version": 1, "Category": "FIRE", "Location": "HALL",
                                   "Severity": "CRITICAL", "Title": "Fire", "Description": "Go", "Attachment": "NONE"})
        self.deliver("ALL_CLEAR", 41, {"Incident_ID": "INC001", "Version": 2, "Message": "Over"})
        self.assertIn("Receipt confirmed: the emergency team knows you got this alert", card_text())
        self.assertNotIn("ALERT_ACK", card_text())

    def test_publish_reply_adds_my_incident(self):
        with contextlib.redirect_stdout(self.out):
            self.client.publish_alert("FIRE", "HALL", "WARNING", "Smoke", "Floor 2", "NONE")
        rq = max(self.client.pending)
        self.deliver("ALERT_ACCEPTED", rq, {"Incident_ID": "INC007"})
        self.assertEqual(self.app.my_incidents["INC007"]["title"], "Smoke")
        with contextlib.redirect_stdout(self.out):
            self.client.close_alert("INC007", "Done")
        self.deliver("ALERT_CLOSED", max(self.client.pending), {"Incident_ID": "INC007"})
        self.assertEqual(self.app.my_incidents["INC007"]["status"], "CLOSED")

    def alert(self, incident_id, severity, rq):
        self.deliver("ALERT", rq, {"Incident_ID": incident_id, "Version": 1, "Category": "FIRE", "Location": "HALL",
                                   "Severity": severity, "Title": incident_id, "Description": "", "Attachment": "NONE"})

    def test_feed_filter(self):
        self.alert("INC001", "CRITICAL", 40)
        self.alert("INC002", "INFO", 41)
        self.alert("INC003", "CRITICAL", 42)
        self.app.feed_filter_bar.set("CRITICAL")
        self.assertEqual(len(self.cards()), 2)
        self.assertIn("Showing 2 of 3", self.app.feed_count.cget("text"))
        self.app.feed_filter_bar.set("WARNING")
        self.assertEqual(self.cards(), [])
        self.assertTrue(self.app.feed_empty.winfo_manager())  # "No warning alerts."
        self.app.feed_filter_bar.set("ALL")
        self.assertEqual(len(self.cards()), 3)
        self.alert("INC004", "WARNING", 43)  # new alerts still go on top
        self.assertIs(self.cards()[0], self.app.feed_cards[0][0])

    def test_reported_status_is_remembered(self):
        self.alert("INC001", "WARNING", 40)
        with contextlib.redirect_stdout(self.out):
            self.client.status_report("INC001", "SAFE")
        self.deliver("STATUS_RECORDED", max(self.client.pending), {"Incident_ID": "INC001"})
        chips = self.app.status_chips["INC001"][0]
        self.assertTrue(chips["SAFE"].selected)
        self.assertFalse(chips["NEED_HELP"].selected)
        self.assertEqual(self.app.my_statuses, {"INC001": "SAFE"})
        self.deliver("ALERT_UPDATE", 41, {"Incident_ID": "INC001", "Version": 2, "Severity": "CRITICAL",
                                          "Title": "Worse", "Description": "", "Attachment": "NONE"})
        self.assertTrue(self.app.status_chips["INC001"][1]["SAFE"].selected)  # the update card shows it too
        self.deliver("ALL_CLEAR", 42, {"Incident_ID": "INC001", "Version": 3, "Message": "Over"})
        self.assertEqual(self.app.my_statuses, {})

    def test_unread_count_in_title(self):
        self.app.show_page("subs")
        self.alert("INC001", "INFO", 40)
        self.alert("INC002", "INFO", 41)
        self.assertTrue(self.root.title().startswith("(2) "))
        self.app.show_page("feed")
        self.assertFalse(self.root.title().startswith("("))

    def test_download_result_is_shown(self):
        self.app.on_download("map.txt", os.path.join("downloads", "map.txt"), None)
        self.assertIn("Downloaded map.txt. Saved to", self.app.toast_label.cget("text"))
        self.app.on_download("map.txt", None, "Checksum_Mismatch")
        self.assertIn("Couldn't download map.txt: the file arrived damaged", self.app.toast_label.cget("text"))
        self.app.on_download("map.txt", None, "Some_New_Reason")
        self.assertIn("Some New Reason", self.app.toast_label.cget("text"))

    def test_denial_is_shown(self):
        with contextlib.redirect_stdout(self.out):
            self.client.status_report("INC009", "SAFE")
        self.deliver("STATUS_REJECTED", max(self.client.pending), {"Reason": "Unknown_Incident"})
        self.assertIn("Unknown Incident", self.app.toast_label.cget("text"))


if __name__ == "__main__":
    unittest.main()
