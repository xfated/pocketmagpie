import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from pocketmagpie import chat, inbox, shell, talk, tools, workflows
from pocketmagpie.state import Folder, UserError, active_folder, open_folder

FAKE = f"""#!{sys.executable}
import json, os, signal, sys, time
from pathlib import Path

here = Path(__file__).parent
text = sys.stdin.read()
args = sys.argv[1:]
with (here / "calls.jsonl").open("a") as calls:
    facts = dict(args=args, text=text, actor=os.environ["PMAG_ACTOR"], cwd=os.getcwd())
    facts["workflow"] = os.environ["PMAG_WORKFLOW"]
    facts["pid"] = os.getpid()
    if text == "stubborn":
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    calls.write(json.dumps(facts) + "\\n")


def say(**event):
    print(json.dumps(event), flush=True)


if "--resume" in args and args[args.index("--resume") + 1] == "gone":
    print("No conversation found with session ID: gone")
    sys.exit(1)
if text == "sign in":
    say(type="assistant", error="authentication_failed",
        message=dict(content=[dict(type="text", text="Please run /login")]))
    say(type="result", is_error=True, result="Not logged in. Please run /login")
    sys.exit(1)
if text == "crash":
    print("boom")
    sys.exit(2)
say(type="system", subtype="init", session_id="s1")
if text in ("slow", "stubborn"):
    while not (here / "go").exists():
        time.sleep(0.02)
say(type="assistant", parent_tool_use_id="t", message=dict(
    content=[dict(type="text", text="a helper's words")]))
say(type="assistant", message=dict(content=[dict(type="text", text="Heard " + text)]))
say(type="result", is_error=False, session_id="s1")
"""


@pytest.fixture
def claude(tmp_path, monkeypatch):
    programs = tmp_path / "programs"
    programs.mkdir()
    (programs / "claude").write_text(FAKE)
    (programs / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", str(programs), prepend=":")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    monkeypatch.setattr(chat, "STRAY_SEARCH_STOP", tmp_path)

    def calls():
        path = programs / "calls.jsonl"
        lines = path.read_text().splitlines() if path.exists() else []
        return [json.loads(line) for line in lines]

    calls.go = lambda: (programs / "go").touch()
    return calls


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


@pytest.fixture
def talking():
    made = talk.Talk()
    yield made
    made.stop()


def until(true):
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def said(talking, folder):
    until(lambda: not talking.state(folder)["working"])
    return [(line["from"], line["text"]) for line in talking.state(folder)["lines"]]


def test_a_message_goes_on_stdin_to_claude_in_the_kit_and_the_answer_is_kept(
    claude, folder, talking
):
    talking.send(folder, "hello")
    assert said(talking, folder) == [("you", "hello"), ("claude", "Heard hello")]
    talking.send(folder, "again")
    said(talking, folder)
    first, second = claude()
    assert first["text"] == "hello" and "hello" not in first["args"]
    assert first["actor"] == "claude" and first["cwd"] == str(chat.installed_kit())
    for flag in chat.COMMAND[1 : chat.COMMAND.index("--")]:
        assert flag in first["args"]
    allowed = first["args"][first["args"].index("--allowedTools") + 1]
    assert "Bash(pmag *)" in allowed.split(",") and "dontAsk" in first["args"]
    assert "--resume" not in first["args"]
    assert second["args"][-2:] == ["--resume", "s1"]


def test_a_second_message_waits_and_stop_drops_it(claude, folder, talking):
    talking.send(folder, "slow")
    talking.send(folder, "next")
    state = talking.state(folder)
    assert state["working"]
    assert state["lines"][-1]["waiting"] is True
    until(claude)
    talking.stop()
    assert said(talking, folder) == [("you", "slow")]
    assert [call["text"] for call in claude()] == ["slow"]


def test_a_waiting_message_is_sent_after_the_first(claude, folder, talking):
    talking.send(folder, "slow")
    talking.send(folder, "next")
    claude.go()
    assert said(talking, folder) == [
        ("you", "slow"),
        ("claude", "Heard slow"),
        ("you", "next"),
        ("claude", "Heard next"),
    ]


def test_a_terminal_chat_and_the_page_never_run_claude_at_once(claude, folder, talking):
    with chat.chat_lock(), pytest.raises(UserError, match="terminal window"):
        talking.send(folder, "hello")
    assert talking.state(folder)["lines"] == [] and claude() == []
    talking.send(folder, "slow")
    with pytest.raises(UserError), chat.chat_lock():
        pass
    claude.go()
    said(talking, folder)
    with chat.chat_lock():
        pass


@pytest.mark.parametrize(
    ("message", "problem"),
    [("sign in", talk.NOT_SIGNED_IN), ("crash", f"{talk.ENDED_EARLY} boom")],
)
def test_a_problem_is_said_in_plain_words(claude, folder, talking, message, problem):
    talking.send(folder, message)
    assert said(talking, folder) == [("you", message), ("pmag", problem)]


def test_a_session_that_is_gone_starts_a_new_one_once(claude, folder, talking):
    talk.Conversation(session="gone").save(folder.artifacts / "talk.json")
    talking.send(folder, "hello")
    assert said(talking, folder) == [("you", "hello"), ("claude", "Heard hello")]
    assert ["--resume" in call["args"] for call in claude()] == [True, False]
    assert talk.conversation(folder).session == "s1"


def test_stop_does_not_wait_for_a_message_sent_after_it(
    claude, folder, talking, monkeypatch
):
    talking.send(folder, "slow")
    until(claude)
    stop_process = tools.stop_process

    def send_then_stop(*args, **options):
        monkeypatch.setattr(tools, "stop_process", stop_process)
        talking.send(folder, "slow")
        stop_process(*args, **options)

    monkeypatch.setattr(tools, "stop_process", send_then_stop)
    before = time.monotonic()
    talking.stop()
    assert time.monotonic() - before < 5
    until(lambda: len(claude()) == 2)
    claude.go()
    assert said(talking, folder)[-1] == ("claude", "Heard slow")


def test_a_terminal_is_told_that_claude_works_in_the_page(
    claude, folder, talking, monkeypatch
):
    monkeypatch.setenv("TMUX", "socket")
    monkeypatch.setenv("TMUX_PANE", "%7")
    talking.send(folder, "slow")
    words = "Claude is working in the PocketMagpie page"
    with pytest.raises(UserError, match=words), chat.chat_lock():
        pass
    with pytest.raises(UserError, match=words):
        shell.chat_to_join()
    claude.go()
    said(talking, folder)


def test_a_waiting_message_that_cannot_be_saved_is_still_shown(
    claude, folder, talking, monkeypatch
):
    talking.send(folder, "slow")
    talking.send(folder, "next")
    real, failed = talk._add, []

    def add(folder, line=None, session=None):
        if line and line.text == "next" and not failed:
            failed.append(True)
            raise OSError("disk full")
        real(folder, line, session)

    monkeypatch.setattr(talk, "_add", add)
    claude.go()
    assert said(talking, folder)[-2:] == [
        ("you", "next"),
        ("pmag", "OSError: disk full"),
    ]


def test_a_message_can_hold_a_joined_emoji(claude, folder, talking):
    family = "\U0001f468\u200d\U0001f469"
    talking.send(folder, family)
    assert said(talking, folder)[0] == ("you", family)


def test_each_workflow_has_its_own_conversation_and_claude_stays_on_its_workflow(
    claude, folder, talking
):
    talking.send(folder, "slow")
    until(claude)
    workflows.new_workflow(folder.root, "Reel", copy=False, chat_running=True)
    reel = active_folder()
    assert talking.state(reel) == {
        "lines": [],
        "working": False,
        "in_terminal": False,
        "terminal_listens": False,
    }
    talking.send(reel, "hello")
    claude.go()
    until(lambda: not any("waiting" in line for line in talking.state(reel)["lines"]))
    until(lambda: not talking.state(reel)["working"])
    assert said(talking, folder) == [("you", "slow"), ("claude", "Heard slow")]
    assert said(talking, reel) == [("you", "hello"), ("claude", "Heard hello")]
    assert [call["workflow"] for call in claude()] == [folder.workflow, reel.workflow]


def test_stop_and_a_broken_talk_leave_the_messages_of_other_workflows(
    claude, folder, talking
):
    talking.send(folder, "slow")
    until(claude)
    workflows.new_workflow(folder.root, "Reel", copy=False, chat_running=False)
    reel = active_folder()
    talking.send(folder, "for the first")
    talking.send(reel, "for the reel")
    talking.send(reel, "dropped")
    assert talking.stop(reel) == ["for the reel", "dropped"]
    assert talking.state(folder)["working"]
    talking.send(reel, "for the reel")
    (folder.artifacts / "talk.json").write_text("{")
    claude.go()
    until(lambda: len(talking.state(reel)["lines"]) == 2)
    assert said(talking, reel) == [
        ("you", "for the reel"),
        ("claude", "Heard for the reel"),
    ]


TERMINAL_CHAT = """
import sys
from pocketmagpie import chat

class App:
    def stop(self):
        print("app stopped", flush=True)

chat.start_app = lambda *asked: App()
chat._say_where_the_app_is = lambda app: None
sys.exit(chat.start(4793, None))
"""
WAITING_CLAUDE = f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path

chat = os.getppid()
(Path(__file__).parent / "terminal.json").write_text(json.dumps(sys.argv[1:]))
while os.getppid() == chat:
    time.sleep(0.05)
"""


@pytest.fixture
def terminal(claude, tmp_path):
    program = tmp_path / "programs/claude"
    program.write_text(WAITING_CLAUDE)
    chat.install_kit()
    running = subprocess.Popen(
        [sys.executable, "-c", TERMINAL_CHAT], stdout=subprocess.PIPE, text=True
    )
    args = tmp_path / "programs/terminal.json"
    until(lambda: args.exists() and args.read_text().endswith("]"))
    program.write_text(FAKE)
    given = json.loads(args.read_text())
    running.session = given[given.index("--session-id") + 1]
    yield running
    running.kill()
    if not running.stdout.closed:
        running.communicate()


def test_the_page_carries_on_the_conversation_of_the_terminal(
    claude, folder, talking, terminal
):
    assert talking.state(folder)["in_terminal"]
    with pytest.raises(UserError, match="open in a terminal"):
        talking.send(folder, "hello")

    talking.bring_from_terminal(folder)
    out, _ = terminal.communicate(timeout=10)
    assert (terminal.returncode, chat.MOVED_NOTE in out) == (0, True)
    assert "app stopped" not in out
    assert not talking.state(folder)["in_terminal"]
    talking.send(folder, "hello")
    assert said(talking, folder)[-1] == ("claude", "Heard hello")
    [call] = claude()
    assert call["args"][call["args"].index("--resume") + 1] == terminal.session


def test_a_conversation_cleared_in_the_terminal_is_not_the_one_carried_on(
    folder, talking, terminal
):
    settings = json.loads((chat.KIT / ".claude/settings.json").read_text())
    [[hook]] = [each["hooks"] for each in settings["hooks"]["SessionStart"]]
    after_clear = json.dumps({"session_id": "after-clear", "source": "clear"})
    subprocess.run(
        hook["command"], shell=True, input=after_clear, text=True, check=True
    )
    talking.bring_from_terminal(folder)
    assert talk.conversation(folder).session == "after-clear"


def test_the_conversation_goes_to_the_workflow_that_claude_was_on(
    folder, talking, terminal
):
    workflows.new_workflow(folder.root, "Reel", copy=False, chat_running=True)
    reel = active_folder()
    assert reel.workflow != folder.workflow
    talking.bring_from_terminal(reel)
    assert talk.conversation(reel).session is None
    assert talk.conversation(folder).session == terminal.session


def test_a_move_asked_for_before_claude_starts_starts_no_claude(
    claude, tmp_path, monkeypatch, capsys
):
    def ask_to_move(*asked):
        os.kill(os.getpid(), chat.MOVE_SIGNAL)

    chat.install_kit()
    monkeypatch.setattr(chat, "start_app", ask_to_move)
    monkeypatch.setattr(
        tools, "run_attached", lambda *asked: pytest.fail("started Claude")
    )
    assert chat.start(4793, None) == 0
    assert chat.MOVED_NOTE in capsys.readouterr().out


def test_a_chat_of_an_older_pmag_is_left_alone(claude, folder, talking):
    with chat.chat_lock(), pytest.raises(UserError, match="older pmag"):
        talking.bring_from_terminal(folder)
    talking.bring_from_terminal(folder)
    assert talk.conversation(folder).session is None


@pytest.fixture
def listener(terminal):
    started = []

    def listen():
        started.append(
            subprocess.Popen(
                [sys.executable, "-m", "pocketmagpie", "inbox", "--wake"],
                env=chat.session_env(),
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        until(inbox.terminal_listens)
        return started[-1]

    yield listen
    for each in started:
        each.kill()
        each.communicate()


def test_a_message_from_the_page_wakes_the_chat_in_the_terminal(
    claude, folder, talking, listener
):
    waiting = listener()
    talking.send(folder, "More animals")
    _, words = waiting.communicate(timeout=20)
    assert (waiting.returncode, words.strip()) == (2, inbox.WAKE_WORDS)
    [line] = talking.state(folder)["lines"]
    assert (line["text"], line["waiting"]) == ("More animals", True)

    [read] = talk.read_from_page()
    assert (read.text, read.workflow) == ("More animals", folder.workflow)
    assert said(talking, folder) == [("you", "More animals")]
    assert "waiting" not in talking.state(folder)["lines"][0]
    assert talk.read_from_page() == []
    assert claude() == []


def test_a_message_wakes_the_chat_once_and_a_later_one_wakes_it_again(
    folder, talking, listener
):
    waiting = listener()
    talking.send(folder, "More animals")
    waiting.communicate(timeout=20)
    again = listener()
    with pytest.raises(subprocess.TimeoutExpired):
        again.wait(timeout=2)
    talking.send(folder, "More animals")
    assert again.wait(timeout=20) == 2


def test_only_one_listener_waits_and_it_ends_with_the_chat(terminal, listener):
    first = listener()
    second = listener()
    assert second.wait(timeout=20) == 0
    assert first.poll() is None
    terminal.kill()
    assert first.wait(timeout=20) == 0
    assert not inbox.terminal_listens()


def test_no_listener_waits_for_the_page_s_own_claude(folder):
    with chat.chat_lock(page=True):
        assert not inbox.wait_to_wake_claude()


def test_messages_that_the_terminal_did_not_read_come_along_to_the_page(
    claude, folder, talking, listener
):
    listener()
    talking.send(folder, "More animals")
    talking.bring_from_terminal(folder)
    assert said(talking, folder) == [
        ("you", "More animals"),
        ("claude", "Heard More animals"),
    ]


def test_messages_stay_when_the_conversation_can_not_move(
    folder, talking, listener, monkeypatch
):
    def refuse():
        raise UserError(chat.STILL_IN_A_TERMINAL)

    waiting = listener()
    talking.send(folder, "More animals")
    waiting.wait(timeout=20)
    monkeypatch.setattr(chat, "end_in_terminal_and_give_session", refuse)
    with pytest.raises(UserError, match="still open"):
        talking.bring_from_terminal(folder)
    [kept] = inbox.unread()
    assert (kept.text, kept.told) == ("More animals", False)


def test_a_message_that_the_terminal_never_read_says_so(
    folder, talking, terminal, listener
):
    listener()
    talking.send(folder, "More animals")
    assert talking.state(folder)["lines"][0]["waiting"]
    terminal.kill()
    until(lambda: not chat.is_running())
    talking.state(folder)
    assert said(talking, folder) == [
        ("you", "More animals"),
        ("pmag", talk.CLOSED_IN_TERMINAL),
    ]


def test_pressing_again_while_claude_is_busy_asks_once_and_wakes_again(
    folder, talking, listener
):
    waiting = listener()
    talking.send(folder, "More animals")
    waiting.wait(timeout=20)
    talking.send(folder, "More animals")
    assert listener().wait(timeout=20) == 2
    assert [each.text for each in talk.read_from_page()] == ["More animals"]


def test_claude_gets_a_message_that_can_not_be_kept(folder, talking, listener):
    listener()
    talking.send(folder, "More animals")
    folder.artifacts.mkdir(parents=True, exist_ok=True)
    (folder.artifacts / "talk.json").write_text("broken")
    assert [each.text for each in talk.read_from_page()] == ["More animals"]


def test_a_broken_inbox_is_an_empty_one(folder, talking, listener):
    waiting = listener()
    (Path.home() / ".pocketmagpie/inbox.json").write_text("broken")
    assert talking.state(folder)["lines"] == []
    talking.send(folder, "More animals")
    assert waiting.wait(timeout=20) == 2


def test_a_message_that_can_not_come_along_does_not_hold_back_the_next(
    folder, talking, listener, tmp_path
):
    (tmp_path / "Gone").mkdir()
    listener()
    talking.send(Folder(tmp_path / "Gone"), "Old")
    talking.send(folder, "More animals")
    shutil.rmtree(tmp_path / "Gone")
    talking.bring_from_terminal(folder)
    assert said(talking, folder)[0] == ("you", "More animals")


def test_a_message_for_a_folder_that_is_no_longer_open_is_not_read(
    folder, talking, listener, tmp_path
):
    listener()
    talking.send(folder, "More animals")
    (tmp_path / "Other").mkdir()
    open_folder(tmp_path / "Other")
    assert talk.read_from_page() == []
    assert said(talking, folder)[-1] == ("pmag", talk.ANOTHER_FOLDER)


def test_messages_of_a_closed_chat_stay_until_they_can_be_kept(
    folder, talking, terminal, listener
):
    listener()
    talking.send(folder, "One")
    talking.send(folder, "Two")
    terminal.kill()
    until(lambda: not chat.is_running())
    folder.artifacts.mkdir(parents=True, exist_ok=True)
    (folder.artifacts / "talk.json").write_text("broken")
    with pytest.raises(UserError):
        talking.state(folder)
    (folder.artifacts / "talk.json").unlink()
    talking.state(folder)
    assert [text for who, text in said(talking, folder) if who == "you"] == [
        "One",
        "Two",
    ]


def test_a_move_that_can_not_be_saved_keeps_the_messages(folder, talking, listener):
    listener()
    talking.send(folder, "One")
    folder.artifacts.mkdir(parents=True, exist_ok=True)
    (folder.artifacts / "talk.json").write_text("broken")
    with pytest.raises(UserError):
        talking.bring_from_terminal(folder)
    (folder.artifacts / "talk.json").unlink()
    assert said(talking, folder) == [("you", "One"), ("pmag", talk.CLOSED_IN_TERMINAL)]


def test_a_listener_tries_again_after_a_failed_save(monkeypatch, tmp_path):
    answers = iter([OSError("No space left"), True])

    def tell(chat_id):
        answer = next(answers)
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(inbox, "_tell_of_new", tell)
    with chat.chat_lock():
        assert inbox.wait_to_wake_claude()


def test_a_message_sent_again_while_the_move_fails_is_asked_once(
    folder, talking, listener
):
    listener()
    talking.send(folder, "One")
    taken = inbox.take()
    talking.send(folder, "One")
    inbox.put_back(taken)
    assert [each.text for each in inbox.unread()] == ["One"]


def test_a_message_for_a_workflow_that_can_not_be_saved_is_kept_by_the_move(
    folder, talking, listener
):
    workflows.new_workflow(folder.root, "Reel", copy=False, chat_running=True)
    reel = active_folder()
    reel.artifacts.mkdir(parents=True, exist_ok=True)
    (reel.artifacts / "talk.json").write_text("broken")
    listener()
    talking.send(reel, "One")
    talking.bring_from_terminal(reel)
    (reel.artifacts / "talk.json").unlink()
    talking.state(reel)
    assert ("you", "One") in said(talking, reel)


def test_a_message_is_said_once_while_the_inbox_can_not_be_saved(
    folder, talking, terminal, listener, monkeypatch
):
    def full(*asked):
        raise OSError("No space left")

    listener()
    talking.send(folder, "One")
    terminal.kill()
    until(lambda: not chat.is_running())
    with monkeypatch.context() as patched:
        patched.setattr(inbox.Inbox, "save", full)
        for _ in range(2):
            with pytest.raises(OSError):
                talking.state(folder)
    talking.state(folder)
    assert said(talking, folder) == [("you", "One"), ("pmag", talk.CLOSED_IN_TERMINAL)]
