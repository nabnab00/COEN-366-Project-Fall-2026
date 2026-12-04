# CENRS demo script

Our script for the 30-minute demo, following `COEN366-F2026-Demo-Marking-Scheme-V2.pdf`.
We run the scenarios in order: later ones use the incidents created earlier (INC001, INC002, INC003).
If the TA asks for a different order, we use the Incident_ID that `ALERT_ACCEPTED` printed.

Every command is run from the repository folder, and is given for macOS (`python3`) and Windows (`py`, in PowerShell).
`tests/test_demo_scenarios.py` runs these scenarios automatically: `python3 -m unittest -v tests.test_demo_scenarios` (Windows: `py`).

## Before the slot

We arrive 10 minutes early and have all nodes started, registered and subscribed before the slot begins.

| Laptop | Person | Node | Terminal | OS |
|--------|--------|------|----------|----|
| A | Jacques | Emergency Server S | T1 | macOS |
| B | Dipi | Publisher P1 | T2 | Windows |
| C | Resham | Subscriber C1 | T3 | Windows |
| D | Nabil | Client C2 (BOTH) | T4 | Windows |
| E | Patricia | Extra client (scenarios 1 and 8) | T5 | Windows |

### 1. Network

- All five laptops join the **same phone hotspot** (campus Wi-Fi blocks traffic between devices), with VPNs off.
  Connect **before** registering anyone. If a laptop's IP changes later, restart that client: it re-REGISTERs with
  `Replace=True` and keeps subscriptions.
- On each **Windows** laptop: Settings → Network & Internet → Wi-Fi → the hotspot → **Network profile type: Private**,
  and we allow Python on **private networks** when the firewall asks. Otherwise clients miss ALERTs and P1 / C2 can't serve files.
- The server uses port **5050**: on macOS, AirPlay Receiver holds port 5000.

### 2. Reset every laptop

```bash
# macOS
rm -rf server_states profiles logs downloads shared_files
# Windows
Remove-Item -Recurse -Force server_states, profiles, logs, downloads, shared_files -ErrorAction SilentlyContinue
```

Dipi (laptop B) also creates P1's attachment:

```bash
# macOS and Windows
mkdir shared_files
# macOS
echo "Exit by the east stairs" > shared_files/map.txt
# Windows
Set-Content shared_files/map.txt "Exit by the east stairs"
```

### 3. Start the server (Jacques, T1)

```bash
# macOS
python3 -m server.emergency_server 5050 --host 0.0.0.0 --ack-timeout 1
# Windows
py -m server.emergency_server 5050 --host 0.0.0.0 --ack-timeout 1
```

T1 prints the IP for the clients: `Clients on other laptops connect with:  --server-host <IP> --server-port 5050`.
With `--ack-timeout 1`, the server resends after 1 s, 2 s and 4 s, so a missing ACK becomes UNCONFIRMED after about 7 s.

### 4. Start the clients (Dipi T2, Resham T3, Nabil T4, Patricia T5)

In each client terminal (and in any new one), we first save the IP that T1 printed:

```bash
# macOS
SERVER=172.20.10.8
# Windows
$SERVER = "172.20.10.8"
```

`ping $SERVER` checks the connection. Then we start and register the clients (macOS: `python3` instead of `py`):

| Terminal | Start command | Option `1` (Name / Role / TCP Port) | Option `3` (Location / Category) |
|----------|---------------|-------------------------------------|----------------------------------|
| T2 (Dipi, P1) | `py -m client.client_app 6003 --server-host $SERVER --server-port 5050` | `CampusSecurity` / `PUBLISHER` / `7001` | — |
| T3 (Resham, C1) | `py -m client.client_app 6001 --server-host $SERVER --server-port 5050` | `Alice` / `SUBSCRIBER` / `0` | `HALL` / `FIRE` |
| T4 (Nabil, C2) | `py -m client.client_app 6002 --server-host $SERVER --server-port 5050` | `Bob` / `BOTH` / `7002` | `ALL` / `FIRE` |

Patricia only sets `SERVER` in T5 for now.

Every node prints each message it sends (`SEND ->`) and receives (`RECV <-`, with `[TCP]` for TCP), and writes the same lines to `logs/` on its laptop.

**If the network fails:** we run every node on Jacques's MacBook, one terminal each, with `SERVER=127.0.0.1`.

## 1. Registration and subscription

Covers: *REGISTER → REGISTERED*, *REGISTER-DENIED and DE-REGISTER*, *SUBSCRIBE / SUBSCRIPTION-DENIED / UNSUBSCRIBE*, *separate machines*.

We point out, from the setup above:
- Each `REGISTERED` carries the location and category lists, with the same RQ# as its `REGISTER`.
- T1 (Jacques) shows each client's own IP (`RECV <- <client IP>:600x`): every node is on its own laptop.
- P1 and C2 print `File server listening on TCP port 7001` / `7002`: they serve attachments directly to other peers.

In **T5** (Patricia), we start a fifth client. If her laptop can't connect, we use a second window on Dipi's laptop instead.

```bash
# macOS
python3 -m client.client_app 6009 --server-host $SERVER --server-port 5050
# Windows
py -m client.client_app 6009 --server-host $SERVER --server-port 5050
```

1. Option `1`: `Alice` / `SUBSCRIBER` / `0` → `REGISTER-DENIED Name_Already_Exists`
2. Option `1`: `Visitor` / `ADMIN` / `0` → `REGISTER-DENIED Invalid_Role`
3. Option `1`: `Visitor` / `SUBSCRIBER` / `0` → `REGISTERED`
4. Option `2` → `DE-REGISTERED`. On Jacques's laptop, `server_states/server_state.json` no longer lists Visitor. Then `q` in T5.

In **T3** (Resham, C1):
1. Option `3`: `HALL` / `FLOOD` → `SUBSCRIPTION-DENIED Invalid_Category`
2. Option `4`: `HALL` / `FIRE` → `UNSUBSCRIBED`, then option `3`: `HALL` / `FIRE` → `SUBSCRIBED`

## 2. Publishing and alert distribution

Covers: *PUBLISH_ALERT → ALERT_ACCEPTED*, *SUBSCRIBER tries to publish → ALERT_DENIED*, *only matching subscriptions receive it*, *Title / Description with spaces*.

1. **T2** (Dipi, P1), option `6`: `FIRE` / `EV` / `WARNING` / `Smoke in the EV lobby` / `Use the south exit` / *(empty attachment)* → `ALERT_ACCEPTED` with `INC001`
2. **T3** (Resham, C1), option `6`: `FIRE` / `HALL` / `INFO` / `Test` / `Test` / *(empty)* → `ALERT_DENIED Unauthorized_Role`, from the server (also in T1)

We point out: only C2 receives INC001 (its `ALL/FIRE` matches FIRE at EV; C1's `HALL/FIRE` doesn't), with `Version: 1` and the spaces kept.
`server_state.json` shows INC001 with `"version": 1` and `"status": "ACTIVE"`.

## 3. CRITICAL alert: ACKs, a client that doesn't answer, reconnecting

Covers: *ALERT_ACK with the same RQ#*, *timeout + retransmission (max. 3)*, *UNCONFIRMED; server keeps serving others*, *several timers at once*, *CRITICAL update requires ACK again*, *GET_ACTIVE_ALERTS*.

1. **T2** (Dipi, P1), option `6`: `FIRE` / `HALL` / `CRITICAL` / `Fire alarm` / `Evacuate now` / *(empty)* → `INC002`
2. **T3** (Resham, C1): `q`. C1 stays registered but no longer answers (a lost ACK).
3. **T4** (Nabil, C2): option `9`, `INC002`, `SAFE`, but **don't press Enter after `SAFE` yet**.
4. **T2** (Dipi, P1), option `7`: `INC002` / `CRITICAL` / `Fire spreading` / `Stay away from the Hall building` → `ALERT_UPDATED`, Version 2.
   While T1 is still resending to C1, we press Enter in **T4** (Nabil) → `STATUS_RECORDED`.
5. After about 7 s, **T3** (Resham) starts C1 again, then option `10`:
   ```bash
   # macOS
   python3 -m client.client_app 6001 --server-host $SERVER --server-port 5050
   # Windows
   py -m client.client_app 6001 --server-host $SERVER --server-port 5050
   ```
6. **Bonus, delivery statistics:** **T2** (Dipi, P1), option `12`, Incident ID `INC002`
   (or the GUI's **Delivery** page, or an incident's **Delivery** button).

We point out:
- Step 1: C1 and C2 ACK with the **same RQ#** as the ALERT. T1 (Jacques): `[ALERT_ACK] INC002 v1 received and confirmed by Alice` and `... by Bob`.
- Step 4: the CRITICAL update needs an ACK again. Bob confirms v2; for Alice, T1 logs `[RETRANSMIT] ... (attempt 2/3)`, `(attempt 3/3)`,
  then `[UNCONFIRMED] ... to Alice after 3 attempts`. Meanwhile it answered C2's status report: each subscriber has its own timer.
- Step 5: `Restored Alice on UDP port 6001`, and option `10` returns over **TCP** `ACTIVE_ALERTS` with one record: INC002 at
  **Version 2** with Incident_ID, Version, Category, Location, Severity, Status, Title, Description and Attachment.
  INC001 (at EV) isn't included: it doesn't match C1's subscriptions.
- Step 6: `GET_DELIVERY_STATS` over **TCP** shows Bob **CONFIRMED** and Alice **UNCONFIRMED** for INC002, with Bob's reported `SAFE`.
  Only the incident's publisher may ask: a SUBSCRIBER is denied with `Unauthorized_Role`.

## 4. Server restart, lost ACKs and duplicate detection

Covers: *server persistence*, *duplicate detection at the client*, *CRITICAL update requires ACK again*.

1. **T1** (Jacques): `Ctrl+C`, then restart the server ignoring every ALERT_ACK:
   ```bash
   # macOS
   python3 -m server.emergency_server 5050 --host 0.0.0.0 --ack-timeout 1 --drop-rate 1
   # Windows
   py -m server.emergency_server 5050 --host 0.0.0.0 --ack-timeout 1 --drop-rate 1
   ```
2. **T2** (Dipi, P1), option `7`: `INC002` / `CRITICAL` / `Fire still spreading` / `Do not re-enter the Hall building`
3. After the two `UNCONFIRMED` lines in T1 (about 7 s): `Ctrl+C`, and restart normally (the command from step 3 of the setup).

We point out:
- Step 1: `STATE Restored users from server_states/server_state.json`, and nobody registers again.
- Step 2: `ALERT_UPDATED` with `'Version': 3`: the restarted server still knew INC002, its version and its publisher.
- T1 drops each ACK (`DROPPED ALERT_ACK ... (simulated packet loss)`) and resends the same ALERT_UPDATE. C1 and C2 ACK every
  copy but show it once, and log `Duplicate ALERT_UPDATE INC002 v3 ... not shown again.` (duplicates are detected by Incident_ID and Version).

## 5. Update, status reports and close

Covers: *UPDATE_ALERT → ALERT_UPDATED → ALERT_UPDATE*, *invalid update rejected*, *STATUS_REPORT / STATUS_REJECTED*, *CLOSE_ALERT → ALERT_CLOSED → ALL_CLEAR*.

1. **T4** (Nabil, C2), option `7`: `INC002` / `INFO` / `Not mine` / `Test` → `ALERT_DENIED Not_Incident_Publisher`
2. **T2** (Dipi, P1), option `7`: `INC999` / `INFO` / `Test` / `Test` → `ALERT_DENIED Unknown_Incident`
3. **T3** (Resham, C1), option `9`: `INC002` / `NEED_HELP`, then `INC002` / `SAFE` → `STATUS_RECORDED` twice
4. **T3** (Resham), option `9`: `INC999` / `SAFE` → `STATUS_REJECTED Unknown_Incident`
5. **T2** (Dipi), option `8`: `INC002` / `Fire out, building reopened` → `ALERT_CLOSED`
6. **T2** (Dipi), option `8`: `INC001` / `Smoke cleared` → `ALERT_CLOSED`
7. **T3** (Resham), option `9`: `INC002` / `SAFE` → `STATUS_REJECTED Incident_Closed`. **T2** (Dipi), option `7` on `INC002` → `ALERT_DENIED Incident_Closed`

We point out:
- Step 3: only the latest status is kept: `server_state.json` → `status_reports` → `INC002` → `Alice: SAFE`.
- Step 5: C1 and C2 get `ALL CLEAR` at **Version 4** and ACK it; INC002 is `"status": "CLOSED"`, `"version": 4`.
- Step 6: INC001 was only a WARNING, yet C2 still ACKs its `ALL CLEAR` (`INC001 v2 received and confirmed by Bob`): ALL_CLEAR always needs an ACK.

## 6. Peer-to-peer attachments

Covers: *ATTACH_REQ → ATTACH_INFO*, *ATTACH_DENIED*, *GET_ATTACHMENT → ATTACH_DATA + File_Size bytes*, *checksum*, *concurrent downloads*, *attachment metadata persistence*.

1. **T2** (Dipi, P1), option `6`: `FIRE` / `HALL` / `WARNING` / `Fire drill` / `Evacuation map attached` / `map.txt` → `INC003`
2. **T3** (Resham, C1), option `11`: `INC003` / `wrong.pdf` → `ATTACH_DENIED File_Mismatch`; then `INC999` / `map.txt` → `ATTACH_DENIED Unknown_Incident`
3. **T3** (Resham) and **T4** (Nabil), option `11`: `INC003` / `map.txt`, pressing Enter in both at about the same time.
4. **T1** (Jacques): `Ctrl+C` and restart normally. **T3** (Resham), option `11`: `INC003` / `map.txt` → works again.

We point out:
- The client asks the **server** over UDP: `ATTACH_INFO` gives the publisher's name, **Dipi's IP** and TCP port 7001.
- It then connects **directly to Dipi's laptop** over TCP: `ATTACH_DATA` with `File_Size` and a SHA-256 `Checksum`, then the bytes.
  T1 shows no file traffic. Each client checks the checksum, replies `ATTACH_OK`, and saves `downloads/map.txt` on its own laptop.
- P1 serves each client on its own thread: two `Subscriber confirmed: map.txt` lines in T2.
  A small transfer takes milliseconds, so if the TA asks about concurrency we also run
  `python3 -m unittest -v tests.test_demo_scenarios.TestAttachments` (Windows: `py`), which holds one transfer open while P1 serves another client.
- Step 4: after the restart, `server_state.json` still has INC001 and INC002 `CLOSED` (versions 2 and 4), INC003 `ACTIVE` with
  `"attachment": "map.txt"` and `"publisher": "CampusSecurity"`, and the status reports.

## 7. Simulated failures: corrupted file, incomplete file, unavailable publisher

Covers: *checksum mismatch / incomplete transfer → ATTACH_ERROR*, *unreachable publisher*, *publisher no longer registered*.

First, Resham deletes the copy from scenario 6, to show that a failed download saves nothing:

```bash
# macOS
rm downloads/map.txt
# Windows
Remove-Item downloads/map.txt
```

**Corrupted file**
1. **T2** (Dipi): `q`, then restart P1 with a simulated error:
   ```bash
   # macOS
   python3 -m client.client_app 6003 --server-host $SERVER --server-port 5050 --simulate-file-error corrupt
   # Windows
   py -m client.client_app 6003 --server-host $SERVER --server-port 5050 --simulate-file-error corrupt
   ```
2. **T3** (Resham), option `11`: `INC003` / `map.txt`

P1 prints `Restored CampusSecurity` and `SIMULATED corrupt file: changed the first byte of map.txt after computing its checksum`.
C1 replies `ATTACH_ERROR Checksum_Mismatch` and retries 3 times, then gives up with no file saved. P1 logs `Subscriber reported error: Checksum_Mismatch`.

**Incomplete file**: the same with `incomplete` instead of `corrupt`. P1 sends half the bytes and closes the connection:
C1 replies `ATTACH_ERROR Incomplete_Transfer`, and P1 logs `Subscriber reported error: Incomplete_Transfer`.

**Unavailable publisher**
1. **T2** (Dipi): `q`. P1 stays registered, but nothing listens on port 7001.
2. **T3** (Resham), option `11`: `INC003` / `map.txt`. The server still answers `ATTACH_INFO`, but each connection fails:
   `attempt 1/3 failed` ... `3/3`, then `Attachment download failed after 3 attempts.`
   A Windows publisher's firewall may drop the connection instead of refusing it: each attempt then times out after 10 s (about 30 s in all).
3. **T2** (Dipi): restart P1 normally (the start command from the setup). It reloads its attachments from its profile, and option `11` in T3 now succeeds.

**Publisher no longer registered** (last, because P1 can't close its incidents afterwards): **T2** (Dipi), option `2` → `DE-REGISTERED`.
Then **T3** (Resham), option `11`: `INC003` / `map.txt` → `ATTACH_DENIED Publisher_Unavailable`, with no endpoint given out.

## 8. Malformed and unexpected messages

Covers: *error/exception handling*, *STATUS_REJECTED for a non-registered client*.
Our menus only send well-formed requests, so Patricia sends these from **T5**, where `SERVER` is set.

A datagram that isn't JSON: no reply, and T1 (Jacques) logs `[('<Patricia's IP>', ...)] Error: Invalid UTF-8 JSON` and keeps running.

```bash
# macOS
python3 -c "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'not json', ('$SERVER', 5050))"
# Windows
py -c "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'not json', ('$SERVER', 5050))"
```

A status report from a client that never registered → `STATUS_REJECTED Not_Registered`:

```bash
# macOS
python3 -c "import socket, json; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2); s.sendto(json.dumps({'type': 'STATUS_REPORT', 'rq': 1, 'data': {'Incident_ID': 'INC003', 'Name': 'Ghost', 'Status': 'SAFE'}}).encode(), ('$SERVER', 5050)); print(s.recv(4096).decode())"
# Windows
py -c "import socket, json; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2); s.sendto(json.dumps({'type': 'STATUS_REPORT', 'rq': 1, 'data': {'Incident_ID': 'INC003', 'Name': 'Ghost', 'Status': 'SAFE'}}).encode(), ('$SERVER', 5050)); print(s.recv(4096).decode())"
```

For other abnormal cases, the README's [Error handling (§4)](README.md#error-handling-4) table lists how we handle each one.

## Where we look

| What | Where |
|------|-------|
| Server messages | T1 and `logs/server.log` (Jacques) |
| Client messages, including peer transfers | each client's terminal and `logs/client_<udp_port>.log` on its laptop |
| Server state (users, subscriptions, incidents, status reports, delivery status) | `server_states/server_state.json` (Jacques) |
| A client's profile | `profiles/<udp_port>.json` on its laptop |
| P1's attachment / downloads | `shared_files/map.txt` (Dipi) / `downloads/map.txt` (Resham, Nabil) |
