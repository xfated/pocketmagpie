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
)
from pocketmagpie.tools import ToolError, open_page, run_gh

REPOSITORY = "github.com/xfated/pocketmagpie"
ISSUES = f"https://{REPOSITORY}/issues"
# GitHub answers 414 to long links.
LINK_LENGTH = 8000
TITLE_LENGTH = 70
BODY_WIDTH = 88
QUOTED_INDENT = "    "
LINK_GITHUB = "brew install gh && gh auth login"

_MEDIA = "|".join(sorted(suffix.removeprefix(".") for suffix in VIDEO | PHOTO | AUDIO))
# An issue is public, so text that points at the user's files or names a person's address
# is refused. A single `/word`, such as /scan, and `and/or` are not paths.
_PRIVATE = {
    "a file path": (
        r"~[\w.-]*/|(?<![\w.:/])/[^\s/]+/[^\s]|/(?:Users|Volumes|home|private)/"
        r"|(?<![\w.])\.\.?/\S|\b[A-Za-z]:\\|(?i:file:/)"
    ),
    "a media file name": rf"(?i)[^\s/]\.(?:{_MEDIA})(?![a-z0-9])",
    "a clip number": r"(?<![A-Za-z0-9])c\d{3,}(?:_w\d+)?(?![A-Za-z0-9])",
    "an e-mail address": r"[^\s@]+@[^\s@]+\.[A-Za-z]{2,}",
}


@dataclass
class Sending:
    request: int
    title: str
    body: list[str]
    sent: bool
    opened: bool
    issue: str | None
    next: str | None


def saved_message(number: int) -> str:
    command = f"send-request {number}"
    how = ask_user_to(command) if actor() == "claude" else f"pmag {command}"
    return (
        f"Saved as tool request {number}, only on this Mac. "
        f"To send it to the maker of PocketMagpie: {how}"
    )


def whereabouts(request: ToolRequest) -> str:
    if request.issue:
        return request.issue
    if request.opened:
        return "opened on GitHub, sent if you pressed Create there"
    return "only on this Mac"


def send_request(
    number: int, *, yes: bool, browser: bool, plain: bool
) -> tuple[Sending, str]:
    refuse_claude(
        "Only a person sends a tool request. "
        f"Fix: {ask_user_to(f'send-request {number}')}."
    )
    with changed_requests() as requests:
        request = numbered_request(requests, number)
        if request.issue:
            made = _sending(request)
            return made, f"Tool request {number} is already sent: {request.issue}"
        _refuse_private(request)
        if not yes:
            return _preview(request, browser=browser, plain=plain)
        if not request.shown:
            raise UserError(
                "Read what would be sent first. "
                f"Fix: {_command(number, browser=browser)}"
            )
        if not browser and _account():
            request.issue = _post(number, _sending(request))
            return _sending(request), f"Sent: {request.issue}"
        _open_form(number, _sending(request))
        request.opened = datetime.now().astimezone()
        return _sending(request, opened=True), (
            f"Opened tool request {number} on GitHub. Nothing is sent until you sign in "
            "and press Create there."
        )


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


def _indented(text: str) -> list[str]:
    # A code block, so that a name, a number, a link or HTML in the text, which may come
    # from footage, does nothing on GitHub.
    return textwrap.wrap(
        text.strip(),
        BODY_WIDTH,
        initial_indent=QUOTED_INDENT,
        subsequent_indent=QUOTED_INDENT,
        break_long_words=False,
        break_on_hyphens=False,
    )


def _sending(request: ToolRequest, *, opened: bool = False) -> Sending:
    what = request.what.strip()
    if len(what) > TITLE_LENGTH:
        what = what[: TITLE_LENGTH - 1] + "…"
    body = ["**What it must do**", "", *_indented(request.what), ""]
    body += ["**Why**", "", *_indented(request.why), ""]
    if request.skill:
        body += [f"A change to the `{request.skill}` editor skill.", ""]
    body += [
        "Sent from PocketMagpie. Whoever wants to build it finds the steps at",
        f"https://{REPOSITORY}#contributing",
    ]
    return Sending(
        request=request.id,
        title=f"Tool request: {what}",
        body=body,
        sent=request.issue is not None,
        opened=opened,
        issue=request.issue,
        next=None,
    )


def _account() -> str | None:
    try:
        return run_gh("api", "--hostname", "github.com", "user", "--jq", ".login")
    except (ToolError, OSError):
        return None


def _preview(
    request: ToolRequest, *, browser: bool, plain: bool
) -> tuple[Sending, str]:
    made = _sending(request)
    made.next = _command(request.id, yes=True, browser=browser)
    account = None if browser else _account()
    if account:
        how = [f"pmag posts it with gh, signed in to GitHub as {account}."]
    else:
        opens = "Your browser opens GitHub with this filled in."
        how = [f"{opens} Sign in there and press Create."]
        if not browser:
            how.append(
                f"To let pmag post it for you, run {LINK_GITHUB} in your own terminal."
            )
    lines = ["Title:", "", QUOTED_INDENT + made.title, "", *made.body, ""]
    lines += [
        "Nothing is sent yet. The issue will be public, under your GitHub name.",
        *how,
        f"To send it: {made.next}",
    ]
    if plain:
        request.shown = datetime.now().astimezone()
    return made, "\n".join(lines)


def _post(number: int, made: Sending) -> str:
    unconfirmed = (
        f"The issue may exist already. Fix: look at {ISSUES} first. If it isn't there: "
        f"{_command(number, yes=True, browser=True)}"
    )
    try:
        printed = run_gh(
            "issue",
            "create",
            "--repo",
            REPOSITORY,
            "--title",
            made.title,
            "--body",
            "\n".join(made.body),
        )
    except (ToolError, OSError) as error:
        raise UserError(f"{error}. {unconfirmed}") from None
    if not re.fullmatch(rf"{re.escape(ISSUES)}/\d+", printed):
        raise UserError(f"gh didn't print the new issue's link. {unconfirmed}")
    return printed


def _open_form(number: int, made: Sending) -> None:
    fields = {"title": made.title, "body": "\n".join(made.body)}
    url = f"{ISSUES}/new?{urlencode(fields, quote_via=quote)}"
    again = _command(number, yes=True)
    if len(url) > LINK_LENGTH:
        raise UserError(
            "The text is too long for a link. "
            f"Fix: run {LINK_GITHUB} in your own terminal, then {again}"
        )
    if not open_page(url):
        raise UserError(
            "No browser could open. "
            f"Fix: run {LINK_GITHUB} in your own terminal, then {again}"
        )
