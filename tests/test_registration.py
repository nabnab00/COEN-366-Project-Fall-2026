import contextlib, io, os, socket, subprocess, sys, time
from server.emergency_server import lan_ip
from tests.helpers import REPO, SERVER, ServerTestCase


# =============================== TEST REGISTRATION ===============================
class TestRegister(ServerTestCase):

    # test that a client can register successfully and if found in the saved state
    def test_register_success(self):
        client = self.new_client()
        reply = self.register(client, "Alice") 
        self.assertEqual(reply["type"], "REGISTERED")
        self.assertIn("Alice", self.saved_state())

    # test that a client with a duplicate name is denied
    def test_duplicate_name_denied(self):
        self.register(self.new_client(), "Alice")
        reply = self.register(self.new_client(), "Alice")
        self.assertEqual(reply["type"], "REGISTER-DENIED")
        self.assertEqual(reply["data"]["Reason"], "Name_Already_Exists")

    # Replace=True updates the endpoint after an IP/port change and keeps subscriptions
    def test_replace_updates_endpoint_and_keeps_subscriptions(self):
        first = self.new_client()
        self.register(first, "Alice")
        self.subscribe(first, "Alice", "HALL", "FIRE")

        second = self.new_client()
        data = self.register_data(second, "Alice")
        data["Replace"] = True
        reply = self.request(second, "REGISTER", 1, data)
        self.assertEqual(reply["type"], "REGISTERED")

        saved = self.saved_state()["Alice"]
        ip, port = second.getsockname()
        self.assertEqual(saved["ip"], ip)
        self.assertEqual(saved["udp_port"], port)
        self.assertIn(["HALL", "FIRE"], saved["subscriptions"])

    # Replace still refuses a role change for an existing name
    def test_replace_rejects_role_change(self):
        self.register(self.new_client(), "Alice")
        other = self.new_client()
        data = self.register_data(other, "Alice", role="PUBLISHER", tcp_port=7001)
        data["Replace"] = True
        reply = self.request(other, "REGISTER", 1, data)
        self.assertEqual(reply["type"], "REGISTER-DENIED")
        self.assertEqual(reply["data"]["Reason"], "Invalid_Role")

    # test that a client with an invalid role is denied
    def test_invalid_role_denied(self):
        reply = self.register(self.new_client(), "Alice", role="ADMIN")
        self.assertEqual(reply["type"], "REGISTER-DENIED")
        self.assertEqual(reply["data"]["Reason"], "Invalid_Role")

    # test that a client with a malformed request is denied
    def test_malformed_request_denied(self):
        client = self.new_client()
        reply = self.request(client, "REGISTER", 1, {"Name": "Alice"}) # missing other fields
        self.assertEqual(reply["type"], "REGISTER-DENIED")
        self.assertEqual(reply["data"]["Reason"], "Malformed_Request")

# =============================== TEST DEREGISTRATION ===============================
class TestDeregister(ServerTestCase):

    # test that a client can deregister successfully and if not found in the saved state
    def test_deregister_success(self):
        client = self.new_client()
        self.register(client, "Alice")
        reply = self.request(client, "DE-REGISTER", 2, {"Name": "Alice"})
        self.assertEqual(reply["type"], "DE-REGISTERED")
        self.assertNotIn("Alice", self.saved_state())

    # test that a client with an unknown name is ignored
    def test_deregister_unknown_name_ignored(self):
        client = self.new_client()
        self.send(client, "DE-REGISTER", 1, {"Name": "Applesauce"})
        with self.assertRaises(socket.timeout):
            self.receive(client)

# =============================== TEST REGISTERING FROM ANOTHER MACHINE ===============================
class TestRegisterOverNetwork(ServerTestCase):
    """The client registers with the IP it uses to reach the server, so it works from another laptop."""

    server_args = ["--host", "0.0.0.0"]  # listen on every interface, as for a multi-laptop demo

    def new_cenrs_client(self, server_host):
        from client.client_app import CENRSClient  # client writes logs/ and profiles/ in the current folder
        old_cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, old_cwd)
        client = CENRSClient(server_host=server_host, server_port=SERVER[1], profile_path="net_test.json")
        self.addCleanup(client.sock.close)
        def close_client_log():  # so Windows can delete the temp folder
            for handler in client.log.handlers[:]:
                handler.close()
                client.log.removeHandler(handler)
        self.addCleanup(close_client_log)
        return client

    def register_and_wait(self, client, name):
        client.start()
        with contextlib.redirect_stdout(io.StringIO()):
            client.register(name, "SUBSCRIBER")
            deadline = time.time() + 3
            while client.name is None and time.time() < deadline:
                time.sleep(0.05)
        self.assertEqual(client.name, name, "the client was not registered")

    # the server prints the options other laptops need, with its LAN IP
    def test_server_prints_how_to_connect(self):
        ip = lan_ip()
        if ip is None:
            self.skipTest("no network interface besides loopback")
        self.assertIn(f"connect with:  --server-host {ip} --server-port {SERVER[1]}", self.server_log())

    # same laptop: the client still registers as 127.0.0.1
    def test_local_server_registers_loopback(self):
        client = self.new_cenrs_client("127.0.0.1")
        self.assertEqual(client.local_ip(), "127.0.0.1")
        self.register_and_wait(client, "Alice")
        self.assertEqual(self.saved_state()["Alice"]["ip"], "127.0.0.1")

    # reaching the server through the LAN IP: the client registers with that IP, not 127.0.0.1
    def test_server_by_lan_ip_registers_lan_ip(self):
        ip = lan_ip()
        if ip is None:
            self.skipTest("no network interface besides loopback")
        client = self.new_cenrs_client(ip)
        self.assertEqual(client.local_ip(), ip)
        self.register_and_wait(client, "Bob")
        self.assertEqual(self.saved_state()["Bob"]["ip"], ip)


# =============================== TEST SERVER STARTUP ===============================
class TestServerStartup(ServerTestCase):

    # a second server on a port already in use exits with a short explanation instead of a traceback
    def test_port_in_use_gives_clear_message(self):
        result = subprocess.run(
            [sys.executable, "-m", "server.emergency_server", str(SERVER[1]), "second.json"],
            cwd=self.folder, env={**os.environ, "PYTHONPATH": REPO},
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"UDP port {SERVER[1]} on 127.0.0.1 is not available", result.stderr)
        self.assertIn("start the server on another port", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
