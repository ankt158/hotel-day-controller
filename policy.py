"""Decisions can be updated during a day without restarting the event stream."""
import json
import os
import re
from pathlib import Path

SIZE = {"single": 1, "double": 2, "family": 3}


def minutes(t):
    match = re.search(r"(\d{1,2}):(\d\d)\s*(am|pm)?", str(t).lower())
    if not match:
        return 1440
    hour, minute, period = match.groups()
    hour = int(hour)
    if period:
        hour = hour % 12 + 12 * (period == "pm")
    return 60 * hour + int(minute)


def requirements(row):
    """Return minimum capacity and acceptable floors, including natural language requests."""
    c = (row.get("comment") or "").lower().replace("’", "'")
    size = SIZE[row["room_type"].lower()]
    floors = {1, 2, 3, 4}
    if re.search(r"family room|three of us|extra beds|both (kids|children)|two (kids|children)", c):
        size = 3
    elif re.search(r"bigger bed|larger bed|double|two beds|twin beds|joining|two of us|for two|extra bed|partner.*coming|my partner got|partner.*too", c):
        size = max(size, 2)
    if row.get("step_free") or re.search(r"wheelchair|stairs|ground floor|step.free|mobility|crutches|can't climb|cannot climb|walking frame|bad knee", c):
        floors = {1}
    elif re.search(r"heights|two lowest|bottom half|low floor|lower floor|above (the )?(2|second)|higher than (the )?(2|second)", c):
        floors = {1, 2}
    elif re.search(r"top half|floor 3 or higher|third floor or higher|street noise|high floor|higher floor|upper floor|up high", c):
        floors = {3, 4}
    else:
        for i, label in enumerate(["first|1st", "second|2nd", "third|3rd", "fourth|4th|top"], 1):
            if re.search(fr"({label}) floor|floor {i}", c):
                floors = floors - {i} if re.search("avoid|not on|anything but", c) else {i}
                break
    return size, floors


def plan(h, pending, blocked):
    """Match active and forecast arrivals together. Commit only live arrivals."""
    from scipy.optimize import linear_sum_assignment
    if not pending:
        return {}
    now = minutes(h.clock)
    forecast = [b for b, row in h.bookings.items()
                if b not in pending and b not in h.closed and row.get("status", "expected") == "expected"
                and b not in {r["occupied_by"] for r in h.rooms.values()}
                and minutes(row.get("arrival_time")) >= now]
    people = pending + forecast
    rooms = [n for n in h.rooms if n not in blocked]
    matrix = []
    impossible = 10**7
    for b in people:
        row = h.bookings[b]
        size, floors = requirements(row)
        arrival = minutes(row.get("arrival_time"))
        costs = []
        for n in rooms:
            r = h.rooms[n]
            extra = SIZE[r["type"]] - size
            available = r["clean"] and not r["cleaner_inside"] and not r["occupied_by"]
            if b in forecast:
                due = h.bookings.get(r["occupied_by"], {}).get("checkout_due")
                ready = minutes(due) if r["occupied_by"] else now
                available = available or ready + 35 <= arrival
            if not available or extra < 0 or n // 100 not in floors:
                costs.append(impossible)
                continue
            cost = extra * 10 + (n // 100 == 1) * 6
            if str(n) in (row.get("comment") or ""):
                cost -= 50
            costs.append(cost)
        # Dummy columns allow a guest to wait without ever placing them unsafely.
        costs.extend([1000 if b in forecast else 100000] * len(people))
        matrix.append(costs)
    rows, cols = linear_sum_assignment(matrix)
    return {people[i]: rooms[j] for i, j in zip(rows, cols)
            if i < len(pending) and j < len(rooms) and matrix[i][j] < impossible}


RULES = {
    "safety": (r"humo|fuego|peligro|chispa|rauch|feuer|fumée|incendie|电火|冒烟|危险|flicker|danger|unsafe|hurt|injur|spark|smoke|burning|fire\b|gas|shock|slip|bleed|threat|emergency|exposed wire|break.in|won.t lock", "Please move away from the hazard and contact emergency services if in immediate danger. I'm alerting the manager urgently."),
    "refund": (r"reembolso|devolu|dinero|rembours|erstattung|退款|退钱|free of charge|amount.*returned|should have to pay|waive.*charge|refund|money back|reimburse|compensat|credit|discount|charge.*back|pay.*back", "I've referred your request to the manager for review. Only the manager can approve a refund."),
    "noise": (r"ruido|ruidos|bruit|lärm|吵|keep it down|noise|noisy|loud|music|party|sleep|shouting|banging|screaming", "I'm sorry for the disturbance. We'll check the source and ask for quiet."),
    "late_arrival": (r"tarde|retard|später|晚到|stuck.*motorway|later than|late arrival|running late|arriv.*(late|midnight|after|delay)|late check.?in|delayed|check in late", "Thanks for letting us know about your late arrival. Please keep reception updated on your ETA."),
    "early_checkin": (r"sooner than|temprano|提前|early|before check.?in", "Early check-in depends on room readiness. Reception can check availability when you arrive."),
    "lost_property": (r"perdí|olvid|dejé|oublié|verloren|遗失|丢了|lost|left (my|a|an|our|something)|forgot|missing|find my|found a", "Please share a description and where you last saw the item so we can check lost property."),
    "room_problem": (r"ducha|no funciona|arregl|rota|roto|agua|climatisa|marche pas|panne|kaputt|funktioniert|坏了|空调|漏水|blows warm|warm air|broken|not work|doesn.t|won.t|isn.t working|leak|drip|clog|blocked|no hot|no water|no power|cold water|air.?con|\bac\b|toilet|shower|fault|repair|fix|spark|flood|stuck", "I'm sorry for the trouble. I'll request a maintenance check."),
    "question": (r"chemist|pharmacy|breakfast(?! area| room| table)|wifi|wi-fi|parking|check.?out time|what time|where is|how much", "Reception can confirm the latest details for you. I'll ask the team to follow up.")
}


def answer(text, topics=None):
    if not topics:
        normalized = text.lower().replace("’", "'")
        normalized = re.sub(r"refund from (my|the) (last|previous|other) hotel", "", normalized)
        topics = [k for k, (pattern, _) in RULES.items() if re.search(pattern, normalized)] or ["question"]
    return dict(topics=topics, escalate=bool({"refund", "safety"}.intersection(topics)),
                text=" ".join(RULES[k][1] for k in topics))


def incident(h):
    blocked = set()
    for notice in h.notices:
        text = notice["text"].lower()
        fire = re.search(r"fire door on floor (\d+)", text)
        if fire and "nobody can stay above" in text:
            limit = int(fire.group(1))
            blocked.update(n for n in h.rooms if n // 100 > limit)
        if "empty and clean" in text:
            deadline = re.search(r"\d{1,2}:\d{2}", text)
            if deadline and minutes(h.clock) >= minutes(deadline.group()) + 60:
                continue
            blocked.update(map(int, re.findall(r"\b[1-4]0[1-5]\b", text)))
    return blocked, {h.rooms[n]["occupied_by"] for n in blocked if h.rooms[n]["occupied_by"]}


def accessibility_move(h, blocked):
    """Free one accessible single when an upgrade would displace a larger party."""
    upcoming = [row for b, row in h.bookings.items()
                if row.get("status") == "expected" and b not in h.closed
                and minutes(row.get("arrival_time")) >= minutes(h.clock)]
    needs = [row for row in upcoming if requirements(row) == (1, {1})]
    if not needs or min(minutes(row["arrival_time"]) for row in needs) > minutes(h.clock) + 65:
        return set()
    vacant = [n for n, r in h.rooms.items() if n not in blocked and not r["occupied_by"]]
    if any(n // 100 == 1 and h.rooms[n]["type"] == "single" for n in vacant):
        return set()
    larger = sum(h.rooms[n]["type"] != "single" for n in vacant)
    if sum(requirements(row)[0] > 1 for row in upcoming) < larger:
        return set()
    available = [n for n in vacant if n >= 200 and h.rooms[n]["type"] == "single"
                 and h.rooms[n]["clean"] and not h.rooms[n]["cleaner_inside"]]
    if not available:
        return set()
    for n, room in h.rooms.items():
        b = room["occupied_by"]
        if n < 200 and room["type"] == "single" and b in h.bookings:
            size, floors = requirements(h.bookings[b])
            if size == 1 and any(dest // 100 in floors for dest in available):
                blocked.update(set(vacant) - set(available))
                return {b}
    return set()


def act(h):
    occupied = {r["occupied_by"]: n for n, r in h.rooms.items() if r["occupied_by"]}
    for b in occupied:
        if b in h.waiting:
            print(h.clock, "Confirmed occupied", b, occupied[b], flush=True)
            h.waiting.pop(b, None)
    # Optional short review window. Always fall back to a local decision.
    review = {}
    if os.getenv("HOTEL_REVIEW"):
        try:
            review = json.loads(Path(os.environ["HOTEL_REVIEW"]).read_text())
        except (OSError, ValueError):
            pass
    if not hasattr(h, "seen_at"):
        h.seen_at = {}
    if not hasattr(h, "answered"):
        h.answered = set()
    for mid, d in list(h.messages.items()):
        if mid in h.answered:
            del h.messages[mid]
            continue
        first = h.seen_at.setdefault(mid, minutes(h.clock))
        override = review.get(str(mid), {})
        delay = min(17, int(os.getenv("HOTEL_DELAY", "0")))
        if not override and minutes(h.clock) - first < delay:
            continue
        reply = answer(d["text"], override.get("topics"))
        if override.get("text"):
            reply["text"] = override["text"]
        b = d["booking_id"]
        if "room_problem" in reply["topics"] or (
                "safety" in reply["topics"] and re.search("socket|wire|outlet", d["text"].lower())):
            h.repairs.setdefault(b, occupied.get(b) or h.bookings.get(b, {}).get("room"))
        if h.api("reply", message_id=mid, **reply) is not None:
            h.answered.add(mid)
            del h.messages[mid]
    if not h.busy:
        for b, n in list(h.repairs.items()):
            n = n or occupied.get(b)
            if n and h.api("repair", room=n) is not None:
                h.busy = n
                del h.repairs[b]
                break
    blocked, move = incident(h)
    if not hasattr(h, "last_report"):
        h.last_report = minutes(h.clock) // 60
    missing = [b for b in h.waiting if "room_type" not in h.bookings.get(b, {})]
    hour = minutes(h.clock) // 60
    if hour > h.last_report or (missing and minutes(h.clock) >= getattr(h, "refresh_after", 0)):
        h.refresh_after = minutes(h.clock) + 6
        report = h.api("bookings")
        for page in range(1, report.get("pages", 1) + 1):
            if page > 1:
                report = h.api(f"bookings?page={page}")
            for row in report["bookings"]:
                b = row["booking_id"]
                if b not in h.closed and ("booking_id" not in h.bookings.get(b, {})):
                    print("Recovered", row, flush=True)
                    h.bookings[b] = {**row, **h.bookings.get(b, {})}
        h.last_report = hour
    if not move and not h.waiting:
        move = accessibility_move(h, blocked)
    pending = [b for b in list(move) + list(h.waiting) if "room_type" in h.bookings.get(b, {}) and b not in h.closed]
    for b, n in plan(h, pending, blocked).items():
        if h.api("assign", booking_id=b, room=h.rooms[n]["room"]) is not None:
            h.waiting.pop(b, None)
            h.bookings[b].update(status="in_house", room=n)
    free = 2 - sum(bool(r["cleaner_inside"]) for r in h.rooms.values())
    dirt = [n for n, r in h.rooms.items() if not r["clean"] and not r["occupied_by"] and not r["cleaner_inside"]]
    h.dirty = {n: h.dirty.get(n, h.clock) for n in dirt}
    for n in sorted(dirt, key=lambda n: (h.dirty[n], -SIZE[h.rooms[n]["type"]]))[:max(free, 0)]:
        h.api("clean", room=h.rooms[n]["room"])
