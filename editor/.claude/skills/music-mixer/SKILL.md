---
name: music-mixer
description: Mix two or more songs into one track that suits the video and sounds like one piece - choose which part of which song plays when, how one hands over to the next, and when one's voice sings over another's band. Use when the user picked several songs, asks for a mashup, a medley or a blend, or says that a mix is messy, crowded, abrupt or dull.
---

# Music mixer

**Goal:** someone who knows both songs smiles when the second one arrives, and someone who knows neither thinks
that it is one track.

Arrange as if you were writing a new song out of parts of others. This page says what listeners notice and why.
The numbers show the scale of things, and the songs in front of you decide. The commands and the layers they
take are in pmag-driver's `songs-and-sounds.md`: read it too.

A track that is only talk is laid over the finished mix, not mixed into it: see build-edit's `voiceover.md`.

You can't hear. What stands in for ears: the words with their times, the `changes` of each song, how alike two
places are, the checks on the finished mix, and the user, who can listen.

## 1. Know the songs

For each: `pmag songs lyrics <name>`, then `pmag song --kept <name> --json`. In `changes`, `low` is bass and
kick, `mid` is voices and chords, `high` is cymbals and brightness; a jump in `level` is a section starting or
falling away. `bands` says for each bar if it is one of the quiet, middle or loud ones, and `no_beats` near the
end is often the last note ringing. For each song, write down:

- **The part people know**: usually the chorus or its title line, sometimes a riff before anyone sings.
- **Its phrases**: the seconds where a sung line starts and where there is a breath. Most songs move in groups
  of 4 or 8 bars.
- **How full it is**: a bare verse has room for a guest, and a full chorus has none.
- **What it is good at**: one has the drums, the other the voice or the tune. Songs that do different jobs give
  a reason to be together. Two that do the same thing, equally full, crowd each other.

Then the pair. `pmag songs match` tells how far apart they are. Its best places are often near a song's end:
with `--leave START-END` and `--enter START-END` you ask about a stretch around the breath you chose. Its
`leave` and `enter`, and nearly always `start` in `pmag songs over`, are first beats of bars.

- **Speed.** Songs stretched by a few percent sound untouched, and by 8 % or more a singer starts to sound
  hurried or sleepy. Drums and plain chords bear more than voices. Meeting in the middle shares the harm; when
  that is too much for both, spare the voice that is heard longest. A song's speed can also move by itself,
  often between a free intro and the verse. One layer across both drifts off the beat, and a new layer at the
  verse holds. `tempo_change` in the finished mix is what each stretch really got.
- **Key.** Notes that belong to different keys rub against each other, and a tune over the wrong chords is what
  makes a mix sound like a mistake. It matters while both play notes. One after the other, on a clean cut, a new
  key can even lift the energy. Keys 5 or 7 semitones apart are neighbours that share all notes but one, so one
  can follow the other without a jolt, and a band moved by that much can give way to its own song. Drums and
  speech have no key.
- **Pitch.** A sung voice moved by 2 semitones or more starts to belong to someone else (people heard 3 lower as
  "deeper"). So let the band come to the voice.
- **Feel.** A swung song over a straight one stumbles even when every beat lines up. No check sees it: judge it
  from what you know of the songs.

## 2. One idea

Before any layer, say in one sentence what this mix does that neither song does alone, such as "the slow song's
voice grows over the fast one's drums, and then the fast one takes over". A mix without such a sentence is a
playlist with short songs.

**Follow the video.** A change of song is the biggest thing that happens in a soundtrack, so people feel that
the story turned there. Put it where something turns in the clips: another place, day into night, the quiet
before the jump. If nothing turns, a small handover suits better than a big one. Words count as well: a line
that fits what is seen is worth more than a famous line that doesn't. When the shots aren't planned yet, make
the mix's turns clear, and the cut can use them.

**Do the sum early.** A video of 30 seconds at 138 bpm is 69 beats, or 17 bars: two to four sections, so perhaps
two ideas, not six. A listener needs a phrase or two to settle into a song. Change before that, and it sounds
like someone skipping through a phone, which only suits a video about exactly that.

**Give it a shape.** Ears tire of a level that never moves, and if everything peaks, nothing does. One shape
that works: start with something that catches, leave room, build, one real peak, then an ending. The strongest
meeting of the two songs makes a good peak, often in the last third. Something that returns, such as the first
song's hook, makes parts feel like one piece.

Ways to put two songs together, from safest to boldest:

| Way | Why it works | Suits |
| -- | -- | -- |
| One after the other, in a breath between lines | nothing clashes, since they hardly meet | keys or feel far apart |
| The next song's drums or riff under the last line, then all of it | the ear is told what comes | a build |
| Bass and drums change hands on the first beat of a phrase, the rest follows | the floor changes, and few notice how | two full songs of one speed |
| One song's voice over the other's band | the familiar in a new light | chords agree (`songs over` says `fits`) |
| Growing from below: its drums under the first song, then its band, then its singer | each step is small, and the last feels due | a build over 8 to 16 bars |
| Taking turns: a line of one, an answer of the other | a conversation | short phrases about one subject |
| A hard stop, a beat of nothing, then the other from its strongest bar | surprise | a turn in the story, once |

## 3. Lay it out, then ask what each moment is for

- **One lead at a time.** People follow one line of words. Two singers with different words turn both into
  noise. "Ooh" and "aah", or a short hook that was heard alone before, can sit under a singer, because nobody
  needs to follow them.
- **One bass at a time.** Two basslines, or two kicks, blur into mud even when they are in time and in key. When
  whole songs overlap for more than a beat or two, leave out one's `bass` and `drums` stems (give its `voice`
  and `rest`) until it takes over.
- **Arrive on a phrase.** The body counts along, and `mix` only moves `start` to the nearest beat, so check that
  it is the first of a bar: a song that enters on the first beat of a 4- or 8-bar group sounds meant, and one
  bar early sounds like a slip, with every beat in time.
- **Let a singer finish.** A cut word is the first thing anyone notices. Take the pick-up too: the little words
  before the first strong beat belong to the line (`lead_in`). When a line has no breath where you need the end,
  end a beat or two earlier, in the breath before.
- **Let the last note ring** (`tail`, a fade of a beat or so) when the next part leaves room for it. A sound
  that stops dead shows the scissors, unless the stop is the point.
- **Fewer parts, chosen well.** One strong thing from each song sounds bigger than everything at once. If a
  layer can go and nobody misses it, it was in the way.
- **Come back to something whole.** A voice alone on a borrowed band feels thinner than a finished record, so
  its own full song returning is a natural lift.
- **Tease.** A phrase of the second song, heard early and then taken away, makes its real arrival feel earned.
- **End on purpose.** A song's own last note, or its chorus closing on a strong beat, lets the video end. A long
  fade sounds as if the time ran out. It can suit a picture that fades too.

**Levels.** Words that must be strained for are lost on a phone. The tool makes a borrowed band as loud as the
voice's own band was, which is a good start: a dense band may need 1 or 2 dB less, a bare one can stay. Judge a
full song after a thin part by the jump, not by the number: 1 or 2 dB up feels like an arrival, and much more
makes people reach for the volume.

**What the tool can't do:** no filter, echo, reverb or ducking, and no volume that moves inside a layer except
its fades. Stems do much of a filter's work (take the bass away, bring it back). For a change of level, cut one
layer into two at a phrase. If a mix truly needs the rest, choose another way from the table instead of
pretending.

## 4. Make two or three, and compare

A stretch is split only once, so a second version that reuses the same stretches costs seconds. New ones take 3
to 5 seconds for each second of voice or band. Change the idea, not a number: who sings first, whether they
overlap at all, where the turn is. Include one simple version. If the clever one isn't clearly better, take the
simple one: nobody hears the effort.

Then for each, take the mix with `pmag song --kept <mix>`, the chosen one last, because it becomes the song of
the video. Read:

1. **`warnings` and `checks`** of `songs mix`. Each one is either meant, and you can say why, or repaired.
   `cut_words` and `sung_over` are nearly always heard. Without lyrics both are null, and a whole song can be
   cut mid-word unseen. Then lay that part as two layers with the same edges, `voice` and `music`: a voice cut
   while singing is named from the sound itself. A layer without drums may be called off the beat just because
   its beat is hard to hear. Try the same stretch with its drums to tell.
2. **`levels`** of `songs mix`, and `changes`. Does the loudness follow the shape you wanted? A jump that you
   didn't plan is a seam. `changes` shows only the strongest, so a turn may be missing there and still be plain
   to hear.
3. **Your list of moments**: every phrase has one lead, one bass and a reason. Read the words in order, as a
   stranger would hear them.
4. **Against the video**: its length, its turns, its end.

Songs that don't go together are an answer too. Say so, and use the one that suits the video best, or let them
follow each other with a clean break.

Tell the user in a line or two what the mix does and where to listen, in seconds: "at 0:14 the second song's
drums come in under the first one's last line". Ask what they hear there. When they say what is wrong, find the
reason behind it here and repair that one thing. If it is about how they like music, keep it with the taste
skill, `--topic sound`.
