import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app

LINK = "https://github.com/xfated/pocketmagpie/issues/7"
ISSUES = "https://github.com/xfated/pocketmagpie/issues"
GH = f"""#!{sys.executable}
import json, os, sys

folder = os.path.dirname(os.path.abspath(__file__))
names = ["GH_TELEMETRY", "GH_PROMPT_DISABLED", "GH_NO_UPDATE_NOTIFIER", "HOME"]
with open(folder + "/calls", "a") as calls:
    env = {{name: os.environ.get(name) for name in names}}
    calls.write(json.dumps({{"argv": sys.argv[1:], "env": env}}) + "\\n")
with open(folder + "/answers") as answers:
    code, printed = json.load(answers)[sys.argv[1]]
print(printed)
sys.exit(code)
"""


def pmag(*args):
    return CliRunner().invoke(app, [*map(str, args)])


class Github:
    def __init__(self, folder):
        self.folder, self.pages, self.browser_opens = folder, [], True
        self.answer()

    def answer(self, login=(0, "octo"), create=(0, LINK)):
        answers = {"api": login, "issue": create}
        (self.folder / "answers").write_text(json.dumps(answers))

    def signed_out(self):
        self.answer(login=(1, "not signed in"))

    def calls(self, word):
        log = self.folder / "calls"
        lines = log.read_text().splitlines() if log.exists() else []
        calls = [json.loads(line) for line in lines]
        return [call for call in calls if call["argv"][0] == word]

    def open(self, url):
        self.pages.append(url)
        return self.browser_opens


@pytest.fixture(autouse=True)
def github(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "gh").write_text(GH)
    (folder / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    fake = Github(folder)
    monkeypatch.setattr("pocketmagpie.send_request.open_page", fake.open)
    return fake


def saved():
    path = Path.home() / ".pocketmagpie/tool_requests.json"
    return json.loads(path.read_text())["requests"][0]


def request(what="Slide a title in", why="The opening", *more):
    result = pmag("request-tool", what, "--why", why, *more)
    assert result.exit_code == 0, result.stderr
    return result.stdout


def preview(*more):
    result = pmag("send-request", 1, "--json", *more)
    assert result.exit_code == 0, result.stderr
    assert pmag("send-request", 1, *more).exit_code == 0
    return json.loads(result.stdout)


def test_a_saved_request_says_it_is_only_here_and_how_to_send_it(monkeypatch):
    said = request()
    assert "tool request 1, only on this Mac" in said
    assert "pmag send-request 1" in said
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert "type /send-request 2 in the pmag pane" in request("Blur it")


def test_the_preview_shows_title_and_body_and_sends_nothing(github):
    what = "Slide @octocat's title in like #12 " + "and hold it " * 9
    request(what, "The opening", "--skill", "judge-draft")
    shown = pmag("send-request", 1).stdout
    assert f"\n    Tool request: {what[:69]}…\n" in shown
    assert "\n    Slide @octocat's title in like #12" in shown
    assert "A change to the `judge-draft` editor skill." in shown
    assert "public" in shown and "as octo" in shown
    assert "pmag send-request 1 --yes" in shown
    assert not github.calls("issue") and not github.pages


def test_long_words_and_chinese_text_are_not_broken(github):
    what = "把标题滑进来" * 30
    request(what)
    found = preview()
    assert f"    {what}" in found["body"]


def test_yes_is_refused_until_the_plain_preview_was_shown(github):
    request()
    assert pmag("send-request", 1, "--json").exit_code == 0
    refused = pmag("send-request", 1, "--yes")
    assert refused.exit_code == 1 and "Fix: pmag send-request 1" in refused.stderr
    assert not github.calls("issue") and not github.pages and saved()["shown"] is None


def test_gh_posts_what_was_previewed_once_and_the_link_is_kept(github):
    request()
    found = preview()
    sent = pmag("send-request", 1, "--yes")
    assert sent.exit_code == 0 and LINK in sent.stdout
    [call] = github.calls("issue")
    assert call["argv"] == [
        "issue",
        "create",
        "--repo",
        "github.com/xfated/pocketmagpie",
        "--title",
        found["title"],
        "--body",
        "\n".join(found["body"]),
    ]
    assert call["env"] == {
        "GH_TELEMETRY": "false",
        "GH_PROMPT_DISABLED": "1",
        "GH_NO_UPDATE_NOTIFIER": "1",
        "HOME": str(Path.home()),
    }
    assert saved()["issue"] == LINK
    again = json.loads(pmag("send-request", 1, "--yes", "--json").stdout)
    assert (again["issue"], again["next"]) == (LINK, None)
    assert len(github.calls("issue")) == 1
    assert LINK in pmag("tool-requests").stdout


@pytest.mark.parametrize(
    "create", [(1, "HTTP 502"), (0, "https://github.com/other/repo/issues/7")]
)
def test_an_unconfirmed_send_is_not_repeated_without_a_new_preview(github, create):
    request()
    preview()
    github.answer(create=create)
    failed = pmag("send-request", 1, "--yes")
    assert failed.exit_code == 1
    assert ISSUES in failed.stderr and "send-request 1 --browser" in failed.stderr
    assert saved()["issue"] is None
    assert "May be sent" in pmag("tool-requests").stdout
    assert pmag("send-request", 1, "--yes").exit_code == 1
    assert len(github.calls("issue")) == 1
    again = pmag("send-request", 1).stdout
    assert "\n    Tool request: Slide a title in\n" in again
    assert "You started to send this on" in again
    assert preview()["started"] is True


def test_a_send_that_is_stopped_is_not_repeated_without_a_new_preview(
    github, monkeypatch
):
    request()
    preview()

    def stopped(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr("pocketmagpie.send_request._post", stopped)
        assert pmag("send-request", 1, "--yes").exit_code != 0
    assert "Read what would be sent" in pmag("send-request", 1, "--yes").stderr
    assert not github.calls("issue")


@pytest.mark.parametrize("before", ["signed out", "--browser", "another account"])
def test_gh_posts_only_as_the_account_that_the_preview_named(github, before):
    request()
    if before == "signed out":
        github.signed_out()
    if before == "another account":
        github.answer(login=(0, "hubot"))
    preview(*["--browser"] * (before == "--browser"))
    github.answer()
    refused = pmag("send-request", 1, "--yes")
    assert refused.exit_code == 1 and "Fix: pmag send-request 1" in refused.stderr
    assert not github.calls("issue") and not github.pages
    account = ["api", "--hostname", "github.com", "user", "--jq", ".login"]
    assert github.calls("api")[0]["argv"] == account


@pytest.mark.parametrize("way", ["signed out", "no gh", "--browser"])
def test_the_browser_way_opens_the_previewed_text_and_never_claims_it_was_sent(
    github, way
):
    request("Blur the back & keep 100% of the front?", "甲 = 乙 + #1")
    more = ["--browser"] if way == "--browser" else []
    if way == "signed out":
        github.signed_out()
    if way == "no gh":
        (github.folder / "gh").unlink()
    found = preview(*more)
    assert found["next"] == " ".join(["pmag send-request 1 --yes", *more])
    shown = pmag("send-request", 1, *more).stdout
    assert found["title"] in shown and "with this filled in" in shown
    assert ("brew install gh && gh auth login" in shown) == (way != "--browser")
    opened = pmag("send-request", 1, "--yes", *more)
    assert opened.exit_code == 0 and "press Create" in opened.stdout
    [url] = github.pages
    assert url.startswith(f"{ISSUES}/new?")
    query = parse_qs(urlsplit(url).query)
    assert query == {"title": [found["title"]], "body": ["\n".join(found["body"])]}
    assert not github.calls("issue")
    assert saved()["issue"] is None
    assert "May be sent" in pmag("tool-requests").stdout


def test_no_browser_says_how_to_link_github(github):
    github.browser_opens = False
    request()
    preview("--browser")
    failed = pmag("send-request", 1, "--yes", "--browser")
    assert failed.exit_code == 1 and "No browser could open. Fix:" in failed.stderr
    assert "Only on this Mac" in pmag("tool-requests").stdout


def test_a_text_too_long_for_a_link_is_refused_in_the_preview_and_gh_takes_it(github):
    request("题" * 1000)
    assert pmag("send-request", 1).exit_code == 0
    github.signed_out()
    refused = pmag("send-request", 1)
    assert refused.exit_code == 1 and "too long for a link. Fix:" in refused.stderr


def test_wide_spaces_are_sent_as_the_plain_spaces_that_the_preview_shows(github):
    request("把标题\u3000滑进来")
    assert "\n    把标题 滑进来\n" in pmag("send-request", 1).stdout


@pytest.mark.parametrize(
    ("text", "which"),
    [
        ("Read /Users/sam/trip", "a file path"),
        ("打开/Volumes/card", "a file path"),
        ("Look in ~/Movies", "a file path"),
        ("Use ./luts", "a file path"),
        ("Cut IMG_0042.MOV shorter", "a media file name"),
        ("Like song.mp3", "a media file name"),
        ("Like IMG (1).mov", "a media file name"),
        ("Tell sam@example.com", "an e-mail address"),
        ("Blur\U000e0141 it", "hidden characters"),
        ("Blur\ufe01 it", "hidden characters"),
        ("Blur\ufe0e\ufe0f it", "hidden characters"),
    ],
)
@pytest.mark.parametrize("field", ["what", "why"])
def test_private_details_are_not_sent(github, field, text, which):
    request(**{field: text})
    refused = pmag("send-request", 1)
    assert refused.exit_code == 1
    assert f"{field.title()} has {which}" in refused.stderr
    assert not refused.stdout and not github.calls("api")


@pytest.mark.parametrize(
    "text",
    [
        "A /scan step and/or 24/30 fps",
        "Hold a clip for ~1/2 s",
        "Read (.heic, .dng) and *.mov",
        "See https://example.com/home/page",
        "A work/home/travel label",
        "mix (L/R)/(M/S)",
        'Offer "fade"/"cut"/"wipe", 50%/100%/200% ❤️',
        "Tag @octocat",
    ],
)
def test_words_that_only_look_private_are_allowed(text):
    request(text)
    result = pmag("send-request", 1)
    assert result.exit_code == 0, result.stderr


def test_text_saved_before_it_was_checked_is_checked_when_sent(github):
    config = Path.home() / ".pocketmagpie"
    config.mkdir(parents=True)
    old = {"id": 1, "at": "2026-01-01T00:00:00+00:00", "why": "Soft"}
    old["what"] = "Filmed at 51.50722, -0.12758"
    (config / "tool_requests.json").write_text(json.dumps({"requests": [old]}))
    assert "Only on this Mac" in pmag("tool-requests").stdout
    refused = pmag("send-request", 1)
    assert refused.exit_code == 1 and "where a clip was filmed" in refused.stderr


def test_claude_is_refused_before_anything_runs(github, monkeypatch):
    request()
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    for more in ([], ["--yes"], ["--browser", "--yes"], ["--json"]):
        refused = pmag("send-request", 1, *more)
        assert refused.exit_code == 1 and "Only a person" in refused.stderr
    assert not github.calls("api") and not github.pages
