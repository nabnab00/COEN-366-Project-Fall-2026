# COEN-366-Project-Fall-2026
Campus Emergency Notification and Response System (CENRS)

## Table of contents
- [Project structure](#project-structure)
- [Running the system](#running-the-system)
  - [Requirements](#requirements)
  - [Commands for your operating system](#commands-for-your-operating-system)
  - [Starting the server](#starting-the-server)
  - [Starting a client](#starting-a-client)
  - [Desktop app](#desktop-app)
  - [Example session](#example-session)
  - [Running on several laptops](#running-on-several-laptops)
  - [Recovering after a restart](#recovering-after-a-restart)
  - [Resetting everything](#resetting-everything)
  - [Current limitations](#current-limitations)
- [Protocol decisions](#protocol-decisions)
  - [TCP framing](#tcp-framing)
  - [REGISTER and Replace](#register-and-replace)
  - [PUBLISH_ALERT](#publish_alert)
  - [ALERT](#alert)
  - [ALERT_ACK](#alert_ack)
  - [UPDATE_ALERT / ALERT_UPDATE](#update_alert--alert_update)
  - [STATUS_REPORT](#status_report)
  - [ATTACH_REQ / ATTACH_INFO](#attach_req--attach_info)
  - [Peer attachment transfer](#peer-attachment-transfer)
  - [GET_DELIVERY_STATS (bonus)](#get_delivery_stats-bonus)
  - [Error handling (§4)](#error-handling-4)
- [Logging](#logging)
  - [Log line format](#log-line-format)
  - [Logger or print?](#logger-or-print)
  - [Log levels](#log-levels)
  - [How to log in your code](#how-to-log-in-your-code)
- [Running the tests](#running-the-tests)
  - [How the tests work](#how-the-tests-work)
  - [Adding a test](#adding-a-test)
  - [If a test fails](#if-a-test-fails)

## Project structure

```
COEN-366-Project-Fall-2026/
├── server/
│   ├── emergency_server.py   UDP + TCP listeners: one thread per UDP message / TCP connection
│   ├── registration.py       REGISTER / DE-REGISTER
│   ├── subscriptions.py      SUBSCRIBE / UNSUBSCRIBE, and matches() for alert matching
│   ├── incidents.py          Incident model (version, ACTIVE/CLOSED) and the Incident_ID generator
│   ├── publish.py            PUBLISH_ALERT
│   ├── alerts.py             ALERT distribution and UPDATE_ALERT / ALERT_UPDATE
│   ├── status_reports.py     STATUS_REPORT
│   ├── attachments.py        ATTACH_REQ → ATTACH_INFO / ATTACH_DENIED (over UDP)
│   ├── active_alerts.py      GET_ACTIVE_ALERTS over TCP
│   ├── delivery_stats.py     GET_DELIVERY_STATS over TCP (bonus: only for publishers)
│   ├── acks.py               ALERT_ACK handling
│   ├── retransmission.py     CRITICAL / ALL_CLEAR retransmission timers
│   └── server_state.py       users, incidents, status reports, delivery status; saved to and loaded from a JSON file
├── client/
│   ├── client_app.py         CENRSClient: sends requests, receives replies on a background thread, saves its profile
│   ├── commands.py           the terminal menu
│   ├── gui.py                the desktop app (Tkinter): same client, with windows instead of the menu
│   └── peer_file_server.py   a publisher's TCP file server for attachments
├── shared/                   code used by both server and client
│   ├── protocol.py           message encoding and decoding
│   ├── tcp.py                TCP framing: JSON header line + read/write exact byte counts
│   ├── constants.py          roles, locations, categories, severities, user and incident statuses, and the RQ# generator
│   └── logger.py             logger setup and the SEND/RECV log helpers
└── tests/                    automated tests (see Running the tests)
```

---
Created when the system runs (all in `.gitignore`):

| Folder | Contents |
|--------|----------|
| `server_states/` | the server's saved state (users, incidents, status reports, delivery status, alert recipients) |
| `profiles/` | each client's saved profile (name, role, subscriptions, publisher attachment map) |
| `logs/` | log files for the server and each client |
| `shared_files/` | files a PUBLISHER/BOTH client sends to peer subscribers (put attachments here before publishing) |
| `downloads/` | files a subscriber saved after a successful peer download |

Every message is a JSON object with the same three fields:
```json
{"type": "REGISTER", "rq": 1, "data": {"Name": "Alice", "Role": "SUBSCRIBER", "IP": "127.0.0.1", "UDP_Port": 6001, "TCP_Port": 0}}
```
`type` is the message type, `rq` is the RQ# (request number), and `data` holds the message's fields.
A reply carries the same `rq` as the request it answers.

## Running the system

Run every command from the repository root, one terminal per process.
For the demo (one laptop per node, following the demo marking scheme), follow [DEMO.md](DEMO.md).

### Requirements
- Python 3.10 or later
- No packages to install: the code only uses Python's standard library
- The desktop app uses Tkinter, which comes with the python.org installers for Windows and macOS. If `import tkinter` fails:
  - macOS with Homebrew Python: `brew install python-tk@3.15` (use your Python's version, from `python3 --version`)
  - Linux: `sudo apt install python3-tk`

### Commands for your operating system
The rest of this README writes commands with `python3`, as on macOS and Linux.
**On Windows, type `py` instead of `python3`** (or `python` if `py` isn't found). Everything after it is the same.

Open a separate terminal window or tab for the server and for each client, and `cd` into the repository folder in each one.

#### macOS
Terminal app: **Cmd + T** opens a new tab.
```bash
python3 --version                                # check Python is installed (3.10 or later)
python3 -m server.emergency_server               # start the server
python3 -m client.client_app 6001                # start a client
python3 -m unittest -v                           # run the tests
rm -rf server_states profiles logs downloads shared_files   # reset everything
```

#### Linux
Most terminals: **Ctrl + Shift + T** opens a new tab.
```bash
python3 --version
python3 -m server.emergency_server
python3 -m client.client_app 6001
python3 -m unittest -v
rm -rf server_states profiles logs downloads shared_files
```

#### Windows (PowerShell)
Windows Terminal: **Ctrl + Shift + T** opens a new tab.
```powershell
py --version
py -m server.emergency_server
py -m client.client_app 6001
py -m unittest -v
Remove-Item -Recurse -Force server_states, profiles, logs, downloads, shared_files -ErrorAction SilentlyContinue
```
If Windows Defender Firewall asks whether to allow Python on the network, allow it on private networks.

### Starting the server
```bash
python3 -m server.emergency_server
```
The server listens on UDP `127.0.0.1:5000` and on TCP at the same host and port number by default.
To accept clients on other laptops, start it with `--host 0.0.0.0` (see [Running on several laptops](#running-on-several-laptops)).
It saves its state to `server_states/server_state.json`.
On startup it restores the saved users, subscriptions, incidents, status reports, alert recipients and delivery status (see [Recovering after a restart](#recovering-after-a-restart)).

Optional arguments (only needed for testing and the demo; [DEMO.md](DEMO.md) uses `--ack-timeout` and `--drop-rate`):

| Argument | Default | Meaning |
|----------|---------|---------|
| `port` | `5000` | UDP port the server listens on |
| `state_file` | `server_state.json` | state file name, inside `server_states/` |
| `--host` | `127.0.0.1` | IP address to listen on; `0.0.0.0` accepts clients on other machines |
| `--tcp-port` | same as `port` | TCP port for `GET_ACTIVE_ALERTS` and TCP services |
| `--ack-timeout` | `2.0` | seconds to wait for the first ALERT_ACK; doubles on each retry |
| `--drop-rate` | `0.0` | chance (0 to 1) of ignoring a received ALERT_ACK, to simulate packet loss |

```bash
python3 -m server.emergency_server 5099 test.json     # test server: port 5099, server_states/test.json
python3 -m server.emergency_server --tcp-port 5100    # TCP on 5100, UDP on 5000
python3 -m server.emergency_server --drop-rate 0.5    # ignore about half of the ALERT_ACKs (demo of lost ACKs)
```

### Starting a client
Start each client in its own terminal, with its own UDP port:
```bash
python3 -m client.client_app 6001
python3 -m client.client_app 6002
```
- Use a port from 1024 to 65535, other than the server's port.
- The client saves its profile in `profiles/`. Starting it again on the same port restores that profile.
- With no port, the client picks a free port the first time and saves it in `profiles/client_profile.json`.

Optional arguments (only needed for testing and the demo):

| Argument | Default | Meaning |
|----------|---------|---------|
| `--server-host` | `127.0.0.1` | IP address of the server, when it runs on another laptop |
| `--server-port` | `5000` | UDP port of the server to talk to |
| `--server-tcp-port` | same as `--server-port` | TCP port of the server |
| `--simulate-file-error` | off | publisher only: `corrupt` changes one byte of each attachment after computing its checksum (the subscriber replies `ATTACH_ERROR Checksum_Mismatch`); `incomplete` sends half of `File_Size` bytes and closes the connection (`Incomplete_Transfer`) |

```bash
python3 -m client.client_app 6101 --server-port 5099                 # talk to the test server
python3 -m client.client_app 6001 --server-host 192.168.1.20         # talk to a server on another laptop
python3 -m client.client_app 6003 --simulate-file-error corrupt      # a publisher that sends corrupted files
```
When switching to a different server, use a client port you haven't used before.
Otherwise the client restores a profile that the other server has never heard of.

#### Menu

| Option | Action | You are asked for |
|--------|--------|-------------------|
| `1` | Register | name, role (`SUBSCRIBER`, `PUBLISHER` or `BOTH`), TCP port (`0` for a subscriber; publishers need a real port) |
| `2` | De-register | — |
| `3` | Subscribe | location, category |
| `4` | Unsubscribe | location, category |
| `5` | List subscriptions | — |
| `6` | Publish alert | category, location, severity, title, description, attachment |
| `7` | Update alert | incident ID, severity, title, description |
| `8` | Close alert | incident ID, reason |
| `9` | Status report | incident ID, status (`SAFE`/`NEED_HELP`/`LEFT_AREA`) |
| `10` | Get active alerts | active incidents matching your subscriptions |
| `11` | Download attachment | incident ID, file name (Role: SUBSCRIBER/BOTH) |
| `12` | Delivery stats | Optional incident ID (blank = all of your incidents; Role: PUBLISHER/BOTH) |
| `q` | Quit | — |

Locations: `HALL`, `EV`, `JMSB`, `LOYOLA`, `SGW`, `ALL`
Categories: `FIRE`, `SECURITY`, `WEATHER`, `POWER`, `BUILDING`, `GENERAL`, `ALL`
`ALL` is a wildcard: `ALL/FIRE` matches a fire alert at any location.

### Desktop app
`client/gui.py` is a window-based version of the client. It runs the same `CENRSClient`, so every button sends the same UDP and TCP messages as the menu, and they appear in the logs as usual. It takes the same arguments as the text client and restores the same saved profiles, so you can switch between the two.

```bash
py -m client.gui 6101                      # Windows
python3 -m client.gui 6101                 # macOS / Linux
python3 -m client.gui 6101 --server-port 5099 --server-tcp-port 5099
python3 -m client.gui 6003 --simulate-file-error corrupt   # a publisher window that sends corrupted files
```

| Page | What it does | Messages |
|------|--------------|----------|
| Register | name, role and (for publishers) a TCP port | `REGISTER` |
| Live alerts (SUBSCRIBER and BOTH only) | alerts as they arrive, newest first, coloured by severity; a banner for CRITICAL alerts; buttons to report SAFE / NEED HELP / LEFT AREA | `ALERT`, `ALERT_UPDATE`, `ALL_CLEAR`, `ALERT_ACK` (automatic), `STATUS_REPORT` |
| Active incidents (SUBSCRIBER and BOTH only) | every active incident matching your subscriptions, with details and status buttons | `GET_ACTIVE_ALERTS` (TCP) |
| Subscriptions (SUBSCRIBER and BOTH only) | add and remove location/category pairs, including `ALL` | `SUBSCRIBE`, `UNSUBSCRIBE` |
| Publish (PUBLISHER and BOTH only) | publish with an optional attachment (copied into `shared_files/` for the file server), then update or close your incidents | `PUBLISH_ALERT`, `UPDATE_ALERT`, `CLOSE_ALERT` |
| Delivery (PUBLISHER and BOTH only) | who confirmed, is still pending, or timed out as unconfirmed for your CRITICAL / ALL_CLEAR messages; optional filter from an incident's Delivery button | `GET_DELIVERY_STATS` (TCP) |
| Activity (PUBLISHER and BOTH only) | the client's log, live: every message sent and received, TCP lines marked | — |
| Deregister (top right) | removes the registration and the saved profile | `DE-REGISTER` |

A PUBLISHER account only sends alerts: the server refuses its subscriptions and sends it no alerts, so the app opens it on Publish. Register as BOTH to publish and receive alerts.

- **No reply:** if the server doesn't answer a request within 4 seconds, the app says so in the bar at the bottom.
- **Your incidents** are remembered in `profiles/incidents_<udp_port>.json`, so they are still listed after a restart.
- **Attachment downloads:** the Download button calls `CENRSClient.download_attachment`, the same as menu option `11`, and saves the file in `downloads/`.
- **How it connects:** the app adds a listener to `client.listeners`. After the client handles each server message, it calls `listener(msg, request)`, where `request` is the `(msg_type, payload)` that message answers. Tkinter can only be updated from its own thread, so the listener puts each message on a queue that the window reads every 100 ms.

### Example session
```bash
# Terminal 1
python3 -m server.emergency_server

# Terminal 2: Alice
python3 -m client.client_app 6001      # 1 → Alice, SUBSCRIBER, 0    then 3 → HALL, FIRE

# Terminal 3: Bob
python3 -m client.client_app 6002      # 1 → Bob, SUBSCRIBER, 0      then 3 → ALL, ALL
```
Each terminal shows the messages sent and received; the same lines are written to `logs/`.

#### Example: Publish and Download an Attachment
```bash
# Put the file where the publisher will share it from (the repo root)
mkdir -p shared_files
echo "evacuation map" > shared_files/map.txt

# Terminal 1: server
python3 -m server.emergency_server

# Terminal 2: publisher (needs a free TCP port, e.g. 7001)
python3 -m client.client_app 6003
# 1 --> CampusSecurity, PUBLISHER, 7001
# 6 --> FIRE, HALL, WARNING, Fire alarm, Leave the building, map.txt

# Terminal 3 — subscriber
python3 -m client.client_app 6001
# 1 --> Alice, SUBSCRIBER, 0
# 3 --> HALL, FIRE
# 11 --> INC001, map.txt          # after the alert arrives
# file is saved under downloads/map.txt
```

### Running on several laptops
The server and the clients can each run on a different laptop, for example one server laptop and three client laptops.

1. **Same network.** Connect every laptop to the same Wi-Fi network. A phone hotspot works best: campus and
   other public Wi-Fi networks often block traffic between devices.
2. **Start the server on every interface:**
   ```bash
   python3 -m server.emergency_server --host 0.0.0.0
   ```
   It prints the options to give the clients, with the server laptop's IP:
   ```
   ... [server] INFO    Clients on other laptops connect with:  --server-host 192.168.1.20
   ```
   If it can't find the IP, look it up on the server laptop: `ipconfig getifaddr en0` (macOS),
   `ipconfig` and the Wi-Fi adapter's `IPv4 Address` line (Windows), or `hostname -I` (Linux).

   **macOS server laptop:** AirPlay Receiver already listens on port 5000 on every interface, so with `--host 0.0.0.0`
   the server stops with `TCP port 5000 on 0.0.0.0 is not available`. (On `127.0.0.1` it still starts, which is why
   single-laptop runs work.) Either turn AirPlay Receiver off in **System Settings > General > AirDrop & Handoff**,
   or use another port and give it to the clients too:
   ```bash
   python3 -m server.emergency_server 5050 --host 0.0.0.0           # server
   python3 -m client.client_app 6001 --server-host 192.168.1.20 --server-port 5050   # clients
   ```
3. **Start each client with those options:**
   ```bash
   python3 -m client.client_app 6001 --server-host 192.168.1.20
   python3 -m client.gui 6001 --server-host 192.168.1.20      # or the desktop app
   ```
4. **Allow Python through the firewall** on **every** laptop: the server receives requests, subscribers receive ALERTs
   over UDP, and publishers accept attachment downloads over TCP. On Windows, allow it on private networks when asked,
   and set the Wi-Fi network's **Network profile type** to **Private** (Settings → Network & Internet → Wi-Fi): on a Public
   network, requests still get replies but ALERTs from the server never arrive. On macOS, click **Allow** when asked whether
   Python may accept incoming connections.

Notes:
- When it registers, a client sends the IP it uses to reach the server (`127.0.0.1` when the server is on the same laptop,
  its Wi-Fi IP otherwise). The server sends ALERTs to that IP, and gives it to subscribers that download the client's attachments.
- Clients on different laptops can use the same UDP port, because the server tells clients apart by IP and port.
- Register only after the laptops are on the network you'll use. If a laptop's IP changes later (hotspot reconnect),
  restart that client: it detects the new IP in its profile and re-REGISTERs with `Replace=True` so the server updates
  the endpoint and keeps subscriptions.
- If a client gets no reply, check that the server was started with `--host 0.0.0.0`, that `--server-host` is right,
  and the firewall. `ping <server IP>` from the client laptop shows whether the laptops can reach each other at all.

### Recovering after a restart
**Server.** The server saves its state to `server_states/` after every change and loads it on startup. Kill it and start it again with the same state file, and it remembers:
- registered users (name, role, IP, UDP and TCP ports) and their subscriptions
- incidents, with their version, status (ACTIVE/CLOSED), publisher and attachment name, so `ATTACH_REQ` still works
- status reports, and who received each incident (used for ALL_CLEAR)
- delivery status: a delivery still `PENDING` when the server stopped is loaded as `UNCONFIRMED`, because the retransmission timers did not survive (see [ALERT_ACK](#alert_ack))

Incident IDs continue from the highest saved one, so a restarted server never reuses an ID.

**Client.** A client keeps its profile in `profiles/<udp_port>.json` (name, role, TCP port, subscriptions and, for publishers, which files it shares). To resume:
1. Start the client again **on the same UDP port** (`python3 -m client.client_app 6001`). It prints `Restored <name> on UDP port 6001` and skips registration. The server already knows this name at this IP and port, so it accepts the client's requests straight away. Sending REGISTER again would be denied with `Name_Already_Exists`.
   If the laptop's IP changed since the profile was saved, the client instead re-registers with `Replace` (see [REGISTER and Replace](#register-and-replace))
   and prints `Updated registration for <name>`. If the server doesn't answer, it says so: restart the client once the server is reachable.
2. A publisher's file server restarts on its TCP port and serves the same attachments as before.
3. Choose menu option `10` (`GET_ACTIVE_ALERTS`) to catch up. Alerts sent while the client or the server was down are not resent over UDP, so this is how the client gets every incident that is still active and matches its subscriptions, at its latest version. Incidents fetched this way are remembered, so the same alert arriving later over UDP is not shown twice.

Tested in `tests/test_recovery.py` and `tests/test_persistence.py`.

### Resetting everything
Delete the generated folders to start from scratch
(on Windows, use the PowerShell command in [Commands for your operating system](#commands-for-your-operating-system)):
```bash
rm -rf server_states profiles logs downloads shared_files
```
Reset `server_states/` and `profiles/` **together**. If only the server is reset, clients still believe
they are registered, and the server ignores their DE-REGISTER because it has no record of them.

### Current limitations
- A client gets no feedback if the server never replies (for example, DE-REGISTER for a name the server doesn't know).
  Over UDP, only `ATTACH_REQ` times out (after 5 s); TCP requests time out after 10 s.
- On Windows, sending UDP to a client that has closed its socket makes the server's next receive fail with `ConnectionResetError`. The server logs a warning and keeps running, so the only effect is that warning in the log.

## Protocol decisions
Choices the spec leaves to the team. Copy these into the report's design and 
assumptions sections.

### TCP framing
UDP still sends one JSON object per datagram. TCP is a byte stream, so both ends use `shared/tcp.py` (`TCPConnection`) and the same rule:

1. **Header line.** Every protocol message is one JSON object (same `{type, rq, data}` shape as UDP) encoded as UTF-8 and ended with a single `\n`.
2. **Optional raw bytes.** For attachment transfer, the header may include `File_Size`. The sender then writes exactly that many file bytes on the same connection (`send_bytes`). The receiver reads the header with `recv_message()`, then reads exactly `File_Size` bytes with `recv_exact(n)`.
3. **Limits.** A header line longer than 64 KiB is refused. `recv_exact` rejects a negative size or a size above 16 MiB (`MAX_FILE_SIZE`).

`GET_ACTIVE_ALERTS`, `GET_DELIVERY_STATS`, peer-to-peer `ATTACH_*`, and any later TCP message all use this framing.

### REGISTER and Replace
Request payload: `Name`, `Role`, `IP`, `UDP_Port`, `TCP_Port`, and optionally `Replace` (our extension, not in the spec).

- **Endpoint check.** `IP` and `UDP_Port` must be the address the datagram actually came from, otherwise `REGISTER-DENIED Endpoint_Mismatch`.
  The client sends the IP it uses to reach the server (`127.0.0.1` when the server is on the same machine), and the server sends its ALERTs there.
- **Duplicate names** are denied with `Name_Already_Exists`, as the spec requires.
- **`Replace: true`** lets a client that **already owns** a name move it to a new address, for example when a laptop gets a new IP
  from the hotspot. The server overwrites that user's `IP`, `UDP_Port` and `TCP_Port` and keeps its subscriptions; the role must not
  change (`Invalid_Role` otherwise). A `Replace` for an unknown name is an ordinary first registration.
- **When the client sends it.** The profile saves the client's IP. On restart, if the IP or UDP port differs from the saved one,
  the client sends REGISTER with `Replace` instead of restoring silently, and prints `Network endpoint changed ...`.
  The menu's option `1` never sends `Replace`, so the demo's duplicate-name check is unaffected.
- **Trade-off.** The server has no authentication, so it can't tell the real owner from another client using the same name and role:
  `Replace` lets that client take the name over. We accept this to recover from IP changes without resetting the server;
  authenticating users (a bonus item) would close the gap.

### PUBLISH_ALERT
Request payload: `Category`, `Location`, `Severity`, `Title`, `Description`, and optionally `Attachment` (missing means `NONE`) and `Name`.

- **Identifying the publisher.** The spec's PUBLISH_ALERT has no Name field, so the server finds the sender by the IP and UDP port it registered with (`ServerState.find_user_by_endpoint`). If the client also sends `Name`, it must be the name registered at that endpoint. UPDATE_ALERT and CLOSE_ALERT use the same lookup.
- **Title and Description** are JSON strings, so spaces need no special encoding. Both must be non-empty; Title is limited to 100 characters and Description to 1000, so every ALERT fits in one UDP datagram.
- **ALL is only a subscription wildcard.** An incident must name a real location and category.
- **Attachment** is `NONE` or a plain file name. Paths (`/`, `\`, `..`) are refused so a subscriber can never ask a publisher for a file outside its shared folder.

| Reply | When |
|-------|------|
| `ALERT_ACCEPTED {Incident_ID}` | incident created at version 1, status ACTIVE |
| `ALERT_DENIED Malformed_Request` | a required field is missing, the wrong type, empty, or too long |
| `ALERT_DENIED Invalid_Category` / `Invalid_Location` / `Invalid_Severity` | value not in the list (or `ALL`) |
| `ALERT_DENIED Invalid_Attachment` | attachment is a path or not a valid file name |
| `ALERT_DENIED Not_Registered` | no client is registered at the sender's IP and UDP port |
| `ALERT_DENIED Endpoint_Mismatch` | `Name` was sent but belongs to a different client |
| `ALERT_DENIED Unauthorized_Role` | the sender is registered as SUBSCRIBER |

### ALERT
Sent right after `ALERT_ACCEPTED`. Payload: `Incident_ID`, `Version`, `Category`, `Location`, `Severity`, `Title`, `Description`, `Attachment`.

- **Who receives it:** every registered SUBSCRIBER or BOTH client with a matching subscription, using the `ALL` wildcard (`matches()` in `subscriptions.py`). A BOTH publisher subscribed to its own location receives its own alert.
- **RQ#:** each ALERT gets a new RQ# from the server's generator, so every recipient sees a different RQ# for the same Incident_ID and Version.
- **Recipients are recorded** in `ServerState.alert_recipients`, so ALL_CLEAR (P2-08) can reach everyone who was sent the incident.
- **Reliability:** CRITICAL alerts are sent with `needs_ack=True` through `EmergencyServer.send_notification`. With no `ALERT_ACK`, the server resends the same ALERT with the same RQ#, up to 3 transmissions in total. It waits about 2 s after the 1st transmission, 4 s after the 2nd and 8 s after the 3rd (`--ack-timeout` sets the first wait; each wait doubles), then marks the subscriber UNCONFIRMED.

### ALERT_ACK
Sent by a subscriber for each CRITICAL ALERT, CRITICAL ALERT_UPDATE and every ALL_CLEAR, with the same RQ# as the message it answers. Payload: `Incident_ID`, `Version`, `Name`. The server sends no reply.

- **Accepted** only if it comes from the address the ALERT was sent to and `Name`, `Incident_ID` and `Version` all match. The subscriber becomes CONFIRMED and retransmission stops.
- **Ignored** if it is malformed or does not match; retransmission continues.
- **Late ACKs** (after the server gave up) still turn UNCONFIRMED back into CONFIRMED. A repeated ACK is logged as a duplicate and ignored.
- **Delivery status** is kept per subscriber and incident in `ServerState.delivery_status` (PENDING, CONFIRMED or UNCONFIRMED).
- **After a restart,** retransmission timers are gone, so any delivery still PENDING when the server stopped is loaded as UNCONFIRMED. The server does not resend it, and an ACK for it arriving after the restart is ignored.

### UPDATE_ALERT / ALERT_UPDATE
Sent by the publisher that owns an active incident. Request payload: `Incident_ID`, `Severity`, `Title`, `Description`, and optionally `Name`.

- **Who may update:** only the original publisher (or BOTH client) that created the incident, found the same way as PUBLISH_ALERT. Location and Category do not change.
- **Version** goes up by 1. The server replies `ALERT_UPDATED`, then sends `ALERT_UPDATE` to every matching subscriber (same matching rules as ALERT). Recipients are added to `alert_recipients` for a future ALL_CLEAR.
- **ALERT_UPDATE payload:** `Incident_ID`, `Version`, `Severity`, `Title`, `Description`.
- **Reliability:** a CRITICAL update is sent with `needs_ack=True` and `name=subscriber_name` through `send_notification`, so each subscriber's ACK is matched the same way as for ALERT. INFO / WARNING updates do not need an ACK.

| Reply | When |
|-------|------|
| `ALERT_UPDATED {Incident_ID, Version}` | incident updated and ALERT_UPDATE sent |
| `ALERT_DENIED Malformed_Request` | a required field is missing, the wrong type, empty, or too long |
| `ALERT_DENIED Invalid_Severity` | severity not in the allowed list |
| `ALERT_DENIED Not_Registered` | no client is registered at the sender's IP and UDP port |
| `ALERT_DENIED Endpoint_Mismatch` | `Name` was sent but belongs to a different client |
| `ALERT_DENIED Unauthorized_Role` | the sender is registered as SUBSCRIBER |
| `ALERT_DENIED Unknown_Incident` | no incident with that Incident_ID |
| `ALERT_DENIED Incident_Closed` | the incident is already CLOSED |
| `ALERT_DENIED Not_Incident_Publisher` | a different publisher tried to update it |

### STATUS_REPORT
Sent by a SUBSCRIBER or BOTH client for an active incident. Request payload: `Incident_ID`, `Name`, `Status` (`SAFE`, `NEED_HELP`, or `LEFT_AREA`).

- **Latest status wins.** The server keeps one status per client per incident in `ServerState.status_reports` and overwrites it when the same client reports again.
- **Publisher-only clients cannot report.** Only SUBSCRIBER and BOTH roles are accepted.
- Status reports are saved with the rest of the server state (`schema_version` 2) so they survive a restart.

| Reply | When |
|-------|------|
| `STATUS_RECORDED` | status stored for that client and incident |
| `STATUS_REJECTED Malformed_Request` | a required field is missing, the wrong type, or empty |
| `STATUS_REJECTED Invalid_Status` | status not in the allowed list |
| `STATUS_REJECTED Not_Registered` | `Name` is unknown or no client is registered at this endpoint |
| `STATUS_REJECTED Endpoint_Mismatch` | `Name` does not match the sender's registered endpoint |
| `STATUS_REJECTED Unauthorized_Role` | the sender is registered as PUBLISHER |
| `STATUS_REJECTED Unknown_Incident` | no incident with that Incident_ID |
| `STATUS_REJECTED Incident_Closed` | the incident is already CLOSED |

### CLOSE_ALERT / ALL_CLEAR
Sent by the publisher that created the incident. Payload: `Incident_ID`, `Reason`.

- The incident becomes CLOSED and its Version goes up by 1. The server replies `ALERT_CLOSED`, then sends `ALL_CLEAR` (`Incident_ID`, `Version`, `Message` = the `Reason`) to everyone who got the alert plus everyone subscribed to it now.
- ALL_CLEAR always needs an `ALERT_ACK` and is retransmitted like a CRITICAL alert.
- Denied with `ALERT_DENIED`: `Malformed_Request`, `Not_Registered`, `Unauthorized_Role`, `Unknown_Incident`, `Incident_Closed`, `Not_Incident_Publisher`.

### ATTACH_REQ / ATTACH_INFO
UDP attachment information coordination (2.9A). A SUBSCRIBER or BOTH client asks the Emergency Server where an attachment can be downloaded from. Payload: `Incident_ID`, `File_Name`.

- The server does **not** store or forward file bytes. It only returns the publisher's current endpoint.
- Menu option `11` sends this request, then opens a peer TCP connection if `ATTACH_INFO` arrives.

| Reply | When |
|-------|------|
| `ATTACH_INFO {Incident_ID, Publisher_Name, IP_Address, TCP_Port, File_Name}` | incident is active, file name matches, publisher still registered with a TCP port |
| `ATTACH_DENIED Malformed_Request` | a required field is missing, the wrong type, or empty |
| `ATTACH_DENIED Not_Registered` | no client is registered at the sender's IP and UDP port |
| `ATTACH_DENIED Unauthorized_Role` | the sender is registered as PUBLISHER |
| `ATTACH_DENIED Unknown_Incident` | no incident with that Incident_ID |
| `ATTACH_DENIED Incident_Closed` | the incident is already CLOSED |
| `ATTACH_DENIED File_Mismatch` | attachment is `NONE` or the file name does not match the incident |
| `ATTACH_DENIED Publisher_Unavailable` | the publisher is gone or has no TCP port |

`ATTACH_DENIED` is permanent for that attempt (no automatic retry). The user can choose menu `11` again.

### Peer Attachment Transfer
Direct publisher to subscriber TCP transfer (2.9B), after receiving `ATTACH_INFO`.

1. Subscriber connects to `IP_Address`:`TCP_Port` and sends `GET_ATTACHMENT` with `Subscriber_Name`, `Incident_ID`, `File_Name`.
2. Publisher (`client/peer_file_server.py`) serves files from `shared_files/`, one thread per connection. Which incidents it will serve is stored in the publisher's profile (`attachments`) so a restart re-authorizes the same files.
3. On success the publisher sends `ATTACH_DATA` (`Incident_ID`, `File_Name`, `File_Size`, `Checksum`) then exactly `File_Size` raw bytes on the same connection.
4. The subscriber reads with `recv_exact(File_Size)`, verifies the checksum, writes the file under `downloads/`, and replies `ATTACH_OK` or `ATTACH_ERROR`.

**Checksum.** We decided to use **SHA-256** (hex digest in `Checksum`). TCP already detects many bit errors; SHA-256 is the application-level end-to-end check required by the spec for a critical context. CRC32 / MD5 / SHA-1 were considered, but SHA-256 is stronger for checksum integrity.

**Retries.** After a successful `ATTACH_INFO`, the subscriber retries the **peer** transfer up to **3** times (0.5 s between attempts) on a refused or timed-out connection (10 s), peer `ATTACH_ERROR`, `Checksum_Mismatch`, or `Incomplete_Transfer`. After 3 attempts, download retry is given up.

| Message | When |
|---------|------|
| `ATTACH_DATA` | publisher is sending the file header (bytes follow immediately) |
| `ATTACH_OK {Incident_ID, File_Name}` | subscriber verified size and SHA-256 |
| `ATTACH_ERROR {Incident_ID, File_Name, Reason}` | publisher or subscriber rejects the transfer |

Common `ATTACH_ERROR` reasons: `File_Not_Found`, `Unknown_Incident_Or_File`, `File_Too_Large`, `Invalid_Request` (publisher); `Checksum_Mismatch`, `Incomplete_Transfer` (subscriber).

### GET_DELIVERY_STATS (bonus)
TCP query so a publisher can see CRITICAL / ALL_CLEAR delivery outcomes without reading `server_state.json`. Same framing as `GET_ACTIVE_ALERTS`.

Request payload: `Name` (required), optional `Incident_ID` (omit to list every incident this publisher owns).

1. Server replies `DELIVERY_STATS {Number_Incidents}`.
2. Then one `DELIVERY_STAT` per incident: `Incident_ID`, `Version`, `Status`, `Category`, `Location`, `Severity`, `Title`, `Summary` (`CONFIRMED` / `PENDING` / `UNCONFIRMED` counts), and `Recipients` (each with `Name`, `Status`, `Version`, live `Attempts` when a retransmission is still tracked, and `User_Status` from the latest `STATUS_REPORT` if any).

INFO / WARNING alerts never set delivery status, so their recipient list is empty. Only the incident's publisher may query it.

| Reply | When |
|-------|------|
| `DELIVERY_STATS` + `DELIVERY_STAT` rows | publisher is registered and owns the incident(s) |
| `DELIVERY_STATS_DENIED Malformed_Request` | `Name` missing/empty, or `Incident_ID` present but empty |
| `DELIVERY_STATS_DENIED Not_Registered` | unknown name |
| `DELIVERY_STATS_DENIED Endpoint_Mismatch` | IP does not match the registered user |
| `DELIVERY_STATS_DENIED Unauthorized_Role` | registered as SUBSCRIBER |
| `DELIVERY_STATS_DENIED Unknown_Incident` | `Incident_ID` not found |
| `DELIVERY_STATS_DENIED Not_Incident_Publisher` | another publisher's incident |

Menu option `12`, the GUI **Delivery** page, and `CENRSClient.get_delivery_stats()` all use this.

### Server errors
If a handler crashes, the server logs the traceback and replies with that request's usual denial and the reason `Server_Error` (for example `STATUS_REJECTED Server_Error`), so the client is not left waiting. If the handler had already replied (for example `ALERT_ACCEPTED`, then a crash while distributing the alert), no second reply is sent: the client keeps the first one. ALERT_ACK never gets a reply, so a crash there is only logged.

### Error handling (§4)
The spec's 13 abnormal cases (§4, "Assumptions/Error/Exception Handling"). Every server reply is logged by `send_response` as a `SEND` line, so each denial below also appears in `logs/server.log`.

| # | Case | What happens | Log line | Test |
|---|------|--------------|----------|------|
| 1 | Non-registered client sends SUBSCRIBE or STATUS_REPORT | `SUBSCRIPTION-DENIED Not_Registered` / `STATUS_REJECTED Not_Registered` | `SEND` line; `STATUS_REPORT rejected` warning | `test_subscriptions`, `test_status_reports` |
| 2 | SUBSCRIBER tries to publish | `ALERT_DENIED Unauthorized_Role`, no ALERT sent | `SEND` line | `test_publish`, `test_alerts` |
| 3 | UPDATE_ALERT for an unknown or closed incident | `ALERT_DENIED Unknown_Incident` / `Incident_Closed` | `UPDATE_ALERT rejected` warning | `test_update_alert` |
| 4 | Another publisher updates or closes an incident | `ALERT_DENIED Not_Incident_Publisher` | `UPDATE_ALERT rejected` / `CLOSE_ALERT denied` warning | `test_update_alert`, `test_close_alert` |
| 5 | Duplicate ALERT_ACK | ignored (ACKs never get a reply) | `is a duplicate ACK. Ignoring...` | `test_alerts`, `test_acks` |
| 6 | Client receives the same ALERT or ALL_CLEAR twice | sends ALERT_ACK again (if one is needed) but does not show it again; detected by (Incident_ID, Version) | client: `Duplicate ... not shown again.` | `test_robustness` |
| 7 | Attachment transfer stops before File_Size bytes | subscriber's `recv_exact` fails: it sends `ATTACH_ERROR Incomplete_Transfer` (if the connection still allows it), saves nothing and retries the download, up to 3 attempts | subscriber: `SEND ... ATTACH_ERROR`; publisher: `Subscriber reported error: Incomplete_Transfer` warning if it arrives, otherwise `File transfer error` | `test_download` (`test_incomplete_transfer_retries`) |
| 8 | Received file has the wrong checksum | subscriber sends `ATTACH_ERROR Checksum_Mismatch`, saves nothing and retries, up to 3 attempts | subscriber: `SEND ... ATTACH_ERROR`; publisher: `Subscriber reported error: Checksum_Mismatch` warning | `test_download` (`test_checksum_mismatch_retries`) |
| 9 | Attachment does not exist, is not for that incident, or is no longer available | server: `ATTACH_DENIED Unknown_Incident` / `File_Mismatch` / `Incident_Closed`; publisher: `ATTACH_ERROR File_Not_Found` / `Unknown_Incident_Or_File` (also after the incident closes), and the subscriber retries up to 3 attempts | server: `ATTACH_REQ rejected` warning; publisher: `SEND ... ATTACH_ERROR`; subscriber: `RECV ... ATTACH_ERROR` | `test_attachments`, `test_peer_file_server`, `test_download` |
| 10 | Status report for a nonexistent or closed incident | `STATUS_REJECTED Unknown_Incident` / `Incident_Closed` | `STATUS_REPORT rejected` warning | `test_status_reports` |
| 11 | Duplicate registration, or re-registration after a server restart | `REGISTER-DENIED Name_Already_Exists`, unless the client sends `Replace` to move its own name to a new IP (see [REGISTER and Replace](#register-and-replace)); the server keeps users across a restart, so a restarted client resumes from its saved profile instead of registering again (see [Recovering after a restart](#recovering-after-a-restart)) | `SEND` line | `test_registration`, `test_persistence`, `test_recovery` |
| 12 | Server gives a publisher endpoint but the TCP connection fails | subscriber retries the connection, up to 3 attempts 0.5 s apart, then gives up. If the publisher has de-registered, the server answers `ATTACH_DENIED Publisher_Unavailable` instead of an endpoint | subscriber: `Attachment download from ... attempt n/3 failed` error | `test_download` (`test_connection_refused_retries`), `test_attachments` (`test_unavailable_publisher_rejected`) |
| 13 | Malformed or incomplete message | bad JSON, bad UTF-8 or a missing `type`/`rq`/`data`: no reply (there is no RQ# to answer), datagram dropped; a missing or wrong field: that request's denial with `Malformed_Request` | `Error: ...` warning | `test_robustness`, each handler's tests, `test_tcp`, `test_peer_file_server` (wrong message type, path traversal) |

## Logging

The spec requires that the marker can see every message sent and received, plus progress and failures.
The server and every client write a log both **on screen** and **to a file**:

| Process | Log file |
|---------|----------|
| Server  | `logs/server.log` |
| Client  | `logs/client_<udp_port>.log` |

`logs/` is in `.gitignore`. Delete it any time to start with empty logs.

### Log line format
```
2026-11-04 16:23:40.317 [server] INFO    RECV <- 127.0.0.1:63009  REGISTER 1 {'Name': 'Jake', ...}
2026-11-04 16:23:40.321 [server] INFO    STATE  [REGISTER] Registered Jake (SUBSCRIBER)
2026-11-04 16:23:40.321 [server] INFO    SEND -> 127.0.0.1:63009  REGISTERED 1 {...}
2026-11-27 22:10:01.100 [server] INFO    RECV <- 127.0.0.1:51234 [TCP]  GET_ACTIVE_ALERTS 22 {'Name': 'Alice'}
```
timestamp · process · level · message

| Tag | Meaning |
|-----|---------|
| `SEND ->` | this process sent a message; the address is who it went **to** |
| `RECV <-` | this process received a message; the address is who it came **from** |
| `[TCP]` | the message went over a TCP connection (omitted for UDP) |
| `STATE` | the stored state changed (user registered, removed, subscribed…) |

Every request appears twice across the logs: `SEND` in the sender's log and `RECV` in the receiver's,
with the same RQ# (request number). A `SEND` with no matching `RECV` means the datagram was lost.

### Logger or print?

**Logs record what happened on the network. Prints are the user interface.**

| Use | When | Examples |
|-----|------|----------|
| `log` | anything about the protocol or the system's state | messages sent/received, state changes, malformed messages, unknown message types, replies with no matching request, errors, crashes |
| `print` | text meant only for the person using the client menu | the menu, prompts, "Registered successfully as Alice", "Your subscriptions:", "You must register first." |

Ask: *would the marker need this to follow what happened on the network?* If yes, log it. If it's only feedback for the user at the menu, print it.

The server has no user interface, so it should only use `log`, never `print`.

### Log levels

| Level | Use for | Example |
|-------|---------|---------|
| `log.info` | normal events | SEND/RECV, STATE changes, server started |
| `log.warning` | something unexpected that was handled | malformed message, unknown message type, reply with no pending request |
| `log.error` | an operation failed | socket error, send failed |
| `log.exception` | inside an `except` block, when something crashed; includes the traceback | a handler raised an exception |

### How to log in your code

**Sending or receiving a message.** Always use the shared helpers, so every line has the same format:
```python
from shared.logger import log_send, log_recv

log_send(self.log, addr, msg_type, rq_num, payload)
log_recv(self.log, addr, msg["type"], msg["rq"], msg["data"])
```
The server already logs every message in `handle_client()` and `send_response()`, and the client in
`send_message()` and `listen_for_alerts()`. Handlers don't need to log messages again.

**In a server module** (e.g. `server/registration.py`). Get the server's logger by name; no setup needed:
```python
import logging
log = logging.getLogger("server")

log.info(f"STATE  [REGISTER] Registered {name} ({role})")
```
The name must be exactly `"server"`. A different name creates a separate logger that writes nowhere.

**In the client.** Use `self.log`, created in `CENRSClient.__init__`.

## Running the tests

Run every command from the repository root.

```bash
python3 -m unittest -v                                   # all tests
python3 -m unittest tests.test_registration -v           # one file
python3 -m unittest tests.test_registration.TestRegister.test_register_success   # one test
```

Run the tests **before every push / pull request**.

### How the tests work
- Each test starts a **real server** as a separate process on port **5999**, inside a temporary folder
  with an empty state file. Your real `server_states/` and `logs/` are never touched.
- Fake clients are plain UDP sockets (see `tests/helpers.py`). They send messages and check the server's replies and saved state.
- The persistence tests kill the server mid-test to simulate a crash, then restart it on the same state file.

| File | Covers |
|------|--------|
| `tests/helpers.py` | shared setup: start/stop server, fake clients, `register`, `subscribe`, `unsubscribe`, `saved_state` |
| `tests/test_tcp.py` | TCP framing (`shared/tcp.py`) and the server's threaded TCP loop |
| `tests/test_gui.py` | `client.listeners`, and the desktop app reacting to server messages (newest alert first, duplicates skipped, publish/close replies, denials). The app tests are skipped if Tkinter or a display is not available |
| `tests/test_registration.py` | REGISTER and DE-REGISTER, including denial reasons; a client registering through the server's LAN IP (`--host 0.0.0.0`); the server's startup hint and its message when a port is in use |
| `tests/test_subscriptions.py` | SUBSCRIBE, UNSUBSCRIBE, and wildcard matching |
| `tests/test_persistence.py` | recovery after a crash: users, incidents, status reports, alert recipients, delivery status, and concurrent clients |
| `tests/test_recovery.py` | server restart (P3-06): attachment metadata still answers ATTACH_REQ, subscriptions and status reports survive, a client catches up with GET_ACTIVE_ALERTS, PENDING becomes UNCONFIRMED |
| `tests/test_publish.py` | PUBLISH_ALERT: who may publish, every denial reason, unique IDs under concurrent publishes, and the reply over UDP |
| `tests/test_alerts.py` | ALERT distribution: notification matching, roles, CRITICAL needs an ACK, and which clients receive it over UDP; retransmission and ALERT_ACK (accepted, ignored, duplicate) over UDP |
| `tests/test_update_alert.py` | ALERT_UPDATE: owner update, matching subscribers, CRITICAL update ACK, and denial reasons over UDP |
| `tests/test_status_reports.py` | STATUS_REPORT: accepted report plus denial reasons (role, unknown incident, invalid status, endpoint mismatch, malformed) over UDP |
| `tests/test_robustness.py` | unknown message types are logged without stopping the server; a restarted client restores its saved profile; a crashed handler replies `Server_Error` unless it already replied; malformed datagrams get no reply; a client shows a duplicate ALERT or ALL_CLEAR once but ACKs both |
| `tests/test_retransmission.py` | RetransmissionManager: retry timing, same RQ#, giving up after 3 attempts, many timers on one thread (unit tests, no server process) |
| `tests/test_acks.py` | ALERT_ACK handling and delivery status: in-time and late ACKs, wrong late ACKs, older versions not overwriting newer ones (unit tests, no server process) |
| `tests/test_incidents.py` | Incident model, version and status changes, and unique Incident_IDs (unit tests, no server process) |
| `tests/test_packet_loss.py` | simulated packet loss (`--drop-rate`): lost ACKs cause 3 copies then UNCONFIRMED, and the server keeps answering other clients meanwhile |
| `tests/test_close_alert.py` | CLOSE_ALERT: ALL_CLEAR to old and new subscribers, retransmission and ACK, closing twice, wrong publisher, unknown incident |
| `tests/test_attachments.py` | ATTACH_REQ --> ATTACH_INFO endpoint fields and denial reasons (unknown incident, file mismatch, role, publisher unavailable) |
| `tests/test_peer_file_server.py` | Publisher peer file server on its own: ATTACH_DATA header and exact bytes, ATTACH_ERROR reasons (unknown incident or file, file not found, revoked attachment, path traversal, wrong message type), several subscribers at once |
| `tests/test_demo_scenarios.py` | the demo scenarios from [DEMO.md](DEMO.md) with real clients (P1, C1 and C2 with both roles): only matching clients receive an alert, a SUBSCRIBER can't publish, a client that doesn't answer ends UNCONFIRMED, lost ACKs and duplicates, server restart then GET_ACTIVE_ALERTS, update / status / close, two downloads at once, corrupt and incomplete files, publisher offline or de-registered |
| `tests/test_download.py` | Peer download: happy path to `downloads/`, ATTACH_DENIED cases, connection refused / checksum mismatch / incomplete transfer / file-not-found retries (up to 3) |
| `tests/test_delivery_stats.py` | bonus `GET_DELIVERY_STATS`: publisher summaries and recipient rows, denials, live attempt counts, end-to-end TCP after CONFIRMED / UNCONFIRMED |


### Adding a test
Add a method whose name starts with `test_` to a class that inherits from `ServerTestCase`:
```python
def test_something(self):
    client = self.new_client() # 1. set up
    reply = self.register(client, "Alice") # 2. do one thing
    self.assertEqual(reply["type"], "REGISTERED") # 3. check the result
```
Keep one behaviour per test, and name the test after what it checks.

### If a test fails
- **FAIL**: the server answered differently than expected. Compare the expected and actual values in the output.
- **ERROR with `TimeoutError`**: the server never replied.
- **A reply with `Server_Error`**: the handler crashed; the traceback is in the server's log.
  Test output hides the server's logs, so reproduce the steps by hand against `python3 -m server.emergency_server 5999` to see them.
- **`Ran 0 tests`**: you're not in the repository root, or a test file isn't directly in `tests/`.
