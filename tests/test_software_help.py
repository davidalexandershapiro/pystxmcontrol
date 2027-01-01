"""The task agent answering questions about the software.

What must hold whatever the model does: a question never moves the instrument without the
operator's Approve, a question asked beside a running task cannot act at all, and people still
get the guide when there is no model to ask.
"""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from pystxmcontrol.agent_tools import TOOL_SPECS
from pystxmcontrol.controller import user_guide as ug
from pystxmcontrol.controller.task_agent import TaskAgent
from pystxmcontrol.controller.task_agent.software_help import WHY_TASK_RUNNING, is_question
from pystxmcontrol.gui.dashboard.agent_app import AgentApp

GUI = Path(ug.__file__).resolve().parents[1] / "gui"


# ── the guide ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def guide():
    return ug.load_user_guide()


@pytest.mark.parametrize("question, title", [
    ("how do I do a focus scan?", "Focus the microscope"),
    ("my image is blurry", "Focus the microscope"),
    ("why is Begin scan greyed out?", "Pick your proposal"),
    ("how do I stop a scan", "Watch or cancel a scan"),
    ("take an image please", "Take your first image"),
    ("where are my files?", "Where your data is saved"),
    ("how do I change the energy", "Change the energy"),
    ("there is no signal", "No signal, and what the Shutter settings do"),
    ("what does Set cursor to 0 do", "What Set cursor to 0 does"),
    ("repeat an earlier scan", "Find and view earlier scans"),
    ("can I stop the agent", "Ask the assistant"),
])
def test_everyday_questions_find_their_section(guide, question, title):
    assert title in [s.title for s in guide.search(question)]


def test_a_title_gets_that_section_alone(guide):
    assert [s.title for s in guide.search("focus the Microscope")] == ["Focus the microscope"]


def test_nothing_fits(guide):
    assert guide.search("zebra unicorn") == []
    assert "nothing in the user guide" in ug.guide_reply("which restaurant is open?", guide, "No.")


def test_this_instruments_notes_can_be_looked_up():
    guide = ug.load_user_guide(ug.help_notes(
        {"task_agent": {"help_notes": ["The scientist on shift is listed on the hutch door."]}}))
    assert guide.titles()[-1] == ug.NOTES_TITLE
    assert ug.NOTES_TITLE in [s.title for s in guide.search("who is the scientist on shift")]


def test_a_section_is_everything_under_its_heading():
    sections = ug._split(
        "# Guide\nintro\n## A\none [see B](#b)\n![picture](a.png)\n### B\ntwo\n"
        "```\n# not a heading\n```\n## C\n")
    assert [s.title for s in sections] == ["Guide", "A"]
    assert sections[1].body.split("\n") == [
        "one see B", "", "### B", "two", "```", "# not a heading", "```"]


def test_every_control_the_guide_names_exists():
    """A renamed button breaks this test instead of misleading a user."""
    source = "".join(p.read_text(encoding="utf-8") for p in GUI.rglob("*.py")
                     if "legacy" not in p.parts).replace("&&", "&").lower()
    text = "".join(p.read_text(encoding="utf-8") for p in ug.GUIDE_DIR.glob("*.md"))
    named = {" ".join(n.split()) for n in re.findall(r"\*\*(.+?)\*\*", text, re.S)
             if n[-1] not in ":."}                      # those open a list item
    assert named
    assert sorted(n for n in named if n.lower() not in source) == []


# ── telling a question from a task ──────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "How do I do a focus scan?", "how do i do a focus scan", "focus scan at 710?",
    "What happens if I press Begin scan?", "Can I move SampleX while it scans?",
    "explain the focus scan", "I want to take an image at 710 eV. How do I do that?",
    "can you tell me how to start a scan", "Is it safe to move CoarseX to 2000?",
    "should I run a focus scan now", "What is the current energy?", "¿Cómo enfoco la muestra?",
])
def test_questions(text):
    assert is_question(text)


@pytest.mark.parametrize("text", [
    "Do a focus scan", "Move SampleX to 10", "Can you take a 5x5 um image at 710 eV?",
    "OK, can you do it for me?", "please move energy to 700", "Could you cancel the scan?", "yes", "go ahead",
    "When the scan finishes, move SampleX to 0", "find the iron particles",
    "stop the scan!", "repeat that scan but at 708 eV",
])
def test_tasks(text):
    assert not is_question(text)


# ── the agent ───────────────────────────────────────────────────────────────

class ScriptedModel:
    """Stands in for the OpenAI client: plays back replies and keeps the requests."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text, calls = (reply, None) if isinstance(reply, str) else ("", [
            SimpleNamespace(id=f"c{i}", function=SimpleNamespace(
                name=name, arguments=json.dumps(args))) for i, (name, args) in enumerate(reply)])
        return SimpleNamespace(choices=[SimpleNamespace(
            finish_reason="tool_calls" if calls else "stop",
            message=SimpleNamespace(content=text, tool_calls=calls))])


class Client:
    """Records every command sent to the server."""

    motorInfo = {"SampleX": {"minValue": -50, "maxValue": 50, "unit": "um"}}
    scanConfig = {}
    currentMotorPositions = {"SampleX": 0.0}
    main_config = {}

    def __init__(self):
        self.sent = []

    def get_config(self):
        pass

    def send_message(self, message):
        self.sent.append(message)
        return {"status": True, "data": "ok"}


@pytest.fixture
def make_agent(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-key")

    def make(*replies, approve=None):
        cards = []

        def confirm(request):
            cards.append(request["summary"])
            return approve
        agent = TaskAgent({}, Client(), confirm_fn=None if approve is None else confirm)
        agent._llm = ScriptedModel(*replies)
        return agent, cards
    return make


MOVE = [("move_motor", {"axis": "SampleX", "pos": 5})]


def moves(agent):
    return [m for m in agent._toolset._client.sent if m.get("command") == "moveMotor"]


def last_tool_result(agent):
    return [m for m in agent._messages if isinstance(m, dict) and m.get("role") == "tool"][-1]


def test_a_question_that_makes_the_model_act_waits_for_approve(make_agent):
    agent, cards = make_agent(MOVE, "explained", approve=False)
    assert agent.run("How do I move SampleX?") == "explained"
    assert len(cards) == 1 and "move_motor" in cards[0]
    assert moves(agent) == []
    assert last_tool_result(agent)["content"].startswith("NOT DONE")


def test_approve_covers_that_action_only(make_agent):
    agent, cards = make_agent(MOVE, MOVE, "done", approve=True)
    agent.run("Should I move SampleX to 5?")
    assert len(cards) == 2 and len(moves(agent)) == 2


def test_the_models_own_card_is_enough(make_agent):
    agent, cards = make_agent(
        [("request_confirmation", {"summary": "Move SampleX to 5"})], MOVE, "done", approve=True)
    agent.run("SampleX to 5?")
    assert cards == ["Move SampleX to 5"] and len(moves(agent)) == 1


def test_consulting_the_guide_also_holds_the_instrument(make_agent):
    """A question that is_question() missed."""
    agent, cards = make_agent([("read_user_guide", {"topic": "moving motors"})], MOVE, "x",
                              approve=False)
    agent.run("moving motors, I am lost")
    assert len(cards) == 1 and moves(agent) == []


def test_without_anyone_to_approve_it_is_refused(make_agent):
    agent, _ = make_agent(MOVE, "explained")
    agent.run("How do I move SampleX?")
    assert moves(agent) == []


def test_a_confirmation_nobody_saw_does_not_free_the_turn(make_agent):
    agent, _ = make_agent(
        [("request_confirmation", {"summary": "Move SampleX to 5"})], MOVE, "explained")
    agent.run("How do I move SampleX?")
    assert moves(agent) == []
    assert all(m["content"].startswith("NOT DONE") for m in agent._messages
               if isinstance(m, dict) and m.get("role") == "tool")


def test_a_question_may_read_the_detector(make_agent):
    agent, cards = make_agent([("read_daq", {})], "about 1000", approve=False)
    assert agent.run("What is the signal right now?") == "about 1000"
    assert cards == []
    assert [m["command"] for m in agent._toolset._client.sent].count("get_data") == 1


def test_a_task_runs_as_before(make_agent):
    agent, cards = make_agent(MOVE, "moved", MOVE, "moved", approve=False)
    agent.run("Move SampleX to 5")
    assert cards == [] and len(moves(agent)) == 1
    agent._needs_approval = True                        # left over from an earlier question
    agent.run("yes")
    assert cards == [] and len(moves(agent)) == 2


def test_everything_that_commands_the_instrument_is_held():
    from pystxmcontrol.controller.task_agent.agent import _ACTS
    assert {s.name for s in TOOL_SPECS if s.mutates_hardware} - _ACTS == {"read_daq"}
    assert "read_user_guide" not in _ACTS and "get_motor_position" not in _ACTS


def test_a_question_beside_a_task_cannot_act(make_agent):
    agent, cards = make_agent([("read_user_guide", {"topic": "focusing"})], MOVE, "Press Focus.",
                              "And again.", approve=True)
    agent._messages = before = [{"role": "system", "content": "the task"}]
    assert agent.answer_question("how do I focus?", WHY_TASK_RUNNING) == "Press Focus."
    for request in agent._llm.requests:
        assert [t["function"]["name"] for t in request["tools"]] == ["read_user_guide"]
    assert "busy with a task" in agent._llm.requests[0]["messages"][0]["content"]
    assert cards == [] and agent._toolset._client.sent == []
    assert agent._messages is before and len(before) == 1       # the task is undisturbed
    agent.answer_question("and then?", WHY_TASK_RUNNING)
    assert [m["content"] for m in agent._llm.requests[-1]["messages"][1:]] == [
        "how do I focus?", "Press Focus.", "and then?"]
    agent.reset_history()
    assert agent._help_messages == []


def test_an_unreachable_model_still_gives_the_guide(make_agent):
    agent, _ = make_agent(ConnectionError("no network"))
    answer = agent.answer_question("how do I do a focus scan?", WHY_TASK_RUNNING)
    assert "can't be reached" in answer and "Focus to cursor" in answer


# ── the controller, without an agent ────────────────────────────────────────

@pytest.fixture
def controller(qapp):
    from pystxmcontrol.gui.controllers.main_controller import MainController

    class Bare(MainController):
        def __init__(self, main_config):                # no server, threads or models
            QObject.__init__(self)
            self.client = SimpleNamespace(main_config=main_config)
            self._task_agent = self._question_thread = self._user_guide = None
            self.queued, self.answers, self.errors = [], [], []
            self.message_queue = SimpleNamespace(put=self.queued.append)
            self.agent_question_answered.connect(self.answers.append)
            self.error_occurred.connect(self.errors.append)
    return Bare


def test_switched_off_answers_from_the_guide(controller):
    c = controller({})
    c.send_agent_query("How do I do a focus scan?")
    assert "isn't turned on" in c.answers[0] and "**Focus the microscope**" in c.answers[0]
    assert c.queued == []


def test_the_monitoring_agent_still_gets_its_questions(controller):
    c = controller({"intelligence": {"enabled": True, "agent": {"enabled": True}}})
    c.send_agent_query("why did the signal drop?")
    assert c.queued == [{"command": "agent_query", "query": "why did the signal drop?"}]


def test_no_api_key_explains_but_does_not_pretend_to_take_tasks(controller):
    c = controller({"task_agent": {"enabled": True}})
    c.send_agent_query("How do I do a focus scan?")
    assert len(c.answers) == 1 and c.errors == []
    c.send_agent_query("Do a focus scan")
    assert len(c.answers) == 1 and "failed to initialize" in c.errors[0]


# ── the Agent tab ───────────────────────────────────────────────────────────

class Recorder(QObject):
    task_agent_status = Signal(str)
    task_agent_done = Signal(str)
    task_agent_running = Signal(bool)
    agent_question_answered = Signal(str)

    def __init__(self):
        super().__init__()
        self.calls = []

    def send_agent_query(self, text):
        self.calls.append(("task", text))

    def ask_agent_question(self, text, why):
        self.calls.append(("question", text))

    def cancel_task(self):
        self.calls.append(("stop",))


@pytest.fixture
def app(qapp):
    widget = AgentApp(controller=Recorder())
    yield widget
    widget.deleteLater()


def enter(app, text):
    app._input.setText(text)
    app._input.returnPressed.emit()


def test_questions_work_before_a_proposal_is_selected(app):
    app.set_gate_allowed(False)
    assert app._input.isEnabled() and app._send.text() == "Ask"
    enter(app, "move SampleX to 5")
    assert app.controller.calls == [("question", "move SampleX to 5")]
    assert not app._input.isEnabled()                   # until the answer comes
    app.controller.agent_question_answered.emit("**No** proposal is selected.")
    assert app._input.isEnabled()
    app.set_gate_allowed(True)
    assert app._send.text() == "Send"
    enter(app, "move SampleX to 5")
    assert app.controller.calls[-1] == ("task", "move SampleX to 5")


def test_a_question_does_not_disturb_the_running_task(app):
    app.controller.task_agent_running.emit(True)
    app.controller.task_agent_status.emit("Tool: start_scan()")
    trace = app._active_trace
    enter(app, "what is dwell time?")
    app._send.click()                                   # Stop stays live meanwhile
    app.controller.agent_question_answered.emit("The time per point.")
    assert app.controller.calls == [("question", "what is dwell time?"), ("stop",)]
    assert app._active_trace is trace and app._send.text() == "Stop"


def test_typing_stop_stops_the_task(app):
    app.controller.task_agent_running.emit(True)
    enter(app, "Stop!")
    assert app.controller.calls == [("stop",)]
