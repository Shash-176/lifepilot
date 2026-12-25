"""What still works without a language model: the everyday requests, by their wording (basics.py)."""
import asyncio
from datetime import datetime

import pytest

from lifepilot import basics
from lifepilot.basics import Answer, Step, Unsaid
from lifepilot.chat import Conversation
from lifepilot.chatmodels import ModelError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.phone import ACTIONS, Phone

S = Settings(use_activitywatch=False, shadow_mode=False, user_name="Asha")
NOW = datetime(2026, 12, 25, 16, 0, tzinfo=S.timezone)       # a Friday


@pytest.fixture
def lp():
    lp = LifePilot(S, Ledger(":memory:"))
    lp.conversation = Conversation(lp, None)
    for title, due in (("Finish the history essay", "2026-12-25T18:00"), ("Buy milk", None), ("Buy a birthday card", None)):
        lp.commands.run("add_task", {"title": title} | ({"due": due} if due else {}), now=NOW)
    return lp


def said(lp, text, source="chat:web"):
    return basics.understand(text, lp, NOW, source=source)


def one(lp, text, source="chat:web"):
    found = said(lp, text, source)
    assert len(found) == 1, found
    return found[0]


@pytest.mark.parametrize("text, name, args", [
    ("add bread to my list", "add_task", {"title": "Bread"}),
    ("Hey Jarvis, can you add bread to my shopping list please?", "add_task", {"title": "Buy bread"}),
    ("put the lab report on my list by monday 5pm", "add_task", {"title": "The lab report", "due": "2026-12-28T17:00:00+05:30"}),
    ("new task: email the professor", "add_task", {"title": "Email the professor"}),
    ("remind me to call mom at 6pm", "remind_me", {"text": "Call mom", "at": "2026-12-25T18:00:00+05:30"}),
    ("Remind me in 20 minutes to check the oven.", "remind_me", {"text": "Check the oven", "at": "2026-12-25T16:20:00+05:30"}),
    ("remind me to renew the passport", "add_task", {"title": "Renew the passport"}),
    ("call me at 4:30 about the exam", "remind_me", {"text": "The exam", "at": "2026-12-25T16:30:00+05:30", "call": True}),
    ("call me at 5 and remind me to eat", "remind_me", {"text": "Eat", "at": "2026-12-25T17:00:00+05:30", "call": True}),
    ("wake me up at 7 tomorrow", "remind_me", {"text": "Time to wake up", "at": "2026-12-26T07:00:00+05:30", "call": True}),
    ("set an alarm for 6am", "remind_me", {"text": "Your alarm", "at": "2026-12-26T06:00:00+05:30", "call": True}),
    ("set a timer for 10 minutes", "remind_me", {"text": "Your timer is up (10 minutes)", "at": "2026-12-25T16:10:00+05:30"}),
    ("remind me every day at 9pm to take my medicine", "create_routine",
     {"name": "Take my medicine", "action": "remind", "text": "Take my medicine", "at": "21:00", "days": "daily"}),
    ("remind me every weekday morning at 8 to stretch", "create_routine",
     {"name": "Stretch", "action": "remind", "text": "Stretch", "at": "08:00", "days": "weekdays"}),
    ("don't disturb me until 5", "do_not_disturb", {"until": "2026-12-25T17:00:00+05:30"}),
    ("no calls for the next two hours", "do_not_disturb", {"minutes": 120}),
    ("do not disturb", "do_not_disturb", {}),
    ("you can disturb me again", "do_not_disturb", {"off": True}),
    ("turn off practice mode", "practice_mode", {"on": False}),
    ("hey jarvis, can you switch practice mode on please", "practice_mode", {"on": True}),
    ("leave practice mode", "practice_mode", {"on": False}),
    ("what's on my list?", "list_tasks", {}),
    ("What do I have to do today?", "list_tasks", {}),
    ("what should I do next", "what_now", {}),
    ("plan my day", "plan_today", {}),
    ("good morning", "morning_brief", {}),
    ("how much did I spend this week?", "money_summary", {"period": "week"}),
    ("money", "money_summary", {"period": "today"}),
    ("how much money do I have left for food", "money_insights", {}),
    ("what's the weather in Goa tomorrow?", "weather", {"day": "2026-12-26", "place": "Goa"}),
    ("I live in Pune", "live_in", {"place": "Pune"}),
    ("Remember that I live in Navi Mumbai.", "live_in", {"place": "Navi Mumbai"}),
    ("remember that I like filter coffee", "remember", {"text": "I like filter coffee"}),
    ("search swiggy", "search_history", {"query": "swiggy"}),
    ("what did I say about the trip?", "search_history", {"query": "the trip"}),
    ("is everything working?", "checkup", {}),
    ("Jarvis, are all systems up and running?", "checkup", {}),
    ("Hey Jarvis, run a full system check", "checkup", {}),
    ("run diagnostics", "checkup", {}),
    ("are you okay?", "checkup", {}),
    ("Why didn't you call me at 5?", "checkup", {}),
    ("why didn’t you wake me up this morning", "checkup", {}),
])
def test_everyday_requests(lp, text, name, args):
    assert one(lp, text) == Step(name, args)


def test_it_finds_the_task_you_mean(lp):
    ids = {t["title"]: t["id"] for t in lp.focus.open_tasks()}
    essay, milk = ids["Finish the history essay"], ids["Buy milk"]
    for text in ("done with the essay", "I finished the history essay", "the essay is done", "mark the essay as done",
                 "I've just finished the essay"):
        assert one(lp, text) == Step("complete_task", {"task_id": essay}), text
    assert one(lp, "I'm done buying milk") == Step("complete_task", {"task_id": milk})
    assert one(lp, "delete the milk task") == Step("drop_task", {"task_id": milk})
    assert one(lp, "take milk off my list") == Step("drop_task", {"task_id": milk})
    which = one(lp, "remove buy from my list")
    assert isinstance(which, Answer) and "“Buy milk”, “Buy a birthday card”" in which.text
    assert "don't see “the report”" in one(lp, "mark the report as done").text
    assert one(lp, "I finished my exam") == "I finished my exam"           # nothing of yours: just something you tell it
    assert one(lp, "cancel my gym membership") == "cancel my gym membership"          # something for you to do
    assert one(lp, "done") == "done"
    lp.commands.run("start_task", {"task_id": essay}, now=NOW)
    assert one(lp, "done") == Step("complete_task")


def test_what_was_ticked_off_by_mistake_comes_back(lp):
    essay, milk = (t["id"] for t in sorted(lp.focus.open_tasks(), key=lambda t: t["id"])[:2])
    run = lambda name, **args: lp.commands.run(name, args, source="chat:web", now=NOW)  # noqa: E731
    assert one(lp, "undo that") == Unsaid("undo that")                     # the last thing was adding a task
    assert one(lp, "the history essay isn't done yet") == Answer("“Finish the history essay” is still on your list.")
    run("complete_task", task_id=essay)
    run("complete_task", task_id=milk)
    for words in ("undo that", "Undo", "no, it isn't done", "oops, that's not finished yet"):
        assert one(lp, words) == Step("reopen_task"), words
    for words in ("the history essay isn't done", "Actually, I haven't finished the history essay yet", "put the history essay back on my list",
                  "reopen the history essay"):
        assert one(lp, words) == Step("reopen_task", {"task_id": essay}), words
    run("log_payment", amount_rupees=240, merchant="Swiggy")
    assert one(lp, "undo that") == Unsaid("undo that")                     # it can't take back a payment, and says so
    assert said(lp, "the rent isn't done") == ["the rent isn't done"]


def test_reminders_can_be_called_off(lp):
    assert one(lp, "cancel the reminder").text == "There's no reminder like that."
    lp.commands.run("remind_me", {"text": "Call Mom", "at": "18:00"}, now=NOW)
    rid = lp.routines.all()[-1]["id"]
    assert one(lp, "cancel the reminder") == Step("delete_routine", {"routine_id": rid})
    lp.commands.run("remind_me", {"text": "Check the oven", "at": "17:00"}, now=NOW)
    assert one(lp, "cancel the reminder about mom") == Step("delete_routine", {"routine_id": rid})
    assert "“Call Mom”, “Check the oven”" in one(lp, "delete the reminder").text


def test_several_things_at_once(lp):
    assert said(lp, "Add bread to my list and remind me to call Riya at 6. What's the capital of France?") == [
        Step("add_task", {"title": "Bread"}), Step("remind_me", {"text": "Call Riya", "at": "2026-12-25T18:00:00+05:30"}),
        Unsaid("What's the capital of France?")]
    assert said(lp, "I paid Rs. 240 for lunch and what's on my list?") == ["I paid Rs 240 for lunch", Step("list_tasks")]


@pytest.mark.parametrize("text", ["why is the sky blue", "tell me a joke", "how much did I spend yesterday?", "don't call me at 5",
                                  "text Riya that I'm late", "what's my name?", "open YouTube", "is the shop open", "kya chal raha hai",
                                  "read https://www.python.org/downloads/", "summarise www.example.com for me",
                                  "Ask Claude to write a poem", "use Claude for the essay", "add a page called Trip to my Notion",
                                  "find the lentil recipe in Notion", "in Notion, add a page"])
def test_questions_and_orders_never_become_tasks(lp, text):
    lp.connections.add(known="notion")
    assert isinstance(one(lp, text), Unsaid)


@pytest.mark.parametrize("text", ["essay due friday 5pm", "240 lunch at mcd", "spent 240 on lunch", "call mom tomorrow",
                                  "finish the page on Notion", "pay for Notion", "ask Riya about the notes", "health checkup on monday", "do the maths test", "have lunch with Riya at 1", "check the oven",
                                  "idea: an app that waters plants", "buy eggs, submit the form by 5 and pay the rent",
                                  "my exam went well"])
def test_what_you_tell_it_goes_to_the_router(lp, text):
    lp.connections.add(known="notion")
    assert one(lp, text) == text


def test_looking_back_does_not_find_the_question_itself(lp):
    def ask(text):
        return asyncio.run(lp.conversation.reply(text, now=NOW, door="web"))["messages"][-1]["text"]
    assert ask("what did I say about the trip?") == "Nothing found for “the trip”."
    lp.conversation.post("you", "The flight is on the 5th", now=NOW)
    assert ask("what did I say about the flight?") == "Found 1:\n25 Dec chat: The flight is on the 5th"


def test_the_phone_does_its_part(lp):
    sent = []
    phone = Phone(ACTIONS, sent.append)
    with lp.phones.here("chat:app", phone):
        for text, step in (("open YouTube", Step("open_app", {"name": "YouTube"})), ("turn on the torch", Step("torch", {"on": True})),
                           ("torch off", Step("torch", {"on": False})), ("play some jazz", Step("play", {"what": "some jazz"})),
                           ("pause the music", Step("media", {"do": "pause"})), ("set a 5 minute timer", Step("set_alarm", {"minutes": 5.0})),
                           ("set an alarm for 6:30", Step("set_alarm", {"at": "18:30"})), ("how much battery is left?", Step("phone_status"))):
            assert one(lp, text, "chat:app") == step, text


# ------------------------------------------------------------------ through the chat
class Out:
    provider, model = "gemini", "test"

    def __init__(self, words):
        self.words = words

    def respond(self, system, messages, tools):
        raise ModelError(self.words)


def reply(lp, text):
    return asyncio.run(lp.conversation.reply(text, now=NOW))["messages"][-1]


def test_a_model_that_is_out_says_so_and_does_what_it_can(lp):
    lp.conversation = Conversation(lp, Out("your local model is taking too long to answer"))
    me = reply(lp, "add bread to my list")
    assert me["text"] == "Your local model is taking too long to answer, so I handled this without it.\nAdded “Bread”."
    assert me["meta"]["model_error"] and me["meta"]["tools"][0]["name"] == "add_task"

    before = len(lp.focus.open_tasks())
    me = reply(lp, "Why is the sky blue?")
    assert me["text"].startswith("Your local model is taking too long to answer, so I can't help with that right now. What still works")
    me = reply(lp, "What's on my list? And why is the sky blue?")
    assert "Buy milk" in me["text"] and "so I can't do the rest right now" in me["text"]
    assert len(lp.focus.open_tasks()) == before


def test_a_yes_still_counts_without_a_model(lp):
    me = reply(lp, "delete the milk task")
    assert "Say yes to confirm" in me["text"] and me["meta"]["asked"] == ["drop_task"]
    assert reply(lp, "yes")["text"] == "Dropped “Buy milk”."
    reply(lp, "delete the card")
    assert reply(lp, "no")["text"] == "Okay."
    assert reply(lp, "yes")["text"] == "Okay."                 # that question is closed
    assert [t["title"] for t in lp.focus.open_tasks()] == ["Finish the history essay", "Buy a birthday card"]


def test_lists_are_readable(lp):
    text = reply(lp, "what's on my list?")["text"]
    assert text.split("\n")[0].startswith("Finish the history essay · due") and "#" not in text


def test_the_first_time_it_asks_where_you_live(lp):
    assert "Which town do you live in?" in reply(lp, "what's the weather")["text"]
