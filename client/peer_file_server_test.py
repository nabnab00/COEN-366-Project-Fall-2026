
import hashlib

from client.peer_file_server import PeerFileServer
from shared.tcp import TCPConnection


server = PeerFileServer(6200)
server.authorize_attachment("INC102", "test.txt")
server.start()

try:
    with TCPConnection.connect("127.0.0.1", 6200) as tcp:

        tcp.send_message("GET_ATTACHMENT", 1, {
            "Subscriber_Name": "Alice",
            "Incident_ID": "INC102",
            "File_Name": "test.txt"
        })

        reply = tcp.recv_message()

        if reply["type"] == "ATTACH_DATA":
            info = reply["data"]

            content = tcp.recv_exact(info["File_Size"])
            checksum = hashlib.sha256(content).hexdigest()

            if checksum == info["Checksum"]:
                tcp.send_message("ATTACH_OK", 1, {
                    "Incident_ID": "INC102",
                    "File_Name": "test.txt"
                })
                print("TEST PASSED: File received correctly!")

            else:
                tcp.send_message("ATTACH_ERROR", 1, {
                    "Incident_ID": "INC102",
                    "File_Name": "test.txt",
                    "Reason": "Checksum_Mismatch"
                })
                print("TEST FAILED: Checksum mismatch!")

        else:
            print("Error:", reply)

finally:
    server.stop()
