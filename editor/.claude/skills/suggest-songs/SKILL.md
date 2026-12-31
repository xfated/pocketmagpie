---
name: suggest-songs
description: Suggest songs the user doesn't have yet, by what a song is about, its lyrics, or what is trending, with a web search. Use when the user asks which song would suit the video, or has no song.
---

# Suggest songs

## 1. Know what the video needs

Read `pmag brief --json` and `pmag taste --topic sound --json`, and `pmag notes list --json` if the clips are
studied. Work out the feeling, what the video is about, how it should build, and its length. If the
user named a song they like, it shows the taste: look for its kind. Follow a note with `video_types` only when this video is of that kind.

Run `pmag recommend "<words>" --songs --json` and `pmag songs used --json` first. A kept or used
song that fits goes in the list too.

## 2. Search

Search the web a few times, from different sides:

- **What it is about:** "songs about leaving home with someone you love".
- **Lyrics:** "songs with lyrics about the sea and freedom".
- **Trending:** "trending travel songs TikTok" with this month and year (`date` is refused, so
  take the date you were given, or leave it out and look at the dates of the results).

Then search each song you mean to suggest by its name and artist, to check that it exists, who
made it and what it is about.

A search leaves this Mac, so use only general words: mood, theme, kind of music. Apart from song
and artist names, a search never holds a person's name, a file name, or words quoted from the
notes or the brief. It names a place, such as a country, city or landmark, only when the user
named it in this chat, never one read from a clip or note. You can't open pages: work from what
the search gives.

## 3. Suggest

Give 3 to 5 songs, your first choice first, and say why it is first. For each one, a line with:

- the song and the artist
- what it is about, and the scenes of this video it suits
- which part to use, such as the last chorus
- "trending" only if a dated result from the last weeks says so

You have not heard these songs. Say what you read and what you know, and call the rest a guess.
Quote at most one short line of lyrics, and only when a result shows it. If two songs could
follow each other, suggest the pair: after both are kept, the music-mixer skill makes one track of them.

## 4. Get the song

No command downloads songs. The user can record one, such as from TikTok, with nobody talking over
it and at least as long as the video, and put the file in the open folder. A video is fine:
`pmag song <file> --json` takes its sound. Then go on with `kept.proposed` as pmag-driver's songs-and-sounds.md says.
The next scan also reads a video recording as a clip: leave it out with
`pmag set exclude_clips=<ids>`, with the ids already there.

When the user likes or turns down a song for a reason that carries over, keep it with the taste
skill, `--topic sound`.
