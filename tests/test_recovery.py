import socket

from shared.tcp import TCPConnection
from tests.helpers import SERVER, ServerTestCase


class TestRecovery(ServerTestCase):
    def test_incident_and_attachment_survive_restart(self):
        # Register the publisher.
        publisher = self.new_client()
        reply = self.register(
            publisher,
            "CampusSecurity",
            "PUBLISHER",
            tcp_port=7001,
        )
        self.assertEqual(reply["type"], "REGISTERED")

        # Register the subscriber.
        subscriber = self.new_client()
        reply = self.register(subscriber, "Alice")
        self.assertEqual(reply["type"], "REGISTERED")

        # Create an incident with attachment metadata.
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
                "Attachment": "map.pdf",
            },
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]

        # Kill the server and restart it using the same saved file.
        # Keep the client sockets open.
        self.stop_server()
        self.start_server()

        # Ask the restarted server about the original incident.
        reply = self.request(
            subscriber,
            "ATTACH_REQ",
            20,
            {
                "Incident_ID": incident_id,
                "File_Name": "map.pdf",
            },
        )

        # Success proves the registrations, incident and attachment
        # metadata were restored into the server's memory.
        self.assertEqual(
            reply,
            {
                "type": "ATTACH_INFO",
                "rq": 20,
                "data": {
                    "Incident_ID": incident_id,
                    "Publisher_Name": "CampusSecurity",
                    "IP_Address": "127.0.0.1",
                    "TCP_Port": 7001,
                    "File_Name": "map.pdf",
                },
            },
        )

    def test_subscription_and_safety_status_survive_restart(self):
        publisher = self.new_client()
        self.register(
            publisher, "CampusSecurity", "PUBLISHER", tcp_port=7001
        )

        subscriber = self.new_client()
        self.register(subscriber, "Alice")
        self.assertEqual(
            self.subscribe(
                subscriber, "Alice", "HALL", "FIRE"
            )["type"],
            "SUBSCRIBED",
        )

        # Publish an incident matching Alice's subscription.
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
                "Attachment": "NONE",
            },
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]

        # Consume the alert so it won't be mistaken for a later reply.
        self.assertEqual(self.receive(subscriber)["type"], "ALERT")

        # Record Alice's safety status before the crash.
        reply = self.request(
            subscriber,
            "STATUS_REPORT",
            20,
            {
                "Incident_ID": incident_id,
                "Name": "Alice",
                "Status": "SAFE",
            },
        )
        self.assertEqual(reply["type"], "STATUS_RECORDED")

        self.stop_server()
        self.start_server()

        # Successful removal proves the subscription was restored.
        reply = self.unsubscribe(
            subscriber, "Alice", "HALL", "FIRE", rq=30
        )
        self.assertEqual(reply["type"], "UNSUBSCRIBED")

        # Unsubscribe saves the restarted server's loaded state.
        # Alice's previous safety report must still be present.
        saved = self.saved_full_state()
        self.assertEqual(
            saved["status_reports"][incident_id]["Alice"],
            "SAFE",
        )
    def test_client_catches_up_after_restart(self):
        publisher = self.new_client()
        alice = self.new_client()

        self.assertEqual(
            self.register(
                publisher, "CampusSecurity", "PUBLISHER", tcp_port=7001
            )["type"],
            "REGISTERED",
        )
        self.assertEqual(self.register(alice, "Alice")["type"], "REGISTERED")
        self.assertEqual(
            self.subscribe(alice, "Alice", "HALL", "FIRE")["type"],
            "SUBSCRIBED",
        )

        alert = {
            "Category": "FIRE",
            "Location": "HALL",
            "Severity": "WARNING",
            "Title": "Fire alarm",
            "Description": "Leave the building",
            "Attachment": "map.pdf",
        }
        reply = self.request(publisher, "PUBLISH_ALERT", 10, alert)
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]

        # This active incident is outside Alice's subscription.
        reply = self.request(
            publisher, "PUBLISH_ALERT", 11, {**alert, "Location": "EV"}
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")

        reply = self.request(
            publisher,
            "UPDATE_ALERT",
            12,
            {
                "Incident_ID": incident_id,
                "Severity": "WARNING",
                "Title": "Fire controlled",
                "Description": "Remain outside",
            },
        )
        self.assertEqual(reply["type"], "ALERT_UPDATED")

        # Restart the server. Alice stays registered and sends no new REGISTER.
        self.stop_server()
        self.start_server()

        # SERVER works here if the test helper uses the default TCP port,
        # which is the same port number as UDP.
        with TCPConnection(socket.create_connection(SERVER, timeout=2)) as tcp:
            tcp.send_message("GET_ACTIVE_ALERTS", 30, {"Name": "Alice"})

            summary = tcp.recv_message()
            self.assertEqual(summary["type"], "ACTIVE_ALERTS")
            self.assertEqual(summary["rq"], 30)
            self.assertEqual(summary["data"]["Number_Alerts"], 1)

            record = tcp.recv_message()
            self.assertEqual(record["type"], "ACTIVE_ALERT")
            self.assertEqual(record["rq"], 30)
            self.assertEqual(record["data"]["Incident_ID"], incident_id)
            self.assertEqual(record["data"]["Version"], 2)
            self.assertEqual(record["data"]["Title"], "Fire controlled")
            self.assertEqual(record["data"]["Status"], "ACTIVE")


class TestPendingDeliveryRecovery(ServerTestCase):
    # Keep the ACK timeout long so the test can crash the server
    # before the delivery times out naturally.
    server_args = ["--ack-timeout", "60"]

    def test_pending_delivery_becomes_unconfirmed(self):
        publisher = self.new_client()
        self.register(
            publisher, "CampusSecurity", "PUBLISHER", tcp_port=7001
        )

        subscriber = self.new_client()
        self.register(subscriber, "Alice")
        self.subscribe(subscriber, "Alice", "HALL", "FIRE")

        # CRITICAL alerts require an acknowledgment.
        reply = self.request(
            publisher,
            "PUBLISH_ALERT",
            10,
            {
                "Category": "FIRE",
                "Location": "HALL",
                "Severity": "CRITICAL",
                "Title": "Fire alarm",
                "Description": "Evacuate now",
                "Attachment": "NONE",
            },
        )
        self.assertEqual(reply["type"], "ALERT_ACCEPTED")
        incident_id = reply["data"]["Incident_ID"]

        # Receive the alert but deliberately don't send ALERT_ACK.
        alert = self.receive(subscriber)
        self.assertEqual(alert["type"], "ALERT")

        # Crash while delivery is still waiting for an ACK.
        self.stop_server()

        saved = self.saved_full_state()
        self.assertEqual(
            saved["delivery_status"][incident_id]["Alice"]["status"],
            "PENDING",
        )

        self.start_server()

        # Trigger a save of the restarted server's loaded state.
        reply = self.register(self.new_client(), "Bob")
        self.assertEqual(reply["type"], "REGISTERED")

        saved = self.saved_full_state()
        self.assertEqual(
            saved["delivery_status"][incident_id]["Alice"],
            {"version": 1, "status": "UNCONFIRMED"},
        )
        
