import os
import socket
import threading
import hashlib
from pathlib import Path

from shared.protocol import MalformedMessageError
from shared.tcp import TCPConnection, ConnectionClosedError, MAX_FILE_SIZE


class PeerFileServer:

    def __init__(self, tcp_port, folder="shared_files"):
        self.tcp_port = tcp_port
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True)

        self.sock = None
        self.incident_files = {}
        self.lock = threading.Lock()

    def accept_clients(self):
        """Handle each subscriber in a new thread."""

        if self.sock is None:
            return

        while True:
            try:
                conn, addr = self.sock.accept()
            except OSError:
                break

            threading.Thread(
                target=self.handle_client,
                args=(conn,),
                daemon=True
            ).start()

    def authorize_attachment(self, incident_id, filename):
        """Store which file belongs to each incident."""
        with self.lock:
            self.incident_files[incident_id] = filename

    def revoke_attachment(self, incident_id):
        """Remove an attachment when its incident closes."""
        with self.lock:
            self.incident_files.pop(incident_id, None)

    def start(self):
        """Start TCP listener."""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # On Windows, SO_REUSEADDR lets a second socket bind a port that is already in use,
        # so two publishers could share one TCP port without an error (same rule as the server)
        if os.name != "nt":
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", self.tcp_port))
        self.sock.listen()
        # port 0 lets the OS pick a free port (useful for tests)
        self.tcp_port = self.sock.getsockname()[1]

        print(f"File server listening on TCP port {self.tcp_port}")

        threading.Thread(
            target=self.accept_clients,
            daemon=True
        ).start()

    def send_error(self, tcp, rq, incident_id, filename, reason):
        tcp.send_message("ATTACH_ERROR", rq, {
            "Incident_ID": incident_id,
            "File_Name": filename,
            "Reason": reason
        })

    def handle_client(self, conn):
        """Receive a file request and send the attachment."""

        with TCPConnection(conn) as tcp:
            try:
                msg = tcp.recv_message()

                rq = msg["rq"]
                data = msg["data"]

                incident_id = data.get("Incident_ID")
                filename = data.get("File_Name")

                if msg["type"] != "GET_ATTACHMENT":
                    self.send_error(
                        tcp, rq, incident_id, filename,
                        "Invalid_Request"
                    )
                    return

                if (
                    not isinstance(incident_id, str)
                    or not incident_id
                    or not isinstance(filename, str)
                    or not filename
                    or Path(filename).name != filename
                    or "/" in filename
                    or "\\" in filename
                ):
                    self.send_error(
                        tcp, rq, incident_id, filename,
                        "Invalid_Request"
                    )
                    return

                # Check that this file belongs to the incident
                with self.lock:
                    authorized = self.incident_files.get(incident_id) == filename
                if not authorized:
                    self.send_error(
                        tcp, rq, incident_id, filename,
                        "Unknown_Incident_Or_File"
                    )
                    return

                path = self.folder / filename

                if not path.is_file():
                    self.send_error(
                        tcp, rq, incident_id, filename,
                        "File_Not_Found"
                    )
                    return

                with open(path, "rb") as file:
                    content = file.read(MAX_FILE_SIZE + 1)

                if len(content) > MAX_FILE_SIZE:
                    self.send_error(
                        tcp, rq, incident_id, filename,
                        "File_Too_Large"
                    )
                    return

                checksum = hashlib.sha256(content).hexdigest()

                # Header first, followed by binary file contents
                tcp.send_message("ATTACH_DATA", rq, {
                    "Incident_ID": incident_id,
                    "File_Name": filename,
                    "File_Size": len(content),
                    "Checksum": checksum
                })

                tcp.send_bytes(content)
                print(f"Sent file: {filename}")

                # Read the subscriber's confirmation
                reply = tcp.recv_message()

                if (
                    reply["rq"] != rq
                    or reply["data"].get("Incident_ID") != incident_id
                    or reply["data"].get("File_Name") != filename
                ):
                    print("Invalid attachment confirmation.")
                    return

                if reply["type"] == "ATTACH_OK":
                    print(f"Subscriber confirmed: {filename}")

                elif reply["type"] == "ATTACH_ERROR":
                    print(
                        "Subscriber reported error:",
                        reply["data"].get("Reason")
                    )

            except (OSError, ValueError, ConnectionError, ConnectionClosedError, MalformedMessageError) as e:
                print("File transfer error:", e)

    def stop(self):
        """Stop accepting connections."""
        if self.sock is not None:
            self.sock.close()
            self.sock = None
