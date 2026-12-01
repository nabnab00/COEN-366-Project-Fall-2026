from tests.helpers import ServerTestCase


class TestAttachments(ServerTestCase):
    def test_valid_attachment_request(self):
        # Register the publisher that will host the attachment.
        publisher = self.new_client()
        reply = self.register(
            publisher,
            "CampusSecurity",
            "PUBLISHER",
            tcp_port=7001,
        )
        self.assertEqual(reply["type"], "REGISTERED")

        # Register a subscriber that will request the file's location.
        subscriber = self.new_client()
        reply = self.register(subscriber, "Alice")
        self.assertEqual(reply["type"], "REGISTERED")

        # Publish an incident referencing map.pdf.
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

        # Ask where the attachment can be downloaded.
        reply = self.request(
            subscriber,
            "ATTACH_REQ",
            20,
            {
                "Incident_ID": incident_id,
                "File_Name": "map.pdf",
            },
        )

        # Check the complete response, including the original request number.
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

    def test_unknown_incident_rejected(self):
        subscriber = self.new_client()
        self.assertEqual(
            self.register(subscriber, "Alice")["type"],
            "REGISTERED",
        )

        reply = self.request(
            subscriber,
            "ATTACH_REQ",
            20,
            {
                "Incident_ID": "INC999999",
                "File_Name": "map.pdf",
            },
        )

        self.assertEqual(
            reply,
            {
                "type": "ATTACH_DENIED",
                "rq": 20,
                "data": {
                    "Incident_ID": "INC999999",
                    "Reason": "Unknown_Incident",
                },
            },
        )

    def test_wrong_filename_rejected(self):
        publisher = self.new_client()
        self.register(
            publisher, "CampusSecurity", "PUBLISHER", tcp_port=7001
        )

        subscriber = self.new_client()
        self.register(subscriber, "Alice")

        # The incident references map.pdf.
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

        # Ask for a different file.
        reply = self.request(
            subscriber,
            "ATTACH_REQ",
            20,
            {
                "Incident_ID": incident_id,
                "File_Name": "wrong.pdf",
            },
        )

        self.assertEqual(reply["type"], "ATTACH_DENIED")
        self.assertEqual(reply["data"]["Reason"], "File_Mismatch")

    def test_unavailable_publisher_rejected(self):
        publisher = self.new_client()
        self.register(
            publisher, "CampusSecurity", "PUBLISHER", tcp_port=7001
        )

        subscriber = self.new_client()
        self.register(subscriber, "Alice")

        # Create an incident with an attachment.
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

        # Remove the publisher's registration.
        reply = self.request(
            publisher,
            "DE-REGISTER",
            11,
            {"Name": "CampusSecurity"},
        )
        self.assertEqual(reply["type"], "DE-REGISTERED")

        # The incident remains, but its publisher is unavailable.
        reply = self.request(
            subscriber,
            "ATTACH_REQ",
            20,
            {
                "Incident_ID": incident_id,
                "File_Name": "map.pdf",
            },
        )

        self.assertEqual(reply["type"], "ATTACH_DENIED")
        self.assertEqual(
            reply["data"]["Reason"], "Publisher_Unavailable"
        )

    def test_closed_incident_rejected(self):
        publisher = self.new_client()
        self.register(
            publisher, "CampusSecurity", "PUBLISHER", tcp_port=7001
        )

        subscriber = self.new_client()
        self.register(subscriber, "Alice")

        # Create an active incident with an attachment.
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

        # Close the incident.
        reply = self.request(
            publisher,
            "CLOSE_ALERT",
            11,
            {
                "Incident_ID": incident_id,
                "Reason": "Incident resolved",
            },
        )
        self.assertEqual(reply["type"], "ALERT_CLOSED")

        # Attachment discovery should now be rejected.
        reply = self.request(
            subscriber,
            "ATTACH_REQ",
            20,
            {
                "Incident_ID": incident_id,
                "File_Name": "map.pdf",
            },
        )

        self.assertEqual(reply["type"], "ATTACH_DENIED")
        self.assertEqual(reply["data"]["Reason"], "Incident_Closed")