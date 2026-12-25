""""Don't disturb me until five" (quiet.py): what it holds back, what still comes, and what you hear before and after."""
from datetime import datetime, timedelta

import pytest

from lifepilot.commands import CommandError
from lifepilot.home import home as home_screen
from lifepilot.phone import ACTIONS, Phone
from lifepilot.reach import ahead
from lifepilot.scheduler import Notice
from lifepilot.voice.brief import situation

from test_reach import IST, Home

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)


@pytest.fixture
def home():
    return Home(NOW)


def sent(home, since=0):
    """What went out: when, the kind, how loud, and the words."""
    return [(n["ts"][11:16], n["kind"], n["rung"], n["text"]) for n in home.scheduler.notices(after=since, limit=200)
            if n["kind"] != "debrief"]


def test_it_says_beforehand_what_falls_in_that_time(home):
    home.do("add_task", title="Essay", due="17:30", est_min=40)
    home.do("add_task", title="Dentist", due="16:15", appointment=True)
    home.do("add_task", title="Report", due="tomorrow 5pm")
    home.do("remind_me", text="Call Mom", at="4pm")
    home.do("remind_me", text="Leave for the airport", at="16:30", call=True)
    home.do("remind_me", text="Water the plants", at="18:00")
    said = home.do("do_not_disturb", until="5pm").message
    assert said == ("Quiet until 5 pm. Your reminder at 4 pm comes without a sound: Call Mom. “Dentist” is at 4:15 pm, and "
                    "I'll only show you that. I'll still ring at 4:30 pm, as you asked: Leave for the airport. And 1 more.")


@pytest.mark.parametrize("due,until,words", [
    ("17:00", "5pm", "Quiet until 5 pm. “Essay” is due 5 pm and needs about 40 min, so start it by 4:05 pm."),
    ("15:45", "5pm", "Quiet until 5 pm. “Essay” is due 3:45 pm and needs about 40 min, so start it now."),
    ("20:00", "5pm", "Quiet until 5 pm.")])
def test_it_says_when_to_start_whats_due_then(home, due, until, words):
    home.do("add_task", title="Essay", due=due, est_min=40)
    said = home.do("do_not_disturb", until=until)
    assert said.message == words and ("next" in said.data) == ("Essay" in words)       # a model is told to pass that on


def test_nothing_of_its_own_until_then_and_one_message_after(home):
    home.do("add_task", title="Essay", due="17:30", est_min=40, priority="high")
    home.do("set_budget", category="everything", amount_rupees=100)
    home.do("remind_me", text="Call Mom", at="4pm")
    home.do("remind_me", text="Leave for the airport", at="16:30", call=True)
    home.do("schedule_followup", about="the gym", at="15:30")
    home.do("do_not_disturb", until="5pm")
    home.do("log_payment", amount_rupees=500, merchant="Metro")
    home.later(119)
    assert sent(home) == [("16:00", "routine", "silent note", "⏰ Call Mom"),
                          ("16:30", "routine", "call-style ring", "Leave for the airport"),
                          ("16:38", "missed", "silent note", "📞 You missed my call: Leave for the airport")]
    assert [c["reason"] for c in home.lp.ledger.query("SELECT * FROM calls WHERE tries=1")] == ["Leave for the airport"]
    home.later()                                                    # five o'clock
    after = {kind: (rung, text) for at, kind, rung, text in sent(home) if at == "17:00"}
    assert after["quiet"] == ("banner", "While you weren't to be disturbed:\n• 4 pm: ⏰ Call Mom\n"
                                        "• 4:38 pm: 📞 You missed my call: Leave for the airport\n"
                                        "• Checking in like we agreed: the gym. How's it going?")
    assert after["chief"][0] == "call-style ring" and "in 30 min" in after["chief"][1]
    assert "money" in after and "followup" not in after
    home.later(2)
    assert not [n for n in sent(home) if n[0] > "17:00"], "said once"


def test_when_nothing_came_in_it_ends_without_a_word(home):
    home.do("do_not_disturb", minutes=30)
    home.later(40)
    assert sent(home) == [] and home.lp.quiet.until(home.now) is None


def test_im_back_ends_it_and_says_what_came_in(home):
    home.do("remind_me", text="Call Mom", at="15:20")
    home.do("do_not_disturb", until="5pm")
    home.later(30)
    home.scheduler.send(Notice("job", "banner", "“Compare three gyms” is ready.\nThe cheapest is…"), home.now)
    r = home.do("do_not_disturb", off=True)
    assert r.message == ("While you weren't to be disturbed, this came in:\n• 3:20 pm: ⏰ Call Mom\n"
                         "• 3:30 pm: “Compare three gyms” is ready.")
    before = len(sent(home))
    home.scheduler.send(Notice("job", "banner", "“Book a table” is ready."), home.now)
    home.later(120)
    assert [n[:3] for n in sent(home)[before:]] == [("15:30", "job", "banner")], "loud again, and nothing at five"
    assert home.do("do_not_disturb", off=True).message == "Nothing is being held back right now."


def test_how_long(home):
    assert home.do("do_not_disturb").message == "Quiet for an hour, until 4 pm."
    assert home.do("do_not_disturb", minutes=90).message == "Quiet until 4:30 pm."
    assert home.do("do_not_disturb", until="tomorrow 9am").message == "Quiet until tomorrow 9 am."
    assert home.lp.quiet.until(home.now) == datetime(2026, 12, 22, 9, 0, tzinfo=IST), "the last one counts"
    assert home.do("do_not_disturb", until="2026-12-21T05:00").message == "Quiet until 5 pm.", "five in the morning is over"
    with pytest.raises(CommandError, match="already passed"):
        home.do("do_not_disturb", until="2026-12-21T14:00")
    with pytest.raises(CommandError, match="longer than a week"):
        home.do("do_not_disturb", until="2027-01-15T09:00")


def test_it_ends_silently_in_the_night_and_a_late_server_still_ends_it(home):
    home.do("remind_me", text="Call Mom", at="4pm")
    home.do("do_not_disturb", until="tomorrow 2am")
    home.later(61)
    home.now = datetime(2026, 12, 22, 3, 0, tzinfo=IST)             # the laptop slept
    home.later()
    assert [n[1:3] for n in sent(home)][-1] == ("quiet", "silent note")
    assert "• Monday 4 pm: ⏰ Call Mom" in sent(home)[-1][3]


def test_the_phone_goes_by_it_too(home):
    home.do("remind_me", text="Call Mom", at="4pm")
    first = home.ask()
    assert first["quiet"] == ""
    home.do("do_not_disturb", until="5pm")
    got = home.ask(first["after"], first["stamp"])
    assert got["quiet"] == "2026-12-21T17:00:00+05:30"
    assert [(c["text"], c.get("quiet", False)) for c in got["ahead"]] == [("⏰ Call Mom", True)]
    home.do("do_not_disturb", off=True)
    assert home.ask(got["after"], got["stamp"])["quiet"] == ""


def test_a_missed_ring_for_a_deadline_waits(home):
    offer = home.calls.offer("deadline at risk", notice_id=home.scheduler.send(
        Notice("chief", "call-style ring", "“Essay” is due", task_id=1), home.now).id, now=home.now)
    home.lp.quiet.begin(home.now + timedelta(hours=1), now=home.now, actor="chief")
    home.later(6)
    assert not home.lp.ledger.query("SELECT 1 FROM calls WHERE tries=2") and home.calls.get(offer.call_id)["status"] == "missed"


def test_it_silences_the_phone_you_say_it_on(home):
    asked = []

    def send(step):
        asked.append((step["action"], step["args"]))
        phone.did(step["id"], ok=True, message="Your phone is silent until then, too.")
    phone = Phone(ACTIONS, send)
    with home.lp.phones.here("chat:app", phone):
        said = home.lp.commands.run("do_not_disturb", {"until": "5pm"}, source="chat:app", now=home.now).message
        home.lp.commands.run("do_not_disturb", {"off": True}, source="chat:app", now=home.now)
    assert said == "Quiet until 5 pm. Your phone is silent until then, too."
    assert asked == [("silence", {"until": "2026-12-21T17:00:00+05:30"}), ("silence", {"until": ""})]
    assert "silence" not in {s["name"] for s in home.lp.commands.schemas()}


def test_the_home_screen_and_the_model_know(home):
    home.do("do_not_disturb", until="5pm")
    assert {"text": "Quiet until 5 pm"} in home_screen(home.lp, home.now)["glance"]
    assert any(line.startswith("They asked not to be disturbed until 5 pm. When they're back") for line in situation(home.lp, home.now))


def test_ahead_leaves_the_deadlines_ring_for_after(home):
    home.do("add_task", title="Essay", due="17:30", est_min=40, priority="high")
    assert [f"{c.at:%H:%M}" for c in ahead(home.lp, home.now)] == ["16:35"]
    home.do("do_not_disturb", until="5pm")
    assert [(f"{c.at:%H:%M}", c.call, c.quiet) for c in ahead(home.lp, home.now)] == [("17:00", True, False)]
