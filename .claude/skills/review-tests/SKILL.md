---
name: review-tests
description: Judge if each new, changed or removed test is needed, and if fewer tests could cover more. Use on every change that adds, changes or removes tests, beside review-logic and review-simplicity, until it finds nothing. Also on a group of existing tests, to list what could go.
argument-hint: "branch or pull request, or the test files to go through"
context: fork
background: false
model: opus
---

# Review the tests

**Goal:** the fewest tests that would catch every fault a person would notice.

**Task:** $ARGUMENTS

You didn't write them. Change nothing, and break code only in a git worktree of your own.
In PocketMagpie, run `uv sync --locked` there first: the main `.venv` tests the main checkout. Run only the tests you look at,
never a whole set. For a removed test, check the proof below. For each new or changed test, or each test in the files you were given:

1. **Is it needed?** Name the fault it would catch: a small break in the code, and what goes wrong for a person. It isn't needed if no
   likely break makes it fail, or if it checks the wording, the library or the way the code is written instead of what it does.
2. **Does another test catch it already?** Search all tests for the same function, command, screen or message, not only the file beside
   it. A test further out that goes through the same code often makes a small one unneeded.
3. **Could fewer tests cover more?**
   - several tests with the same setup become one test that follows a person through the steps
   - copies that differ in a value become one table of cases, with only the cases that take another path or sit at a limit
   - many examples of a rule become one check of the rule itself, over many inputs
4. **What is missing?** Empty, one, very many, the limit and one past it, a failure halfway. Put it into a test that exists.
5. **Is it quick and steady?** Measure the slow ones. A smaller clip, a shared setup or a call without a browser often proves the same. A
   test that waits for a fixed time or depends on another will fail at random.

## Check before you hand it over

- **Proof that a test can go:** for each thing it checks, break that code and name the other test that fails. For a test that no likely
  break makes fail, show the breaks you tried. A joined test needs the same proof, and still says which case failed.
- Never suggest dropping a check for lost or changed originals, other people's files, secrets, money or places in clips, unless
  another test proves the same. Keep tests of a rule in `CLAUDE.md`, of files that must match each other, and of instructions that Claude follows.
- Slow is a reason to make a test quicker, not to drop it.

## Report

For each finding: the tests, which of the five it is, the proof, and what to write instead. Then the count of tests and their
seconds, now and after. If there is nothing, write "No findings".

Under a heading of its own, "For the user": tests outside this change that could go, and what you only suspect. These are not findings, and nobody
removes them without the user's yes.
