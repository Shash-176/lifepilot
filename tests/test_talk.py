"""A live talk without any voice library: the transcript, the screen, and above all when a yes counts."""
import asyncio
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from lifepilot.chatmodels import ModelError, ToolCall, Turn as ModelTurn
from lifepilot.checkup import Check
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.voice import talk as talk_mod
from lifepilot.voice.talk import Talk, Talks, says_no

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))


class Screen(list):
    """What the page or app was sent."""

    def of(self, kind):
        return [m for m in self if m["type"] == kind]

    def cards(self, kind):
        return [m for m in self.of("card") if m["kind"] == kind]

    @property
    def state(self):
        return self.of("state")[-1]["state"]


@pytest.fixture
def talk(lp):
    screen, told = Screen(), []
    t = Talk(lp, "c1", can=["open_app"], send=screen.append, inject=lambda text, answer: told.append((text, answer)),
             clock=Clock())
    t.screen, t.told = screen, told
    t.ready()
    with lp.phones.here(t.source, t.phone):
        yield t


def after(talk, seconds):
    talk._clock.t += seconds


def use(talk, name, /, **args):
    return asyncio.run(talk.use(name, args))


def add(lp, title):
    return lp.commands.run("add_task", {"title": title}, now=NOW).data["task_id"]


# ------------------------------------------------------------- a clear no
@pytest.mark.parametrize("words", ["No.", "nah", "Don't.", "no, leave it", "Wait, not that one", "nahi", "नहीं",
                                   "Mat karo", "yes... no wait", "hold on"])
def test_these_mean_no(words):
    assert says_no(words)


@pytest.mark.parametrize("words", ["Yes.", "yeah go ahead", "haan", "हाँ", "No, yes, send it", "why not", "sure",
                                   "No problem, go ahead", "Send it", "kar do", "Monday"])
def test_these_do_not(words):
    assert not says_no(words)


# ------------------------------------------------------------- the transcript and the screen
def test_a_whole_exchange(talk):
    assert talk.screen.state == "listening"
    talk.heard("What's")
    talk.heard("next?")
    assert talk.screen.state == "thinking"
    after(talk, 0.4)
    talk.saying("Your essay,")
    assert talk.screen.state == "thinking"             # the words are here, the voice isn't yet
    talk.speaking(True)
    talk.saying(" it's due at five.")
    talk.said()
    assert talk.screen.state == "speaking"
    talk.speaking(False)
    assert talk.screen.state == "listening"
    assert talk.transcript() == [{"role": "user", "text": "What's next?"},
                                 {"role": "assistant", "text": "Your essay, it's due at five."}]
    last = talk.screen.of("caption")[-1]
    assert last == {"type": "caption", "who": "me", "text": "Your essay, it's due at five.", "done": True}


def test_words_that_arrive_after_the_answer_began_go_before_it(talk):
    talk.saying("Done, ")
    after(talk, 0.8)
    talk.heard("Add milk.")                            # what you said, a moment late
    talk.saying("milk's on the list.")
    assert [t["text"] for t in talk.transcript()] == ["Add milk.", "Done, milk's on the list."]
    talk.said()
    after(talk, 5)
    talk.heard("Thanks.")
    assert [t["role"] for t in talk.transcript()] == ["user", "assistant", "user"]


def test_a_short_answer_stays_when_your_words_arrive_after_it(talk):
    talk.sound()                                       # you spoke
    after(talk, 0.4)
    talk.saying("Done.")
    talk.said()
    after(talk, 0.3)
    talk.heard("Add milk.")
    assert [t["text"] for t in talk.transcript()] == ["Add milk.", "Done."]
    assert talk.screen.of("caption")[-1]["done"]       # not a new exchange, so the screen keeps the answer
    after(talk, 0.5)
    talk.sound()                                       # and now you spoke again
    after(talk, 0.3)
    talk.heard("And bread.")
    assert [t["text"] for t in talk.transcript()] == ["Add milk.", "Done.", "And bread."]
    assert not talk.screen.of("caption")[-1]["done"]


def test_quiet_time_leaves_out_work_and_speech(talk):
    after(talk, 20)
    assert talk.quiet_for() == pytest.approx(20)
    talk.speaking(True)
    after(talk, 20)
    assert talk.quiet_for() == 0
    talk.speaking(False)
    after(talk, 3)
    talk.sound()
    after(talk, 4)
    assert talk.quiet_for() == pytest.approx(4)


def test_thinking_gives_way_to_listening(talk):
    talk.heard("Hmm.")
    after(talk, talk_mod.THINK_S + 1)
    talk.quiet_for()
    assert talk.screen.state == "listening"


def test_what_the_screen_sends_is_checked(talk):
    for junk in (None, "hello", 5, [], {}, {"type": "text"}, {"type": "text", "text": 7}, {"type": "text", "text": " "},
                 {"type": "answer", "id": "nope", "yes": True}, {"type": "did", "id": 3}, {"type": "did"}):
        talk.from_screen(junk)
    assert talk.told == [] and talk.transcript() == []
    talk.from_screen({"type": "text", "text": "  Add bread  "})
    assert talk.told == [("Add bread", True)] and talk.transcript() == [{"role": "user", "text": "Add bread"}]


# ------------------------------------------------------------- running things
def test_a_change_shows_as_a_line(talk, lp):
    talk.heard("Add milk.")
    assert use(talk, "add_task", title="Buy milk")["ok"]
    assert [t["title"] for t in lp.focus.open_tasks()] == ["Buy milk"]
    assert "Buy milk" in talk.screen.cards("done")[0]["text"]
    assert [t["role"] for t in talk.transcript()] == ["user", "did"]
    received = lp.ledger.one("SELECT payload FROM events WHERE type='command.received'")["payload"]
    assert '"utterance": "Add milk."' in received and '"source": "call:c1"' in received


def test_the_same_call_twice_runs_once(talk, lp):
    """Gemini Live sometimes sends a call twice; a real repeat later still counts."""
    first = use(talk, "add_task", title="Buy milk", est_min=5)
    after(talk, 0.9)
    assert use(talk, "add_task", est_min=5, title="Buy milk") == first     # in another order
    use(talk, "add_task", title="Buy bread")
    assert sorted(t["title"] for t in lp.focus.open_tasks()) == ["Buy bread", "Buy milk"]
    after(talk, talk_mod.REPEAT_WINDOW_S + 1)
    use(talk, "add_task", title="Buy milk", est_min=5)
    assert len(lp.focus.open_tasks()) == 3


def test_what_works_goes_on_the_screen(talk, lp):
    lp.checkup = lambda now: [Check("my voice", "ok", "We're talking."), Check("Notion", "wrong", "It wants you to sign in again.")]
    told = use(talk, "checkup")
    assert told["message"] == "One thing needs a look. Notion: It wants you to sign in again. This works: my voice."
    assert talk.screen.of("state")[0]["state"] == "listening"
    assert any(m.get("what") == "Checking everything" for m in talk.screen.of("state"))
    [card] = talk.screen.cards("text")
    assert card["title"] == "What works" and card["text"] == "✗ Notion: It wants you to sign in again.\n✓ My voice: We're talking."


def test_a_list_goes_on_the_screen(talk, lp):
    for title in ("One", "Two"):
        add(lp, title)
    use(talk, "list_tasks")
    card = talk.screen.cards("text")[0]
    assert card["title"] == "Open tasks" and len(card["text"].splitlines()) == 2


def test_the_sound_never_stops_for_a_tool(talk, lp, monkeypatch):
    """A slow command must not hold up the loop that carries the voice."""
    slow = lp.commands.specs["web_search"]
    monkeypatch.setattr(slow, "needs", None)
    monkeypatch.setattr(slow, "fn", lambda a, **_: time.sleep(0.4) or talk_mod_result("Found it."))

    async def go():
        ticks = 0
        work = asyncio.ensure_future(talk.use("web_search", {"query": "gyms"}))
        while not work.done():
            await asyncio.sleep(0.01)
            ticks += 1
        return ticks, work.result()
    ticks, result = asyncio.run(go())
    assert ticks > 15 and result["message"] == "Found it."
    assert {"type": "state", "state": "working", "what": "Searching the web"} in talk.screen


def talk_mod_result(message):
    from lifepilot.commands import Result
    return Result(True, message)


# ------------------------------------------------------------- a yes is yours
def test_saying_that_its_done_is_the_yes_also_when_the_text_comes_late(talk, lp, monkeypatch):
    start = 2000 - time.monotonic()                        # after what the made-up clock showed, however long this computer is on
    monkeypatch.setattr(talk, "_clock", lambda: start + time.monotonic())
    monkeypatch.setattr(talk_mod, "HEAR_WAIT_S", 0.6)
    essay, form = add(lp, "Finish the essay"), add(lp, "Send the form")
    open_ = lambda: {t["title"] for t in lp.focus.open_tasks()}  # noqa: E731

    async def go():
        talk.sound()
        step = asyncio.ensure_future(talk.use("complete_task", {"task_id": essay}))
        await asyncio.sleep(0.25)
        assert not step.done()                             # it was picked before there was any text
        talk.heard("I finished")
        talk.heard("the essay.")
        assert (await step)["ok"] and open_() == {"Send the form"}
        talk.saying("Well done.")
        talk.said()
        # the next thing said has no text at all, and what they said before that isn't about it
        await asyncio.sleep(0.05)
        talk.sound()
        r = await talk.use("complete_task", {"task_id": form})
        assert r["needs_confirmation"] and open_() == {"Send the form"}
    asyncio.run(go())


def test_a_yes_to_its_own_question_counts_also_when_the_text_comes_late(talk, lp, monkeypatch):
    """The voice asked by itself, without picking the tool first. It isn't asked for twice."""
    start = 2000 - time.monotonic()
    monkeypatch.setattr(talk, "_clock", lambda: start + time.monotonic())
    monkeypatch.setattr(talk_mod, "HEAR_WAIT_S", 0.6)
    tickets, form = add(lp, "Book train tickets"), add(lp, "Send the form")
    open_ = lambda: {t["title"] for t in lp.focus.open_tasks()}  # noqa: E731

    async def go():
        talk.heard("Drop the train tickets.")
        talk.saying("Are you sure you want to drop the train tickets?")
        talk.said()
        await asyncio.sleep(0.05)
        talk.sound()                                       # it hears the yes before there's any text
        other = await talk.use("drop_task", {"task_id": form})
        assert other["needs_confirmation"]                 # that's not what they were asked
        step = asyncio.ensure_future(talk.use("drop_task", {"task_id": tickets, "confirm": True}))
        await asyncio.sleep(0.2)
        assert not step.done()
        talk.heard("Yes, drop it.")
        assert (await step)["ok"] and open_() == {"Send the form"}
    asyncio.run(go())


def test_a_yes_the_model_doesnt_mention(talk, lp):
    """It asked through the tool, and after the yes picks the same tool again without saying that there was one."""
    tid = add(lp, "Book train tickets")
    talk.heard("Drop the train tickets.")
    assert use(talk, "drop_task", task_id=tid)["needs_confirmation"]
    assert use(talk, "drop_task", task_id=tid)["needs_confirmation"]       # repeating itself changes nothing
    after(talk, 0.2)
    talk.saying("Drop the train tickets for good?")
    talk.said()
    after(talk, 1)
    talk.sound()
    talk.heard("Yes.")
    assert use(talk, "drop_task", task_id=tid)["ok"] and lp.focus.open_tasks() == []
    assert talk.screen.cards("answered")[0]["id"] == talk.screen.cards("confirm")[-1]["id"]


def test_a_yes_has_to_come_after_the_question(talk, lp):
    tid = add(lp, "Buy milk")
    talk.heard("Yes, drop the milk one.")
    first = use(talk, "drop_task", task_id=tid)
    assert first["needs_confirmation"] and talk.screen.cards("confirm")[0]["text"]
    after(talk, 0.2)
    early = use(talk, "drop_task", task_id=tid, confirm=True)      # it never asked you
    assert not early["ok"] and "Ask them" in early["message"] and len(lp.focus.open_tasks()) == 1
    after(talk, 0.2)
    talk.saying("Drop it for good?")
    talk.said()
    after(talk, 1)
    talk.heard("Yes.")
    after(talk, talk_mod.REPEAT_WINDOW_S)
    assert use(talk, "drop_task", task_id=tid, confirm=True)["ok"] and lp.focus.open_tasks() == []
    assert talk.screen.cards("answered")[0]["id"] == talk.screen.cards("confirm")[0]["id"]


def ticking(talk, monkeypatch):
    """Let waiting pass at once."""
    real = asyncio.sleep

    async def sleep(seconds):
        after(talk, seconds)
        await real(0)
    monkeypatch.setattr(talk_mod.asyncio, "sleep", sleep)


@pytest.mark.parametrize("answer, runs", [("No.", False), ("Nahi, rehne do", False), (None, False), ("Go ahead.", True)])
def test_no_and_silence_leave_it(talk, lp, monkeypatch, answer, runs):
    ticking(talk, monkeypatch)
    tid = add(lp, "Buy milk")
    use(talk, "drop_task", task_id=tid)
    after(talk, 0.2)
    talk.saying("Drop it for good?")
    talk.said()
    after(talk, 1)
    if answer:
        talk.heard(answer)
    else:
        talk.sound()                    # a noise is not a yes for something that can't be undone
    result = use(talk, "drop_task", task_id=tid, confirm=True)
    assert result["ok"] is runs and len(lp.focus.open_tasks()) == (0 if runs else 1)


def test_a_tap_answers_for_you(talk, lp):
    tid, other = add(lp, "Buy milk"), add(lp, "Buy bread")
    for task, tap in ((tid, True), (other, False)):
        use(talk, "drop_task", task_id=task)
        card = talk.screen.cards("confirm")[-1]
        talk.from_screen({"type": "answer", "id": card["id"], "yes": tap})
        assert use(talk, "drop_task", task_id=task, confirm=True)["ok"] is tap
    assert [t["title"] for t in lp.focus.open_tasks()] == ["Buy bread"]
    assert [t[0] for t in talk.told] == ["Yes, go ahead.", "No, leave it."]


def test_what_you_agreed_to_is_what_runs(talk, lp, monkeypatch):
    """The model may word a step differently after your yes; the words you were asked about are sent."""
    ran = []
    spec = lp.commands.specs["answer_notification"]
    monkeypatch.setattr(spec, "needs", None)
    monkeypatch.setattr(spec, "fn", lambda a, **_: ran.append(a) or talk_mod_result("Sent."))
    asked = use(talk, "answer_notification", who="Riya", text="Reaching in 10")
    assert asked["needs_confirmation"] and "Reaching in 10" in asked["message"]
    after(talk, 0.2)
    talk.saying("Reply to Riya: reaching in 10?")
    talk.said()
    after(talk, 1)
    talk.heard("Yes")
    assert use(talk, "answer_notification", who="riya", text="I love you", confirm=True)["ok"]
    assert ran == [{"who": "Riya", "text": "Reaching in 10"}]


def test_one_yes_is_one_step(talk, lp):
    a, b = add(lp, "Buy milk"), add(lp, "Buy bread")
    use(talk, "drop_task", task_id=a)
    after(talk, 0.2)
    talk.saying("Drop milk?")
    talk.said()
    after(talk, 1)
    talk.heard("Yes")
    assert use(talk, "drop_task", task_id=a, confirm=True)["ok"]
    assert use(talk, "drop_task", task_id=b, confirm=True)["needs_confirmation"]    # a new question, not a yes
    assert [t["title"] for t in lp.focus.open_tasks()] == ["Buy bread"]


# ------------------------------------------------------------- the phone
def test_the_phone_does_a_step_and_says_how_it_went(talk):
    def phone():
        while not talk.screen.of("do"):
            time.sleep(0.01)
        step = talk.screen.of("do")[0]
        talk.from_screen({"type": "did", "id": step["id"], "ok": True, "message": "Opened YouTube."})
    threading.Thread(target=phone, daemon=True).start()
    assert use(talk, "open_app", name="YouTube") == {"ok": True, "message": "Opened YouTube."}
    assert talk.screen.of("do")[0]["args"] == {"name": "YouTube"}


def test_only_what_this_phone_can_do(talk):
    refused = use(talk, "torch", on=True)
    assert not refused["ok"] and "LifePilot app on their phone" in refused["message"]


# ------------------------------------------------------------- everything else, news, and the end
class Model:
    provider, model = "fake", "fake-1"

    def __init__(self, *turns):
        self.turns, self.asked = list(turns), []

    def respond(self, system, messages, tools):
        self.asked.append([m.get("text") for m in messages])
        return self.turns.pop(0)


def test_anything_else_goes_to_the_chat_model(talk, lp):
    tid = add(lp, "Buy milk")
    lp.conversation._model = Model(
        ModelTurn("", [ToolCall("drop_task", {"task_id": tid}, "1")]), ModelTurn("Drop it for good?"),
        ModelTurn("", [ToolCall("drop_task", {"task_id": tid, "confirm": True}, "2")]), ModelTurn("Gone."))
    asked = use(talk, "anything_else", request="get rid of the milk task")
    assert asked["needs_confirmation"] and asked["message"] == "Drop it for good?"
    after(talk, 0.2)
    talk.saying("Drop it for good?")
    talk.said()
    after(talk, 1)
    talk.heard("Yes")
    done = use(talk, "anything_else", request="get rid of the milk task", confirm=True)
    assert done == {"ok": True, "message": "Gone."} and lp.focus.open_tasks() == []


def test_news_and_goodbye(talk):
    talks = Talks()
    assert not talks and not talks.tell("hello")
    with talks.on(talk):
        assert talks and talks.tell("Claude finished the essay.")
        assert "Claude finished the essay." in talk.told[-1][0] and talk.told[-1][1] is True
        talk.bye("done")
        talk.bye("quiet")
        assert not talks and not talks.tell("More news.")      # it's saying goodbye: too late for news
    assert talk.screen.of("bye") == [{"type": "bye", "why": "done", "text": ""}]


# ------------------------------------------------------------- when the line breaks
def broken(talk, seconds=2.0, **how):
    """The line breaks and is back a moment later. What the model is told then, and whether it's to answer."""
    talk.told.clear()
    talk.lost(**how)
    assert talk.screen.of("state")[-1] == {"type": "state", "state": "connecting", "what": "Getting the line back"}
    assert not talk.listening and talk.lines
    after(talk, seconds)
    talk.ready()
    return talk.told[0]


def test_after_a_break_it_goes_on_where_it_was(talk):
    talk.heard("What should I cook?")
    talk.saying("How about dal? Do you have")
    text, answer = broken(talk, mid_answer=True)
    assert answer and "pick it up where it stopped" in text and "Them: What should I cook?\nYou: How about dal? Do you have" in text
    assert talk.screen.state == "thinking"

    talk.saying("Lentils, I mean.")
    talk.said()
    talk.speaking(True)
    talk.speaking(False)
    text, answer = broken(talk)                                       # nothing was open
    assert not answer and "Nothing is open" in text and talk.screen.state == "listening"


def test_a_question_it_never_answered(talk):
    talk.saying("Hello.")
    talk.speaking(True)
    talk.heard("What's the time in Tokyo?", typed=True)                # while it was still speaking
    talk.speaking(False)
    text, answer = broken(talk)
    assert answer and "pick it up" in text

    after(talk, 60)
    talk.quiet_for()
    text, answer = broken(talk)                                       # long over
    assert not answer


def test_words_that_got_lost_with_the_line(talk):
    talk.sound()                                                      # a voice, and it never became text
    after(talk, 8)
    text, answer = broken(talk)
    assert answer and "ask them to say it again" in text
    talk.sound()
    after(talk, 60)                                                   # that was noise
    talk.quiet_for()
    assert not broken(talk)[1]


def test_what_you_say_meanwhile_is_what_it_answers(talk):
    talk.told.clear()
    talk.lost()
    after(talk, 1)
    talk.sound()                                                      # the sound of it is kept (concierge.Ear)
    talk.from_screen({"type": "text", "text": "And milk."})
    assert talk.told == [] and not talk.tell("The essay is finished.")
    after(talk, 1)
    talk.ready()
    (first, answer), then = talk.told[0], talk.told[1:]
    assert "the line broke" in first and not answer and then == [("And milk.", True)]


def test_news_that_got_lost_with_the_line_comes_again(talk):
    assert talk.tell("The essay is finished.")
    broken(talk)
    assert "The essay is finished." in talk.told[1][0] and talk.told[1][1]
    talk.saying("Your essay's finished.")
    broken(talk)
    assert len(talk.told) == 1                                        # it has told them


def test_a_voice_model_that_was_not_there_gets_the_talk_so_far(talk):
    talk.heard("Add milk.")
    talk._did("Added “Buy milk”.")
    talk.saying("Added milk.")
    talk.said()
    broken(talk, 5)
    talk.heard("And bread?")
    assert talk.so_far() == [{"role": "user", "content": "Add milk."}, {"role": "user", "content": "(Done: Added “Buy milk”.)"},
                             {"role": "assistant", "content": "Added milk."}, {"role": "user", "content": "And bread?"}]


def test_a_break_is_no_silence(talk):
    talk.lost()
    after(talk, 60)
    assert talk.quiet_for() == 0
    lines = talk.lines
    talk.lost()
    assert talk.lines == lines                                        # still the same one


def test_what_it_says_before_and_after_a_look_reads_well(talk):
    for part in ("Checking", " your messages.", "You have one from Riya: 3.", "5 stars for the cafe."):
        talk.saying(part)
    assert talk.turns[-1].text == "Checking your messages. You have one from Riya: 3.5 stars for the cafe."


def test_no_news_for_a_phone_that_is_gone(talk):
    assert talk.tell("The essay is finished.")
    talk.here()
    after(talk, 1)
    assert not talk.silent_line() and talk.tell("The essay is finished.")
    after(talk, 3)
    assert talk.silent_line() and not talk.tell("The essay is finished.")


def test_a_new_talk_ends_the_old_one(talk):
    talks, over = Talks(), []

    async def go():
        async def old_one():
            closed = asyncio.Event()
            talk.hang_up = closed.set
            with talks.on(talk):
                await closed.wait()
                await asyncio.sleep(0.05)
                over.append(talk.why)
        task = asyncio.ensure_future(old_one())
        await asyncio.sleep(0)
        await talks.make_way()
        assert over == ["moved"] and not list(talks)
        await task
        await talks.make_way()                                        # nobody there: nothing to do
    asyncio.run(go())
    assert talk.screen.of("bye")[-1]["why"] == "moved"


def test_an_unfinished_tool_is_reported_later(talk, lp):
    async def go():
        work = asyncio.ensure_future(talk.use("add_task", {"title": "Buy milk"}))
        await work
        talk.finished_anyway("add_task", {"title": "Buy milk"}, work)
    asyncio.run(go())
    text, answer = talk.told[-1]
    assert "add_task finished after all" in text and answer is False


@pytest.mark.parametrize("name, result, model, says", [
    ("web_search", {"ok": True, "message": "Title: Spain win\nURL: https://a.example"}, "Spain won it, 2-1.", ["Spain won it, 2-1."]),
    ("web_search", {"ok": True, "message": "Spain won."}, None, ["Spain won."]),
    ("web_search", {"ok": True, "message": "Spain won."}, ModelError("Gemini is at its limit"), ["Spain won."]),
    ("anything_else", {"ok": True, "message": "Share “Trip” with Riya. Shall I go ahead?", "needs_confirmation": True}, "never asked",
     ["You hung up before I could ask: Share “Trip” with Riya. Shall I go ahead? Tell me again if you still want that."]),
    ("ask_agent", {"ok": True, "message": "Claude is working on it.", "data": {"working": True}}, "no", []),   # it sends word itself
    ("add_task", {"ok": True, "message": "Added."}, "no", [])])                                                # done in no time
def test_what_you_hung_up_on_arrives_as_a_message(talk, lp, name, result, model, says):
    seen = []

    class Model:
        def respond(self, system, messages, tools):
            seen.append((messages[-1]["text"], tools))
            if isinstance(model, Exception):
                raise model
            return ModelTurn(model)
    if model is not None:
        lp.conversation._model = Model()
    talk.heard("Look that up and message me. Bye.")
    talk.close()

    async def go():
        work = asyncio.get_running_loop().create_future()
        work.set_result(result)
        talk.finished_anyway(name, {"query": "world cup winner"}, work)
        await asyncio.get_running_loop().shutdown_default_executor()
    asyncio.run(go())
    notices = lp.jobs.told()
    assert [n.text for n in notices] == says and all(n.others for n in notices)
    if seen:
        asked, tools = seen[0]
        assert "message me. Bye." in asked and "world cup winner" in asked and result["message"] in asked and tools == []
    assert talk.told == []


def test_a_yes_right_after_the_question_counts_on_a_clock_that_barely_moves(lp, talk):
    """Windows' clock stands still for 16 ms at a time, so the question and the yes can carry the same time."""
    tid = lp.commands.run("add_task", {"title": "Essay"}, now=NOW).data["task_id"]
    assert use(talk, "drop_task", task_id=tid)["needs_confirmation"]
    talk.saying("Drop the essay for good?")
    talk.said()
    talk.heard("yes")
    assert use(talk, "drop_task", task_id=tid, confirm=True)["ok"]
