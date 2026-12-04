import logging

from shared.constants import Role

log = logging.getLogger("server")


def _summary(recipients):
    counts = {"CONFIRMED": 0, "PENDING": 0, "UNCONFIRMED": 0}
    for row in recipients:
        status = row.get("Status")
        if status in counts:
            counts[status] += 1
    return counts


def _attempts_map(retransmitter):
    """Incident_ID, Version, Name -> current retransmission attempt count (live only)."""
    if retransmitter is None:
        return {}
    mapping = {}
    with retransmitter.condition:
        for notification in list(retransmitter.pending.values()) + list(retransmitter.unconfirmed.values()):
            payload = notification.payload or {}
            key = (payload.get("Incident_ID"), payload.get("Version"), notification.name)
            mapping[key] = notification.attempts
    return mapping


def build_incident_stat(incident, deliveries, status_reports, attempts):
    """One DELIVERY_STAT payload for a publisher's incident."""
    recipients = []
    for name in sorted(deliveries):
        entry = deliveries[name]
        version = entry["version"]
        status = entry["status"]
        row = {
            "Name": name,
            "Status": status,
            "Version": version,
            "Attempts": attempts.get((incident.incident_id, version, name)),
            "User_Status": status_reports.get(name),
        }
        recipients.append(row)
    return {
        "Incident_ID": incident.incident_id,
        "Version": incident.version,
        "Status": incident.status,
        "Category": incident.category,
        "Location": incident.location,
        "Severity": incident.severity,
        "Title": incident.title,
        "Summary": _summary(recipients),
        "Recipients": recipients,
    }


def handle_get_delivery_stats(state, msg, addr, send, retransmitter=None):
    """Bonus: TCP query of CRITICAL / ALL_CLEAR delivery status for a publisher's incidents.

    Request data: Name (required), Incident_ID (optional).
    Reply: DELIVERY_STATS {Number_Incidents}, then one DELIVERY_STAT per incident,
    or DELIVERY_STATS_DENIED {Reason}.
    """
    rq_num = msg["rq"]
    data = msg.get("data") or {}
    name = data.get("Name")
    incident_id = data.get("Incident_ID")
    error = None
    records = []

    if not isinstance(name, str) or not name.strip():
        error = "Malformed_Request"
    elif incident_id is not None and (not isinstance(incident_id, str) or not incident_id.strip()):
        error = "Malformed_Request"
    else:
        name = name.strip()
        if isinstance(incident_id, str):
            incident_id = incident_id.strip().upper()

        with state.lock:
            user = state.users.get(name)
            if user is None:
                error = "Not_Registered"
            elif user["ip"] != addr[0]:
                error = "Endpoint_Mismatch"
            elif user["role"] == Role.SUBSCRIBER.value:
                error = "Unauthorized_Role"
            else:
                attempts = _attempts_map(retransmitter)
                if incident_id is not None:
                    incident = state.incidents.get(incident_id)
                    if incident is None:
                        error = "Unknown_Incident"
                    elif incident.publisher != name:
                        error = "Not_Incident_Publisher"
                    else:
                        deliveries = state.delivery_status.get(incident_id, {})
                        reports = state.status_reports.get(incident_id, {})
                        records.append(build_incident_stat(incident, deliveries, reports, attempts))
                else:
                    for incident in state.incidents.values():  # oldest first
                        if incident.publisher != name:
                            continue
                        deliveries = state.delivery_status.get(incident.incident_id, {})
                        reports = state.status_reports.get(incident.incident_id, {})
                        records.append(build_incident_stat(incident, deliveries, reports, attempts))

    if error is not None:
        send("DELIVERY_STATS_DENIED", rq_num, {"Reason": error})
        return

    send("DELIVERY_STATS", rq_num, {"Number_Incidents": len(records)})
    for record in records:
        send("DELIVERY_STAT", rq_num, record)
    log.info(f"STATE  [DELIVERY_STATS] sent {len(records)} incident(s) to {name}")
