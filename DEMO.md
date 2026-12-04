# CENRS demo script (P3-08)

Our script for the 30-minute demo, following the demo marking scheme (`COEN366-F2026-Demo-Marking-Scheme-V2.pdf`).
For each scenario, it lists what we type, what we point out to the TA, and which marking-scheme items it covers.
We run the scenarios in order: later ones use the incidents created earlier (INC001 in scenario 2, INC002 in scenario 3,
INC003 in scenario 6), and the versions given assume the earlier updates were made. If the TA asks for something in a
different order, we use the Incident_ID that `ALERT_ACCEPTED` printed and the Version shown in the clients.

Before the demo, we run the same scenarios automatically to check that everything still works:

```bash
python3 -m unittest -v tests.test_demo_scenarios
```

## Before the slot

We arrive 10 minutes early, with all four nodes registered and subscribed **before** the slot starts.

We run every terminal **from the repository root**, so they all share `shared_files/`, `downloads/` and `logs/`.
On Windows, we use `py` instead of `python3`, and the PowerShell reset command from the README.
Everything runs on one laptop with one console per node, because the server and clients use `127.0.0.1`.

We start from an empty state and create P1's attachment:

```bash
rm -rf server_states profiles logs downloads shared_files
mkdir shared_files
echo "Exit by the east stairs" > shared_files/map.txt
```

Then we start and register the four nodes:

| Node | Terminal | We start it with | Option `1` (Name / Role / TCP Port) | Option `3` (Location / Category) |
|------|----------|------------------|-------------------------------------|----------------------------------|
| Emergency Server S | T1 | `python3 -m server.emergency_server --ack-timeout 1` | — | — |
| Publisher P1 | T2 | `python3 -m client.client_app 6003` | `CampusSecurity` / `PUBLISHER` / `7001` | — |
| Subscriber C1 | T3 | `python3 -m client.client_app 6001` | `Alice` / `SUBSCRIBER` / `0` | `HALL` / `FIRE` |
| Client C2 (BOTH) | T4 | `python3 -m client.client_app 6002` | `Bob` / `BOTH` / `7002` | `ALL` / `FIRE` |

We use `--ack-timeout 1` so the server waits 1 s, 2 s and 4 s for each ALERT_ACK instead of 2 s, 4 s and 8 s: a lost ACK then takes 7 s instead of 14 s.

Every node prints each message it sends (`SEND ->`) and receives (`RECV <-`), with `[TCP]` for TCP messages.
The same lines are in `logs/server.log` and `logs/client_<udp_port>.log`, so we can show either one.

## 1. Setup, registration and subscription

Covers: *Initial setup*, *REGISTER → REGISTERED*, *REGISTER-DENIED and DE-REGISTER*, *SUBSCRIBE / SUBSCRIPTION-DENIED / UNSUBSCRIBE*.

We show the four registrations from the table above: each `REGISTERED` carries the location and category lists, and the same RQ# as its `REGISTER`.
We point out that P1 and C2 print `File server listening on TCP port 7001` / `7002`: nodes that can publish serve their files directly to other peers.

Then we open a fifth terminal **T5** with `python3 -m client.client_app 6009`:
1. Option `1`: `Alice` / `SUBSCRIBER` / `0` → `REGISTER-DENIED Name_Already_Exists`
2. Option `1`: `Visitor` / `ADMIN` / `0` → `REGISTER-DENIED Invalid_Role`
3. Option `1`: `Visitor` / `SUBSCRIBER` / `0` → `REGISTERED`
4. Option `2` → `DE-REGISTERED`. We show that `server_states/server_state.json` no longer lists Visitor, then type `q`.

In **T3** (C1):
1. Option `3`: `HALL` / `FLOOD` → `SUBSCRIPTION-DENIED Invalid_Category`
2. Option `4`: `HALL` / `FIRE` → `UNSUBSCRIBED`, then option `3`: `HALL` / `FIRE` again → `SUBSCRIBED`

## 2. Publishing and alert distribution

Covers: *PUBLISH_ALERT → ALERT_ACCEPTED*, *SUBSCRIBER tries to publish → ALERT_DENIED*, *only matching subscriptions receive it*, *Title / Description containing spaces*.

1. **T2** (P1), option `6`: `FIRE` / `EV` / `WARNING` / `Smoke in the EV lobby` / `Use the south exit` / *(we leave Attachment empty)* → `ALERT_ACCEPTED` with `INC001`
2. **T3** (C1), option `6`: `FIRE` / `HALL` / `INFO` / `Test` / `Test` / *(empty)*

**We point out:**
- Step 1: only C2 shows the alert, because its `ALL/FIRE` matches FIRE at EV. C1 (`HALL/FIRE`) receives nothing. The ALERT has `Version: 1`, and the title and description keep their spaces.
- `server_states/server_state.json` shows `INC001` with `"version": 1` and `"status": "ACTIVE"`.
- Step 2: C1 sends the request and the **server** refuses it: `ALERT_DENIED Unauthorized_Role` appears in T3 and T1.

## 3. CRITICAL alert: ACKs, a client that doesn't answer, reconnecting

Covers: *ALERT_ACK with the same RQ#, CRITICAL alert acknowledged by every receiver*, *timeout + retransmission (max. 3 attempts)*, *UNCONFIRMED after the 3rd attempt; server keeps serving others*, *several timers active at once*, *CRITICAL update requires ACK again*, *GET_ACTIVE_ALERTS for a reconnected client*.

1. **T2** (P1), option `6`: `FIRE` / `HALL` / `CRITICAL` / `Fire alarm` / `Evacuate now` / *(empty)* → `INC002`
2. **T3** (C1): we type `q`. C1 is still registered but no longer answers (a lost ACK, as the marking scheme suggests).
3. **T4** (C2): we type option `9`, `INC002` and `SAFE`, but **don't press Enter after `SAFE` yet**: the server only resends for about 7 s, so we prepare this first.
4. **T2** (P1), option `7`: `INC002` / `CRITICAL` / `Fire spreading` / `Stay away from the Hall building` → `ALERT_UPDATED` with Version 2. While the server is still resending to C1, we press Enter in **T4** → `STATUS_RECORDED`
5. After about 7 s, in **T3**, we start C1 again with `python3 -m client.client_app 6001`, then choose option `10` (Get active alerts).
6. **Bonus - delivery stats:** in **T2** (P1), option `12`, Incident ID `INC002` (or open the GUI **Delivery** page / an incident's **Delivery** button).

**We point out:**
- Step 1: C1 and C2 both show the alert and send `ALERT_ACK` with the **same RQ#** as the ALERT they received, before displaying it. T1 logs `STATE  [ALERT_ACK] INC002 v1 received and confirmed by Alice` and `... by Bob`.
- Step 4: the update is CRITICAL, so it needs an ACK again. C2 ACKs it (`INC002 v2 ... confirmed by Bob`), but C1 has quit: T1 logs `STATE  [RETRANSMIT] ALERT_UPDATE rq=... to Alice (attempt 2/3)`, `(attempt 3/3)`, then `STATE  [UNCONFIRMED] ALERT_UPDATE rq=... to Alice after 3 attempts`.
- Each subscriber has its own timer, and the server answered C2's status report while it was still waiting for C1.
- Step 5: C1 prints `Restored Alice on UDP port 6001` (its profile is in `profiles/6001.json`), and option `10` gets the update it missed over **TCP**: `ACTIVE_ALERTS` with the number of records, then one record for INC002 at **Version 2** (`Fire spreading`) with Incident_ID, Version, Category, Location, Severity, Status, Title, Description and Attachment. It only includes incidents that match C1's subscriptions, so INC001 at EV isn't there.
- Step 6: `GET_DELIVERY_STATS` over TCP shows Bob **CONFIRMED** and Alice **UNCONFIRMED** for INC002 (plus Bob's reported `SAFE` if the status report from step 4 was recorded). A SUBSCRIBER asking for the same stats is denied with `Unauthorized_Role`.
- On Windows, T1 may also log `ConnectionResetError ... Continuing...` while it resends to the closed C1. That's expected: the server ignores it and keeps running.

## 4. Server restart, lost ACKs and duplicate detection

Covers: *Server persistence test*, *duplicate detection at the client*, *CRITICAL update requires ACK again*.

1. **T1**: we press `Ctrl+C` to stop the server. On Windows, if `Ctrl+C` does nothing, we close the terminal and open a new one in the repository root.
2. **T1**: we start it again, this time ignoring every ALERT_ACK: `python3 -m server.emergency_server --ack-timeout 1 --drop-rate 1`
3. **T2** (P1), option `7`: `INC002` / `CRITICAL` / `Fire still spreading` / `Do not re-enter the Hall building`
4. We wait for the two `UNCONFIRMED` lines in T1 (about 7 s). Then, in **T1**, we press `Ctrl+C` and start the server normally again: `python3 -m server.emergency_server --ack-timeout 1`

**We point out:**
- Step 2: T1 prints `STATE Restored users from server_states/server_state.json`, and nobody registers again. Users, subscriptions, incidents (with version and status) and status reports were all reloaded: `server_state.json` still has C2's `SAFE` for INC002. We show attachment metadata and closed incidents surviving a restart in scenario 6.
- Step 3: the update is accepted with `ALERT_UPDATED ... 'Version': 3`, so the restarted server still knew INC002, its version and who created it. C1 and C2 show `ALERT UPDATE` with Version 3.
- The update is CRITICAL, so it needs an ACK again. T1 drops each ACK (`DROPPED ALERT_ACK ... (simulated packet loss)`) and resends the **same** ALERT_UPDATE. C1 and C2 ACK every copy but show it only once, and their logs have `Duplicate ALERT_UPDATE INC002 v3 ... not shown again.` Duplicates are detected by (Incident_ID, Version).

## 5. Update, status reports and close

Covers: *UPDATE_ALERT → ALERT_UPDATED → ALERT_UPDATE*, *invalid update rejected*, *STATUS_REPORT → STATUS_RECORDED*, *STATUS_REJECTED*, *CLOSE_ALERT → ALERT_CLOSED → ALL_CLEAR*.

1. **T4** (C2 has the PUBLISHER role, but didn't create INC002), option `7`: `INC002` / `INFO` / `Not mine` / `Test` → `ALERT_DENIED Not_Incident_Publisher`
2. **T2** (P1), option `7`: `INC999` / `INFO` / `Test` / `Test` → `ALERT_DENIED Unknown_Incident`
3. **T3** (C1), option `9`: `INC002` / `NEED_HELP`, then option `9`: `INC002` / `SAFE` → `STATUS_RECORDED` twice
4. **T3**, option `9`: `INC999` / `SAFE` → `STATUS_REJECTED Unknown_Incident`
5. **T2** (P1), option `8`: `INC002` / `Fire out, building reopened` → `ALERT_CLOSED`
6. **T2** (P1), option `8`: `INC001` / `Smoke cleared` → `ALERT_CLOSED`
7. **T3**, option `9`: `INC002` / `SAFE` → `STATUS_REJECTED Incident_Closed`. **T2**, option `7` on `INC002` → `ALERT_DENIED Incident_Closed`.

**We point out:**
- Step 3: the server keeps only the latest status per client: `server_state.json` → `status_reports` → `INC002` → `Alice: SAFE`.
- Step 5: C1 and C2 show `ALL CLEAR` with **Version 4** and ACK it. T1 logs `INC002 v4 received and confirmed by Alice` and `... by Bob`, and `server_state.json` shows INC002 with `"status": "CLOSED"` and `"version": 4`.
- Step 6: INC001 was only a WARNING, yet C2 (the client that received it) gets `ALL CLEAR` with Version 2 and still ACKs it (`INC001 v2 received and confirmed by Bob`): ALL_CLEAR always needs an ACK, whatever the incident's severity.

## 6. Peer-to-peer attachments

Covers: *ATTACH_REQ → ATTACH_INFO*, *ATTACH_DENIED*, *GET_ATTACHMENT → ATTACH_DATA + File_Size bytes, from the publisher*, *checksum verification*, *concurrent downloads (C1 and C2)*.

1. **T2** (P1), option `6`: `FIRE` / `HALL` / `WARNING` / `Fire drill` / `Evacuation map attached` / `map.txt` → `INC003`
2. **T3** (C1), option `11`: `INC003` / `wrong.pdf` → `ATTACH_DENIED File_Mismatch`; then option `11`: `INC999` / `map.txt` → `ATTACH_DENIED Unknown_Incident`
3. **T3** and **T4**, option `11`: `INC003` / `map.txt`. We type the file name in both terminals, then press Enter in each one quickly.

**We point out:**
- Each client first asks the **server** over UDP: `ATTACH_REQ` → `ATTACH_INFO` with the publisher's name, IP and TCP port 7001.
- It then connects **directly to P1** over TCP: `GET_ATTACHMENT` → `ATTACH_DATA` with `File_Size` and a SHA-256 `Checksum`, then exactly `File_Size` bytes. T1 shows no file traffic: the file never goes through the server.
- Each client checks the checksum and replies `ATTACH_OK`, and the file is saved as `downloads/map.txt`.
- P1 serves each client on its own connection and thread (two `Subscriber confirmed: map.txt` lines in T2, one per client), separate from the thread that receives its UDP messages.

On one laptop, a transfer takes only milliseconds, so two people pressing Enter can't make two downloads overlap visibly. If the TA asks about concurrency, we explain the thread per connection and run `python3 -m unittest -v tests.test_demo_scenarios.TestAttachments`: `test_publisher_serves_others_while_a_transfer_is_open` keeps one transfer open and checks that P1 still serves a second client and still publishes over UDP.

**Persistence of attachment metadata and closed incidents**

4. **T1**: `Ctrl+C`, then start the server again: `python3 -m server.emergency_server --ack-timeout 1`
5. **T3** (C1), option `11`: `INC003` / `map.txt` → the download works again.

We point out that `server_states/server_state.json` still has INC001 and INC002 as `CLOSED` (versions 2 and 4), INC003 as `ACTIVE` with `"attachment": "map.txt"` and `"publisher": "CampusSecurity"`, and C1's `SAFE` status. The restarted server answered `ATTACH_REQ` with P1's endpoint without anyone registering or publishing again.

## 7. Simulated failures: corrupted file, incomplete file, unavailable publisher

Covers: *checksum mismatch or incomplete transfer → ATTACH_ERROR*, *unreachable publisher*, and the failures the TA may ask us to simulate.

First we delete the copy downloaded in scenario 6, so we can show that a failed download saves nothing:
`rm downloads/map.txt` (PowerShell: `Remove-Item downloads/map.txt`).

**Corrupted file**
1. **T2**: we type `q`, then restart P1 with `python3 -m client.client_app 6003 --simulate-file-error corrupt`
2. **T3**, option `11`: `INC003` / `map.txt`

We point out that P1 restores its profile (`Restored CampusSecurity`) and logs `SIMULATED corrupt file: changed the first byte of map.txt after computing its checksum`.
C1's SHA-256 doesn't match, so it replies `ATTACH_ERROR Checksum_Mismatch`, retries up to 3 times, then gives up: `downloads/map.txt` doesn't exist. P1 logs `Subscriber reported error: Checksum_Mismatch`.

**Incomplete file**: we do the same with `--simulate-file-error incomplete`. P1 sends half of `File_Size` bytes and closes the connection, so C1 replies `ATTACH_ERROR Incomplete_Transfer` and retries. P1 logs `Subscriber reported error: Incomplete_Transfer`.

**Unavailable publisher**
1. **T2**: we type `q`. P1 stays registered, but nothing listens on TCP port 7001 any more.
2. **T3**, option `11`: `INC003` / `map.txt`. The server still answers `ATTACH_INFO`, but the connection is refused: `attempt 1/3 failed` ... `3/3`, then `Attachment download failed after 3 attempts.`
3. **T2**: we start P1 normally again (`python3 -m client.client_app 6003`). It reloads which file belongs to which incident from its profile, and option `11` in T3 now succeeds.

If the TA asks for a publisher that has **de-registered** (option `2` in T2), the server refuses straight away with `ATTACH_DENIED Publisher_Unavailable`, without giving out an endpoint. We do this last, because P1 can't close its incidents afterwards.

## 8. Malformed and unexpected messages

Covers: *error/exception handling*, *STATUS_REJECTED for a non-registered client*. Our menus only send well-formed requests, so we send these from any free terminal.

A malformed datagram (not JSON): there's no reply, and T1 logs a warning `[('127.0.0.1', ...)] Error: Invalid UTF-8 JSON` and keeps running.
```bash
python3 -c "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'not json', ('127.0.0.1', 5000))"
```

A status report from a client that never registered gets `STATUS_REJECTED Not_Registered`:
```bash
python3 -c "import socket, json; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2); s.sendto(json.dumps({'type': 'STATUS_REPORT', 'rq': 1, 'data': {'Incident_ID': 'INC003', 'Name': 'Ghost', 'Status': 'SAFE'}}).encode(), ('127.0.0.1', 5000)); print(s.recv(4096).decode())"
```

If the TA asks about other abnormal cases, the README's [Error handling (§4)](README.md#error-handling-4) table lists how we handle each of the 13 cases in the project description, with its log line and test.

## Where we look

| What | Where |
|------|-------|
| Every message the server sent and received | T1, and `logs/server.log` |
| Every message a client sent and received, including peer transfers | its terminal, and `logs/client_<udp_port>.log` |
| What the server saved (users, subscriptions, incidents, status reports, delivery status) | `server_states/server_state.json` |
| A client's saved profile | `profiles/<udp_port>.json` |

## Automated version

| Scenario | Test in `tests/test_demo_scenarios.py` |
|----------|------------------------------------------|
| 1. Registration and subscription | `tests/test_registration.py`, `tests/test_subscriptions.py` |
| 2. Publishing and distribution | `test_only_matching_clients_receive_the_alert`, `test_subscriber_cannot_publish` |
| 3. CRITICAL alert, client not answering | `test_client_not_answering_becomes_unconfirmed` |
| 4. Server restart, lost ACKs, duplicates | `test_restart_then_get_active_alerts`, `test_critical_alert_resent_then_unconfirmed` |
| 5. Update, status reports, close | `test_update_status_report_and_close` |
| 6. Peer-to-peer attachments | `test_two_clients_download_at_once`, `test_publisher_serves_others_while_a_transfer_is_open` |
| 7. Simulated failures | `test_corrupt_file`, `test_incomplete_file`, `test_publisher_offline`, `test_publisher_deregistered` |
| 8. Malformed messages | `tests/test_robustness.py` (`TestMalformedDatagram`), `tests/test_status_reports.py` |
