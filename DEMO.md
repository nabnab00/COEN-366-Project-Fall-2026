# CENRS demo script (P3-08)

One continuous session with four terminals that shows every part of the protocol. It takes about 15 minutes.
Each scenario says what to type and what to point out. The same scenarios run automatically in
`tests/test_demo_scenarios.py`: run them before the demo to check everything still works.

```bash
python3 -m unittest -v tests.test_demo_scenarios
```

## Setup

Run every terminal **from the repository root** so they share `shared_files/`, `downloads/` and `logs/`.
On Windows, use `py` instead of `python3` and the PowerShell reset command from the README.

```bash
rm -rf server_states profiles logs downloads shared_files   # start from an empty state
mkdir shared_files
echo "Exit by the east stairs" > shared_files/map.txt       # the attachment for scenario 4
```

| Terminal | Who | Start with |
|----------|-----|------------|
| T1 | Server | `python3 -m server.emergency_server --ack-timeout 1 --drop-rate 0.5` |
| T2 | Publisher `CampusSecurity` | `python3 -m client.client_app 6003` |
| T3 | Subscriber `Alice` | `python3 -m client.client_app 6001` |
| T4 | Subscriber `Bob` | `python3 -m client.client_app 6002` |

`--ack-timeout 1` makes the server wait 1 s, 2 s and 4 s for each ALERT_ACK instead of 2 s, 4 s and 8 s.
`--drop-rate 0.5` makes it ignore half of the ALERT_ACKs it receives, to simulate packet loss.

Register everyone (menu option `1`) and subscribe the two subscribers (option `3`):

| Terminal | Option `1` (Name / Role / TCP Port) | Option `3` (Location / Category) |
|----------|-------------------------------------|----------------------------------|
| T2 | `CampusSecurity` / `PUBLISHER` / `7001` | — |
| T3 | `Alice` / `SUBSCRIBER` / `0` | `HALL` / `FIRE` |
| T4 | `Bob` / `SUBSCRIBER` / `0` | `ALL` / `FIRE` |

**Point out:** T2 prints `File server listening on TCP port 7001`: the publisher is ready to share files directly with subscribers.
Bob's `ALL` is a wildcard, so he gets fire alerts from every location.

## Scenario 1: CRITICAL alert with packet loss

**T2**, option `6`: `FIRE` / `HALL` / `CRITICAL` / `Fire alarm` / `Evacuate now` / *(leave Attachment empty)* → `INC001`

**Point out:**
- T3 and T4 show `EMERGENCY ALERT` **once each**, and send `ALERT_ACK` before displaying it.
- T1 usually drops some ACKs: `DROPPED ALERT_ACK ... (simulated packet loss)`, then resends the same ALERT with the **same RQ#**: `STATE  [RETRANSMIT] ALERT rq=...`. If nothing was dropped, publish another CRITICAL alert.
- A subscriber that gets a resent copy ACKs it again but does not show it again: its log has `Duplicate ALERT INC001 v1 ... not shown again.`
- Each subscriber ends up either `STATE  [ALERT_ACK] INC001 v1 received and confirmed by Alice`, or, if all 3 ACKs were dropped, `STATE  [UNCONFIRMED] ALERT rq=... to Alice after 3 attempts`. With a 50 % drop rate, run it again if you want to show the other outcome.

## Scenario 2: server crash and restart

1. **T1**: press `Ctrl+C` to kill the server. On Windows, if `Ctrl+C` does nothing, close the terminal and open a new one in the repository root (otherwise the server won't find its saved state).
2. **T1**: start it again **without packet loss**: `python3 -m server.emergency_server --ack-timeout 1`
3. **T3**, option `10` (Get active alerts).

**Point out:**
- T1 prints `STATE Restored users from ...`: the server loaded users, subscriptions, incidents, status reports and delivery status from `server_states/server_state.json`.
- Alice did not register again; the server still knows her. Option `10` asks the server over **TCP** for the active incidents matching her subscriptions and gets `INC001`. This is how a client catches up on alerts it missed while it or the server was down.
- Any delivery still waiting for an ACK when the server died is now `UNCONFIRMED` (`server_states/server_state.json`, `delivery_status`).

## Scenario 3: update, status report, close

1. **T2**, option `7`: `INC001` / `WARNING` / `Fire contained` / `Stay outside`
2. **T3**, option `9`: `INC001` / `SAFE`
3. **T2**, option `8`: `INC001` / `Fire out, building reopened`

**Point out:**
- T3 and T4 show `ALERT UPDATE` with **Version 2**, then `ALL CLEAR` with **Version 3**. ALL_CLEAR always needs an `ALERT_ACK`, whatever the severity.
- T3 gets `Status report recorded successfully.`
- After the close, option `9` or `7` on `INC001` is denied with `Incident_Closed`: closed incidents can't be changed.

## Scenario 4: two subscribers download the same attachment

1. **T2**, option `6`: `FIRE` / `HALL` / `WARNING` / `Fire drill` / `Map attached` / `map.txt` → `INC002`
2. **T3** and **T4**, option `11` (Download attachment): `INC002` / `map.txt`. Type the file name in both terminals, then press Enter in each one quickly.

**Point out:**
- Each subscriber first asks the **server** over UDP (`ATTACH_REQ` → `ATTACH_INFO` with the publisher's IP and TCP port 7001). The server never touches the file.
- Each then connects **directly to the publisher** over TCP (`GET_ATTACHMENT` → `ATTACH_DATA` with `File_Size` and SHA-256 `Checksum`, then the file bytes), checks the checksum, and replies `ATTACH_OK`.
- T2's file server handles each subscriber on its own thread: `logs/client_6003.log` has two `Subscriber confirmed: map.txt` lines.
- The file is saved as `downloads/map.txt`.

Pressing Enter in two terminals is rarely simultaneous; `test_two_subscribers_download_at_once` starts both downloads together on two threads.

## Scenario 5: unavailable publisher, then recovery

1. **T2**: type `q` to quit the publisher. It is still registered, but its file server is gone.
2. **T3**, option `11`: `INC002` / `map.txt`
3. **T2**: start it again on the same port: `python3 -m client.client_app 6003`
4. **T3**, option `11` again: `INC002` / `map.txt`

**Point out:**
- Step 2: the server still answers `ATTACH_INFO` (the publisher is registered), but the TCP connection is refused. Alice retries 3 times, 0.5 s apart (`attempt 1/3 failed` ... `3/3` in `logs/client_6001.log`), then prints `Attachment download failed after 3 attempts.` Nothing is saved.
- Step 3: T2 prints `Restored CampusSecurity on UDP port 6003` and restarts its file server. It reloads which file belongs to which incident from its profile.
- Step 4: the download succeeds.
- If the publisher had **de-registered** (option `2`) instead of quitting, the server would refuse straight away with `ATTACH_DENIED Publisher_Unavailable`, without giving out an endpoint.

## Where to look

| What | Where |
|------|-------|
| Every message the server sent and received | T1, and `logs/server.log` |
| Every message a client sent and received, including peer transfers | its terminal, and `logs/client_<udp_port>.log` |
| What the server saved (users, incidents, status reports, delivery status) | `server_states/server_state.json` |
| A client's saved profile | `profiles/<udp_port>.json` |

## Automated version

| Scenario | Test in `tests/test_demo_scenarios.py` |
|----------|------------------------------------------|
| 1. CRITICAL alert with packet loss | `test_critical_alert_resent_then_unconfirmed` (drop rate 1, so the result is always UNCONFIRMED) |
| 2. Server crash and restart | `test_restart_then_get_active_alerts` |
| 3. Update, status report, close | `test_update_status_report_and_close` |
| 4. Two subscribers download at once | `test_two_subscribers_download_at_once` |
| 5. Unavailable publisher | `test_publisher_offline`, `test_publisher_deregistered` |
