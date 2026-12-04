import hashlib
import tempfile
import threading
import unittest
from pathlib import Path

from client.peer_file_server import PeerFileServer
from shared.tcp import TCPConnection, ConnectionClosedError


class TestPeerFileServer(unittest.TestCase):
    """Test the publisher peer file server over TCP."""


    def setUp(self):
        """Set up the test environment."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

        self.content = b"Hello from the CENRS publisher!\n"
        self.filename = "evacuation_map.pdf"
        (self.folder / self.filename).write_bytes(self.content)
        self.checksum = hashlib.sha256(self.content).hexdigest()

        self.server = PeerFileServer(0, folder=self.folder)
        self.server.authorize_attachment("INC102", self.filename)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.port = self.server.tcp_port


    def request(self, incident_id, filename, rq=94, msg_type="GET_ATTACHMENT",
                subscriber="Alice", timeout=2.0):
        """Open a TCP connection and send a GET_ATTACHMENT request."""
        tcp = TCPConnection.connect("127.0.0.1", self.port, timeout=timeout)
        self.addCleanup(tcp.close)
        tcp.send_message(msg_type, rq, {
            "Subscriber_Name": subscriber,
            "Incident_ID": incident_id,
            "File_Name": filename,
        })
        return tcp


    def test_attach_data_then_ok(self):
        """Test: peer server sends attachment and client replies with ATTACH_OK message."""
        tcp = self.request("INC102", self.filename, rq=94)

        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_DATA")
        self.assertEqual(reply["rq"], 94)
        self.assertEqual(reply["data"]["Incident_ID"], "INC102")
        self.assertEqual(reply["data"]["File_Name"], self.filename)
        self.assertEqual(reply["data"]["File_Size"], len(self.content))
        self.assertEqual(reply["data"]["Checksum"], self.checksum)

        payload = tcp.recv_exact(reply["data"]["File_Size"])
        self.assertEqual(payload, self.content)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), self.checksum)

        tcp.send_message("ATTACH_OK", 94, {
            "Incident_ID": "INC102",
            "File_Name": self.filename,
        })


    def test_subscriber_can_send_checksum_error(self):
        """Test: after receiving the data, the subscriber can send ATTACH_ERROR (Checksum_Mismatch) on the same connection."""
        # subscriber still replies on the same connection after a bad checksum
        tcp = self.request("INC102", self.filename, rq=95)

        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_DATA")
        tcp.recv_exact(reply["data"]["File_Size"])

        tcp.send_message("ATTACH_ERROR", 95, {
            "Incident_ID": "INC102",
            "File_Name": self.filename,
            "Reason": "Checksum_Mismatch",
        })


    def test_unknown_incident_or_file(self):
        """Test: peer server sends ATTACH_ERROR message if unknown incident or file."""
        tcp = self.request("INC999", self.filename, rq=96)
        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_ERROR")
        self.assertEqual(reply["rq"], 96)
        self.assertEqual(reply["data"]["Reason"], "Unknown_Incident_Or_File")


    def test_wrong_filename_for_incident(self):
        """Test: peer server sends ATTACH_ERROR message if wrong filename for incident."""
        tcp = self.request("INC102", "other.pdf", rq=97)
        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_ERROR")
        self.assertEqual(reply["data"]["Reason"], "Unknown_Incident_Or_File")


    def test_file_not_found(self):
        """Test: peer server sends ATTACH_ERROR message if file not found."""
        self.server.authorize_attachment("INC200", "missing.pdf")
        tcp = self.request("INC200", "missing.pdf", rq=98)
        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_ERROR")
        self.assertEqual(reply["data"]["Reason"], "File_Not_Found")


    def test_revoked_attachment_is_denied(self):
        """Test: peer server sends ATTACH_ERROR message if incident has already closed."""
        self.server.revoke_attachment("INC102")
        tcp = self.request("INC102", self.filename, rq=99)
        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_ERROR")
        self.assertEqual(reply["data"]["Reason"], "Unknown_Incident_Or_File")


    def test_path_traversal_rejected(self):
        """Test: peer server sends ATTACH_ERROR message if the file name tries to leave the shared folder."""
        tcp = self.request("INC102", "../secret.txt", rq=100)
        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_ERROR")
        self.assertEqual(reply["data"]["Reason"], "Invalid_Request")


    def test_invalid_message_type(self):
        """Test: peer server sends ATTACH_ERROR message if invalid message type."""
        tcp = self.request("INC102", self.filename, rq=101, msg_type="ATTACH_REQ")
        reply = tcp.recv_message()
        self.assertEqual(reply["type"], "ATTACH_ERROR")
        self.assertEqual(reply["data"]["Reason"], "Invalid_Request")


    def start_simulating(self, file_error):
        """Replace the server from setUp with one that sends bad files (--simulate-file-error)."""
        self.server.stop()
        self.server = PeerFileServer(0, folder=self.folder, file_error=file_error)
        self.server.authorize_attachment("INC102", self.filename)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.port = self.server.tcp_port


    def test_simulated_corrupt_file(self):
        """Test: with file_error="corrupt", the header is correct but the bytes no longer match the checksum."""
        self.start_simulating("corrupt")
        tcp = self.request("INC102", self.filename)

        reply = tcp.recv_message()
        self.assertEqual(reply["data"]["File_Size"], len(self.content))
        self.assertEqual(reply["data"]["Checksum"], self.checksum)
        payload = tcp.recv_exact(reply["data"]["File_Size"])
        self.assertNotEqual(hashlib.sha256(payload).hexdigest(), self.checksum)


    def test_simulated_incomplete_transfer(self):
        """Test: with file_error="incomplete", the connection closes before File_Size bytes arrive."""
        self.start_simulating("incomplete")
        tcp = self.request("INC102", self.filename)

        reply = tcp.recv_message()
        self.assertEqual(reply["data"]["File_Size"], len(self.content))
        with self.assertRaises(ConnectionClosedError):
            tcp.recv_exact(reply["data"]["File_Size"])


    def test_concurrent_subscribers(self):
        """Test: peer server serves multiple TCP clients without blocking each other."""

        errors = []
        barrier = threading.Barrier(4)

        def worker(rq):
            try:
                barrier.wait(timeout=2.0)
                with TCPConnection.connect("127.0.0.1", self.port, timeout=3.0) as tcp:
                    tcp.send_message("GET_ATTACHMENT", rq, {
                        "Subscriber_Name": f"Sub{rq}",
                        "Incident_ID": "INC102",
                        "File_Name": self.filename,
                    })
                    reply = tcp.recv_message()
                    self.assertEqual(reply["type"], "ATTACH_DATA")
                    self.assertEqual(reply["rq"], rq)
                    payload = tcp.recv_exact(reply["data"]["File_Size"])
                    self.assertEqual(payload, self.content)
                    self.assertEqual(reply["data"]["Checksum"], self.checksum)
                    tcp.send_message("ATTACH_OK", rq, {
                        "Incident_ID": "INC102",
                        "File_Name": self.filename,
                    })
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(200 + i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
            self.assertFalse(t.is_alive())

        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
