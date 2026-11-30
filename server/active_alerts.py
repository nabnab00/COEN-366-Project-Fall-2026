import logging

from server.subscriptions import matches

log = logging.getLogger("server")


def handle_get_active_alerts(state, msg, addr, send):
    """2.10. Replies ACTIVE_ALERTS with Number_Alerts, then one ACTIVE_ALERT message per active incident
    matching the client's subscriptions. send(msg_type, rq_num, payload) writes one message on the TCP connection."""
    rq_num = msg["rq"]
    name = msg["data"].get("Name")
    error = None
    records = []

    if not isinstance(name, str) or not name.strip():
        error = "Malformed_Request"
    else:
        with state.lock:
            user = state.users.get(name)
            if user is None:
                error = "Not_Registered"
            elif user["ip"] != addr[0]:
                error = "Endpoint_Mismatch"
            else:
                subscriptions = user.get("subscriptions", set())
                for incident in state.incidents.values():  # oldest first
                    if incident.is_active and matches(subscriptions, incident.location, incident.category):
                        records.append({**incident.alert_fields(), "Status": incident.status})

    if error is not None:
        send("ACTIVE_ALERTS_DENIED", rq_num, {"Reason": error})
        return

    send("ACTIVE_ALERTS", rq_num, {"Number_Alerts": len(records)})
    for record in records:
        send("ACTIVE_ALERT", rq_num, record)
    log.info(f"STATE  [ACTIVE_ALERTS] sent {len(records)} active incident(s) to {name}")