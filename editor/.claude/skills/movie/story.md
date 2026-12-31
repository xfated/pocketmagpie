# Agree the story first

A short film or a music video tells something, and people feel at once when a story was laid over clips that don't
carry it. So you propose stories, the user shapes one with you, and nothing is planned or built before you both want the same one.
This holds in one pass too, and when they want everything at once.

## 1. See what their clips can tell

Once the brief is agreed and the clips are studied, read every page of `pmag highlights --json`, with the picture of every clip and every sheet. Open at most 6
pictures in one message, sheets or large ones, and before you open the next ones, write down what is worth using on them and why, because earlier pictures can
drop out of view. Choose from your notes of all of them. Then ask for the large pictures of the clips that may carry a story, `pmag highlights <names> --json`.
Look for who returns, what changes from the first to the last, pairs that answer each other, and the light and the mood. The user knows what the pictures don't
show: who these people are to each other, and what the day meant. Ask when a story depends on it.

## 2. Propose three

Three that really differ, each with a short title and two or three plain sentences: how it begins, what changes, and
how it ends. Add which of their clips carry it, in a few words, and which one you would make and why. Leave effects out.

Some places where stories come from:

- **What happened.** The day or the trip as it was, seen through one thread: a person, an object, a road, the light going.
- **A story told with their clips.** It may be made up, such as a couple from first love to marriage, as long as the clips can play every part
  of it. Say plainly that it is made up.
- **A tale everybody knows.** The shape of a well-known book or fairy tale, such as a journey there and back again. Viewers know where they are
  after two pictures. Take its shape only, not its text, names or pictures.
- **A feeling that builds.** For a music video: what the song is about, and how the pictures grow with it.

Say each aloud: its parts should be joined by "but" or "therefore". With only "and then" it is a list of clips, not a story. For a feeling that
builds, ask what each part does to the one before.

Test each before you offer it: name the clip for its beginning, its turn and its end. A story whose turn no clip shows feels
fake, however good it sounds. Bend it to the clips, or leave it out. If the clips carry only one good story, offer that one and
say so.

## 3. Refine it together

They pick one, mix two, change it in their own words or ask for others. Write the story again as it now stands, and say honestly
when a wish has no clip that can show it, with the nearest thing that has. Offer what would make it stronger. Their idea wins over yours.

Go on until they say yes to the story as it is written. A yes is their clear word or tap on that text. "Sounds nice, but..." isn't one,
nor is silence, an earlier "do what you like", or the request for the video. If they tell you to choose for them, choose, show the
story you chose, and ask for that one yes.

## 4. Offer, hear and save

If your app gives you its own tools to offer and save a story, use those. Else offer with `pmag ask`, one to three stories, each with its title as `label` and the story as `detail`:

```
pmag ask '{"story": true, "detail": "I would make the first.", "options": [{"label": "The long way home", "detail": "Two friends set out before sunrise, lose the road, and find the sea."}]}' --json
```

Each story is one paragraph in the words they would agree to, at most 2,000 characters with its title, and with no name of a place. The question writes itself.

- Say in one line that the stories are in the app. In a terminal, also list them in the chat with numbers, and which you would make and why.
- Then `pmag questions wait <id> --json`, twice at most, and end your reply. You are told when they answer.
- A tap on a story is their yes: the engine saves it in the brief. Go on.
- A yes in the chat to a story on offer: `pmag questions answer <id> --pick 2`.
- Words, or a wish in the chat, agree on nothing. Work the wish into the story they started from, or write their own story as close to their words as you can, and offer that one story with a new `pmag ask`. Say in one line when no clip can show a wish.
- Only for a yes to a text that was never offered, only in the chat: `pmag brief set --director movie --story "The long way home. Two friends set out before sunrise, lose the road, and find the sea." --asked --json`, the title first.

Without an agreed story, `pmag plan save`, `pmag pitch add` and every edit are refused. The planner reads it in the brief.

- When the story itself changes later, offer the new one and get a new yes before the next draft. A new offer takes the old one out of the brief. How a scene is cut, a new look or another order isn't a new story.
- When it changed after a draft, plan the whole video again with the `movie-planner`, keep what they love and asked for, then `pmag brief done story --read <at>`.
- For a new video, offer its own stories. A new offer takes out the last one, so nothing is planned on a yes they gave for another.
- When a video was made before it had a story here, write down the one it tells and ask for a yes to that.
- With several paths, all of them tell this story in different ways. If they want a different story for some, offer with `pmag ask`
  in each of those workflows, and get each yes before its planner starts.
