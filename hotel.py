"""Local controller for one simulated hotel day."""
import getpass
import importlib
import os
from pathlib import Path
import time
import traceback

import requests
import policy

BASE = "https://ai-interview.azzurrohotels.com/api/hotel/v1/"


class Hotel:
    def __init__(self, key):
        self.http = requests.Session()
        self.http.headers.update(Authorization="Bearer " + key)
        self.next_call = 0
        self.clock = None
        self.cursor = 0
        self.seen = set()
        self.versions = {}
        self.bookings = {}
        self.waiting = {}
        self.messages = {}
        self.repairs = {}
        self.closed = set()
        self.notices = []
        self.busy = None
        self.dirty = {}
        self.started = False

    def api(self, path, **body):
        time.sleep(max(0, self.next_call - time.monotonic()))
        self.next_call = time.monotonic() + 0.28
        r = self.http.request("POST" if body else "GET", BASE + path,
                              json=body or None, timeout=6, allow_redirects=False)
        if r.status_code in (401, 403):
            raise SystemExit("Check HOTEL_KEY.")
        if r.status_code == 409 and path == "status":
            if self.started:
                raise SystemExit("No active day.")
            return None
        if r.status_code == 429:
            time.sleep(2)
            r.raise_for_status()
        if r.status_code >= 500:
            r.raise_for_status()
        data = r.json()
        self.clock = data.get("hotel_time", self.clock)
        if body or not r.ok:
            print(self.clock, path, body, r.status_code, data, flush=True)
        if not body:
            r.raise_for_status()
        if path == "reply" and r.status_code == 409 and "already" in data.get("error", ""):
            return {"ok": True}
        return data if r.ok and not data.get("error") else None

    def event(self, event):
        kind, d = event["type"], event["data"]
        print(event["occurred_at"], kind, d, flush=True)
        b = d.get("booking_id")
        if kind in ("booking.created", "booking.changed"):
            row = d.get("booking", d)
            b = row.get("booking_id", b)
            for field, value in row.get("changes", row).items():
                version = (event["occurred_at"], kind == "booking.changed")
                if version >= self.versions.get((b, field), ("", False)):
                    self.bookings.setdefault(b, {})[field] = value
                    self.versions[b, field] = version
        elif kind == "guest.arrived":
            self.waiting[b] = event["occurred_at"]
        elif kind in ("booking.cancelled", "guest.checked_out", "guest.left"):
            self.waiting.pop(b, None)
            self.closed.add(b)
        elif kind == "message.received":
            self.messages[d["message_id"]] = d
        elif kind == "repair.finished":
            self.busy = None
        elif kind == "notice":
            self.notices.append(d)
            print("\aNOTICE", d, flush=True)

    def tick(self):
        while True:
            data = self.api(f"events?after={self.cursor}")
            for event in data["events"]:
                eid = event["event_id"]
                if eid not in self.seen:
                    self.event(event)
                    self.seen.add(eid)
            if self.cursor == data["next"] or len(data["events"]) < 50:
                self.cursor = data["next"]
                break
            self.cursor = data["next"]
        rows = self.api("rooms")["rooms"]
        rooms = {int(r["room"]): r for r in rows}
        if not hasattr(self, "rooms"):
            print("Initial rooms", rooms, flush=True)
        self.rooms = rooms
        policy.act(self)

    def run(self):
        stamp = None
        check = 0
        print("Waiting for a hotel day...", flush=True)
        while True:
            try:
                if time.monotonic() >= check:
                    s = self.api("status")
                    if s is None:
                        time.sleep(3)
                        continue
                    print("Status", s, flush=True)
                    if s.get("finished") or s.get("status") in ("finished", "ended", "completed"):
                        break
                    check = time.monotonic() + 15
                if not self.started:
                    report = self.api("bookings")
                    print("Report", report, flush=True)
                    self.bookings = {b["booking_id"]: b for b in report["bookings"]}
                    self.pages = report.get("pages", 1)
                    for page in range(2, self.pages + 1):
                        part = self.api(f"bookings?page={page}")
                        print("Report", part, flush=True)
                        self.bookings.update({b["booking_id"]: b for b in part["bookings"]})
                    self.loaded = True
                    self.started = True
                version = Path(policy.__file__).stat().st_mtime_ns
                if version != stamp:
                    importlib.reload(policy)
                    stamp = version
                self.tick()
                time.sleep(1.8)
            except requests.RequestException as error:
                print(self.clock, "API interruption", error, flush=True)
                time.sleep(1)
            except Exception:
                traceback.print_exc()
                time.sleep(2)


if __name__ == "__main__":
    Hotel(os.getenv("HOTEL_KEY") or getpass.getpass("Hotel key: ").strip()).run()
