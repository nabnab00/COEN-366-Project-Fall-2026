"""CENRS desktop front end (Tkinter).

Runs a normal CENRSClient underneath, so every button sends the same UDP/TCP protocol
messages as the text menu, and the logs show them.

    python -m client.gui                      # restores the last profile, like client_app
    python -m client.gui 6101                 # this client's UDP port
    python -m client.gui 6101 --server-port 5000 --server-tcp-port 5000
"""
import argparse
import json
import logging
import os
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter import font as tkfont

from client.client_app import CENRSClient, PROFILE_DIR, load_profile, refresh_failed_message, wait_until_registered
from shared.constants import Category, Location, Severity, Status
from shared.tcp import MAX_FILE_SIZE

# ---------- look (modern web-app palette, Concordia maroon accent) ----------
CRIMSON = "#912338"          # Concordia maroon
CRIMSON_DARK = "#6F1A2A"
CRIMSON_SOFT = "#F8E8EC"
CREAM = "#F1F5F9"            # page canvas (cool gray)
CARD = "#FFFFFF"
LINE = "#E2E8F0"
INK = "#0F172A"
MAUVE = "#64748B"            # secondary label color
MUTED = "#94A3B8"
GOLD = "#F59E0B"
GOLD_SOFT = "#FEF3C7"
GREEN = "#059669"
GREEN_SOFT = "#D1FAE5"
INFO = "#2563EB"
INFO_SOFT = "#DBEAFE"
SIDEBAR = "#0F172A"
SIDEBAR_MUTED = "#94A3B8"
SIDEBAR_TEXT = "#E2E8F0"
SIDEBAR_HOVER = "#1E293B"
TOPBAR = "#FFFFFF"

SEVERITY_STYLE = {  # stripe, badge background, badge text
    "CRITICAL": (CRIMSON, CRIMSON, CARD),
    "WARNING": (GOLD, GOLD_SOFT, "#92400E"),
    "INFO": (INFO, INFO_SOFT, "#1E40AF"),
    "ALL_CLEAR": (GREEN, GREEN_SOFT, "#065F46"),
}

LOCATIONS = [loc.value for loc in Location]
CATEGORIES = [cat.value for cat in Category]
INCIDENT_LOCATIONS = [loc for loc in LOCATIONS if loc != "ALL"]
INCIDENT_CATEGORIES = [cat for cat in CATEGORIES if cat != "ALL"]
SEVERITIES = [sev.value for sev in Severity]
STATUSES = [status.value for status in Status]
PUBLISHER_ROLES = ("PUBLISHER", "BOTH")
SUBSCRIBER_ROLES = ("SUBSCRIBER", "BOTH")
APP_NAME = "Campus Emergency Notification and Response System"
APP_TITLE = f"CENRS · {APP_NAME}"

REPLY_TIMEOUT_MS = 4000
ACTION_NAMES = {  # how requests are described to the user
    "REGISTER": "your registration", "DE-REGISTER": "your de-registration",
    "SUBSCRIBE": "your subscription", "UNSUBSCRIBE": "your unsubscribe request",
    "STATUS_REPORT": "your status report", "PUBLISH_ALERT": "your alert",
    "UPDATE_ALERT": "your update", "CLOSE_ALERT": "your close request",
}
SHARED_FOLDER = Path("shared_files")  # where the peer file server reads attachments from


def spaced(text):
    """Imitates letter-spacing for small uppercase labels (Tk has no tracking option)."""
    return "   ".join(" ".join(word) for word in text.upper().split(" "))


def readable(reason):
    return (reason or "Unknown reason").replace("_", " ")


# ---------- reusable widgets ----------
class Fonts:
    def __init__(self, root):
        families = {f.lower(): f for f in tkfont.families(root)}
        def pick(names, fallback):
            return next((families[n.lower()] for n in names if n.lower() in families), fallback)
        sans = pick(("Segoe UI", "Cascadia Sans", "SF Pro Text", "Helvetica Neue", "Arial", "DejaVu Sans"), "TkDefaultFont")
        mono = pick(("Cascadia Mono", "Consolas", "SF Mono", "DejaVu Sans Mono", "Courier New"), "TkFixedFont")
        self.display = (sans, 28, "bold")
        self.h1 = (sans, 20, "bold")
        self.h2 = (sans, 14, "bold")
        self.title = (sans, 13, "bold")
        self.body = (sans, 11)
        self.body_bold = (sans, 11, "bold")
        self.small = (sans, 9)
        self.small_bold = (sans, 9, "bold")
        self.eyebrow = (sans, 8, "bold")
        self.wordmark = (sans, 15, "bold")
        self.mono = (mono, 9)


def tint(color, amount=0.88, base=CARD):
    """Mixes a colour with the card colour: a light version for hover backgrounds."""
    c = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * (1 - amount) + y * amount):02X}" for x, y in zip(c, b))


class Chip(tk.Frame):
    """A button with a visible 1-pixel border. The border is a frame around the button, because
    Windows ignores Tk's highlight ring on buttons. Can be shown as selected (filled) or disabled."""

    def __init__(self, parent, text, command, fonts, color=CRIMSON, text_on=CREAM, idle_border=None,
                 idle_fg=None, bg=None, font=None, padx=12, pady=4):
        self.color, self.text_on = color, text_on
        self.idle_border, self.idle_fg = idle_border or color, idle_fg or color
        self.base_bg = bg or parent["bg"]
        self.selected, self.enabled, self.hover = False, True, False
        self.command = command
        super().__init__(parent, bg=self.idle_border)
        self.button = tk.Button(self, text=text, command=self._click, relief="flat", bd=0, highlightthickness=0,
                                cursor="hand2", font=font or fonts.small_bold, padx=padx, pady=pady,
                                disabledforeground="#BFB5B1")
        self.button.pack(padx=1, pady=1)
        self.button.bind("<Enter>", lambda e: self._set_hover(True))
        self.button.bind("<Leave>", lambda e: self._set_hover(False))
        self._paint()

    def _click(self):
        if self.enabled and self.command:
            self.command()

    def _set_hover(self, on):
        self.hover = on
        self._paint()

    def _paint(self):
        if not self.enabled:
            border, bg, fg = LINE, self.base_bg, "#BFB5B1"
        elif self.selected:
            border, bg, fg = self.color, self.color, self.text_on
        elif self.hover:
            border, bg, fg = self.color, tint(self.color), self.color
        else:
            border, bg, fg = self.idle_border, self.base_bg, self.idle_fg
        self.configure(bg=border)
        self.button.configure(bg=bg, fg=fg, activebackground=self.color, activeforeground=self.text_on,
                              cursor="hand2" if self.enabled else "arrow")

    def set_selected(self, on):
        self.selected = on
        self._paint()

    def set_enabled(self, on):
        self.enabled = on
        self.button.configure(state="normal" if on else "disabled")
        self._paint()

    def set_text(self, text):
        self.button.configure(text=text)


def button(parent, text, command, kind="primary", fonts=None, **kw):
    """Flat button. kind: primary, secondary (outlined Chip), quiet (text only), on_dark (on rose/dark)."""
    if kind == "secondary":
        return Chip(parent, text, command, fonts, bg=kw.get("bg") or CARD, font=fonts.body_bold,
                    idle_border=LINE, idle_fg=INK, color=CRIMSON, text_on=CARD,
                    padx=kw.get("padx", 14), pady=kw.get("pady", 6))
    colors = {
        "primary": (CRIMSON, CARD, CRIMSON_DARK, CARD),
        "secondary": (CARD, CRIMSON, CRIMSON_SOFT, CRIMSON_DARK),
        "quiet": (CREAM, MAUVE, CRIMSON_SOFT, CRIMSON_DARK),
        "on_dark": (CRIMSON_DARK, CARD, "#5A1522", CARD),
    }[kind]
    bg, fg, active_bg, active_fg = colors
    options = dict(bg=bg, fg=fg, activebackground=active_bg, activeforeground=active_fg, relief="flat", bd=0,
                   cursor="hand2", padx=14, pady=7, disabledforeground="#CBD5E1",
                   highlightthickness=0, font=fonts.body_bold if fonts else None)
    options.update(kw)
    b = tk.Button(parent, text=text, command=command, **options)
    rest_bg, rest_fg = options["bg"], options["fg"]
    hover_bg = {"primary": CRIMSON_DARK, "quiet": tint(CRIMSON, 0.92, rest_bg), "on_dark": "#5A1522"}[kind]
    b.bind("<Enter>", lambda e: b.configure(bg=hover_bg) if str(b["state"]) != "disabled" else None)
    b.bind("<Leave>", lambda e: b.configure(bg=rest_bg, fg=rest_fg))
    return b


def badge(parent, text, bg, fg, fonts):
    return tk.Label(parent, text=f"  {text}  ", bg=bg, fg=fg, font=fonts.small_bold, padx=2, pady=2)


class ScrollFrame(tk.Frame):
    """A vertically scrolling area; put children in .inner."""

    def __init__(self, parent, bg=CREAM):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar.pack(side="right", fill="y")
        self.bind("<Enter>", lambda e: self._bind_wheel(True))
        self.bind("<Leave>", lambda e: self._bind_wheel(False))

    def _bind_wheel(self, on):
        if on:
            self.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units"))
            self.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
            self.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))
        else:
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.unbind_all(seq)


class Segmented(tk.Frame):
    """A row of toggle buttons; .get() returns the selected value."""

    def __init__(self, parent, values, fonts, value=None, colors=None, labels=None, command=None):
        super().__init__(parent, bg=parent["bg"])
        self.var = tk.StringVar(value=value or values[0])
        self.colors = colors or {}
        self.command = command
        self.buttons = {}
        for v in values:
            color, text_on = self.colors.get(v, (INK, CARD))
            b = Chip(self, (labels or {}).get(v, v), lambda v=v: self.set(v), fonts, color=color, text_on=text_on,
                     idle_border=LINE, idle_fg=INK, padx=12, pady=6)
            b.pack(side="left", padx=(0, 6))
            self.buttons[v] = b
        self._paint()

    def get(self):
        return self.var.get()

    def set(self, value):
        self.var.set(value)
        self._paint()
        if self.command:
            self.command(value)

    def _paint(self):
        for v, b in self.buttons.items():
            b.set_selected(v == self.var.get())


class LogHandler(logging.Handler):
    """Copies the client's SEND/RECV log lines into the Activity page."""

    def __init__(self, events):
        super().__init__()
        self.events = events
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))

    def emit(self, record):
        self.events.put(("log", self.format(record), record.levelno))


SEVERITY_COLORS = {"CRITICAL": (CRIMSON, CARD), "WARNING": (GOLD, INK), "INFO": (INFO, CARD)}
STATUS_COLORS = {"SAFE": (GREEN, CARD), "NEED_HELP": (CRIMSON, CARD), "LEFT_AREA": (INFO, CARD)}


# ---------- the application ----------
class CENRSApp:
    PAGES = [  # key, nav label, eyebrow, heading, subtitle
        ("feed", "Live alerts", "Campus emergency notification · Live", "Every alert counts.",
         "Alerts for your subscriptions arrive here the moment they are published."),
        ("active", "Active incidents", "Ongoing incidents", "What's happening now.",
         "Every incident still in progress that matches your subscriptions."),
        ("subs", "Subscriptions", "Locations and categories", "Choose what you hear about.",
         "ALL works as a wildcard: ALL / FIRE covers a fire at any location."),
        ("publish", "Publish", "Publisher tools", "Raise an alert.",
         "Publish, update and close incidents. Subscribers get them right away."),
        ("delivery", "Delivery", "CRITICAL delivery and ACK status", "Who got the alert.",
         "Confirmed, pending and unconfirmed subscribers for your CRITICAL and ALL_CLEAR messages."),
        ("activity", "Activity", "Protocol log · UDP and TCP", "Every message, in order.",
         "What this client sent and received, as it happens."),
    ]

    def __init__(self, root, client, server_label):
        self.root = root
        self.client = client
        self.server_label = server_label
        self.fonts = Fonts(root)
        self.events = queue.Queue()
        self.shown_alerts = set()            # (Incident_ID, Version) already in the feed
        self.alert_actions = {}              # Incident_ID -> action rows on feed cards (hidden on ALL_CLEAR)
        self.active_records = []
        self.delivery_records = []           # DELIVERY_STAT payloads from GET_DELIVERY_STATS
        self.delivery_filter_id = None       # optional Incident_ID filter for the Delivery page
        self.my_incidents = {}               # Incident_ID -> details of incidents published by this client
        self.my_statuses = {}                # Incident_ID -> the status this user last reported (SAFE, ...)
        self.status_chips = {}               # Incident_ID -> list of {status: Chip} rows showing that status
        self.feed_cards = []                 # (card frame, kind), newest first; kind is CRITICAL ... or ALL_CLEAR
        self.feed_filter = "ALL"
        self.unread = 0
        self.page = None
        self.toast_job = None

        client.listeners.append(lambda msg, request: self.events.put(("msg", msg, request)))
        client.log.addHandler(LogHandler(self.events))

        root.title(APP_TITLE)
        root.configure(bg=CREAM)
        root.geometry("1180x780")
        root.minsize(980, 660)
        self._style()

        self.register_screen = tk.Frame(root, bg=CREAM)
        self.dashboard = tk.Frame(root, bg=CREAM)
        self._build_register()
        self._build_dashboard()
        self.status_bar = self._build_status_bar()

        if client.name is None:
            self.show_register()
        else:
            self._load_my_incidents()
            self._load_my_statuses()
            self.show_dashboard()
            self.toast(f"Restored {client.name} ({client.role}) from the saved profile.")
        root.after(100, self.poll)

    # ----- styling -----
    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=INK,
                        bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, arrowcolor=MAUVE, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", CARD)],
                  bordercolor=[("focus", CRIMSON)], lightcolor=[("focus", CRIMSON)])
        for orient in ("Vertical", "Horizontal"):
            style.configure(f"{orient}.TScrollbar", background="#CBD5E1", troughcolor=CREAM, bordercolor=CREAM,
                            arrowcolor=MAUVE, lightcolor="#CBD5E1", darkcolor="#CBD5E1")
        style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK, rowheight=32,
                        bordercolor=LINE, font=self.fonts.body)
        style.configure("Treeview.Heading", background=CREAM, foreground=MAUVE, relief="flat",
                        font=self.fonts.small_bold, bordercolor=LINE, padding=8)
        style.map("Treeview", background=[("selected", CRIMSON_SOFT)], foreground=[("selected", CRIMSON_DARK)])
        self.root.option_add("*TCombobox*Listbox.background", CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", INK)
        self.root.option_add("*TCombobox*Listbox.selectBackground", CRIMSON)
        self.root.option_add("*TCombobox*Listbox.selectForeground", CARD)

    def entry(self, parent, width=30, **kw):
        return tk.Entry(parent, width=width, bg=CARD, fg=INK, insertbackground=INK, relief="flat",
                        highlightthickness=1, highlightbackground=LINE, highlightcolor=CRIMSON,
                        font=self.fonts.body, **kw)

    def label(self, parent, text, kind="body", fg=INK, **kw):
        return tk.Label(parent, text=text, bg=kw.pop("bg", parent["bg"]), fg=fg,
                        font=getattr(self.fonts, kind), justify="left", anchor="w", **kw)

    def field_label(self, parent, text):
        return self.label(parent, spaced(text), "eyebrow", MAUVE)

    def hero(self, parent, eyebrow, heading, subtitle):
        box = tk.Frame(parent, bg=parent["bg"])
        self.label(box, spaced(eyebrow), "eyebrow", MAUVE).pack(anchor="w")
        heading_label = self.label(box, heading, "display", INK)
        heading_label.pack(anchor="w", pady=(6, 4))
        subtitle_label = self.label(box, subtitle, "body", MUTED)
        subtitle_label.pack(anchor="w")
        return box, heading_label, subtitle_label

    def _band(self, parent):
        wrap = tk.Frame(parent, bg=LINE)
        wrap.pack(fill="x")
        band = tk.Frame(wrap, bg=TOPBAR, height=58)
        band.pack(fill="x", pady=(0, 1))
        band.pack_propagate(False)
        mark = tk.Frame(band, bg=TOPBAR)
        mark.pack(side="left", padx=22)
        logo = tk.Frame(mark, bg=CRIMSON, width=10, height=10)
        logo.pack(side="left", padx=(0, 10))
        logo.pack_propagate(False)
        tk.Label(mark, text="CENRS", bg=TOPBAR, fg=INK, font=self.fonts.wordmark).pack(side="left")
        tk.Label(mark, text=f"  {APP_NAME}", bg=TOPBAR, fg=MUTED,
                 font=self.fonts.small).pack(side="left", pady=(3, 0))
        return band

    def _build_status_bar(self):
        wrap = tk.Frame(self.root, bg=LINE)
        wrap.pack(side="bottom", fill="x")
        bar = tk.Frame(wrap, bg=TOPBAR)
        bar.pack(fill="x", pady=(1, 0))
        self.toast_label = tk.Label(bar, text="", bg=TOPBAR, fg=INK, font=self.fonts.small, anchor="w")
        self.toast_label.pack(side="left", padx=18, pady=8)
        self.conn_label = tk.Label(bar, text="", bg=TOPBAR, fg=MUTED, font=self.fonts.small)
        self.conn_label.pack(side="right", padx=18)
        self._update_conn_label()
        return wrap

    def _update_conn_label(self):
        me = f"UDP {self.client.local_udp_port}"
        if self.client.tcp_port:
            me += f" · TCP {self.client.tcp_port}"
        self.conn_label.configure(text=f"Server {self.server_label}   ·   This client {me}")

    def toast(self, text, error=False):
        self.toast_label.configure(text=("✕  " if error else "✓  ") + text, fg=CRIMSON if error else GREEN)
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast_job = self.root.after(8000, lambda: self.toast_label.configure(text=""))

    # ----- register screen -----
    def _build_register(self):
        f = self.register_screen
        self._band(f)
        body = tk.Frame(f, bg=CREAM)
        body.pack(fill="both", expand=True)
        # Center the hero + form as one group (no giant empty middle gap).
        tk.Frame(body, bg=CREAM).pack(side="left", expand=True, fill="both")
        center = tk.Frame(body, bg=CREAM)
        center.pack(side="left", padx=24, pady=40)
        tk.Frame(body, bg=CREAM).pack(side="left", expand=True, fill="both")

        left = tk.Frame(center, bg=CREAM)
        left.pack(side="left", anchor="n", padx=(0, 36))
        box, heading, _ = self.hero(left, "COEN 366 · Campus Emergency Notification and Response System", "Stay informed, \nAct fast!",
                                    "Real-time campus alerts with confirmed delivery for critical incidents.")
        box.pack(anchor="w")
        steps = tk.Frame(left, bg=CREAM)
        steps.pack(anchor="w", pady=(28, 0))
        for n, text in enumerate(("Register with a name and a role",
                                  "Subscribe to buildings and disaster categories you care about",
                                  "Get alerts instantly: critical alerts require acknowledgement"), start=1):
            row = tk.Frame(steps, bg=CREAM)
            row.pack(anchor="w", pady=6)
            num = tk.Label(row, text=f" {n} ", bg=CRIMSON_SOFT, fg=CRIMSON_DARK, font=self.fonts.small_bold)
            num.pack(side="left")
            self.label(row, "  " + text, "body", INK).pack(side="left")

        card = tk.Frame(center, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        card.pack(side="left", anchor="n")
        accent = tk.Frame(card, bg=CRIMSON, height=3)
        accent.pack(fill="x")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(padx=28, pady=24, fill="both")
        self.label(inner, "Register", "h1", INK).pack(anchor="w")
        self.label(inner, "Join the campus alert network.", "small", MUTED).pack(anchor="w", pady=(2, 16))

        self.field_label(inner, "Name").pack(anchor="w")
        self.reg_name = self.entry(inner, 34)
        self.reg_name.pack(anchor="w", fill="x", pady=(6, 14), ipady=7)

        self.field_label(inner, "Role").pack(anchor="w")
        self.reg_role = Segmented(inner, ["SUBSCRIBER", "PUBLISHER", "BOTH"], self.fonts,
                                  colors={r: (CRIMSON, CARD) for r in ("SUBSCRIBER", "PUBLISHER", "BOTH")},
                                  command=lambda v: self._toggle_tcp_field())
        self.reg_role.pack(anchor="w", pady=(6, 6))
        self.reg_role_hint = self.label(inner, "", "small", MUTED, wraplength=320)
        self.reg_role_hint.pack(anchor="w", pady=(0, 12))

        self.reg_tcp_label = self.field_label(inner, "File-sharing port")
        self.reg_tcp_label.pack(anchor="w")
        self.reg_tcp = self.entry(inner, 28)
        self.reg_tcp.pack(anchor="w", fill="x", pady=(6, 4), ipady=7)
        self.reg_tcp_hint = self.label(inner, "", "small", MUTED, wraplength=320)
        self.reg_tcp_hint.pack(anchor="w", pady=(0, 16))

        self.reg_error = self.label(inner, "", "small_bold", CRIMSON, wraplength=320)
        self.reg_error.pack(anchor="w", pady=(0, 8))
        self.reg_button = button(inner, "Register  →", self.do_register, fonts=self.fonts, pady=10)
        self.reg_button.pack(anchor="w", fill="x")
        self.reg_name.bind("<Return>", lambda e: self.do_register())
        self._toggle_tcp_field()

    ROLE_HINTS = {
        "SUBSCRIBER": "Receive alerts for the places and topics you follow, and tell the team you're safe.",
        "PUBLISHER": "Campus staff: publish, update and close incidents, and share files with them. "
                     "Publishers don't receive alerts; choose BOTH for that.",
        "BOTH": "Do both: publish incidents and receive alerts yourself.",
    }

    def _default_file_port(self):
        """A free-ish port for attachments - never the Emergency Server's TCP port."""
        server_tcp = self.client.server_tcp_addr[1]
        suggested = self.client.local_udp_port + 1000
        if not (1024 <= suggested <= 65535) or suggested == server_tcp:
            suggested = 7001 if server_tcp != 7001 else 7002
        return suggested

    def _toggle_tcp_field(self):
        self.reg_role_hint.configure(text=self.ROLE_HINTS.get(self.reg_role.get(), ""))
        needs_tcp = self.reg_role.get() in PUBLISHER_ROLES
        self.reg_tcp.configure(state="normal" if needs_tcp else "disabled",
                               disabledbackground=CREAM)
        if needs_tcp and not self.reg_tcp.get().strip():
            self.reg_tcp.insert(0, str(self._default_file_port()))
        server_tcp = self.client.server_tcp_addr[1]
        self.reg_tcp_hint.configure(
            text=f"Publishers share attachments on this port (1024–65535). Do not use {server_tcp} as that is the server port."
            if needs_tcp else "Only publishers need a file-sharing port.")

    def do_register(self):
        name = self.reg_name.get().strip()
        role = self.reg_role.get()
        self.reg_error.configure(text="")
        if not name:
            self.reg_error.configure(text="Enter a name.")
            return
        tcp_port = 0
        if role in PUBLISHER_ROLES:
            try:
                tcp_port = int(self.reg_tcp.get().strip())
            except ValueError:
                self.reg_error.configure(text="The file-sharing port must be a number from 1024 to 65535.")
                return
            server_tcp = self.client.server_tcp_addr[1]
            if not (1024 <= tcp_port <= 65535):
                self.reg_error.configure(text="The file-sharing port must be a number from 1024 to 65535.")
                return
            if tcp_port == server_tcp:
                self.reg_error.configure(
                    text=f"Port {tcp_port} is the Emergency Server. Use another port (e.g. {self._default_file_port()}).")
                return
            if tcp_port == self.client.local_udp_port:
                self.reg_error.configure(text="Use a different port than this client's UDP port.")
                return
        self.reg_button.configure(text="Waiting for the server…", state="disabled")
        self.send_request("REGISTER", self.client.register, name, role, tcp_port)

    def show_register(self):
        self.dashboard.pack_forget()
        self.register_screen.pack(fill="both", expand=True)
        self.reg_button.configure(text="Register  →", state="normal")
        self.reg_name.focus_set()

    # ----- dashboard -----
    def _build_dashboard(self):
        d = self.dashboard
        band = self._band(d)
        right = tk.Frame(band, bg=TOPBAR)
        right.pack(side="right", padx=20)
        self.user_label = tk.Label(right, text="", bg=TOPBAR, fg=INK, font=self.fonts.body_bold)
        self.user_label.pack(side="left", padx=(0, 8))
        self.role_badge = tk.Label(right, text="", bg=CRIMSON_SOFT, fg=CRIMSON_DARK, font=self.fonts.small_bold, padx=8, pady=2)
        self.role_badge.pack(side="left", padx=(0, 14))
        button(right, "Deregister", self.do_deregister, "secondary", self.fonts, padx=12, pady=4).pack(side="left")

        self.banner = tk.Frame(d, bg=CRIMSON)
        self.banner_text = tk.Label(self.banner, text="", bg=CRIMSON, fg=CARD, font=self.fonts.body_bold, anchor="w")
        self.banner_text.pack(side="left", padx=24, pady=10, fill="x", expand=True)
        button(self.banner, "View", lambda: (self.show_page("feed"), self.banner.pack_forget()), "on_dark",
               self.fonts, padx=12, pady=3).pack(side="right", padx=(0, 8))
        button(self.banner, "✕", self.banner.pack_forget, "on_dark", self.fonts, padx=10, pady=3).pack(side="right")

        main = tk.Frame(d, bg=CREAM)
        main.pack(fill="both", expand=True)
        self.main_area = main
        nav = tk.Frame(main, bg=SIDEBAR, width=260, highlightthickness=0)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        self.nav_items = {}
        tk.Label(nav, text=spaced("Navigate"), bg=SIDEBAR, fg=SIDEBAR_MUTED,
                 font=self.fonts.eyebrow, anchor="w", padx=22).pack(fill="x", pady=(22, 10))
        for key, text, *_ in self.PAGES:
            item = tk.Frame(nav, bg=SIDEBAR, cursor="hand2")
            item.pack(fill="x", padx=12, pady=2)
            bar = tk.Frame(item, bg=SIDEBAR, width=3)
            bar.pack(side="left", fill="y", pady=6)
            lbl = tk.Label(item, text=text, bg=SIDEBAR, fg=SIDEBAR_TEXT, font=self.fonts.body, anchor="w", padx=14, pady=12)
            lbl.pack(side="left", fill="x", expand=True)
            count = tk.Label(item, text="", bg=SIDEBAR, fg=CARD, font=self.fonts.small_bold)
            count.pack(side="right", padx=14)
            for w in (item, lbl, count):
                w.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            item.bind("<Enter>", lambda e, k=key: self._hover_nav(k, True))
            item.bind("<Leave>", lambda e, k=key: self._hover_nav(k, False))
            self.nav_items[key] = (item, bar, lbl, count)

        self.content = tk.Frame(main, bg=CREAM)
        self.content.pack(side="left", fill="both", expand=True)
        self.pages = {}
        for key, _, eyebrow, heading, subtitle in self.PAGES:
            page = tk.Frame(self.content, bg=CREAM)
            box, *_ = self.hero(page, eyebrow, heading, subtitle)
            box.pack(anchor="w", fill="x", padx=40, pady=(28, 18))
            body = tk.Frame(page, bg=CREAM)
            body.pack(fill="both", expand=True, padx=40, pady=(0, 24))
            self.pages[key] = (page, body)
        self._build_feed(self.pages["feed"][1])
        self._build_active(self.pages["active"][1])
        self._build_subs(self.pages["subs"][1])
        self._build_publish(self.pages["publish"][1])
        self._build_delivery(self.pages["delivery"][1])
        self._build_activity(self.pages["activity"][1])

    def show_dashboard(self):
        self.register_screen.pack_forget()
        self.dashboard.pack(fill="both", expand=True)
        self.user_label.configure(text=self.client.name)
        self.role_badge.configure(text=self.client.role)
        # Live alerts, Active incidents and Subscriptions are for SUBSCRIBER and BOTH: the server refuses a
        # PUBLISHER's subscriptions, never sends it alerts, and lists active incidents by subscription.
        # Publish, Delivery and Activity are for PUBLISHER and BOTH.
        role = self.client.role
        pages = [key for key, *_ in self.PAGES
                 if (key not in ("feed", "active", "subs") or role in SUBSCRIBER_ROLES)
                 and (key not in ("publish", "delivery", "activity") or role in PUBLISHER_ROLES)]
        for key, (item, *_) in self.nav_items.items():
            item.pack_forget()
        for key in pages:
            self.nav_items[key][0].pack(fill="x")
        if role in SUBSCRIBER_ROLES:
            self.pub_role_note.pack_forget()
        else:
            self.pub_role_note.pack(fill="x", padx=(0, 12), pady=(0, 12), before=self.pub_form_card)
        self._update_conn_label()
        self.refresh_subs()
        self.refresh_my_incidents()
        self.refresh_feed_placeholder()
        self.show_page("feed" if "feed" in pages else "publish")

    def show_page(self, key):
        if self.page:
            self.pages[self.page][0].pack_forget()
        self.page = key
        self.pages[key][0].pack(fill="both", expand=True)
        for k, (item, bar, lbl, count) in self.nav_items.items():
            on = k == key
            bg = SIDEBAR_HOVER if on else SIDEBAR
            for w in (item, lbl):
                w.configure(bg=bg)
            if not (k == "feed" and self.unread):
                count.configure(bg=bg, fg=SIDEBAR_TEXT)
            bar.configure(bg=CRIMSON if on else SIDEBAR)
            lbl.configure(font=self.fonts.body_bold if on else self.fonts.body,
                          fg=CARD if on else SIDEBAR_TEXT)
        if key == "feed":
            self.unread = 0
            self._paint_unread()
        if key == "active":
            self.refresh_active()
        if key == "delivery":
            self.refresh_delivery()

    def _hover_nav(self, key, on):
        if key == self.page:
            return
        item, bar, lbl, count = self.nav_items[key]
        bg = SIDEBAR_HOVER if on else SIDEBAR
        for w in (item, lbl):
            w.configure(bg=bg)
        if not (key == "feed" and self.unread):
            count.configure(bg=bg)
        bar.configure(bg=SIDEBAR_MUTED if on else SIDEBAR)

    def _paint_unread(self):
        item, bar, lbl, count = self.nav_items["feed"]
        if self.unread:
            count.configure(text=f" {self.unread} ", bg=CRIMSON, fg=CARD)
        else:
            count.configure(text="", bg=lbl["bg"], fg=SIDEBAR_TEXT)
        self.root.title(f"({self.unread}) {APP_TITLE}" if self.unread else APP_TITLE)

    # ----- live alert feed -----
    def _build_feed(self, body):
        top = tk.Frame(body, bg=CREAM)
        top.pack(fill="x", pady=(0, 10))
        self.feed_filter_bar = Segmented(top, ["ALL", "CRITICAL", "WARNING", "INFO", "ALL_CLEAR"], self.fonts,
                                         value="ALL",
                                         colors={"ALL": (INK, CARD), **SEVERITY_COLORS, "ALL_CLEAR": (GREEN, CARD)},
                                         labels={"ALL": "All", "CRITICAL": "Critical", "WARNING": "Warning",
                                                 "INFO": "Info", "ALL_CLEAR": "All clear"},
                                         command=self.set_feed_filter)
        self.feed_filter_bar.pack(side="left")
        button(top, "Clear feed", self.clear_feed, "quiet", self.fonts, padx=8, pady=2).pack(side="right")
        self.feed_count = self.label(top, "", "small", MUTED)
        self.feed_count.pack(side="right", padx=12)
        self.feed = ScrollFrame(body)
        self.feed.pack(fill="both", expand=True)
        self.feed_empty = tk.Frame(self.feed.inner, bg=CREAM)
        self.label(self.feed_empty, "No alerts yet.", "h2", INK).pack(anchor="w")
        self.label(self.feed_empty, "Alerts for your subscriptions will appear here as soon as they are published. "
                   "Check Subscriptions if you haven't chosen any.", "body", MUTED, wraplength=560).pack(anchor="w", pady=(4, 0))

    def set_feed_filter(self, kind):
        self.feed_filter = kind
        self.refresh_feed_placeholder()
        self.feed.canvas.yview_moveto(0)

    def refresh_feed_placeholder(self):
        """Shows the cards that match the filter (newest first), or a message when there are none."""
        for card, _ in self.feed_cards:
            card.pack_forget()
        shown = [card for card, kind in self.feed_cards if self.feed_filter in ("ALL", kind)]
        for card in shown:
            card.pack(fill="x", pady=(0, 12))
        self.feed_empty.pack_forget()
        if not shown:
            heading, text = self.feed_empty.winfo_children()
            if self.feed_cards:
                name = self.feed_filter_bar.buttons[self.feed_filter].button["text"].lower()
                heading.configure(text=f"No {name} alerts.")
                text.configure(text="Choose All to see every alert from this session.")
            else:
                heading.configure(text="No alerts yet.")
                text.configure(text="Alerts for your subscriptions will appear here as soon as they are published. "
                                    "Check Subscriptions if you haven't chosen any.")
            self.feed_empty.pack(anchor="w", pady=20)
        total = len(self.feed_cards)
        text = f"{total} alert{'s' if total != 1 else ''} this session" if total else ""
        if total and len(shown) != total:
            text = f"Showing {len(shown)} of {total} alerts"
        self.feed_count.configure(text=text)

    def clear_feed(self):
        for card, _ in self.feed_cards:
            card.destroy()
        self.feed_cards.clear()
        self.alert_actions.clear()
        self.status_chips.clear()
        self.refresh_feed_placeholder()

    def add_alert_card(self, msg_type, data):
        incident_id, version = data.get("Incident_ID"), data.get("Version")
        severity = data.get("Severity")
        kind = "ALL_CLEAR" if msg_type == "ALL_CLEAR" else (severity or "INFO")
        stripe, badge_bg, badge_fg = SEVERITY_STYLE.get(kind, SEVERITY_STYLE["INFO"])

        card = tk.Frame(self.feed.inner, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        self.feed_cards.insert(0, (card, kind))
        tk.Frame(card, bg=stripe, width=4).pack(side="left", fill="y")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(side="left", fill="both", expand=True, padx=20, pady=16)

        head = tk.Frame(inner, bg=CARD)
        head.pack(fill="x")
        label = {"ALERT": kind, "ALERT_UPDATE": f"UPDATE · {kind}", "ALL_CLEAR": "ALL CLEAR"}[msg_type]
        badge(head, label, badge_bg, badge_fg, self.fonts).pack(side="left")
        self.label(head, f"   {incident_id}  ·  version {version}", "small_bold", MAUVE).pack(side="left")
        self.label(head, time.strftime("%H:%M:%S"), "small", MUTED).pack(side="right")

        if msg_type == "ALL_CLEAR":
            title = "Incident closed"
            text = data.get("Message") or "The incident is over."
        else:
            title = data.get("Title") or "(no title)"
            text = data.get("Description") or ""
        title_label = self.label(inner, title, "title", INK)
        title_label.pack(anchor="w", pady=(8, 2))
        text_label = self.label(inner, text, "body", INK)
        text_label.pack(anchor="w", fill="x")
        card.bind("<Configure>", lambda e: (title_label.configure(wraplength=e.width - 60),
                                            text_label.configure(wraplength=e.width - 60)))

        meta = []
        if data.get("Location"):
            meta.append(f"{data['Location']}  ·  {data.get('Category', '')}")
        attachment = data.get("Attachment")
        if attachment and attachment != "NONE":
            meta.append(f"Attachment: {attachment}")
        if msg_type == "ALL_CLEAR":
            meta.append("✓ Receipt confirmed")
        elif severity == "CRITICAL":
            meta.append("✓ Receipt confirmed: the emergency team knows you got this alert")
        if meta:
            self.label(inner, "      ".join(meta), "small", MUTED).pack(anchor="w", pady=(8, 0))

        if msg_type != "ALL_CLEAR":
            actions = self._incident_actions(inner, incident_id, attachment)
            if actions:
                self.alert_actions.setdefault(incident_id, []).append(actions)
        else:
            for row in self.alert_actions.pop(incident_id, []):
                if row.winfo_exists():
                    row.destroy()
            self.status_chips.pop(incident_id, None)
            self.my_statuses.pop(incident_id, None)
            self._save_my_statuses()
        self.refresh_feed_placeholder()

    def _incident_actions(self, parent, incident_id, attachment):
        """Status buttons (subscribers) and a download button (if there is an attachment)."""
        show_status = self.client.role in SUBSCRIBER_ROLES
        show_download = attachment and attachment != "NONE"
        if not (show_status or show_download):
            return None
        row = tk.Frame(parent, bg=parent["bg"])
        row.pack(anchor="w", fill="x", pady=(12, 0))
        if show_status:
            self.label(row, spaced("Your status"), "eyebrow", MAUVE).pack(side="left", padx=(0, 10))
            chips = {}
            for status in STATUSES:
                color, text_on = STATUS_COLORS[status]
                chip = Chip(row, status.replace("_", " "), lambda s=status: self.do_status(incident_id, s),
                            self.fonts, color=color, text_on=text_on, padx=10, pady=3)
                chip.pack(side="left", padx=(0, 6))
                chips[status] = chip
            note = self.label(row, "", "small", MUTED)
            note.pack(side="left", padx=(6, 0))
            chips["_note"] = note
            self.status_chips.setdefault(incident_id, []).append(chips)
            self._paint_status(incident_id)
        if show_download:
            self._download_button(row, incident_id, attachment).pack(side="right")
        return row

    def _paint_status(self, incident_id):
        """Fills in the status this user reported for an incident, on every card that shows it."""
        current = self.my_statuses.get(incident_id)
        rows = [r for r in self.status_chips.get(incident_id, []) if r["_note"].winfo_exists()]
        self.status_chips[incident_id] = rows
        for chips in rows:
            for status in STATUSES:
                chips[status].set_selected(status == current)
            chips["_note"].configure(text="Sent to the emergency team. Tap another to change it." if current else
                                     "Let the emergency team know how you are.")

    def _download_button(self, parent, incident_id, attachment):
        available = hasattr(self.client, "download_attachment")
        b = button(parent, f"Download {attachment}", lambda: self.do_download(incident_id, attachment),
                   "secondary", self.fonts, padx=10, pady=3)
        if not available:
            b.set_text("Download (not available yet)")
            b.set_enabled(False)
        return b

    # ----- active incidents -----
    def _build_active(self, body):
        top = tk.Frame(body, bg=CREAM)
        top.pack(fill="x", pady=(0, 10))
        button(top, "↻  Refresh", self.refresh_active, "secondary", self.fonts, padx=12, pady=4).pack(side="left")
        self.active_info = self.label(top, "", "small", MUTED)
        self.active_info.pack(side="left", padx=12)

        cols = ("id", "ver", "sev", "where", "title", "file")
        headers = ("INCIDENT", "VER", "SEVERITY", "LOCATION · CATEGORY", "TITLE", "ATTACHMENT")
        widths = (100, 70, 100, 170, 260, 150)
        mins = (90, 60, 90, 140, 160, 120)
        frame = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        frame.pack(fill="both", expand=True)
        self.active_table = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse", height=8)
        for col, text, width, minw in zip(cols, headers, widths, mins):
            self.active_table.heading(col, text=text, anchor="w")
            # Share stretch so ATTACHMENT is not clipped far away from the other columns
            self.active_table.column(col, width=width, minwidth=minw, anchor="w",
                                     stretch=col in ("where", "title", "file"))
        self.active_table.tag_configure("CRITICAL", foreground=CRIMSON)
        self.active_table.pack(fill="both", expand=True, padx=1, pady=1)
        self.active_table.bind("<<TreeviewSelect>>", lambda e: self.show_active_detail())

        self.active_detail = tk.Frame(body, bg=CREAM)
        self.active_detail.pack(fill="x", pady=(14, 0))

    def refresh_active(self):
        if self.client.name is None:
            return
        self.active_info.configure(text="Checking for active incidents…")

        def work():
            records = self.client.get_active_alerts()
            self.events.put(("active", records))
        threading.Thread(target=work, daemon=True).start()

    def on_active(self, records):
        if records is None:
            self.active_info.configure(text="Could not reach the server. Try Refresh in a moment.")
            return
        self.active_records = records
        selected = self.active_table.selection()
        self.active_table.delete(*self.active_table.get_children())
        for r in records:
            attachment = r.get("Attachment") if r.get("Attachment") != "NONE" else "-"
            self.active_table.insert("", "end", iid=r["Incident_ID"], tags=(r.get("Severity"),), values=(
                r["Incident_ID"], r.get("Version"), r.get("Severity"),
                f"{r.get('Location')} · {r.get('Category')}", r.get("Title"), attachment))
        if selected and self.active_table.exists(selected[0]):
            self.active_table.selection_set(selected[0])
        self.active_info.configure(text=f"{len(records)} active incident{'s' if len(records) != 1 else ''} · "
                                        f"updated {time.strftime('%H:%M:%S')}")
        self.show_active_detail()

    def show_active_detail(self):
        for child in self.active_detail.winfo_children():
            child.destroy()
        selected = self.active_table.selection()
        record = next((r for r in self.active_records if selected and r["Incident_ID"] == selected[0]), None)
        if record is None and not self.active_records:
            self.label(self.active_detail, "All quiet.", "h2", INK).pack(anchor="w")
            self.label(self.active_detail, "There are no active incidents on campus right now.",
                       "body", MUTED).pack(anchor="w", pady=(4, 0))
            return
        if record is None:
            self.label(self.active_detail, "Select an incident to see its details and report your status.",
                       "body", MUTED).pack(anchor="w")
            return
        card = tk.Frame(self.active_detail, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        card.pack(fill="x")
        stripe = SEVERITY_STYLE.get(record.get("Severity"), SEVERITY_STYLE["INFO"])[0]
        tk.Frame(card, bg=stripe, width=4).pack(side="left", fill="y")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(side="left", fill="both", expand=True, padx=18, pady=14)
        self.label(inner, f"{record['Incident_ID']}  ·  version {record.get('Version')}  ·  {record.get('Status')}",
                   "small_bold", MAUVE).pack(anchor="w")
        self.label(inner, record.get("Title", ""), "title", INK).pack(anchor="w", pady=(6, 2))
        self.label(inner, record.get("Description", ""), "body", INK, wraplength=760).pack(anchor="w")
        self._incident_actions(inner, record["Incident_ID"], record.get("Attachment"))

    # ----- subscriptions -----
    def _build_subs(self, body):
        add = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        add.pack(side="left", anchor="n", padx=(0, 24))
        inner = tk.Frame(add, bg=CARD)
        inner.pack(padx=24, pady=20)
        self.label(inner, "Add a subscription", "h2", INK).pack(anchor="w", pady=(0, 14))
        self.field_label(inner, "Location").pack(anchor="w")
        self.sub_location = ttk.Combobox(inner, values=LOCATIONS, state="readonly", width=24, font=self.fonts.body)
        self.sub_location.set("HALL")
        self.sub_location.pack(anchor="w", pady=(4, 12))
        self.field_label(inner, "Category").pack(anchor="w")
        self.sub_category = ttk.Combobox(inner, values=CATEGORIES, state="readonly", width=24, font=self.fonts.body)
        self.sub_category.set("FIRE")
        self.sub_category.pack(anchor="w", pady=(4, 16))
        button(inner, "Subscribe", self.do_subscribe, fonts=self.fonts).pack(anchor="w", fill="x")

        listing = tk.Frame(body, bg=CREAM)
        listing.pack(side="left", fill="both", expand=True, anchor="n")
        self.label(listing, spaced("Your subscriptions"), "eyebrow", MAUVE).pack(anchor="w", pady=(0, 8))
        self.subs_list = tk.Frame(listing, bg=CREAM)
        self.subs_list.pack(fill="x", anchor="n")

    def refresh_subs(self):
        for child in self.subs_list.winfo_children():
            child.destroy()
        with self.client.lock:
            subscriptions = sorted(self.client.subscriptions)
        if not subscriptions:
            self.label(self.subs_list, "None yet. You won't receive any alerts until you subscribe.",
                       "body", MUTED).pack(anchor="w")
        for location, category in subscriptions:
            row = tk.Frame(self.subs_list, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
            row.pack(fill="x", pady=(0, 8))
            self.label(row, location, "body_bold", INK, bg=CARD, width=10).pack(side="left", padx=(16, 0), pady=10)
            self.label(row, "·", "body", MUTED, bg=CARD).pack(side="left", padx=6)
            self.label(row, category, "body_bold", CRIMSON_DARK, bg=CARD).pack(side="left")
            if "ALL" in (location, category):
                badge(row, "WILDCARD", GOLD_SOFT, INK, self.fonts).pack(side="left", padx=10)
            button(row, "Remove", lambda l=location, c=category: self.do_unsubscribe(l, c), "quiet",
                   self.fonts, padx=10, pady=2, bg=CARD).pack(side="right", padx=10)

    def do_subscribe(self):
        self.send_request("SUBSCRIBE", self.client.subscribe, self.sub_location.get(), self.sub_category.get())

    def do_unsubscribe(self, location, category):
        self.send_request("UNSUBSCRIBE", self.client.unsubscribe, location, category)

    # ----- publisher tools -----
    def _build_publish(self, body):
        column = ScrollFrame(body)
        column.canvas.configure(width=470)
        column.pack(side="left", fill="y", padx=(0, 24))
        form_card = tk.Frame(column.inner, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        form_card.pack(fill="x", anchor="n", padx=(0, 12))
        self.pub_form_card = form_card
        # shown only to PUBLISHER accounts, which cannot receive alerts
        self.pub_role_note = tk.Frame(column.inner, bg=GOLD_SOFT)
        tk.Frame(self.pub_role_note, bg=GOLD, width=4).pack(side="left", fill="y")
        self.label(self.pub_role_note, "Want to receive alerts too? Publisher accounts only send them. "
                   "Register as BOTH to also subscribe and get alerts.", "small", INK,
                   wraplength=400).pack(side="left", padx=12, pady=10)
        form = tk.Frame(form_card, bg=CARD)
        form.pack(padx=24, pady=20)
        self.label(form, "New alert", "h2", INK).pack(anchor="w", pady=(0, 14))

        row = tk.Frame(form, bg=CARD)
        row.pack(anchor="w", fill="x")
        col1, col2 = tk.Frame(row, bg=CARD), tk.Frame(row, bg=CARD)
        col1.pack(side="left", padx=(0, 16))
        col2.pack(side="left")
        self.field_label(col1, "Category").pack(anchor="w")
        self.pub_category = ttk.Combobox(col1, values=INCIDENT_CATEGORIES, state="readonly", width=14, font=self.fonts.body)
        self.pub_category.set("FIRE")
        self.pub_category.pack(anchor="w", pady=(4, 12))
        self.field_label(col2, "Location").pack(anchor="w")
        self.pub_location = ttk.Combobox(col2, values=INCIDENT_LOCATIONS, state="readonly", width=14, font=self.fonts.body)
        self.pub_location.set("HALL")
        self.pub_location.pack(anchor="w", pady=(4, 12))

        self.field_label(form, "Severity").pack(anchor="w")
        self.pub_severity = Segmented(form, SEVERITIES, self.fonts, value="WARNING", colors=SEVERITY_COLORS)
        self.pub_severity.pack(anchor="w", pady=(4, 12))

        self.pub_title_label = self.field_label(form, "Title  0/100")
        self.pub_title_label.pack(anchor="w")
        self.pub_title = self.entry(form, 44)
        self.pub_title.pack(anchor="w", fill="x", pady=(4, 12), ipady=5)
        self.pub_title.bind("<KeyRelease>", lambda e: self.pub_title_label.configure(
            text=spaced(f"Title  {len(self.pub_title.get())}/100")))

        self.pub_desc_label = self.field_label(form, "Description  0/1000")
        self.pub_desc_label.pack(anchor="w")
        self.pub_desc = tk.Text(form, width=44, height=4, bg=CARD, fg=INK, insertbackground=INK, relief="flat",
                                highlightthickness=1, highlightbackground=LINE, highlightcolor=CRIMSON,
                                font=self.fonts.body, wrap="word", padx=6, pady=6)
        self.pub_desc.pack(anchor="w", fill="x", pady=(4, 12))
        self.pub_desc.bind("<KeyRelease>", lambda e: self.pub_desc_label.configure(
            text=spaced(f"Description  {len(self.pub_desc.get('1.0', 'end-1c'))}/1000")))

        self.field_label(form, "Attachment").pack(anchor="w")
        att = tk.Frame(form, bg=CARD)
        att.pack(anchor="w", fill="x", pady=(4, 4))
        self.pub_attachment = None
        self.pub_att_label = self.label(att, "None", "body", MUTED)
        self.pub_att_label.pack(side="left")
        self.pub_att_clear = button(att, "Remove", self.clear_attachment, "quiet", self.fonts, padx=6, pady=2, bg=CARD)
        self.pub_att_button = button(att, "Choose file…", self.choose_attachment, "secondary", self.fonts, padx=10, pady=2)
        self.pub_att_button.pack(side="right")
        self.pub_att_hint = self.label(form, "", "small", MUTED, wraplength=400)
        self.pub_att_hint.pack(anchor="w", pady=(0, 14))

        self.pub_error = self.label(form, "", "small_bold", CRIMSON, wraplength=380)
        self.pub_error.pack(anchor="w")
        button(form, "Publish alert", self.do_publish, fonts=self.fonts, pady=9).pack(anchor="w", fill="x", pady=(6, 0))

        side = tk.Frame(body, bg=CREAM)
        side.pack(side="left", fill="both", expand=True, anchor="n")
        self.label(side, spaced("Your incidents"), "eyebrow", MAUVE).pack(anchor="w", pady=(0, 8))
        self.mine = ScrollFrame(side)
        self.mine.pack(fill="both", expand=True)

    def choose_attachment(self):
        path = filedialog.askopenfilename(title="Choose an attachment to share")
        if not path:
            return
        size = os.path.getsize(path)
        if size > MAX_FILE_SIZE:
            self.toast(f"That file is {size // (1024 * 1024)} MB; the limit is {MAX_FILE_SIZE // (1024 * 1024)} MB.", error=True)
            return
        self.pub_attachment = Path(path)
        self.pub_att_label.configure(text=self.pub_attachment.name, fg=INK)
        self.pub_att_clear.pack(side="left", padx=8)

    def clear_attachment(self):
        self.pub_attachment = None
        self.pub_att_label.configure(text="None", fg=MUTED)
        self.pub_att_clear.pack_forget()

    def _refresh_attachment_hint(self):
        can_share = bool(self.client.tcp_port)
        self.pub_att_button.set_enabled(can_share)
        self.pub_att_hint.configure(
            text=f"The file is copied into {SHARED_FOLDER}/ and subscribers download it from you over TCP port {self.client.tcp_port}."
            if can_share else "Attachments need a TCP port; register with one to share files.")

    def do_publish(self):
        title = self.pub_title.get().strip()
        description = self.pub_desc.get("1.0", "end-1c").strip()
        self.pub_error.configure(text="")
        if not title or not description:
            self.pub_error.configure(text="Title and description are both required.")
            return
        if len(title) > 100 or len(description) > 1000:
            self.pub_error.configure(text="Title is limited to 100 characters and description to 1000.")
            return
        attachment = "NONE"
        if self.pub_attachment is not None:
            try:
                SHARED_FOLDER.mkdir(exist_ok=True)
                target = SHARED_FOLDER / self.pub_attachment.name
                if self.pub_attachment.resolve() != target.resolve():
                    shutil.copy2(self.pub_attachment, target)
                attachment = self.pub_attachment.name
            except OSError as e:
                self.pub_error.configure(text=f"Could not copy the attachment: {e}")
                return
        self.send_request("PUBLISH_ALERT", self.client.publish_alert, self.pub_category.get(),
                          self.pub_location.get(), self.pub_severity.get(), title, description, attachment)

    def refresh_my_incidents(self):
        if not hasattr(self, "mine"):
            return
        self._refresh_attachment_hint()
        for child in self.mine.inner.winfo_children():
            child.destroy()
        if not self.my_incidents:
            self.label(self.mine.inner, "Incidents you publish appear here, so you can update or close them.",
                       "body", MUTED, wraplength=320).pack(anchor="w")
        for incident_id, inc in sorted(self.my_incidents.items(), reverse=True):
            closed = inc["status"] == "CLOSED"
            card = tk.Frame(self.mine.inner, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
            card.pack(fill="x", pady=(0, 10))
            stripe = LINE if closed else SEVERITY_STYLE[inc["severity"]][0]
            tk.Frame(card, bg=stripe, width=4).pack(side="left", fill="y")
            inner = tk.Frame(card, bg=CARD)
            inner.pack(side="left", fill="both", expand=True, padx=14, pady=10)
            head = tk.Frame(inner, bg=CARD)
            head.pack(fill="x")
            if closed:
                badge(head, "CLOSED", LINE, MUTED, self.fonts).pack(side="left")
            else:
                _, bg, fg = SEVERITY_STYLE[inc["severity"]]
                badge(head, inc["severity"], bg, fg, self.fonts).pack(side="left")
            self.label(head, f"   {incident_id}  ·  v{inc['version']}  ·  {inc['location']} · {inc['category']}",
                       "small_bold", MAUVE).pack(side="left")
            self.label(inner, inc["title"], "body_bold", MUTED if closed else INK).pack(anchor="w", pady=(6, 0))
            if inc.get("attachment", "NONE") != "NONE":
                self.label(inner, f"Attachment: {inc['attachment']}", "small", MUTED).pack(anchor="w")
            actions = tk.Frame(inner, bg=CARD)
            actions.pack(anchor="w", pady=(8, 0))
            button(actions, "Delivery", lambda i=incident_id: self.open_delivery(i), "secondary", self.fonts,
                   padx=10, pady=2).pack(side="left", padx=(0, 6))
            if not closed:
                button(actions, "Update", lambda i=incident_id: self.open_update(i), "secondary", self.fonts,
                       padx=10, pady=2).pack(side="left", padx=(0, 6))
                button(actions, "Close incident", lambda i=incident_id: self.open_close(i), "quiet", self.fonts,
                       padx=10, pady=2, bg=CARD).pack(side="left")

    def _dialog(self, title):
        win = tk.Toplevel(self.root, bg=CARD)
        win.title(title)
        win.transient(self.root)
        win.resizable(False, False)
        tk.Frame(win, bg=CRIMSON, height=6).pack(fill="x")
        body = tk.Frame(win, bg=CARD)
        body.pack(padx=24, pady=20)
        self.label(body, title, "h2", INK).pack(anchor="w", pady=(0, 14))

        def centre():
            win.update_idletasks()
            x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 3
            win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
            win.grab_set()
        win.after(30, centre)
        return win, body

    def open_update(self, incident_id):
        inc = self.my_incidents[incident_id]
        win, body = self._dialog(f"Update {incident_id}")
        self.field_label(body, "Severity").pack(anchor="w")
        severity = Segmented(body, SEVERITIES, self.fonts, value=inc["severity"], colors=SEVERITY_COLORS)
        severity.pack(anchor="w", pady=(4, 12))
        self.field_label(body, "Title").pack(anchor="w")
        title = self.entry(body, 44)
        title.insert(0, inc["title"])
        title.pack(anchor="w", pady=(4, 12), ipady=5)
        self.field_label(body, "Description").pack(anchor="w")
        desc = tk.Text(body, width=44, height=5, bg=CARD, fg=INK, relief="flat", highlightthickness=1,
                       highlightbackground=LINE, highlightcolor=CRIMSON, font=self.fonts.body, wrap="word", padx=6, pady=6)
        desc.insert("1.0", inc.get("description", ""))
        desc.pack(anchor="w", pady=(4, 12))
        error = self.label(body, "", "small_bold", CRIMSON)
        error.pack(anchor="w")

        def submit():
            t, d = title.get().strip(), desc.get("1.0", "end-1c").strip()
            if not t or not d or len(t) > 100 or len(d) > 1000:
                error.configure(text="Title (1–100) and description (1–1000) are required.")
                return
            self.send_request("UPDATE_ALERT", self.client.update_alert, incident_id, severity.get(), t, d)
            win.destroy()
        row = tk.Frame(body, bg=CARD)
        row.pack(anchor="e", pady=(10, 0))
        button(row, "Cancel", win.destroy, "quiet", self.fonts, bg=CARD).pack(side="left", padx=6)
        button(row, "Send update", submit, fonts=self.fonts).pack(side="left")

    def open_close(self, incident_id):
        win, body = self._dialog(f"Close {incident_id}")
        self.label(body, "Everyone who received this incident gets an ALL_CLEAR.", "body", MUTED).pack(anchor="w", pady=(0, 12))
        self.field_label(body, "Reason").pack(anchor="w")
        reason = self.entry(body, 44)
        reason.insert(0, "Incident resolved")
        reason.pack(anchor="w", pady=(4, 12), ipady=5)

        def submit():
            if not reason.get().strip():
                return
            self.send_request("CLOSE_ALERT", self.client.close_alert, incident_id, reason.get().strip())
            win.destroy()
        row = tk.Frame(body, bg=CARD)
        row.pack(anchor="e", pady=(10, 0))
        button(row, "Cancel", win.destroy, "quiet", self.fonts, bg=CARD).pack(side="left", padx=6)
        button(row, "Close and send ALL_CLEAR", submit, fonts=self.fonts).pack(side="left")

    def _incidents_path(self):
        return os.path.join(PROFILE_DIR, f"incidents_{self.client.local_udp_port}.json")

    def _save_my_incidents(self):
        try:
            os.makedirs(PROFILE_DIR, exist_ok=True)
            with open(self._incidents_path(), "w") as f:
                json.dump(self.my_incidents, f)
        except OSError:
            pass

    def _statuses_path(self):
        return os.path.join(PROFILE_DIR, f"statuses_{self.client.local_udp_port}.json")

    def _save_my_statuses(self):
        try:
            os.makedirs(PROFILE_DIR, exist_ok=True)
            with open(self._statuses_path(), "w") as f:
                json.dump(self.my_statuses, f)
        except OSError:
            pass

    def _load_my_statuses(self):
        try:
            with open(self._statuses_path()) as f:
                self.my_statuses = json.load(f)
        except (OSError, ValueError):
            self.my_statuses = {}

    def _load_my_incidents(self):
        try:
            with open(self._incidents_path()) as f:
                self.my_incidents = json.load(f)
        except (OSError, ValueError):
            self.my_incidents = {}

    # ----- delivery stats (only for publishers) -----
    def _build_delivery(self, body):
        top = tk.Frame(body, bg=CREAM)
        top.pack(fill="x", pady=(0, 10))
        button(top, "↻  Refresh", self.refresh_delivery, "secondary", self.fonts, padx=12, pady=4).pack(side="left")
        button(top, "Show all", self.clear_delivery_filter, "quiet", self.fonts, padx=10, pady=4).pack(side="left", padx=(8, 0))
        self.delivery_info = self.label(top, "", "small", MUTED)
        self.delivery_info.pack(side="left", padx=12)

        cols = ("id", "ver", "sev", "confirmed", "pending", "unconfirmed", "title")
        headers = ("INCIDENT", "VER", "SEVERITY", "CONFIRMED", "PENDING", "UNCONFIRMED", "TITLE")
        widths = (90, 55, 95, 95, 85, 110, 260)
        frame = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        frame.pack(fill="both", expand=True)
        self.delivery_table = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse", height=7)
        for col, text, width in zip(cols, headers, widths):
            self.delivery_table.heading(col, text=text, anchor="w")
            self.delivery_table.column(col, width=width, minwidth=50, anchor="w",
                                       stretch=col in ("title",))
        self.delivery_table.tag_configure("CRITICAL", foreground=CRIMSON)
        self.delivery_table.tag_configure("has_unconfirmed", foreground=CRIMSON_DARK)
        self.delivery_table.pack(fill="both", expand=True, padx=1, pady=1)
        self.delivery_table.bind("<<TreeviewSelect>>", lambda e: self.show_delivery_detail())

        self.delivery_detail = tk.Frame(body, bg=CREAM)
        self.delivery_detail.pack(fill="x", pady=(14, 0))

    def open_delivery(self, incident_id):
        self.delivery_filter_id = incident_id
        self.show_page("delivery")

    def clear_delivery_filter(self):
        self.delivery_filter_id = None
        self.refresh_delivery()

    def refresh_delivery(self):
        if self.client.name is None:
            return
        label = f"Loading delivery for {self.delivery_filter_id}…" if self.delivery_filter_id else "Loading delivery stats…"
        self.delivery_info.configure(text=label)
        incident_id = self.delivery_filter_id

        def work():
            records = self.client.get_delivery_stats(incident_id)
            self.events.put(("delivery", records))
        threading.Thread(target=work, daemon=True).start()

    def on_delivery(self, records):
        if records is None:
            self.delivery_info.configure(text="Could not reach the server, or the request was denied.")
            return
        self.delivery_records = records
        self.delivery_table.delete(*self.delivery_table.get_children())
        for r in records:
            summary = r.get("Summary") or {}
            tags = (r.get("Severity"),)
            if summary.get("UNCONFIRMED"):
                tags = ("has_unconfirmed",)
            self.delivery_table.insert("", "end", iid=r["Incident_ID"], tags=tags, values=(
                r.get("Incident_ID"),
                r.get("Version"),
                r.get("Severity"),
                summary.get("CONFIRMED", 0),
                summary.get("PENDING", 0),
                summary.get("UNCONFIRMED", 0),
                r.get("Title") or "",
            ))
        if self.delivery_filter_id:
            self.delivery_info.configure(text=f"Showing {self.delivery_filter_id} · {len(records)} record(s)")
        else:
            self.delivery_info.configure(text=f"{len(records)} incident(s) · CRITICAL / ALL_CLEAR ACK status")
        if records:
            first = records[0]["Incident_ID"]
            if self.delivery_filter_id and self.delivery_filter_id in self.delivery_table.get_children():
                self.delivery_table.selection_set(self.delivery_filter_id)
            else:
                self.delivery_table.selection_set(first)
            self.show_delivery_detail()
        else:
            for child in self.delivery_detail.winfo_children():
                child.destroy()
            self.label(self.delivery_detail,
                       "No incidents yet. Publish a CRITICAL alert, then refresh to see who confirmed it.",
                       "body", MUTED, wraplength=640).pack(anchor="w")

    def show_delivery_detail(self):
        for child in self.delivery_detail.winfo_children():
            child.destroy()
        selected = self.delivery_table.selection()
        if not selected:
            return
        incident_id = selected[0]
        record = next((r for r in self.delivery_records if r.get("Incident_ID") == incident_id), None)
        if record is None:
            return

        summary = record.get("Summary") or {}
        head = tk.Frame(self.delivery_detail, bg=CREAM)
        head.pack(fill="x")
        self.label(head, f"{incident_id}  ·  v{record.get('Version')}  ·  "
                         f"{record.get('Location')} / {record.get('Category')}  ·  {record.get('Status')}",
                   "body_bold", INK).pack(anchor="w")
        self.label(head, record.get("Title") or "", "body", MUTED).pack(anchor="w", pady=(2, 8))

        chips = tk.Frame(head, bg=CREAM)
        chips.pack(anchor="w", pady=(0, 10))
        for label, key, bg, fg in (
            ("Confirmed", "CONFIRMED", GREEN_SOFT, "#065F46"),
            ("Pending", "PENDING", GOLD_SOFT, "#92400E"),
            ("Unconfirmed", "UNCONFIRMED", CRIMSON_SOFT, CRIMSON_DARK),
        ):
            badge(chips, f"{label}  {summary.get(key, 0)}", bg, fg, self.fonts).pack(side="left", padx=(0, 8))

        recipients = record.get("Recipients") or []
        if not recipients:
            self.label(self.delivery_detail,
                       "No ACK tracking for this incident yet (INFO / WARNING alerts do not require ALERT_ACK).",
                       "body", MUTED, wraplength=640).pack(anchor="w")
            return

        cols = ("name", "status", "ver", "attempts", "user_status")
        headers = ("SUBSCRIBER", "DELIVERY", "ALERT VER", "ATTEMPTS", "REPORTED STATUS")
        widths = (140, 120, 90, 90, 150)
        table_frame = tk.Frame(self.delivery_detail, bg=CARD, highlightthickness=1,
                               highlightbackground=LINE, highlightcolor=LINE)
        table_frame.pack(fill="x")
        table = ttk.Treeview(table_frame, columns=cols, show="headings", height=min(8, max(3, len(recipients))))
        for col, text, width in zip(cols, headers, widths):
            table.heading(col, text=text, anchor="w")
            table.column(col, width=width, minwidth=60, anchor="w", stretch=col == "name")
        table.tag_configure("CONFIRMED", foreground=GREEN)
        table.tag_configure("PENDING", foreground="#92400E")
        table.tag_configure("UNCONFIRMED", foreground=CRIMSON)
        table.pack(fill="x", padx=1, pady=1)
        for row in recipients:
            attempts = row.get("Attempts")
            user_status = row.get("User_Status") or "-"
            table.insert("", "end", tags=(row.get("Status"),), values=(
                row.get("Name"),
                row.get("Status"),
                row.get("Version"),
                attempts if attempts is not None else "-",
                user_status,
            ))

    # ----- activity log -----
    def _build_activity(self, body):
        top = tk.Frame(body, bg=CREAM)
        top.pack(fill="x", pady=(0, 10))
        legend = tk.Frame(top, bg=CREAM)
        legend.pack(side="left")
        for text, color in (("SEND", CRIMSON), ("RECV", INK), ("[TCP]", "#9A6B00"), ("warning", CRIMSON_DARK)):
            tk.Label(legend, text="■", fg=color, bg=CREAM, font=self.fonts.small).pack(side="left")
            self.label(legend, f" {text}    ", "small", MUTED).pack(side="left")
        button(top, "Clear", lambda: self.log_text.delete("1.0", "end"), "quiet", self.fonts, padx=8, pady=2).pack(side="right")
        frame = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        frame.pack(fill="both", expand=True)
        self.log_text = tk.Text(frame, bg=CARD, fg=INK, relief="flat", font=self.fonts.mono, wrap="none",
                                padx=12, pady=10, height=10)
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.log_text.yview)
        hbar = ttk.Scrollbar(frame, orient="horizontal", command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=bar.set, xscrollcommand=hbar.set)
        bar.pack(side="right", fill="y")
        hbar.pack(side="bottom", fill="x")
        self.log_text.pack(fill="both", expand=True)
        self.log_text.tag_configure("send", foreground=CRIMSON)
        self.log_text.tag_configure("recv", foreground=INK)
        self.log_text.tag_configure("tcp", foreground="#9A6B00")
        self.log_text.tag_configure("warn", foreground=CRIMSON_DARK, font=(self.fonts.mono[0], 9, "bold"))

    def on_log(self, line, level):
        tag = "warn" if level >= logging.WARNING else "send" if " SEND " in line else "recv"
        self.log_text.insert("end", line + "\n", (tag,) + (("tcp",) if "[TCP]" in line and tag != "warn" else ()))
        if int(self.log_text.index("end-1c").split(".")[0]) > 2000:
            self.log_text.delete("1.0", "200.0")
        self.log_text.see("end")

    # ----- requests and replies -----
    def send_request(self, label, method, *args):
        """Calls a CENRSClient method and warns if the server never answers."""
        with self.client.lock:
            before = set(self.client.pending)
        try:
            method(*args)
        except OSError as e:
            self.toast(f"Could not send {ACTION_NAMES.get(label, label)}: {e}", error=True)
            self.reg_button.configure(text="Register  →", state="normal")
            return
        with self.client.lock:
            new = set(self.client.pending) - before
        for rq in new:
            self.root.after(REPLY_TIMEOUT_MS, lambda rq=rq: self._check_reply(rq, label))

    def _check_reply(self, rq, label):
        with self.client.lock:
            missing = self.client.pending.pop(rq, None)
        if missing is not None:
            self.toast(f"The server at {self.server_label} didn't answer {ACTION_NAMES.get(label, label)}. Is it running?", error=True)
            if label == "REGISTER":
                self.reg_button.configure(text="Register  →", state="normal")
                self.reg_error.configure(text="The server did not answer. Check that it is running.")

    def do_deregister(self):
        self.send_request("DE-REGISTER", self.client.deregister)

    def do_status(self, incident_id, status):
        self.send_request("STATUS_REPORT", self.client.status_report, incident_id, status)

    def do_download(self, incident_id, attachment):
        self.toast(f"Downloading {attachment}…")

        def work():
            try:
                path = self.client.download_attachment(incident_id, attachment)
                with self.client.lock:
                    reason = self.client.download_errors.pop((incident_id, attachment), None)
                self.events.put(("download", attachment, path, reason))
            except Exception as e:
                self.events.put(("download", attachment, None, str(e)))
        threading.Thread(target=work, daemon=True).start()

    DOWNLOAD_PROBLEMS = {
        "Checksum_Mismatch": "the file arrived damaged (checksum mismatch)",
        "Incomplete_Transfer": "the file arrived incomplete",
        "Incident_Closed": "this incident has been closed",
        "Publisher_Unavailable": "the publisher isn't online to send it",
        "File_Mismatch": "that file isn't attached to this incident",
        "Unknown_Incident_Or_File": "the publisher no longer shares this file",
        "File_Not_Found": "the publisher no longer has this file",
        "No_Reply_From_Server": "the server didn't answer",
    }

    def on_download(self, attachment, path, reason):
        if path:
            self.toast(f"Downloaded {attachment}. Saved to {Path(path).resolve()}.")
        else:
            why = self.DOWNLOAD_PROBLEMS.get(reason, readable(reason))
            self.toast(f"Couldn't download {attachment}: {why}.", error=True)

    def poll(self):
        try:
            while True:
                kind, *args = self.events.get_nowait()
                getattr(self, "on_" + kind)(*args)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def on_msg(self, msg, request):
        msg_type, data = msg["type"], msg["data"]
        sent_type, payload = request if request else (None, {})

        if msg_type == "REGISTERED":
            self.my_incidents, self.my_statuses = {}, {}
            self._save_my_incidents()
            self._save_my_statuses()
            self.show_dashboard()
            self.toast(f"Registered as {self.client.name} ({self.client.role}).")
        elif msg_type == "REGISTER-DENIED":
            self.reg_button.configure(text="Register  →", state="normal")
            self.reg_error.configure(text=f"Registration denied: {readable(data.get('Reason'))}.")
        elif msg_type == "DE-REGISTERED":
            for path in (self._incidents_path(), self._statuses_path()):
                try:
                    os.remove(path)
                except OSError:
                    pass
            self.my_incidents, self.my_statuses = {}, {}
            self.clear_feed()
            self.shown_alerts.clear()
            self.banner.pack_forget()
            self.show_register()
            self.toast("De-registered. Your profile was removed.")
        elif msg_type == "DEREGISTER-DENIED":
            self.toast(f"De-registration denied: {readable(data.get('Reason'))}", error=True)

        elif msg_type in ("SUBSCRIBED", "UNSUBSCRIBED", "SUBSCRIPTION-DENIED", "UNSUBSCRIPTION-DENIED"):
            self.refresh_subs()
            where = f"{payload.get('Location')}/{payload.get('Category')}"
            if msg_type == "SUBSCRIBED":
                self.toast(f"Subscribed to {where}.")
            elif msg_type == "UNSUBSCRIBED":
                self.toast(f"Unsubscribed from {where}.")
            else:
                reason = data.get("Reason")
                if reason == "Already_Subscribed":
                    self.toast(f"You're already subscribed to {where}.")
                elif reason == "Not_Subscribed":
                    self.toast(f"You weren't subscribed to {where}.")
                else:
                    verb = "unsubscribe from" if sent_type == "UNSUBSCRIBE" else "subscribe to"
                    self.toast(f"Couldn't {verb} {where}: {readable(reason)}.", error=True)

        elif msg_type in ("ALERT", "ALERT_UPDATE", "ALL_CLEAR"):
            key = (data.get("Incident_ID"), data.get("Version"))
            if key in self.shown_alerts:
                return  # a retransmitted copy; the client already sent the ACK
            self.shown_alerts.add(key)
            self.add_alert_card(msg_type, data)
            if self.page != "feed":
                self.unread += 1
                self._paint_unread()
            if data.get("Severity") == "CRITICAL" and msg_type != "ALL_CLEAR":
                parts = ["CRITICAL", data.get("Incident_ID"), data.get("Title"), data.get("Location")]
                self.banner_text.configure(text="  ·  ".join(p for p in parts if p))
                self.banner.pack(fill="x", before=self.main_area)
                self.root.bell()
            elif msg_type == "ALL_CLEAR" and data.get("Incident_ID") in self.banner_text.cget("text"):
                self.banner.pack_forget()
            if self.page == "active":
                self.refresh_active()

        elif msg_type == "ALERT_ACCEPTED":
            incident_id = data.get("Incident_ID")
            self.my_incidents[incident_id] = {
                "version": 1, "status": "ACTIVE", "severity": payload.get("Severity", "INFO"),
                "title": payload.get("Title", ""), "description": payload.get("Description", ""),
                "location": payload.get("Location", ""), "category": payload.get("Category", ""),
                "attachment": payload.get("Attachment", "NONE")}
            self._save_my_incidents()
            self.refresh_my_incidents()
            self.pub_title.delete(0, "end")
            self.pub_desc.delete("1.0", "end")
            self.clear_attachment()
            self.toast(f"Published {incident_id}.")
        elif msg_type == "ALERT_UPDATED":
            inc = self.my_incidents.get(data.get("Incident_ID"))
            if inc:
                inc.update(version=data.get("Version"), severity=payload.get("Severity", inc["severity"]),
                           title=payload.get("Title", inc["title"]), description=payload.get("Description", inc["description"]))
                self._save_my_incidents()
                self.refresh_my_incidents()
            self.toast(f"Updated {data.get('Incident_ID')} to version {data.get('Version')}.")
        elif msg_type == "ALERT_CLOSED":
            inc = self.my_incidents.get(data.get("Incident_ID"))
            if inc:
                inc["status"] = "CLOSED"
                self._save_my_incidents()
                self.refresh_my_incidents()
            self.toast(f"Closed {data.get('Incident_ID')}. ALL_CLEAR sent to subscribers.")
        elif msg_type == "STATUS_RECORDED":
            incident_id, status = payload.get("Incident_ID"), payload.get("Status")
            if incident_id and status:
                self.my_statuses[incident_id] = status
                self._save_my_statuses()
                self._paint_status(incident_id)
            self.toast(f"Thanks. The emergency team now sees you as {(status or '').replace('_', ' ')} for {incident_id}.")
        elif msg_type in ("ALERT_DENIED", "STATUS_REJECTED"):
            what = ACTION_NAMES.get(sent_type, "your request")
            self.toast(f"{what[0].upper() + what[1:]} was refused: {readable(data.get('Reason'))}.", error=True)
            if sent_type == "PUBLISH_ALERT":
                self.pub_error.configure(text=f"Denied: {readable(data.get('Reason'))}")


def restore_profile(client, profile):
    """Puts a saved registration back into the client, like the text client does at start-up."""
    client.name = profile["name"]
    client.role = profile["role"]
    client.tcp_port = profile.get("tcp_port", 0) or 0
    client.subscriptions = {tuple(pair) for pair in profile.get("subscriptions", [])}
    # Incident_ID -> File_Name, so the file server shares this publisher's attachments again after a restart
    attachments = profile.get("attachments", {})
    if isinstance(attachments, dict):
        client.authorized_attachments = {str(i): str(f) for i, f in attachments.items() if i and f and f != "NONE"}
    client._start_peer_file_server()


def main():
    parser = argparse.ArgumentParser(description="CENRS desktop client")
    parser.add_argument("local_port", nargs="?", type=int, default=None, help="this client's UDP port (1024-65535, not the server's)")
    parser.add_argument("--server-host", default="127.0.0.1", help="Emergency server IP (default: 127.0.0.1)")
    parser.add_argument("--server-port", type=int, default=5000, help="Emergency server UDP port (default: 5000)")
    parser.add_argument("--server-tcp-port", type=int, default=None, help="Emergency server TCP port (default: same as --server-port)")
    parser.add_argument("--simulate-file-error", choices=["corrupt", "incomplete"], default=None,
                        help="publisher only: send attachments with one byte changed, or only half of them, to show checksum and incomplete-transfer handling")
    args = parser.parse_args()

    # same profile rules as the text client, so both can restore each other's registration
    if args.local_port is None:
        profile_path = "client_profile.json"
        profile = load_profile(PROFILE_DIR + profile_path)
        local_port = profile["udp_port"] if profile else 0
    else:
        local_port = args.local_port
        if not 1024 <= local_port <= 65535 or local_port == args.server_port:
            raise SystemExit(f"Use a port from 1024 to 65535, other than {args.server_port}.")
        profile_path = f"{local_port}.json"
        profile = load_profile(PROFILE_DIR + profile_path)

    if sys.platform == "win32":
        try:  # sharp text on high-DPI Windows screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    client = CENRSClient(server_host=args.server_host, server_port=args.server_port, local_port=local_port,
                         profile_path=profile_path, server_tcp_port=args.server_tcp_port,
                         file_error=args.simulate_file_error)
    need_refresh = False
    if profile is not None:
        need_refresh = client.restore_from_profile(profile)

    client.start()
    if need_refresh:
        client.refresh_registration(profile)
        if not wait_until_registered(client):
            print(refresh_failed_message(profile["name"]))

    root = tk.Tk()
    server_tcp = args.server_tcp_port or args.server_port
    label = f"{args.server_host}:{args.server_port}" + (f" (TCP {server_tcp})" if server_tcp != args.server_port else "")
    CENRSApp(root, client, label)
    root.mainloop()


if __name__ == "__main__":
    main()
