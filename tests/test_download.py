import contextlib
import hashlib
import io
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from client.client_app import CENRSClient
from client.peer_file_server import PeerFileServer
from shared.tcp import TCPConnection
from tests.helpers import SERVER, ServerTestCase


def free_tcp_port():
    """Find a free TCP port on the local machine"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class TestDownloadAttachment(ServerTestCase):
    """Test: ATTACH_REQ → peer GET_ATTACHMENT → file on disk locally."""

    def setUp(self):
        """Set up the test environment"""
        super().setUp()
        # PeerFileServer uses shared_files/, client writes downloads/ + logs/
        self._old_cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, self._old_cwd)


    def _close_client_log(self, client):
        """Close the client log handlers"""
        for handler in client.log.handlers[:]:
            handler.close()
            client.log.removeHandler(handler)


    def _make_subscriber(self, name="Alice"):
        """Make a new subscriber client"""
        client = CENRSClient(
            server_port=SERVER[1],
            profile_path=f"{name}.json",
        )
        self.addCleanup(client.sock.close)
        self.addCleanup(self._close_client_log, client)
        client.start()
        client.register(name, "SUBSCRIBER", 0)
        for _ in range(30):
            if client.name == name:
                break
            time.sleep(0.1)
        self.assertEqual(client.name, name)
        return client


    def _publish_with_file(self, filename, content, tcp_port=None):
        """Publish an alert with a file attachment"""
        os.makedirs("shared_files", exist_ok=True) # create shared_files directory if it doesn't exist
        with open(os.path.join("shared_files", filename), "wb") as f: # mode "wb": write binary file
            f.write(content)

        if tcp_port is None:
            tcp_port = free_tcp_port() # find a free TCP port on the local machine

        peer = PeerFileServer(tcp_port) # create a new PeerFileServer
        peer.start() # start the PeerFileServer
        self.addCleanup(peer.stop)

        publisher = self.new_client() # create a new publisher client
        self.assertEqual( # register the publisher client with the server
            self.register(publisher, "CampusSecurity", "PUBLISHER", tcp_port=tcp_port)["type"],
            "REGISTERED",
        )
        reply = self.request( # send a PUBLISH_ALERT request to the server
            publisher,
            "PUBLISH_ALERT",
            10,
            {
                "Category": "FIRE",
                "Location": "HALL",
                "Severity": "WARNING",
                "Title": "Fire alarm",
                "Description": "Leave the building",
                "Attachment": filename,
            },
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]
        peer.authorize_attachment(incident_id, filename)
        return incident_id, tcp_port, peer


    def test_subscriber_downloads_file(self):
        """Test: subscriber downloads a file attachment successfully"""
        # publish an alert with a file attachment
        content = b"evacuation map bytes\n"
        incident_id, _, _ = self._publish_with_file("map.txt", content) 
        
        # make a new subscriber client
        subscriber = self._make_subscriber()
        
        with contextlib.redirect_stdout(io.StringIO()) as out: # redirect stdout to a StringIO object
            result = subscriber.download_attachment(incident_id, "map.txt")

        path = os.path.join("downloads", "map.txt")
        self.assertEqual(result, path)  # the GUI shows where the file was saved
        self.assertEqual(subscriber.download_errors, {})
        self.assertTrue(os.path.isfile(path), out.getvalue())
        with open(path, "rb") as f:
            self.assertEqual(f.read(), content)
        self.assertIn("Downloaded attachment", out.getvalue())


    def test_must_register_first(self):
        """Test: subscriber must register first"""
        client = CENRSClient(server_port=SERVER[1], profile_path="nobody.json")
        self.addCleanup(client.sock.close)
        self.addCleanup(self._close_client_log, client)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            client.download_attachment("INC001", "map.txt")
        self.assertIn("You must register first", out.getvalue())


    def test_publisher_role_cannot_download(self):
        """Test: publisher role cannot download a file attachment"""
        client = CENRSClient(server_port=SERVER[1], profile_path="bob.json")
        self.addCleanup(client.sock.close)
        self.addCleanup(self._close_client_log, client)
        client.name = "Bob"
        client.role = "PUBLISHER"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            client.download_attachment("INC001", "map.txt")
        self.assertIn("You must be a subscriber", out.getvalue())


    def test_attach_denied_unknown_incident_id(self):
        """Test: subscriber cannot download a file attachment with an unknown incident ID"""
        subscriber = self._make_subscriber()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = subscriber.download_attachment("INC999999", "map.txt")
        self.assertIn("Attachment denied", out.getvalue())
        self.assertIn("Unknown_Incident", out.getvalue())
        self.assertIsNone(result)
        self.assertEqual(subscriber.download_errors[("INC999999", "map.txt")], "Unknown_Incident")  # shown by the GUI


    def test_attach_denied_file_name_mismatch(self):
        """Test: subscriber cannot download a file attachment with a file name mismatch"""
        content = b"real attachment\n"
        incident_id, _, _ = self._publish_with_file("map.txt", content)
        subscriber = self._make_subscriber()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            subscriber.download_attachment(incident_id, "wrong.pdf")
        text = out.getvalue()
        self.assertIn("Attachment denied", text)
        self.assertIn("File_Mismatch", text)


    def test_connection_refused_retries(self):
        """Test: subscriber retries 3 timesto download a file attachment when the connection is refused"""
        publisher_port = free_tcp_port()
        publisher = self.new_client()
        self.register(publisher, "CampusSecurity", "PUBLISHER", tcp_port=publisher_port)
        reply = self.request( # send a PUBLISH_ALERT request to the server
            publisher,
            "PUBLISH_ALERT",
            10,
            {
                "Category": "FIRE",
                "Location": "HALL",
                "Severity": "WARNING",
                "Title": "Fire alarm",
                "Description": "Leave the building",
                "Attachment": "map.txt",
            },
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]

        subscriber = self._make_subscriber()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            subscriber.download_attachment(incident_id, "map.txt")
        text = out.getvalue()
        self.assertIn("attempt 1/3", text)
        self.assertIn("attempt 2/3", text)
        self.assertIn("attempt 3/3", text)
        self.assertIn("failed after 3 attempts", text)


    def test_checksum_mismatch_retries(self):
        """Test: subscriber retries 3 times when the publisher's checksum does not match the bytes."""
        content = b"evacuation map bytes\n"
        incident_id, _, _ = self._publish_with_file("map.txt", content)

        real_send = TCPConnection.send_message

        def corrupt_checksum(self, msg_type, rq_num, payload=None):
            if msg_type == "ATTACH_DATA" and payload is not None:
                payload = dict(payload)
                payload["Checksum"] = "0" * 64
            return real_send(self, msg_type, rq_num, payload)

        subscriber = self._make_subscriber()
        with mock.patch.object(TCPConnection, "send_message", corrupt_checksum):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                subscriber.download_attachment(incident_id, "map.txt")

        text = out.getvalue()
        self.assertIn("Checksum_Mismatch", text)
        self.assertEqual(subscriber.download_errors[(incident_id, "map.txt")], "Checksum_Mismatch")
        self.assertIn("attempt 1/3", text)
        self.assertIn("attempt 2/3", text)
        self.assertIn("attempt 3/3", text)
        self.assertIn("failed after 3 attempts", text)
        self.assertFalse(os.path.isfile(os.path.join("downloads", "map.txt")))


    def test_incomplete_transfer_retries(self):
        """Test: subscriber retries 3 times when the publisher closes the connection before all file bytes arrive."""
        content = b"0123456789ABCDEF" # 16 bytes file content
        filename = "partial.txt"
        tcp_port = free_tcp_port()

        ready = threading.Event()
        stop = threading.Event()

        def fake_publisher():
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", tcp_port))
            srv.listen(5)
            srv.settimeout(1.0)
            ready.set()
            while not stop.is_set():
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    with TCPConnection(conn, timeout=2.0) as tcp:
                        req = tcp.recv_message()
                        rq = req["rq"]
                        data = req["data"]
                        tcp.send_message("ATTACH_DATA", rq, {
                            "Incident_ID": data.get("Incident_ID"),
                            "File_Name": data.get("File_Name"),
                            "File_Size": len(content),
                            "Checksum": hashlib.sha256(content).hexdigest(),
                        })
                        # send only half the file, then drop the connection
                        tcp.send_bytes(content[: len(content) // 2])
                except (OSError, Exception):
                    pass
            srv.close()

        thread = threading.Thread(target=fake_publisher, daemon=True)
        thread.start()
        self.addCleanup(stop.set)
        self.assertTrue(ready.wait(timeout=2))

        publisher = self.new_client()
        self.register(publisher, "CampusSecurity", "PUBLISHER", tcp_port=tcp_port)
        reply = self.request(
            publisher,
            "PUBLISH_ALERT",
            10,
            {
                "Category": "FIRE",
                "Location": "HALL",
                "Severity": "WARNING",
                "Title": "Fire alarm",
                "Description": "Leave the building",
                "Attachment": filename,
            },
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]

        subscriber = self._make_subscriber()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            subscriber.download_attachment(incident_id, filename)
        text = out.getvalue()
        self.assertIn("Incomplete_Transfer", text)
        self.assertIn("attempt 1/3", text)
        self.assertIn("attempt 3/3", text)
        self.assertIn("failed after 3 attempts", text)
        self.assertFalse(os.path.isfile(os.path.join("downloads", filename)))


    def test_peer_file_not_found_retries(self):
        """Test: subscriber retries 3 times when the file is missing from shared_files/."""
        content = b"will be deleted\n"
        incident_id, _, peer = self._publish_with_file("gone.txt", content)
        os.remove(os.path.join("shared_files", "gone.txt"))

        subscriber = self._make_subscriber()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            subscriber.download_attachment(incident_id, "gone.txt")
        text = out.getvalue()
        self.assertIn("File_Not_Found", text)
        self.assertIn("attempt 1/3", text)
        self.assertIn("attempt 3/3", text)
        self.assertIn("failed after 3 attempts", text)

    def test_publisher_restart_restores_authorized_attachments(self):
        """Test: profile restore rebuilds incident_files so downloads still work after publisher restart."""
        content = b"still served after restart\n"
        filename = "map.txt"
        os.makedirs("shared_files", exist_ok=True)
        with open(os.path.join("shared_files", filename), "wb") as f:
            f.write(content)

        tcp_port = free_tcp_port()
        publisher = self.new_client()
        self.assertEqual(
            self.register(publisher, "CampusSecurity", "PUBLISHER", tcp_port=tcp_port)["type"],
            "REGISTERED",
        )
        reply = self.request(
            publisher,
            "PUBLISH_ALERT",
            10,
            {
                "Category": "FIRE",
                "Location": "HALL",
                "Severity": "WARNING",
                "Title": "Fire alarm",
                "Description": "Leave the building",
                "Attachment": filename,
            },
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]

        # Simulate a publisher client that saved attachments, then restarted its PeerFileServer
        client = CENRSClient(server_port=SERVER[1], profile_path="publisher.json")
        self.addCleanup(client.sock.close)
        self.addCleanup(self._close_client_log, client)
        client.name = "CampusSecurity"
        client.role = "PUBLISHER"
        client.tcp_port = tcp_port
        client.authorized_attachments = {incident_id: filename}
        client.save_profile()
        client._start_peer_file_server()
        self.addCleanup(lambda: client.peer_file_server and client.peer_file_server.stop())

        # Restart peer server the same way profile restore does
        client.peer_file_server.stop()
        client.peer_file_server = None
        client._start_peer_file_server()

        with client.peer_file_server.lock:
            self.assertEqual(
                client.peer_file_server.incident_files.get(incident_id),
                filename,
            )

        subscriber = self._make_subscriber()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            subscriber.download_attachment(incident_id, filename)
        path = os.path.join("downloads", filename)
        self.assertTrue(os.path.isfile(path), out.getvalue())
        with open(path, "rb") as f:
            self.assertEqual(f.read(), content)



class TestPeerFileServerPort(unittest.TestCase):
    """two publishers cannot listen on the same TCP port (SO_REUSEADDR allows this on Windows)."""

    def test_second_server_on_same_port_fails(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name) # PeerFileServer creates shared_files/ in the current folder

        port = free_tcp_port()
        first = PeerFileServer(port)
        first.start()
        self.addCleanup(first.stop)

        second = PeerFileServer(port)
        self.addCleanup(second.stop)
        with self.assertRaises(OSError):
            second.start()


if __name__ == "__main__":
    unittest.main()
