# Record Collection widget

Connects the record player to a record collection you keep in [Coda](https://coda.io) (Superhuman Docs). Each song the `now-playing` widget is told about is matched to the record it is on, logged to Coda, and counted toward that record's plays.

This is a niche widget: it only makes sense if you have a turntable feeding `now-playing` (for example through [record-pi](https://github.com/allaboutduncan/record-pi)) and a collection in Coda laid out as described here.

## What you need

1. Foreground with the `now-playing` widget placed and something posting `track` events to it.
2. A Coda doc with a **Records** table and a **Songs Played** table (below).
3. A Coda API token.

## Getting your collection into Coda

**Recommended: the [Discogs Collection Sync Pack](https://coda.io/packs/discogs-collection-sync-56765).** It is a Coda Pack that brings a [Discogs](https://www.discogs.com) collection into your doc as a table that refreshes by itself, with the track list, cover and Discogs release id this widget relies on. If your records are on Discogs, start there and you will not have to type a track list by hand.

1. Install the Pack in your doc and connect it with a Discogs personal access token (Discogs: Settings, Developers, Generate new token).
2. Add its **Collection** table to a page. In the table's sync options turn on **Include Track Details**. Without it the track list stays empty and no song can be matched. It makes one extra request per record, so the first sync of a large collection is slow.
3. Add the columns the Pack does not show by default: **Tracklist** and **Release Id** (Add column, then pick them from the Release).
4. Add `Plays` and `Last Played` from [the three formulas](#the-three-formulas).
5. In the widget's settings, set `records_table` to `Collection`.

That is all the table needs. The widget reads the Pack's own columns (`Title`, `Artist`, `Tracklist`, `Cover Image`, `Release Id`) as they are, however Coda spells them. In the formulas below, write `Collection` wherever they say `Records`, and `[Release Id]` for the Records table's `[Discogs ID]`; the Songs Played table keeps its own `Discogs ID` column. With the Pack the `Record` formula is:

```
Collection.Filter([Release Id].ToText() = thisRow.[Discogs ID].ToText() AND thisRow.[Discogs ID].ToText().IsNotBlank()).First()
```

Sync refreshes never touch the columns you added. A column you add under the widget's own name (`Album`, `Track List`, `Cover`, `Discogs ID`) is used ahead of the Pack's when it is filled in, which is how to correct one record's track list by hand.

**Not using the Pack?** Any table works. The widget finds columns **by name**, so they must be named as below. If your table names one differently, add a formula column with the expected name that returns the other column.

## The Records table

One row per record. The widget only reads this table.

| Column | Type | What the widget does with it |
| --- | --- | --- |
| `Album` | Text | The record's name. Shown on the card and compared with the album a song was identified from. |
| `Artist` | Text or select list | Compared with the song's artist. `Various`, `Various Artists`, `Unknown Artist` and `Soundtrack` mark a compilation, which is matched by song title alone. A trailing Discogs number, as in `John Williams (4)`, is ignored. |
| `Track List` | Text | One track per line, in the form `A1: Title (3:10)`. See below. |
| `Cover` | Image | Shown on the card. Must be an `https://` address the screen's browser can load. Optional. |
| `Discogs ID` | Text or number | The key: anything unique to the record. Written to each song row so Coda can link the two. The column's name is the `key_column` setting. |
| `Plays` | Formula | Read for the card. See [formulas](#the-three-formulas). |
| `Last Played` | Formula | Read for the card. |

Other columns are ignored.

### Track list format

```
A1: Opening Number (3:10)
A2: Second Song (4:02)
B1: Flip Side (5:00)
B2: The Closer ()
```

- The part before the colon is the position (side and track). It is optional: a line with no position is still a track. The record on screen draws one groove band for each track on the playing side (the positions that share its letters, such as `A1` to `A6`) and lights the one playing; with no position it draws plain grooves.
- The length in brackets at the end is optional and may be empty.
- A line that starts with a colon, such as `: Disc One ()`, is a heading and is skipped.
- Titles are compared loosely: case, accents, punctuation, a leading "The", anything in brackets and tails such as "- Remastered 2011" are ignored.

A record with an empty track list can never be matched.

## The Songs Played table

One row per song heard. The widget only adds rows here; it never edits or deletes them. Create these columns:

| Column | Type | Filled with |
| --- | --- | --- |
| `Title` | Text | The song. Make this the display column. |
| `Played At` | Date and time | When the song was identified, in the Foreground server's time zone. When Now Playing guessed the song at the gap before it and the recognizer then agreed, when the song began. |
| `Artist` | Text | The song's artist as identified. |
| `Album` | Text | The album the song was identified from. This is often not the record you played: a compilation, a reissue, a single. |
| `Discogs ID` | Text | The matched record's key, or empty when the song is on none of your records. Named by `key_column`. |
| `Position` | Text | Where the song sits on the record, such as `A2`. |
| `New Play` | Checkbox | Ticked on the one song that completes a play of its record. |
| `Seconds` | Number | The song's length in seconds, or empty when none was found. Optional. Named by `length_column`. |
| `Record` | Formula | See below. |

### Song lengths

Each row's `Seconds` comes from, in order:

1. The matched record's `Track List`: the length in brackets on the song's line, such as `(3:10)`.
2. A `duration` (seconds) posted with the `track` event, for capture devices that know it.
3. [LRCLIB](https://lrclib.net), a free lyrics database that needs no key: the length it gives for the title and artist, from the same album when it has one. It is asked once per song. Turn `look_up_lengths` off to send it nothing.

When none gives a length, the cell stays empty. Make `Seconds` a Number column. Time listened is then a formula over the table, for example hours in the last 7 days:

```
[Songs Played].Filter([Played At] >= Today() - 7).Seconds.Sum() / 3600
```

Without a `Seconds` column songs are still logged, only without their length; the widget tries the column again each time it reads the collection, every 10 minutes. Rows logged before this column existed have no length.

## The three formulas

Coda does the counting, so the figures can always be traced to rows in the log.

| Table | Column | Formula |
| --- | --- | --- |
| Songs Played | `Record` | `Records.Filter([Discogs ID].ToText() = thisRow.[Discogs ID].ToText() AND thisRow.[Discogs ID].ToText().IsNotBlank()).First()` |
| Records | `Plays` | `[Songs Played].Filter(Record = thisRow AND [New Play]).Count()` |
| Records | `Last Played` | `[Songs Played].Filter(Record = thisRow).[Played At].Max()` |

`ToText()` is there because Discogs ids are often stored as numbers on one side and text on the other. Set `Plays` to a whole number. `Last Played` can be shown as a date: Coda still hands the widget the time of the last song, which is what orders the records played on one day. If the column drops the time, the songs this Foreground logged order them instead.

To correct history, edit the log: untick `New Play`, or delete a row, and the record's figures follow.

## The API token

In Coda, open your account settings, find API settings, and generate a token. It can be restricted to the one doc; it needs to read the Records table and write to Songs Played.

The token is stored in Foreground's `foreground.yaml` in plain text, stays on the server, and is never sent to the screen.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `api_token` | | The Coda API token |
| `doc` | | The doc's address from the browser, or just its id |
| `records_table` | `Records` | Name of the records table |
| `songs_table` | `Songs Played` | Name of the songs table |
| `key_column` | `Discogs ID` | The column both tables share |
| `length_column` | `Seconds` | The songs table's column for each song's length in seconds |
| `look_up_lengths` | on | Ask LRCLIB for a length the track list does not give |
| `session_hours` | `3` | A record heard again within this many hours is the same play |
| `songs_for_play` | `2` | Different songs from a record that must be heard before the play counts |
| `show` | `5` | Records in each list on the card |

If you rename a table in Coda, change the matching setting. The Coda formulas above refer to the tables by name too.

## How it decides

**Which record a song is on**

1. Every record with a track of that title is a candidate.
2. A record by the song's artist beats a compilation.
3. If several remain: the record already playing (heard in the last 30 minutes) wins, then the one whose `Album` matches the album the song was identified from.
4. Two rows for the same album count as one, and the first is used.
5. Otherwise the song is logged with no record. It is better to leave a link empty than to guess.

**When a song is logged.** A song must stay on show for 40 seconds first. A first guess that is corrected within seconds is dropped and never reaches Coda. The same song announced again within 10 minutes is the same play of it.

**The next song on the side.** Now Playing asks this widget (`GET /api/widgets/collection/next?title=&artist=&album=`) which record a song is on and what follows it on the same side, with each song's length from the track list, so it can show the next song as soon as it starts. Sides are the letters of the positions (`B` in `B2`); the last song of a side has nothing after it. Guessed songs are never logged until the recognizer names them. See [Guessing the next song](../../../README.md#guessing-the-next-song).

**What counts as a play.** One play is one sitting with a record. The song that brings the count of different songs heard from a record to `songs_for_play` gets `New Play`. The record cannot be counted again until it has gone unheard for `session_hours`. Both sides in an evening are one play; the same record tomorrow is another. A record with fewer tracks than `songs_for_play` needs only as many as it has.

**When Coda cannot be reached.** Songs are kept in `data/collection/plays.sqlite3` and sent in order once Coda answers. The card says how many are waiting.

## On screen

- **A record from the collection is playing:** its cover, the song and its position, the play count and when it was last played before this sitting.
- **Otherwise:** the most recently played records, newest first (one row per record, however many of its songs were heard), and the most played as well when fullscreen.

The widget never takes the screen by itself. Counts appear on the card at once; Coda's own figures take over when the collection is next read, every 10 minutes.

## Checking it works

Open `http://<foreground>/api/widgets/collection/state` in a browser:

| You see | It means |
| --- | --- |
| `"configured": false` | The token or doc is not saved in the widget's settings |
| `"error": "Coda answered 401..."` | The token is wrong or cannot see the doc |
| `"error": "Coda answered 404..."` | The doc id or a table name is wrong |
| `"records": 0` with no error | The Records table is empty, or has no `Album` column |
| `"records"` is your collection's size | It is reading the collection correctly |
| `"waiting"` above 0 and staying there | Songs are stored but Coda is not accepting them; `error` says why |

If songs are logged but never linked to a record, check that the song's title appears in that record's `Track List` and that the `Artist` matches, then check the `Record` formula.
