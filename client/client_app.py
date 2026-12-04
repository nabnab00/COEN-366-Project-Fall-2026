import socket
import threading
import time
import os, json, sys
import argparse
import hashlib
from shared.protocol import MalformedMessageError, ProtocolMessage
from shared.constants import RQGenerator, Role
from shared.logger import get_logger, log_recv, log_send
from shared.tcp import TCPConnection, ConnectionClosedError
from client.commands import run_menu_commands
from client.peer_file_server import PeerFileServer

PROFILE_DIR = "profiles/" # where each client saves its profile, and loads it on restart

class CENRSClient:

    def __init__(self, server_host='127.0.0.1', server_port=5000, local_port=0, profile_path="client_profile.json", server_tcp_port=None, file_error=None):
        self.server_addr = (server_host, server_port)
        self.server_tcp_addr = (server_host, server_port if server_tcp_port is None else server_tcp_port)
        self.profile_path = PROFILE_DIR + profile_path
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.peer_file_server = None
        self.tcp_port = 0
        self.file_error = file_error      # None, "corrupt" or "incomplete": passed to the publisher's file server

        try:
            self.sock.bind(('', local_port))
        except OSError:
            raise SystemExit(f"UDP port {local_port} is already in use. Choose another port.")

        self.local_udp_port = self.sock.getsockname()[1]
        self.log = get_logger(f"CLIENT:{self.local_udp_port}", f"logs/client_{self.local_udp_port}.log")
        self.rq_gen = RQGenerator()

        self.name = None
        self.role = None
        self.subscriptions = set()   # subscribed (location, category) pairs
        self.pending = {}                 # rq_num -> (msg_type, payload) of requests waiting for a server reply
        self.lock = threading.Lock()      # guards subscriptions and pending lists
        self.attach_replies = {}          # rq_num -> ATTACH_INFO / ATTACH_DENIED message received from server
        self.attach_events = {}           # rq_num -> threading.Event (wakes download_attachment)
        self.authorized_attachments = {}  # Incident_ID -> File_Name (survives publisher restart via profile)
        self.download_errors = {}         # (Incident_ID, File_Name) -> why the last download failed (shown by the GUI)
        self.log.info(f"Client initialized. Listening on UDP port {self.local_udp_port}")
        self.seen_alerts = set()
        self.listeners = []               # functions called as listener(msg, request) after each server message (used by the GUI)


    def listen_for_alerts(self):
        """Background thread to continuously listen for server responses and alerts."""
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
            except OSError as e:
                try:
                    closed = self.sock.fileno() == -1 # check if socket is closed
                except OSError:
                    closed = True # if error, assume socket is closed
                if closed:
                    break # socket closed, so stop the thread
                self.log.error(f"Socket error while receiving data: {e}")
                continue

            try:
                msg = ProtocolMessage.decode(data)
            except MalformedMessageError as e:
                self.log.warning(f"[{addr[0]}:{addr[1]}] MALFORMED ({e}) raw={data[:200]!r}")
                continue

            log_recv(self.log, addr, msg['type'], msg['rq'], msg['data'])
            try:
                self.handle_incoming_message(msg)
            except Exception:
                self.log.exception(f"Handler for {msg['type']} (RQ: {msg['rq']}) crashed.")


    def handle_incoming_message(self, msg: dict):
        """Routes an incoming message to the right handler based on its type."""
        msg_type = msg["type"]
        with self.lock:
            request = self.pending.get(msg["rq"])  # the (msg_type, payload) this reply answers, if any
        try:
            self._dispatch(msg, msg_type)
        finally:
            for listener in list(self.listeners):
                try:
                    listener(msg, request)
                except Exception:
                    self.log.exception(f"Listener failed for {msg_type} (RQ: {msg['rq']})")

    def _dispatch(self, msg: dict, msg_type: str):
        if msg_type in ("REGISTERED", "REGISTER-DENIED", "DE-REGISTERED", "DEREGISTER-DENIED"):
            self.handle_registration_reply(msg)
        elif msg_type in ("SUBSCRIBED", "SUBSCRIPTION-DENIED", "UNSUBSCRIBED", "UNSUBSCRIPTION-DENIED"):
            self.handle_subscription_reply(msg)
        elif msg_type in ("ALERT", "ALERT_UPDATE", "ALL_CLEAR"):
            self.handle_alert(msg)
        elif msg_type in ("ALERT_ACCEPTED","ALERT_DENIED","ALERT_UPDATED","ALERT_CLOSED","STATUS_RECORDED","STATUS_REJECTED"):
            self.handle_incident_reply(msg)
        elif msg_type in ("ATTACH_INFO", "ATTACH_DENIED"):
            self.handle_attach_reply(msg)
        else:
            self.log.warning(f"Unknown message type: {msg_type!r} (RQ: {msg['rq']}), ignored.")

    def handle_alert(self, msg: dict):
        msg_type = msg["type"]
        data = msg["data"]

        incident_id = data.get("Incident_ID")
        version = data.get("Version")
        if incident_id is None or version is None:
            self.log.warning(f"{msg_type} (RQ: {msg['rq']}) has no Incident_ID or Version, ignored.")
            return

        severity = data.get("Severity")

        # send ALERT_ACK before displaying
        if severity == "CRITICAL" or msg_type == "ALL_CLEAR":
            self.send_alert_ack(msg["rq"], incident_id, version)

        alert_key = (incident_id, version)

        with self.lock:
            duplicate = alert_key in self.seen_alerts

            if not duplicate:
                self.seen_alerts.add(alert_key)

        if duplicate:
            self.log.info(f"Duplicate {msg_type} {incident_id} v{version} (RQ: {msg['rq']}), not shown again.")

        if not duplicate:

            if msg_type == "ALERT":
                print("\n===== EMERGENCY ALERT =====")
                print("Incident ID:", incident_id)
                print("Version:", version)
                print("Category:", data.get("Category"))
                print("Location:", data.get("Location"))
                print("Severity:", severity)
                print("Title:", data.get("Title"))
                print("Description:", data.get("Description"))
                print("Attachment:", data.get("Attachment"))

            elif msg_type == "ALERT_UPDATE":
                print("\n===== ALERT UPDATE =====")
                print("Incident ID:", incident_id)
                print("Version:", version)
                print("Severity:", severity)
                print("Title:", data.get("Title"))
                print("Description:", data.get("Description"))

            elif msg_type == "ALL_CLEAR":
                print("\n===== ALL CLEAR =====")
                print("Incident ID:", incident_id)
                print("Version:", version)
                print("Message:", data.get("Message"))


    def send_alert_ack(self, rq_num, incident_id, version):

        payload = {
            "Incident_ID": incident_id,
            "Version": version,
            "Name": self.name
        }

        data = ProtocolMessage.encode(
            "ALERT_ACK",
            rq_num,
            payload
        )

        self.sock.sendto(data, self.server_addr)

        log_send(
        self.log,
        self.server_addr,
        "ALERT_ACK",
        rq_num,
        payload
        )

        print(f"Sent ALERT_ACK (RQ: {rq_num})")
        

    def handle_incident_reply(self, msg: dict):
        
        msg_type = msg["type"]
        rq_num = msg["rq"]
        data = msg["data"]

        with self.lock:
            pending_request = self.pending.pop(rq_num, None)

            if pending_request is None:
                print("No matching pending request.")
                return

        _, payload = pending_request

        if msg_type == "ALERT_ACCEPTED":
            print("Alert published successfully.")
            print("Incident ID:", data["Incident_ID"])
            attachment = payload.get("Attachment", "NONE")
            if attachment and attachment != "NONE":
                self.authorized_attachments[data["Incident_ID"]] = attachment
                if self.peer_file_server:
                    self.peer_file_server.authorize_attachment(data["Incident_ID"], attachment)
                self.save_profile()

        elif msg_type == "ALERT_UPDATED":
            print("Alert updated successfully.")
            print("Incident ID:", data["Incident_ID"])
            print("Version:", data["Version"])

        elif msg_type == "ALERT_CLOSED":
            print("Alert closed successfully.")
            print("Incident ID:", data["Incident_ID"])
            self.authorized_attachments.pop(data["Incident_ID"], None)
            if self.peer_file_server:
                self.peer_file_server.revoke_attachment(data["Incident_ID"])
            self.save_profile()

        elif msg_type == "STATUS_RECORDED":
            print("Status report recorded successfully.")

        else:
            print("Request denied:", data.get("Reason"))



    def handle_attach_reply(self, msg: dict):
        """Called by the listener thread when ATTACH_INFO or ATTACH_DENIED arrives."""
        rq_num = msg["rq"]
        with self.lock:
            event = self.attach_events.get(rq_num)
            if event is None: # nobody is waiting for this rq
                self.log.warning(f"Unexpected {msg['type']} (RQ: {rq_num}), ignoring.")
                return
            self.attach_replies[rq_num] = msg
            event.set()  # wake up download_attachment



    def _download_failed(self, incident_id, file_name, reason):
        """Remembers why a download failed, so the GUI can show it. Returns None, like a failed download."""
        with self.lock:
            self.download_errors[(incident_id, file_name)] = reason
        return None

    def download_attachment(self, incident_id, file_name):
        """Ask the server where the attachment file is (UDP), then download it from the publisher (TCP).
        Returns the path of the saved file, or None if the download failed (the reason is in download_errors)."""
        request_key = (incident_id, file_name)
        with self.lock:
            self.download_errors.pop(request_key, None)

        if self.name is None:
            print("You must register first.")
            return self._download_failed(*request_key, "Not_Registered")
        if self.role not in ("SUBSCRIBER", "BOTH"):
            print("You must be a subscriber to download attachments.")
            return self._download_failed(*request_key, "Unauthorized_Role")

        payload = {
            "Incident_ID": incident_id, 
            "File_Name": file_name
        }

        event = threading.Event() # event to wait for server reply
        
        # step 1: request attachment information from server

        with self.lock:
            rq_num = self.rq_gen.get_next()
            self.attach_events[rq_num] = event # register the event for this rq
            self.pending[rq_num] = ("ATTACH_REQ", payload) # store the request message for this rq
            data = ProtocolMessage.encode("ATTACH_REQ", rq_num, payload)
            try:
                self.sock.sendto(data, self.server_addr) # send request for attachment information to server
            except OSError as e:
                self.pending.pop(rq_num, None)
                self.attach_events.pop(rq_num, None)
                self.log.error(
                    f"SEND -> {self.server_addr[0]}:{self.server_addr[1]}  "
                    f"ATTACH_REQ rq={rq_num} FAILED: {e}"
                )
                print(f"Could not request attachment: {e}")
                return self._download_failed(*request_key, f"Could not reach the server ({e})")
        log_send(self.log, self.server_addr, "ATTACH_REQ", rq_num, payload) # log the request

        # Event.wait returns False on timeout (after waiting for 5 seconds)
        # wait may time out even if a late reply arrived in the same instant, so always check replies
        timed_out = not event.wait(timeout=5)

        # step 2: receive and check attachment information from server

        with self.lock:
            reply = self.attach_replies.pop(rq_num, None)
            self.attach_events.pop(rq_num, None)
            self.pending.pop(rq_num, None)

        if reply is None:
            if timed_out:
                print("No attachment information received (timeout).")
            else:
                print("No attachment information received.")
            return self._download_failed(*request_key, "No_Reply_From_Server")

        elif reply["type"] == "ATTACH_DENIED":
            print("Attachment denied:", reply["data"].get("Reason"))
            return self._download_failed(*request_key, reply["data"].get("Reason") or "Denied")

        elif reply["type"] != "ATTACH_INFO":
            print("Unexpected reply type:", reply["type"])
            return self._download_failed(*request_key, f"Unexpected reply {reply['type']}")

        ip_address = reply["data"].get("IP_Address")
        tcp_port = reply["data"].get("TCP_Port")
        file_name = reply["data"].get("File_Name")
        incident_id = reply["data"].get("Incident_ID", incident_id)
        peer_addr = (ip_address, tcp_port)

        if not ip_address or not isinstance(tcp_port, int) or isinstance(tcp_port, bool) or tcp_port <= 0:
            print("ATTACH_INFO is missing a valid publisher endpoint.")
            return self._download_failed(*request_key, "Publisher_Unavailable")

        # step 3: retry peer download attachment up to 3 times

        problem = None  # why the latest attempt failed
        for attempt in range(1, 4):
            print(f"Requesting download of attachment from {ip_address}:{tcp_port} (attempt {attempt}/3)...")
            try:
                with TCPConnection.connect(ip_address, tcp_port) as tcp:
                    peer_rq = self.rq_gen.get_next()
                    payload = {
                        "Subscriber_Name": self.name,
                        "Incident_ID": incident_id,
                        "File_Name": file_name,
                    }
                    tcp.send_message("GET_ATTACHMENT", peer_rq, payload)
                    log_send(self.log, peer_addr, "GET_ATTACHMENT", peer_rq, payload, tcp=True)

                    peer_reply = tcp.recv_message() # receive reply from publisher
                    log_recv(self.log, peer_addr, peer_reply["type"], peer_reply["rq"], peer_reply["data"], tcp=True)

                    if peer_reply["rq"] != peer_rq:
                        print("Unexpected RQ from publisher.")
                        problem = "Unexpected reply from the publisher"
                    elif peer_reply["type"] == "ATTACH_ERROR":
                        print("Attachment request denied:", peer_reply["data"].get("Reason"))
                        problem = peer_reply["data"].get("Reason") or "Denied by the publisher"
                    elif peer_reply["type"] != "ATTACH_DATA":
                        print("Unexpected reply type:", peer_reply["type"])
                        problem = f"Unexpected reply {peer_reply['type']}"
                    # if all checks pass, reply is ATTACH_DATA, so handle it
                    else:
                        path, problem = self.handle_attach_data(tcp, peer_reply, peer_addr)
                        if path:
                            return path  # success

            except (OSError, ConnectionClosedError, MalformedMessageError, ValueError, TypeError) as e:
                self.log.error(
                    f"Attachment download from {ip_address}:{tcp_port} "
                    f"attempt {attempt}/3 failed: {e}"
                )
                print(f"Could not download attachment: {e}")
                problem = f"Could not connect to the publisher ({e})"

            if attempt < 3:
                print("Retrying...")
                time.sleep(0.5)

        print("Attachment download failed after 3 attempts.")
        return self._download_failed(*request_key, problem or "Download_Failed")



    def handle_attach_data(self, tcp, reply: dict, peer_addr):
        """Read file bytes after receiving ATTACH_DATA, verify SHA-256 checksum, reply ATTACH_OK / ATTACH_ERROR.
        Returns (saved path, None) on success, or (None, reason) on failure."""
        rq_num = reply["rq"]
        data = reply["data"]
        incident_id = data.get("Incident_ID")
        file_name = data.get("File_Name")
        file_size = data.get("File_Size")
        checksum = data.get("Checksum")

        # function to send ATTACH_ERROR message to publisher
        def send_attach_error(reason):
            payload = {
                "Incident_ID": incident_id,
                "File_Name": file_name,
                "Reason": reason,
            }
            tcp.send_message("ATTACH_ERROR", rq_num, payload)
            log_send(self.log, peer_addr, "ATTACH_ERROR", rq_num, payload, tcp=True)
            print(f"Attachment error: {reason}")
        
        # receive file content bytes from publisher
        # recv_exact either returns exactly file_size bytes or raises ConnectionClosedError
        try:
            file_content = tcp.recv_exact(file_size)
        except ConnectionClosedError:
            # connection already dead, usually cannot deliver ATTACH_ERROR
            try:
                send_attach_error("Incomplete_Transfer")
            except (OSError, ConnectionClosedError):
                print("Attachment error: Incomplete_Transfer")
            return None, "Incomplete_Transfer"

        # verify the checksum using SHA-256 hash
        if hashlib.sha256(file_content).hexdigest() != checksum:
            send_attach_error("Checksum_Mismatch")
            return None, "Checksum_Mismatch"
        
        # check if file name is valid
        safe_name = os.path.basename(file_name or "")
        if not safe_name:
            send_attach_error("Invalid_Request")
            return None, "Invalid_Request"
        
        # save file content to downloads
        os.makedirs("downloads", exist_ok=True) # create downloads directory if it doesn't exist
        path = os.path.join("downloads", safe_name)
        with open(path, "wb") as f: # mode "wb": write binary file
            f.write(file_content) # write file content to downloads

        # send ATTACH_OK message to publisher
        ok_payload = {
            "Incident_ID": incident_id,
            "File_Name": safe_name,
        }
        tcp.send_message("ATTACH_OK", rq_num, ok_payload)
        log_send(self.log, peer_addr, "ATTACH_OK", rq_num, ok_payload, tcp=True)
        print(f"Downloaded attachment to {path}")
        return path, None



    def handle_registration_reply(self, msg: dict):
        """Handles registration-related replies from the server."""
        msg_type = msg["type"]
        rq_num = msg["rq"]

        with self.lock:
            pending_request = self.pending.get(rq_num)

            if pending_request is None:
                self.log.warning("No matching pending request.")
                return

            sent_type, payload = pending_request

            if sent_type == "REGISTER":
                valid_replies = ("REGISTERED", "REGISTER-DENIED")
            elif sent_type == "DE-REGISTER":
                valid_replies = ("DE-REGISTERED", "DEREGISTER-DENIED")
            else:
                valid_replies = ()

            if msg_type not in valid_replies:
                self.log.warning("Unexpected registration response.")
                return

            self.pending.pop(rq_num)

            if msg_type == "REGISTERED":
                self.name = payload["Name"]
                self.role = payload["Role"]
                self.tcp_port = payload.get("TCP_Port", 0) or 0
                # Replace refreshes IP/ports after a DHCP change; keep local subscriptions and attachments.
                if not payload.get("Replace"):
                    self.subscriptions.clear()
                    self.authorized_attachments.clear()
                self._start_peer_file_server()
                self.save_profile()
                if payload.get("Replace"):
                    print(f"Updated registration for {self.name} ({self.role}) at {self.local_ip()}:{self.local_udp_port}")
                else:
                    print(f"Registered successfully as {self.name} ({self.role})")
                print("Locations:", msg["data"].get("Location_List", []))
                print("Categories:", msg["data"].get("Category_List", []))

            elif msg_type == "REGISTER-DENIED":
                print("Registration denied:", msg["data"].get("Reason"))

            elif msg_type == "DE-REGISTERED":
                print(f"De-registration successful: {self.name}")
                self.delete_profile()
                self.name = None
                self.role = None
                self.tcp_port = 0
                self.subscriptions.clear()
                self.seen_alerts.clear()
                self.authorized_attachments.clear()

                if self.peer_file_server:
                    self.peer_file_server.stop()
                    self.peer_file_server = None

                self.pending = {
                    rq: request
                    for rq, request in self.pending.items()
                    if request[0] not in ("SUBSCRIBE", "UNSUBSCRIBE")
                }

            elif msg_type == "DEREGISTER-DENIED":
                print("De-registration denied:", msg["data"].get("Reason"))



    def handle_subscription_reply(self, msg: dict):
        """Updates the local subscription list once the server answers SUBSCRIBED/UNSUBSCRIBED."""
        msg_type = msg["type"]
        rq_num = msg["rq"]

        with self.lock:
            pending_request = self.pending.pop(rq_num, None)
            if pending_request is None:
                self.log.warning(f"Reply {msg_type} (RQ: {rq_num}) does not match any pending request, ignoring.")
                return

            sent_msg_type, payload = pending_request
            subscription = (payload["Location"], payload["Category"])
            error_reason = msg["data"].get("Reason")

            location, category = subscription

            if msg_type == "SUBSCRIBED":
                self.subscriptions.add(subscription)
                print(f"Subscribed to {location}/{category}.")
            elif msg_type == "UNSUBSCRIBED":
                self.subscriptions.discard(subscription)
                print(f"Unsubscribed from {location}/{category}.")
            elif error_reason == "Already_Subscribed":
                # Adding a duplicate item to a set still maintains one instance of it
                self.subscriptions.add(subscription)
                print(f"Already subscribed to {location}/{category}.")
            elif error_reason == "Not_Subscribed":
                self.subscriptions.discard(subscription)
                print(f"Not subscribed to {location}/{category}.")
            else:
                print(f"{sent_msg_type} {location}/{category} denied: {error_reason}")
                return

            self.save_profile()


    def send_message(self, msg_type: str, payload: dict, expect_reply: bool = True) -> int:
        """Encodes and sends a datagram to the server. If expect_reply, 
        stores the sent message so the reply can be matched by RQ#."""
        with self.lock:
            rq_num = self.rq_gen.get_next()
            data = ProtocolMessage.encode(msg_type, rq_num, payload)
            if expect_reply:
                self.pending[rq_num] = (msg_type, payload)
            try:
                self.sock.sendto(data, self.server_addr)
            except OSError as e:
                self.pending.pop(rq_num, None)
                self.log.error(f"SEND -> {self.server_addr[0]}:{self.server_addr[1]}  {msg_type} rq={rq_num} FAILED: {e}")
                raise
        log_send(self.log, self.server_addr, msg_type, rq_num, payload)
        return rq_num

    def local_ip(self):
        """The IP this machine uses to reach the server: 127.0.0.1 when the server is local, the LAN IP otherwise.
        The server checks REGISTER's IP against the packet's source address, and sends alerts to it."""
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(self.server_addr)  # UDP connect sends nothing: it only picks the route and source address
            return probe.getsockname()[0]
        except OSError as e:
            self.log.warning(f"Could not find the local IP used to reach {self.server_addr[0]} ({e}); using 127.0.0.1")
            return "127.0.0.1"
        finally:
            probe.close()

    def register(self, name: str, role: str, tcp_port: int = 0, replace: bool = False):

        if self.name is not None and not replace:
            print("Already registered.")
            return

        payload = {
            "Name": name.strip(),
            "Role": role.strip().upper(),
            "IP": self.local_ip(),
            "UDP_Port": self.local_udp_port,
            "TCP_Port": tcp_port
        }
        if replace:
            payload["Replace"] = True
        self.send_message("REGISTER", payload)

    def deregister(self):
        if self.name is None:
            print("You must register first.")
            return

        self.send_message("DE-REGISTER", {
            "Name": self.name
        })

    def subscribe(self, location: str, category: str):
        if self.name is None:
            print("You must register before subscribing.")
            return
        self.send_message("SUBSCRIBE", {
            "Name": self.name,
            "Location": location.strip().upper(),
            "Category": category.strip().upper(),
        })


    def unsubscribe(self, location: str, category: str):
        if self.name is None:
            print("You must register first.")
            return
        self.send_message("UNSUBSCRIBE", {
            "Name": self.name,
            "Location": location.strip().upper(),
            "Category": category.strip().upper(),
        })


    def list_subscriptions(self):
        with self.lock:
            subscriptions = sorted(self.subscriptions)
        if not subscriptions:
            print("You have no subscriptions.")
            return
        print("Your subscriptions:")
        for location, category in subscriptions:
            print(f" - {location} / {category}")

    def publish_alert(self, category, location, severity, title, description, attachment="NONE"):
            if self.name is None:
                print("You must register first.")
                return

            # the role is checked by the server (ALERT_DENIED Unauthorized_Role), so the denial is visible in the logs
            self.send_message("PUBLISH_ALERT", {
                "Category": category.strip().upper(),
                "Location": location.strip().upper(),
                "Severity": severity.strip().upper(),
                "Title": title.strip(),
                "Description": description.strip(),
                "Attachment": attachment.strip() or "NONE"  
                })

    def update_alert(self, incident_id, severity, title, description):
        if self.name is None:
            print("You must register first.")
            return

        # the role is checked by the server (ALERT_DENIED Unauthorized_Role), so the denial is visible in the logs
        self.send_message("UPDATE_ALERT", {
            "Incident_ID":incident_id.strip().upper() ,
            "Severity": severity.strip().upper(),
            "Title": title.strip() ,
            "Description": description.strip() 
        })

    def close_alert(self, incident_id, reason):
        if self.name is None:
            print('You must register first')
            return

        # the role is checked by the server (ALERT_DENIED Unauthorized_Role), so the denial is visible in the logs
        self.send_message("CLOSE_ALERT", {
            "Incident_ID":incident_id.strip().upper(),
            "Reason": reason.strip()
        })

    def status_report(self, incident_id, status):
        if self.name is None:
            print('You must register first')
            return
        
        # the role is checked by the server (STATUS_REJECTED Unauthorized_Role), so the denial is visible in the logs
        self.send_message("STATUS_REPORT", {
            "Incident_ID": incident_id.strip().upper(),
            "Name": self.name.strip(),
            "Status": status.strip().upper()
        })

        
    def _start_peer_file_server(self):
        """Start the publisher TCP file server when this client has a TCP port."""
        if self.role not in ("PUBLISHER", "BOTH") or not self.tcp_port:
            return
        if self.peer_file_server:
            self.peer_file_server.stop()
            self.peer_file_server = None
        self.peer_file_server = PeerFileServer(self.tcp_port, log=self.log, file_error=self.file_error)
        self.peer_file_server.start()
        # after a restart, incident_files is empty, so restore them from profile
        for incident_id, filename in self.authorized_attachments.items():
            self.peer_file_server.authorize_attachment(incident_id, filename)
      
      
      
    def get_active_alerts(self):
        if self.name is None:
            print("You must register first.")
            return None

        rq_num = self.rq_gen.get_next()
        payload = {"Name": self.name}
        records = []
        try:
            with TCPConnection.connect(*self.server_tcp_addr) as tcp:
                tcp.send_message("GET_ACTIVE_ALERTS", rq_num, payload)
                log_send(self.log, self.server_tcp_addr, "GET_ACTIVE_ALERTS", rq_num, payload, tcp=True)

                reply = tcp.recv_message()
                log_recv(self.log, self.server_tcp_addr, reply["type"], reply["rq"], reply["data"], tcp=True)
                if reply["rq"] != rq_num:
                    raise MalformedMessageError(f"Unexpected rq {reply['rq']!r}, expected {rq_num}")
                if reply["type"] != "ACTIVE_ALERTS":
                    print(f"Request denied: {reply['data'].get('Reason', 'unknown reason')}")
                    return None

                count = reply["data"].get("Number_Alerts")
                if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    raise MalformedMessageError(f"Invalid Number_Alerts: {count!r}")

                # the header says how many incident records follow
                for _ in range(count):
                    record = tcp.recv_message()
                    log_recv(self.log, self.server_tcp_addr, record["type"], record["rq"], record["data"], tcp=True)
                    if record["type"] != "ACTIVE_ALERT" or record["rq"] != rq_num:
                        raise MalformedMessageError(f"Expected ACTIVE_ALERT rq={rq_num}, got {record['type']} rq={record['rq']}")
                    records.append(record["data"])
        except (OSError, ConnectionClosedError, MalformedMessageError) as e:
            self.log.error(f"GET_ACTIVE_ALERTS rq={rq_num} failed: {e}")
            print(f"Could not get active alerts: {e}")
            return None

        # remember these versions so the same alert arriving later over UDP is not shown twice
        with self.lock:
            self.seen_alerts.update((r.get("Incident_ID"), r.get("Version")) for r in records)

        if not records:
            print("\nNo active alerts match your subscriptions.")
        for r in records:
            print(f"\nACTIVE ALERT")
            print("Incident ID:", r.get("Incident_ID"))
            print("Version:", r.get("Version"))
            print("Status:", r.get("Status"))
            print("Category:", r.get("Category"))
            print("Location:", r.get("Location"))
            print("Severity:", r.get("Severity"))
            print("Title:", r.get("Title"))
            print("Description:", r.get("Description"))
            print("Attachment:", r.get("Attachment"))
        return records

    def get_delivery_stats(self, incident_id=None):
        """Bonus: Ask the server for delivery statuses on this publisher's incidents."""
        if self.name is None:
            print("You must register first.")
            return None

        rq_num = self.rq_gen.get_next()
        payload = {"Name": self.name}
        if incident_id:
            payload["Incident_ID"] = incident_id.strip().upper()
        records = []
        try:
            with TCPConnection.connect(*self.server_tcp_addr) as tcp:
                tcp.send_message("GET_DELIVERY_STATS", rq_num, payload)
                log_send(self.log, self.server_tcp_addr, "GET_DELIVERY_STATS", rq_num, payload, tcp=True)

                reply = tcp.recv_message()
                log_recv(self.log, self.server_tcp_addr, reply["type"], reply["rq"], reply["data"], tcp=True)
                if reply["rq"] != rq_num:
                    raise MalformedMessageError(f"Unexpected rq {reply['rq']!r}, expected {rq_num}")
                if reply["type"] != "DELIVERY_STATS":
                    print(f"Request denied: {reply['data'].get('Reason', 'unknown reason')}")
                    return None

                count = reply["data"].get("Number_Incidents")
                if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    raise MalformedMessageError(f"Invalid Number_Incidents: {count!r}")

                for _ in range(count):
                    record = tcp.recv_message()
                    log_recv(self.log, self.server_tcp_addr, record["type"], record["rq"], record["data"], tcp=True)
                    if record["type"] != "DELIVERY_STAT" or record["rq"] != rq_num:
                        raise MalformedMessageError(
                            f"Expected DELIVERY_STAT rq={rq_num}, got {record['type']} rq={record['rq']}")
                    records.append(record["data"])
        except (OSError, ConnectionClosedError, MalformedMessageError) as e:
            self.log.error(f"GET_DELIVERY_STATS rq={rq_num} failed: {e}")
            print(f"Could not get delivery stats: {e}")
            return None

        if not records:
            print("\nNo incidents found for delivery stats.")
        for r in records:
            summary = r.get("Summary") or {}
            print(f"\nDELIVERY  {r.get('Incident_ID')}  v{r.get('Version')}  "
                  f"{r.get('Severity')}  {r.get('Status')}  -  {r.get('Title')}")
            print(f"  Confirmed {summary.get('CONFIRMED', 0)}  ·  "
                  f"Pending {summary.get('PENDING', 0)}  ·  "
                  f"Unconfirmed {summary.get('UNCONFIRMED', 0)}")
            for row in r.get("Recipients") or []:
                attempts = row.get("Attempts")
                attempt_bit = f", attempts={attempts}" if attempts is not None else ""
                user_status = row.get("User_Status")
                status_bit = f", reported={user_status}" if user_status else ""
                print(f"  - {row.get('Name')}: {row.get('Status')} "
                      f"(alert v{row.get('Version')}{attempt_bit}{status_bit})")
        return records

    # Helper functions to save client profile locally
    def save_profile(self):
        folder = os.path.dirname(self.profile_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(self.profile_path, "w") as f:
            json.dump({
                "name": self.name,
                "role": self.role,
                "ip": self.local_ip(),
                "udp_port": self.local_udp_port,
                "tcp_port": self.tcp_port,
                "subscriptions": list(self.subscriptions),
                "attachments": self.authorized_attachments,
            }, f)

    # Helper function to delete the client profile locally
    def delete_profile(self):
        if os.path.exists(self.profile_path):
            os.remove(self.profile_path)

    def restore_from_profile(self, profile):
        """Load a saved profile. Returns True if REGISTER with Replace is needed (IP/port changed)."""
        self.role = profile["role"]
        self.tcp_port = profile.get("tcp_port", 0) or 0
        self.subscriptions = {
            tuple(pair) for pair in profile.get("subscriptions", [])
        }
        raw_attachments = profile.get("attachments", {})
        if isinstance(raw_attachments, dict):
            self.authorized_attachments = {
                str(incident_id): str(filename)
                for incident_id, filename in raw_attachments.items()
                if incident_id and filename and filename != "NONE"
            }
        else:
            self.authorized_attachments = {}

        stale = (
            profile.get("ip") != self.local_ip()
            or profile.get("udp_port") != self.local_udp_port
        )
        if stale:
            return True

        self.name = profile["name"]
        self._start_peer_file_server()
        return False

    def refresh_registration(self, profile):
        """Re-REGISTER with Replace=True so the server learns this laptop's new IP/port."""
        print(
            f"Network endpoint changed "
            f"(was {profile.get('ip', '?')}:{profile.get('udp_port', '?')}, "
            f"now {self.local_ip()}:{self.local_udp_port}); updating server registration..."
        )
        self.register(
            profile["name"],
            profile["role"],
            profile.get("tcp_port", 0) or 0,
            replace=True,
        )

    def start(self):
        # Start the background listening thread
        threading.Thread(target=self.listen_for_alerts, daemon=True).start()


# Helper function to load a previously registered client profile from a file
def load_profile(path):
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)


def refresh_failed_message(name):
    """Shown when the Replace REGISTER after an IP/port change gets no reply.
    The saved profile is kept, so restarting the client retries; a plain REGISTER from the menu would be
    refused with Name_Already_Exists, because the server still has this name at the old address."""
    return (f"Could not update {name}'s registration: the server did not reply.\n"
            f"Check that the server is running and that --server-host is right, then restart this client "
            f"on the same UDP port: it will try again with its saved profile.\n"
            f"Don't register again from the menu: the server still knows {name} and would refuse it (Name_Already_Exists).")


def wait_until_registered(client, timeout=3.0):
    """Wait until a Replace/REGISTER reply sets client.name (used after profile refresh)."""
    deadline = time.time() + timeout
    while client.name is None and time.time() < deadline:
        time.sleep(0.05)
    return client.name is not None

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CENRS Client")
    parser.add_argument("local_port", nargs="?", type=int, default=None, help="this client's UDP port (1024-65535, not 5000)")
    parser.add_argument("--server-host", default="127.0.0.1", help="Emergency server IP (default: 127.0.0.1)")
    parser.add_argument("--server-port", type=int, default=5000, help="Emergency server UDP port (default: 5000)")
    parser.add_argument("--server-tcp-port", type=int, default=None, help="Emergency server TCP port (default: same as --server-port)")
    parser.add_argument("--simulate-file-error", choices=["corrupt", "incomplete"], default=None,
                        help="publisher only: send attachments with one byte changed, or only half of them, to show checksum and incomplete-transfer handling")
    args = parser.parse_args()

    if args.local_port is None:
        profile_path = "client_profile.json"
        profile = load_profile(PROFILE_DIR + profile_path)
        local_port = profile["udp_port"] if profile else 0
    else:
        local_port = args.local_port
        if not 1024 <= local_port <= 65535 or local_port == args.server_port:
            raise SystemExit(f"Use a port from 1024 to 65535, other than {args.server_port}.")
        profile_path = f"{local_port}.json"
        profile = load_profile(PROFILE_DIR + profile_path)

    client = CENRSClient(server_host=args.server_host, server_port=args.server_port, local_port=local_port, profile_path=profile_path,
                         server_tcp_port=args.server_tcp_port, file_error=args.simulate_file_error)
    need_refresh = False
    if profile is not None:
        need_refresh = client.restore_from_profile(profile)
        if not need_refresh:
            print(f"Restored {client.name} on UDP port {client.local_udp_port}")

    client.start()

    if need_refresh:
        client.refresh_registration(profile)
        if not wait_until_registered(client):
            print(refresh_failed_message(profile["name"]))
    else:
        time.sleep(0.5)

    run_menu_commands(client)
