import logging

log = logging.getLogger("server")


def handle_attach_req(state, msg, addr, send_response):
    rq_num = msg["rq"]
    data = msg["data"]
    error = None

    # Keep the incident ID for the reply, if one was supplied.
    incident_id = (
        data.get("Incident_ID")
        if isinstance(data, dict)
        else None
    )

    # Check that both required fields contain non-empty strings.
    required_fields = ("Incident_ID", "File_Name")

    if not isinstance(data, dict) or any(
        not isinstance(data.get(field), str) or not data[field].strip()
        for field in required_fields
    ):
        error = "Malformed_Request"

    if error is None:
        # Protect shared users and incidents while checking them.
        with state.lock:
            sender_name, user = state.find_user_by_endpoint(addr)
            incident = state.get_incident(incident_id)

            if sender_name is None:
                error = "Not_Registered"

            # Our design allows subscribers and BOTH clients to request files.
            elif user["role"] not in ("SUBSCRIBER", "BOTH"):
                error = "Unauthorized_Role"

            elif incident is None:
                error = "Unknown_Incident"

            elif not incident.is_active:
                error = "Incident_Closed"

            # The requested file must belong to this incident.
            # NONE means the incident has no attachment.
            elif (
                incident.attachment == "NONE"
                or data["File_Name"] != incident.attachment
            ):
                error = "File_Mismatch"

            else:
                publisher = state.users.get(incident.publisher)

                # The publisher must still have a registered file-server endpoint.
                if (
                    publisher is None
                    or publisher["role"] not in ("PUBLISHER", "BOTH")
                    or publisher["tcp_port"] == 0
                ):
                    error = "Publisher_Unavailable"

                else:
                    # Copy the information while holding the lock.
                    # Send the reply after releasing it.
                    payload = {
                        "Incident_ID": incident.incident_id,
                        "Publisher_Name": incident.publisher,
                        "IP_Address": publisher["ip"],
                        "TCP_Port": publisher["tcp_port"],
                        "File_Name": incident.attachment,
                    }

    # Reject an invalid request using its original request number.
    if error is not None:
        log.warning(f"ATTACH_REQ rejected from {addr}: {error}")

        send_response(
            addr,
            "ATTACH_DENIED",
            rq_num,
            {
                "Incident_ID": incident_id,
                "Reason": error,
            },
        )
        return

    # Return the publisher's endpoint so the client can connect directly.
    log.info(
        f"ATTACH_INFO: {incident_id}, "
        f"file={payload['File_Name']}, "
        f"publisher={payload['Publisher_Name']}"
    )

    send_response(addr, "ATTACH_INFO", rq_num, payload)