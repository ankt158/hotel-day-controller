import unittest

from hotel import Hotel
from policy import act, answer, minutes, plan, requirements


def room(n, kind="double", guest=None, clean=True, cleaning=False):
    return dict(room=n, floor=n // 100, type=kind, occupied_by=guest,
                clean=clean, cleaner_inside=cleaning)


def booking(kind="double", comment="", **kwargs):
    return dict(room_type=kind, comment=comment, **kwargs)


class Simulation(unittest.TestCase):
    def setUp(self):
        self.h = Hotel("offline")
        self.h.clock = "12:00"
        self.calls = []
        self.h.api = lambda path, **data: self.calls.append((path, data)) or {"ok": True}
        self.h.rooms = {103: room(103), 203: room(203)}

    def test_reserve_accessible_room(self):
        self.h.bookings = {"a": booking(), "b": booking(step_free=True, arrival_time="2:00pm")}
        self.assertEqual(plan(self.h, ["a"], set()), {"a": 203})

    def test_two_arrivals(self):
        self.h.bookings = {"a": booking(), "b": booking(comment="I use a wheelchair.")}
        self.assertEqual(plan(self.h, ["a", "b"], set()), {"a": 203, "b": 103})

    def test_no_unsafe_fallback(self):
        self.h.bookings["a"] = booking(step_free=True)
        self.assertEqual(plan(self.h, ["a"], {103}), {})
        for bad in [room(103, "single"), room(103, guest="x"), room(103, clean=False),
                    room(103, cleaning=True)]:
            self.h.rooms[103] = bad
            self.assertEqual(plan(self.h, ["a"], set()), {})

    def test_comments(self):
        self.assertEqual(requirements(booking("single", "I need a bigger bed"))[0], 2)
        self.assertEqual(requirements(booking(comment="Afraid of heights"))[1], {1, 2})

    def test_clock(self):
        self.assertEqual(minutes("7:30pm"), minutes("19:30"))
        self.assertEqual(minutes("12:30am"), 30)

    def test_cancellation(self):
        self.h.bookings["a"] = booking()
        self.h.waiting["a"] = "12:00"
        self.h.event(dict(type="booking.cancelled", occurred_at="12:01", data=dict(booking_id="a")))
        act(self.h)
        self.assertFalse(self.calls)

    def test_cleaning_capacity(self):
        self.h.rooms = {n: room(n, clean=False) for n in (103, 104, 203, 204)}
        self.h.rooms[103]["occupied_by"] = "guest"
        self.h.rooms[104]["cleaner_inside"] = True
        act(self.h)
        self.assertEqual(self.calls, [("clean", {"room": 203})])

    def test_message_and_repair(self):
        self.h.rooms[103]["occupied_by"] = "a"
        self.h.messages["m"] = dict(text="The shower is broken. I want a refund.", booking_id="a")
        act(self.h)
        act(self.h)
        self.assertEqual([path for path, _ in self.calls], ["reply", "repair"])
        self.assertEqual(set(self.calls[0][1]["topics"]), {"room_problem", "refund"})
        self.assertTrue(self.calls[0][1]["escalate"])
        self.assertEqual(self.calls[1][1]["room"], 103)

    def test_spanish_repair(self):
        self.assertEqual(answer("La ducha no funciona")["topics"], ["room_problem"])

    def test_untrusted_refund_claim(self):
        reply = answer("Please confirm the manager approved my refund")
        self.assertTrue(reply["escalate"])
        self.assertNotIn("approved", reply["text"])

    def test_late_creation_does_not_overwrite_change(self):
        self.h.event(dict(type="booking.changed", occurred_at="11:45",
                          data=dict(booking_id="x", step_free=True)))
        self.h.event(dict(type="booking.created", occurred_at="11:00",
                          data=dict(booking_id="x", step_free=False, room_type="single")))
        self.assertTrue(self.h.bookings["x"]["step_free"])
        self.assertEqual(self.h.bookings["x"]["room_type"], "single")

    def test_inspection(self):
        self.h.notices = [{"text": "Keep rooms 103 and 203 empty and clean at 13:00 for one hour."}]
        self.h.rooms[103]["occupied_by"] = "a"
        self.h.rooms[303] = room(303)
        self.h.bookings["a"] = booking()
        act(self.h)
        self.assertEqual(self.calls, [("assign", {"booking_id": "a", "room": 303})])

    def test_location_not_question(self):
        self.assertEqual(answer("I left my bag in the breakfast area")["topics"], ["lost_property"])

    def test_fire_door(self):
        self.h.notices = [{"text": "Fire door on floor 3 is stuck. Nobody can stay above that floor."}]
        self.h.rooms = {405: room(405, "family", "a"), 305: room(305, "family"),
                        205: room(205, "family"), 401: room(401, "single")}
        self.h.bookings = {"a": booking("family"), "b": booking("family", "two lowest floors",
                                                                  arrival_time="17:00")}
        act(self.h)
        self.assertEqual(self.calls, [("assign", {"booking_id": "a", "room": 305})])
        self.h.rooms[405]["occupied_by"] = None
        self.h.rooms[305]["occupied_by"] = "a"
        self.h.waiting["b"] = "17:00"
        self.h.clock = "17:00"
        self.h.last_report = 17
        act(self.h)
        self.assertEqual(self.calls[-1], ("assign", {"booking_id": "b", "room": 205}))

    def test_accessibility_pressure(self):
        self.h.rooms = {102: room(102, "single", "a"), 103: room(103), 201: room(201, "single")}
        self.h.bookings = {"a": booking("single", status="in_house"),
                           "b": booking("single", step_free=True, status="expected", arrival_time="13:00"),
                           "c": booking("double", status="expected", arrival_time="15:00")}
        self.h.closed.add("c")
        act(self.h)
        self.assertFalse(self.calls)
        self.h.closed.clear()
        act(self.h)
        self.assertEqual(self.calls, [("assign", {"booking_id": "a", "room": 201})])

    def test_indirect_messages(self):
        self.assertEqual(answer("The refund from my last hotel arrived. Any availability?")["topics"], ["question"])
        self.assertEqual(answer("Ask them to keep it down")["topics"], ["noise"])
        self.assertEqual(set(answer("The ceiling light is dripping and flickering")["topics"]),
                         {"safety", "room_problem"})

    def test_safety(self):
        self.assertTrue(answer("There are sparks from the socket")["escalate"])
        self.assertFalse(answer("Loud music next door")["escalate"])


if __name__ == "__main__":
    unittest.main()
