---
name: review-design-details
description: Test every screen, button and state of a UI change, on phone and computer. Use on every UI change before the user sees it or it goes live, beside review-design-big-picture.
argument-hint: "what to test, and where it is"
context: fork
background: false
model: sonnet
---

# Review the details of a design

**Goal:** everything on the screen works, in every state, for everyone.

**Task:** $ARGUMENTS

You didn't make it, and someone else judges the big picture. Open it in a real browser, on a phone's size and on a
computer's. Change nothing.

1. List every screen, button, link, field and state that the change can reach. This list is your plan.
2. Try each one, and keep a picture of what is wrong:
   - **States:** empty, one, many, loading, failed, offline, finished, signed out, no longer allowed
   - **Buttons:** once, twice quickly, while something is running, with Back and reload in between
   - **Text:** very long names, no name, other alphabets, 200% text size
   - **Sizes:** a small phone, a large phone, a tablet, a computer. Nothing is cut off, overlaps or scrolls sideways
   - **Everyone:** only the keyboard, names for screen readers, contrast of at least 4.5 to 1, targets of 44 pixels, less motion when asked
3. Look at the console and the network for errors.

## Report

The list with a result for each. Then the faults, worst first: the steps to see it, what happens, what should
happen. Name what you couldn't try, such as a real phone. If there is nothing, write "No findings" under the list.
