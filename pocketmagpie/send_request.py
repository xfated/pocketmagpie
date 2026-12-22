import re
import textwrap
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote, urlencode

from pocketmagpie.notes import checked_text
from pocketmagpie.state import (
    AUDIO,
    PHOTO,
    REQUEST_LENGTH,
    VIDEO,
    ToolRequest,
    UserError,
    actor,
    ask_user_to,
    changed_requests,
    numbered_request,
    refuse_claude,
    tool_requests,
)
from pocketmagpie.tools import ToolError, open_page, run_gh

REPOSITORY = "github.com/xfated/pocketmagpie"
ISSUES = f"https://{REPOSITORY}/issues"
# GitHub answers 414 to long links and doesn't publish the limit. Its sign-in page puts the
# link inside another one, encoded again, which makes it up to 1.7 times as long.
LINK_LENGTH = 4800
TITLE_LENGTH = 70
BODY_WIDTH = 88
QUOTED_INDENT = "    "
LINK_GITHUB = "brew install gh && gh auth login"
# With spaces, which a GitHub name can't have.
BROWSER = "the browser"

_MEDIA = "|".join(sorted(suffix.removeprefix(".") for suffix in VIDEO | PHOTO | AUDIO))
# An issue is public, so text that points at the user's files or names a person's address
# is refused.
_PRIVATE = {
    "a file path": (
        r"(?<!\w)~(?:[A-Za-z][\w.-]*)?/|(?:^|(?<=[\s(\[=]))/[^\s/]+/[^\s]"
        r"|(?<![A-Za-z0-9.])/(?:Users|Volumes|home|private)/"
        r"|(?<![\w.])\.\.?/\S|\b[A-Za-z]:\\|(?i:file:/)"
    ),
    "a media file name": rf"(?i)[\w)\]]\.(?:{_MEDIA})(?![a-z0-9])",
    # These show as nothing, so the preview would leave out what they carry.
    "hidden characters": (
        r"[\u034f\u115f\u1160\u2800\u3164\uffa0\ufe00-\ufe0d\U000e0100-\U000e01ef]"
        r"|[\ufe0e\ufe0f]{2}"
    ),
    "an e-mail address": r"[^\s@]+@[^\s@]+\.[A-Za-z]{2,}",
}


@dataclass
class Sending:
    request: int
    title: str
    body: list[str]
    started: bool
    issue: str | None
    next: str | None = None


def saved_message(number: int) -> str:
    command = f"send-request {number}"
    how = ask_user_to(command) if actor() == "claude" else f"pmag {command}"
    return (
        f"Saved as tool request {number}, only on this Mac. "
        f"To send it to the maker of PocketMagpie: {how}"
    )


def whereabouts(request: ToolRequest) -> str:
    if request.issue:
        return f"Sent: {request.issue}"
    if request.started:
        return f"May be sent. To see if it is there: {ISSUES}"
    return "Only on this Mac"


def send_request(
    number: int, *, yes: bool, browser: bool, plain: bool
) -> tuple[Sending, str]:
    refuse_claude(
        "Only a person sends a tool request. "
        f"Fix: {ask_user_to(f'send-request {number}')}."
    )
    request = numbered_request(tool_requests(), number)
    if request.issue:
        return _sending(
            request
        ), f"Tool request {number} is already sent: {request.issue}"
    _refuse_private(request)
    way = BROWSER if browser else _account() or BROWSER
    if way == BROWSER:
        _form_link(_sending(request))
    if not yes:
        if plain:
            _save(number, shown=way)
        return _preview(request, way, browser=browser)
    made = _sending(_started(number, way, browser=browser))
    if way == BROWSER:
        try:
            _open_form(made)
        except UserError:
            _save(number, started=request.started)
            raise
        return made, (
            f"Opened tool request {number} on GitHub. It is sent only when you sign in "
            "and press Create there."
        )
    made.issue = _post(made)
    _save(number, issue=made.issue)
    return made, f"Sent: {made.issue}"


def _save(number: int, **values: str | datetime | None) -> None:
    with changed_requests() as requests:
        request = numbered_request(requests, number)
        for name, value in values.items():
            setattr(request, name, value)


def _started(number: int, way: str, *, browser: bool) -> ToolRequest:
    with changed_requests() as requests:
        request = numbered_request(requests, number)
        if request.shown != way:
            raise UserError(
                "Read what would be sent, and how, first. "
                f"Fix: {_command(number, browser=browser)}"
            )
        request.shown = None
        request.started = datetime.now().astimezone()
    return request


def _command(number: int, *, yes: bool = False, browser: bool = False) -> str:
    flags = " --yes" * yes + " --browser" * browser
    return f"pmag send-request {number}{flags}"


def _refuse_private(request: ToolRequest) -> None:
    for noun, text in (("What", request.what), ("Why", request.why)):
        checked = checked_text(text, REQUEST_LENGTH, noun, minimum=1)
        for which, pattern in _PRIVATE.items():
            if re.search(pattern, checked):
                raise UserError(
                    f"{noun} has {which}, and an issue is public. "
                    "Fix: say it without that in a new pmag request-tool"
                )


def _with_plain_spaces(text: str) -> str:
    return " ".join(text.split())


def _quoted(text: str) -> list[str]:
    # A code block, so that a name, a number, a link or HTML in the text, which may come
    # from footage, does nothing on GitHub.
    return textwrap.wrap(
        text,
        BODY_WIDTH,
        initial_indent=QUOTED_INDENT,
        subsequent_indent=QUOTED_INDENT,
        break_long_words=False,
        break_on_hyphens=False,
    )


def _sending(request: ToolRequest) -> Sending:
    what, why = map(_with_plain_spaces, (request.what, request.why))
    short = what if len(what) <= TITLE_LENGTH else what[: TITLE_LENGTH - 1] + "…"
    body = ["**What it must do**", "", *_quoted(what), ""]
    body += ["**Why**", "", *_quoted(why), ""]
    if request.skill:
        body += [f"A change to the `{request.skill}` editor skill.", ""]
    body += [
        "Sent from PocketMagpie. Whoever wants to build it finds the steps at",
        f"https://{REPOSITORY}#contributing",
    ]
    return Sending(
        request=request.id,
        title=f"Tool request: {short}",
        body=body,
        started=request.started is not None,
        issue=request.issue,
    )


def _account() -> str | None:
    try:
        return run_gh("api", "--hostname", "github.com", "user", "--jq", ".login")
    except (ToolError, OSError):
        return None


def _preview(request: ToolRequest, way: str, *, browser: bool) -> tuple[Sending, str]:
    made = _sending(request)
    made.next = _command(request.id, yes=True, browser=browser)
    lines = ["Title:", "", QUOTED_INDENT + made.title, "", *made.body, ""]
    if request.started:
        lines += [
            (
                f"You started to send this on {request.started:%-d %B at %H:%M}. Send it again "
                f"only if it isn't there: {ISSUES}"
            )
        ]
    lines += [
        "This has sent nothing. The issue will be public, under your GitHub name."
    ]
    if way != BROWSER:
        lines += [f"pmag posts it with gh, signed in to GitHub as {way}."]
    else:
        lines += [
            "Your browser opens GitHub with this filled in. Sign in there and press Create."
        ]
        if not browser:
            lines += [
                f"To let pmag post it for you, run {LINK_GITHUB} in your own terminal."
            ]
    return made, "\n".join([*lines, f"To send it: {made.next}"])


def _post(made: Sending) -> str:
    unconfirmed = (
        f"The issue may exist already. Fix: look at {ISSUES} first. If it isn't there: "
        f"{_command(made.request, browser=True)}"
    )
    body = "\n".join(made.body)
    fields = ["--repo", REPOSITORY, "--title", made.title, "--body", body]
    try:
        printed = run_gh("issue", "create", *fields)
    except (ToolError, OSError) as error:
        raise UserError(f"{error}. {unconfirmed}") from None
    if not re.fullmatch(rf"{re.escape(ISSUES)}/\d+", printed):
        raise UserError(f"gh didn't print the new issue's link. {unconfirmed}")
    return printed


def _form_link(made: Sending) -> str:
    fields = {"title": made.title, "body": "\n".join(made.body)}
    link = f"{ISSUES}/new?{urlencode(fields, quote_via=quote)}"
    if len(link) > LINK_LENGTH:
        raise _needs_gh("The text is too long for a link", made)
    return link


def _open_form(made: Sending) -> None:
    if not open_page(_form_link(made)):
        raise _needs_gh("No browser could open", made)


def _needs_gh(problem: str, made: Sending) -> UserError:
    return UserError(
        f"{problem}. Fix: run {LINK_GITHUB} in your own terminal, then "
        f"{_command(made.request)}. If gh is signed in, check your internet connection"
    )
