import logging
import os
import socket
import threading
import hashlib
from pathlib import Path

from shared.protocol import MalformedMessageError
from shared.tcp import TCPConnection, ConnectionClosedError, MAX_FILE_SIZE
from shared.logger import log_recv, log_send


class PeerFileServer:

    def __init__(self, tcp_port, folder="shared_files", log=None, file_error=None):
        self.tcp_port = tcp_port
        # for the demo: "corrupt" changes one byte after the checksum is computed,
        # "incomplete" sends half of File_Size bytes and closes the connection
        self.file_error = file_error
        # the client passes its own logger, so transfers appear in logs/client_<port>.log
        self.log = log or logging.getLogger("peer_file_server")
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
                args=(conn, addr),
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

        simulating = f" (simulating {self.file_error} files)" if self.file_error else ""
        self.log.info(f"File server listening on TCP port {self.tcp_port}{simulating}")

        threading.Thread(
            target=self.accept_clients,
            daemon=True
        ).start()

    def send_error(self, tcp, addr, rq, incident_id, filename, reason):
        payload = {
            "Incident_ID": incident_id,
            "File_Name": filename,
            "Reason": reason
        }
        tcp.send_message("ATTACH_ERROR", rq, payload)
        log_send(self.log, addr, "ATTACH_ERROR", rq, payload, tcp=True)

    def handle_client(self, conn, addr):
        """Receive a file request and send the attachment."""

        with TCPConnection(conn) as tcp:
            try:
                msg = tcp.recv_message()
                log_recv(self.log, addr, msg["type"], msg["rq"], msg["data"], tcp=True)

                rq = msg["rq"]
                data = msg["data"]

                incident_id = data.get("Incident_ID")
                filename = data.get("File_Name")

                if msg["type"] != "GET_ATTACHMENT":
                    self.send_error(
                        tcp, addr, rq, incident_id, filename,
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
                        tcp, addr, rq, incident_id, filename,
                        "Invalid_Request"
                    )
                    return

                # Check that this file belongs to the incident
                with self.lock:
                    authorized = self.incident_files.get(incident_id) == filename
                if not authorized:
                    self.send_error(
                        tcp, addr, rq, incident_id, filename,
                        "Unknown_Incident_Or_File"
                    )
                    return

                path = self.folder / filename

                if not path.is_file():
                    self.send_error(
                        tcp, addr, rq, incident_id, filename,
                        "File_Not_Found"
                    )
                    return

                with open(path, "rb") as file:
                    content = file.read(MAX_FILE_SIZE + 1)

                if len(content) > MAX_FILE_SIZE:
                    self.send_error(
                        tcp, addr, rq, incident_id, filename,
                        "File_Too_Large"
                    )
                    return

                checksum = hashlib.sha256(content).hexdigest()

                # Header first, followed by binary file contents
                header = {
                    "Incident_ID": incident_id,
                    "File_Name": filename,
                    "File_Size": len(content),
                    "Checksum": checksum
                }
                tcp.send_message("ATTACH_DATA", rq, header)
                log_send(self.log, addr, "ATTACH_DATA", rq, header, tcp=True)

                if self.file_error == "corrupt" and content:
                    content = bytes([content[0] ^ 0xFF]) + content[1:]
                    self.log.warning(f"SIMULATED corrupt file: changed the first byte of {filename} after computing its checksum")

                if self.file_error == "incomplete":
                    self.log.warning(f"SIMULATED incomplete transfer: sending {len(content) // 2} of {len(content)} bytes of {filename}, then closing")
                    tcp.send_bytes(content[:len(content) // 2])
                    conn.shutdown(socket.SHUT_WR)  # no more bytes will come, but we can still read the subscriber's ATTACH_ERROR
                else:
                    tcp.send_bytes(content)
                    self.log.info(f"Sent file: {filename}")

                # Read the subscriber's confirmation
                reply = tcp.recv_message()
                log_recv(self.log, addr, reply["type"], reply["rq"], reply["data"], tcp=True)

                if (
                    reply["rq"] != rq
                    or reply["data"].get("Incident_ID") != incident_id
                    or reply["data"].get("File_Name") != filename
                ):
                    self.log.warning(f"[TCP {addr}] Invalid attachment confirmation.")
                    return

                if reply["type"] == "ATTACH_OK":
                    self.log.info(f"Subscriber confirmed: {filename}")

                elif reply["type"] == "ATTACH_ERROR":
                    self.log.warning(f"Subscriber reported error: {reply['data'].get('Reason')}")

            except (OSError, ValueError, ConnectionError, ConnectionClosedError, MalformedMessageError) as e:
                self.log.error(f"[TCP {addr}] File transfer error: {e}")

    def stop(self):
        """Stop accepting connections."""
        if self.sock is not None:
            try:
                # On Linux and macOS, close() alone does not wake the thread blocked in accept(), so the
                # port stays open and files are still served. shutdown() wakes it. (Windows raises here: ignore.)
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
            self.sock = None
