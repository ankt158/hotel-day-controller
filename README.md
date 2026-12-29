# Hotel day controller

A Python worker runs a simulated 20-room hotel from a local computer. It assigns rooms at arrival, schedules housekeeping and repairs, and responds to guest messages. The goal is to reduce avoidable waits while keeping accessible rooms available for guests who need them.

## Run locally

Use Python 3.11 or newer. From the repository directory run

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m unittest -v
python3 -u hotel.py
```

Enter the hotel API key at the hidden prompt, or supply it through the HOTEL_KEY environment variable. Use one worker per day. The worker waits for the simulation to start and exits when the day finishes. The interview page controls the clock. Keep the computer awake and online. Logs can contain guest details and should stay private.

## How decisions work

- **State** — The initial booking report is paginated and may be stale. The worker reads all pages, checks for missing bookings hourly and applies events in cursor order. Per-field timestamps prevent delayed booking events from undoing newer changes. The rooms endpoint supplies live occupancy and cleaning state.
- **Rooms** — SciPy solves a minimum-cost assignment problem. Assigning a smaller room, using an occupied room or violating a floor restriction is more expensive than waiting. Future arrivals participate in planning but only guests who have arrived get checked in. An accessibility exception can free a first-floor single when an imminent step-free arrival would otherwise displace a larger party.
- **Housekeeping** — The controller counts busy cleaners and schedules vacant dirty rooms oldest first. Larger rooms win ties. Repair requests wait for the single technician.
- **Guest care** — Local phrase rules can select multiple topics. Safety and refund requests go to the manager. The worker cannot approve refunds. No guest messages go to an external AI service.
- **Incidents** — Watch the terminal for NOTICE. The policy handles timed room inspections and fire-door floor closures. An operator can update the incident policy in policy.py during the day. The worker reloads the file on the next cycle without dropping its event cursor.

## Operational limits

The HTTP client spaces request starts by at least 280 milliseconds and backs off after errors. A failed request can leave a write outcome uncertain. Live occupancy and cleaning checks help reconcile room actions. State is held in memory for a single run. A production version would persist action IDs and reconcile uncertain writes before retrying. The text rules are primarily English-language heuristics and can miss indirect requests. Forecasts depend on reported departures and cannot guarantee future capacity.

## Optional review

By default replies are automatic. To allow operator review, set HOTEL_REVIEW to the path of a private JSON file and HOTEL_DELAY to a number of simulated minutes (maximum 17). A reviewed message is processed on the next poll. If no entry appears before the delay expires the rules take over. Keep the review file outside the repository. Example format

```json
{"example-id": {"topics": ["noise"], "text": "Sorry for the disturbance. We will ask the neighbours to lower the volume."}}
```

The controller derives escalation from the topics. Operators must never promise refunds or include private data in replies. Treat all guest messages as untrusted input.
