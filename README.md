# Foreground

A self-hosted display for an always-on screen. Foreground shows a grid of widget cards, and any widget can take the whole screen when something relevant happens: a record starts playing, a meeting begins, a schedule fires. When it is done, the grid comes back.

It runs as one Docker container. Widgets are folders, so you can add your own.

- **Display page** at `/`, for the TV or monitor.
- **Control page** at `/control`, for a phone or computer on the same network.
- **Thirteen built-in widgets:** clock, weather, stocks, calendar, cameras, Spotify, Last.fm, Jellyfin, now playing, focus, web page (iframe), stream and slideshow, and more such as Claude usage, lights and a visualizer.
- **Three themes** (Dusk, Instrument, Marquee), each in dark and light, plus a `custom.css` for your own styling.

## Quick start

You need Docker with Compose.

```bash
git clone https://github.com/allaboutduncan/foreground.git
cd foreground
docker compose up -d --build
```

Then open:

- `http://<server-ip>:8080/` on the screen
- `http://<server-ip>:8080/control` on your phone
- `http://<server-ip>:8080/settings` to choose and set up your widgets

On the first start, Foreground copies an example `foreground.yaml` and `custom.css` into `./config`. The settings page edits `foreground.yaml` for you and applies changes at once. If you edit the files by hand, restart the container to apply changes:

```bash
docker compose restart
```

### Folders

| Folder | What lives there |
| --- | --- |
| `./config` | `foreground.yaml` (layout and settings) and `custom.css` (your styles) |
| `./widgets` | Widgets you add. Each is one folder. |
| `./data` | Per-widget storage, such as play history and slideshow images |

### Choosing a theme

Foreground has three themes. Each one comes in a dark and a light version.

| Theme | Look |
| --- | --- |
| **Dusk** (default) | Soft, deeply rounded cards on a blue-grey ground with one warm accent. Calm, for a living room. |
| **Instrument** | Hairline panels with labelled header strips and monospaced numerals. Reads like equipment. |
| **Marquee** | Square blocks, tight gaps and big condensed capitals. Loud, readable from across a room. |

Pick the **Theme** and the **Appearance** (Dark, Light or Auto) on the settings page at `/settings`. The page previews your choice, and Save applies it to the display at once. Auto follows the light or dark preference of the browser showing the page.

You can also set them without the page:

- In `config/foreground.yaml`: `theme: instrument` and `appearance: light`.
- For a fresh install, in `docker-compose.yml`: `FOREGROUND_THEME` and `FOREGROUND_APPEARANCE`.

The file wins over the environment variables. The defaults are `dusk` and `dark`.

Older configs that say `theme: dark`, `theme: light` or `theme: auto` still work: the value is read as the appearance.

The themes bundle their own fonts, so the display needs no internet access.

### Set your time zone

Set `TZ` in `docker-compose.yml` to your time zone, for example `America/Chicago`. Widgets that take the screen on a schedule use it. It defaults to `UTC`. The clock widget is not affected, because it uses the time zone of the browser showing the display.

### Change the event token

`EVENT_TOKEN` in `docker-compose.yml` is the password outside devices use to post events. Change it from `change-me`. If it is unset, the event API is switched off and everything else still works.

## The settings page

Open `http://<server-ip>:8080/settings`. The page lists **Look** (theme and appearance), **Grid** (columns and rows), **Home Assistant** (the connection widgets share) and each widget in use, with where it shows. Pick a row to open it. On a wide screen it opens beside the list; on a phone it takes the list's place, and **Back** returns.

A widget's panel has:

- **Where it shows.** *On the grid* gives it a card on the display, and *Full screen only* keeps it off the grid but lets it take the screen.
- **Position.** Column, row, width and height, in grid cells. The small picture shows the layout, and marks widgets that overlap or fall outside the grid; so does the list. Click a widget in the picture to open it.
- **Its settings.** For example the clock's time zone and 12 or 24-hour time, the weather's ZIP code, the calendars to show, and the address a web page widget shows.
- **Remove** takes the widget out of use and keeps its settings for later.

**Home Assistant** takes the address of your Home Assistant and a long-lived access token (in Home Assistant: your profile, Security, Long-lived access tokens). **Test connection** tries them before you save. The token is stored in `foreground.yaml` and is never shown again or sent to a page; leave the box empty to keep it. If you change the address, enter the token again.

**Schedule** sets the times the screen sleeps, and what it shows while asleep: Black, Logo or Starfield. **Preview** opens that screen in a new tab. See [Sleep schedule](#sleep-schedule).

**Fan** switches a Raspberry Pi's fan by temperature: the GPIO pin of its control wire, the temperatures it starts and stops at, and whether temperatures are in °C or °F. See [Raspberry Pi temperature and fan](#raspberry-pi-temperature-and-fan).

**Add widget**, at the end of the list, offers every installed widget that is not in use, and another of those that make sense more than once, such as Web page and Weather. A widget you removed comes back with its settings, where it was.

**Save** checks everything first. If something is wrong nothing is saved and the problems are listed. Otherwise `foreground.yaml` is rewritten and open display and control pages update by themselves. No restart is needed.

The first time you save, your hand-written file is kept as `config/foreground.yaml.bak`, because the rewritten file does not keep comments. Entries that had a problem when Foreground started are not shown on the page and are removed by a save.

Like the control page, the settings page has no login.

## Configuration

You can also edit `config/foreground.yaml` by hand:

```yaml
theme: dusk            # dusk, instrument or marquee. Optional.
appearance: dark       # dark, light or auto. Optional.

grid:
  columns: 4           # default 4
  rows: 3              # default 3

widgets:
  - id: clock          # the widget's folder name
    col: 1             # numbered from 1
    row: 1
  - id: now-playing
    col: 1
    row: 2
    width: 2           # cells wide, default 1
    height: 1          # cells tall, default 1
    priority: 50       # optional, overrides the widget's own priority
  - id: iframe
    col: 3
    row: 1
    width: 2
    height: 2
    settings:          # each widget documents its settings in its widget.yaml
      url: "http://192.168.1.10:3000"
```

- A widget can be placed more than once. The second copy is named `<id>-2`, the third `<id>-3`.
- A widget that is installed but not placed still loads, and can still go fullscreen. To give such a widget settings, list it without `col` and `row`.
- Add `enabled: false` to an entry to switch it off and keep its settings. A widget whose every entry is switched off does not load at all.
- Mistakes do not stop the display. A placement that overlaps another, falls outside the grid, or is missing a required setting is skipped and listed on the control page.

### Built-in widgets

| Widget | What it shows | Settings |
| --- | --- | --- |
| `clock` | Time and date | `hour12` (false for 24-hour time), `timezone` (such as `America/Chicago`; empty uses the display's own), `show_seconds`, `show_date`, `locale` |
| `weather` | Current conditions on a background that matches them, today's range, 5-day forecast when fullscreen. Data from Open-Meteo, no API key. | `zip` (in quotes) and `country`, or `latitude` and `longitude`; `label`, `units` (`imperial` or `metric`), `refresh_minutes`, `backdrop` (`true` or `false`: a background that matches the conditions) |
| `stocks` | Up to five stocks, one at a time: symbol, name, price and the day's change, green when up and red when down. Behind them, the day's prices as a line that grows across the card through the trading day and stays after the close. Prices come from Yahoo Finance, which needs no key but is unofficial and may be delayed. | `symbols` (such as `"AAPL, MSFT, VOO"`; the first five are used), `carousel_seconds`, `refresh_minutes` |
| `calendar` | What is coming up on your Home Assistant calendars, merged into one agenda. The next few events on the card, the full agenda when fullscreen. See [Home Assistant](#home-assistant). | `calendars` (such as `[calendar.work, calendar.family]`), `days_ahead`, `title`, `max_events`, `show_all_day`, `hour12`, `refresh_seconds` |
| `cameras` | Home Assistant cameras side by side, a new picture every few seconds. Takes the screen for about 30 seconds when the doorbell rings or a camera sees motion, showing that camera alone. Pictures come through Foreground, so the Home Assistant token never reaches the screen. See [Cameras](#cameras). | `cameras`, `takeover` (`both`, `ring`, `motion` or `none`), `triggers`, `takeover_seconds`, `refresh_seconds`, `fit` |
| `lastfm` | **Needs Last.fm Pro.** What a [Last.fm](https://www.last.fm) account is playing: title, artist, album, cover and progress over a blurred copy of the cover. With nothing playing it steps through the last few tracks. Can take the screen while a song plays. See [Last.fm](#lastfm). | `username`, `api_key`, `recent_count`, `carousel_seconds`, `take_screen`, `poll_seconds` |
| `jellyfin` | What a [Jellyfin](https://jellyfin.org) server is playing, music or video: title, details, cover and progress over a blurred copy of the cover. With nothing playing it steps through the last few items played. Can take the screen while something plays. See [Jellyfin](#jellyfin). | `address`, `api_key`, `username`, `recent_count`, `carousel_seconds`, `take_screen`, `poll_seconds` |
| `spotify` | What a [Spotify](https://www.spotify.com) account is playing: title, artist, album, cover and progress over a blurred copy of the cover. With nothing playing it steps through the last few tracks. Can take the screen while something plays. Needs a one-time sign-in. See [Spotify](#spotify). | `client_id`, `client_secret`, `account`, `recent_count`, `carousel_seconds`, `take_screen`, `poll_seconds` |
| `collection` | Your record collection, kept in a Coda doc. Matches each song the record player identifies to the record it is on, logs every song to Coda, and counts plays. Shows the record on the turntable with its play count, or your recently and most played records. See [Record collection](#record-collection). | `api_token`, `doc`, `records_table`, `songs_table`, `key_column`, `session_hours`, `songs_for_play`, `show` |
| `now-playing` | The last recognized track (credits such as `(feat. ...)` or `- 2011 Remaster` shown on their own small line, and a long title shrunk to two lines), on a muted record with the album art as its label, turning while something plays. Fullscreen, `record_image` picks what stands beside the track: `spinning` (the record), `cover` (the album art, as before the record) or `combo` (the album art with the record sliding out of its right side). Goes fullscreen when audio is detected and returns after 5 minutes of silence. Can show the track's lyrics when fullscreen; see [Lyrics](#lyrics). Shows the next song on a record's side as soon as it starts; see [Guessing the next song](#guessing-the-next-song). | `history_size`, `unconfirmed_after`, `lyrics`, `record_image`, `guess_next` |
| `status` | Shown as **Focus**. Busy, in a meeting, a status of your own, a timer, or free. Goes fullscreen when you are busy, in a meeting, or have set a status. See [Focus](#focus). | `busy_entity`, `busy_match`, `busy_states`, `meeting_calendars`, `focus_keywords`, `lost_contact_seconds` |
| `lights` | Colours your lights to match the cover of what is playing (record player, Spotify, Jellyfin or Last.fm), can put lights with a microphone in their music mode while a record plays, and puts them back when the music stops. The card shows the colour and which track it came from; the broker and the lights are set on the settings page. Needs an MQTT broker with [govee2mqtt](https://github.com/wez/govee2mqtt). See [Lights](#lights). | `sync`, `lights`, `music_lights`, `music_mode`, `sources`, `fade_seconds`, `idle_seconds` |
| `visualizer` | Music visualizations, MilkDrop's (through [Butterchurn](https://github.com/jberg/butterchurn)) or [pulsr](https://github.com/1337raspberry/pulsrweb)'s, that take the screen while Spotify or a record plays, with the track's title and artist. For a record it can stand in only when there are no lyrics to show. See [Visualizer](#visualizer). | `spotify` (off by default), `records` (`off` by default, `no-lyrics` or `always`), `engine` (`butterchurn` or `pulsr`), `preset` and `pulsr_look` (`cycle` or one by name), `mood` (`lively` or `calm`), `preset_seconds`, `quality` (`low`, `medium` or `high`), `caption` |
| `claude-usage` | How much of your Claude plan you have used, as Claude Code reports it: the 5-hour and weekly limits with their reset times, and the latest Claude Code session (tokens in context, cache hit rate, time spent working). On one of three Claude backgrounds, or a plain card in your theme. Needs a status line script on each computer you use Claude Code on. See [Claude usage](#claude-usage). | `background` (`clay`, `paper`, `night` or `theme`), `plan` (the name shown, `Max` by default), `show_session` |
| `iframe` | Any http or https page | `url` (required), `refresh`, `title` |
| `stream` | A camera or video from an address: an MJPEG stream, a snapshot reloaded on a timer, or a video the browser can play. Shows "No signal" and retries every 10 seconds when it cannot be loaded. | `url` (required), `kind` (`auto`, `image` or `video`), `fit` (`contain` or `cover`), `refresh`, `title` |
| `slideshow` | Images from `data/slideshow/images` | `folder`, `interval`, `shuffle` |

Some websites refuse to be embedded in the `iframe` widget. That is the site's choice and cannot be overridden.

The `stream` widget shows what the display's browser can load by itself:

- **MJPEG** (such as `http://192.168.1.20:8080/stream`): set `refresh` to how often to reconnect, such as 300. With 0 the card connects once: a browser gives no sign when a running MJPEG stream stops, so after the camera restarts the last frame would stay on screen until the page is reloaded.
- **A snapshot** (a camera address that gives one picture per request): set `refresh` to the seconds between pictures. The next one is asked for once the last has arrived.
- **Video**: MP4 and WebM everywhere; HLS (`.m3u8`) only in browsers that play it without help, such as Safari. Video plays muted and loops; one that stops moving for 10 to 20 seconds is asked for again.

With `kind: auto`, an address ending in `.mp4`, `.webm`, `.m4v`, `.mov`, `.ogv` or `.m3u8` is a video and anything else is an image; set `kind` when the address does not say.

Limits: a browser cannot play RTSP, so put [go2rtc](https://github.com/AlexxIT/go2rtc) or similar in front of an RTSP camera. A stream that needs a login header does not work. An `http://` stream is blocked when Foreground itself is opened over https.

## How focus works

Each widget has a priority number. A widget claims the screen when one of its triggers fires.

1. Among the widgets claiming the screen, the highest priority is shown fullscreen. A tie goes to the most recent claim.
2. When it lets go, the next-highest claim takes over. With no claims, the grid returns.
3. A lower-priority widget that claims while a higher one is showing waits its turn.

Built-in priorities: `status` (Focus) 80, `cameras` 70, `visualizer` 55, `now-playing` 50, `lastfm`, `jellyfin` and `spotify` 40 (only with `take_screen` on), the rest 0. So a meeting covers a playing record, and the record view returns when the meeting ends.

## Sleep schedule

If the display is a TV you would otherwise switch off by hand, the schedule keeps the screen dark at set times. During a sleep time the screen shows one of four things:

- **Black**: a plain black screen.
- **Logo**: the Foreground logo drifting slowly and bouncing off the edges. The soft glow behind it changes colour at each bounce.
- **Starfield**: a slowly drifting field of stars on a night sky.
- **Visualizer**: MilkDrop's calm presets, dimmed, drifting slowly with no music (a new pattern every five minutes). It needs WebGL 2 in the display's browser; without it the Starfield is shown. It works whether or not the `visualizer` widget is placed. It keeps the TV's graphics chip busy all night, unlike the other three.

Set it up on the settings page under **Schedule**: add sleep times, pick their days, pick what to show, and Save. Or write it by hand:

```yaml
sleep:
  show: starfield          # black, logo, starfield or visualizer. Default: black
  times:
    - start: "22:30"
      end: "07:00"
      days: [mon, tue, wed, thu, fri]   # the days it starts on. Left out or empty: every day
    - start: "13:00"
      end: "14:00"
```

- `days` names the day a sleep time **starts**: Friday 22:30 to 07:00 ends on Saturday morning.
- An `end` earlier than the `start` crosses midnight. A `start` equal to its `end` is a problem, and that time is ignored.
- Times are 24-hour `HH:MM`. Quotes are best, but unquoted times such as `22:30` work too.
- Without a `sleep:` section the screen never sleeps. A mistake in it is listed with the other problems and the rest of the file still works.

Sleep times follow the server's clock, so [set your time zone](#set-your-time-zone).

**A takeover still shows.** When a widget takes the full screen during a sleep time (a record plays, a meeting starts, Show is pressed), it is shown; when it lets go, the screen goes back to sleep. A **Show** pressed before a sleep time starts is dropped when it starts, so a forgotten Show does not keep the screen lit. Claims are left alone: a record still playing keeps showing until it stops.

**Wake**, on the control page, brings the dashboard back during a sleep time. It lasts until the next sleep time starts, and is forgotten if Foreground restarts.

To see a sleep screen at any time, open `http://<server-ip>:8080/?sleep=black`, `?sleep=logo`, `?sleep=starfield` or `?sleep=visualizer`.

Sleep only draws a dark page. It does not switch the TV or its backlight off.

## The control page

Open `http://<server-ip>:8080/control`.

- **Show** pins any widget fullscreen until you dismiss it, whatever its priority.
- **Dismiss** sends the current widget back. It stays away until its trigger ends and fires again, so a record that is still playing does not pop straight back.
- Each widget shows its state: on the grid, wants the screen, on screen now, or failed to load.
- A widget can add controls of its own under its row. **Focus** has them: set a status in your own words, and start a timer. See [Focus](#focus).
- Problems with your config file are listed at the top.
- During a sleep time the line at the top says until when, and **Wake** brings the dashboard back until the next sleep time starts (`POST /api/control/wake`). See [Sleep schedule](#sleep-schedule).
- Devices set up on the settings page get a panel of their own: to the right of the widgets on a wide screen, under them on a phone. See [Yamaha receiver](#yamaha-receiver) and [Roku TV](#roku-tv). On a Raspberry Pi the Pi itself gets one too: see [Raspberry Pi temperature and fan](#raspberry-pi-temperature-and-fan).

There is no login. Foreground is meant for a home or office network you trust. Do not expose it to the internet.

### Yamaha receiver

Control a Yamaha AV receiver from the control page: power, input, volume and mute, the sound program (DSP), and bass and treble.

![The receiver's panel beside the widget list](docs/images/yamaha-control.png)

1. On the settings page pick **Yamaha receiver**, enter its IP address (such as `192.168.1.20`), press **Test connection** and **Save**. The test names the model that answered.
2. Open `/control`. The receiver's panel is there, and follows the receiver every 3 seconds, so a change made with its remote shows too.
3. Optional: back on the settings page, under **Inputs**, untick the inputs you never use and give any input a name of your own, such as `Phono` for `AV4`, then **Save**. The control page's Input list then offers only the ticked inputs, under your names. The input the receiver is on is always shown, ticked or not. The receiver is still sent its own input, so nothing changes on the receiver itself. **Show none** and **Show all** untick or tick the whole list at once.

In `foreground.yaml` that is:

```yaml
connections:
  yamaha:
    url: 192.168.1.20
    names: {AV4: Phono}        # the receiver's id: your name; the ids are the ones the settings page lists
    shown: [AV4, HDMI1, Spotify]   # left out: every input
```

Foreground speaks both of Yamaha's network APIs and picks the one the receiver answers: MusicCast units (most from 2016 on, such as the RX-V485 and later) use Yamaha Extended Control, and older RX-V and RX-A units use the XML API at `/YamahaRemoteControl/ctrl`. The inputs, sound programs and ranges are the receiver's own, read once and again every 10 minutes; tone is offered only when the receiver has it. The page never talks to the receiver: Foreground does, so the address stays on the server. To switch the receiver on over the network while it is in standby, turn on **Network Standby** in the receiver's own setup menu.

Like the rest of the control page, the receiver's controls have no login.

### Roku TV

Control a Roku TV from the control page: power, input or app, volume and mute, and a remote's arrows, OK, Back, Home, Play and Options (`✱`).

![The Roku panel beside the widget list](docs/images/roku-control.png)

1. On the TV, find its IP address (Settings, Network, About) and turn on **Control by mobile apps** (Settings, System, Advanced system settings). Without it the TV answers but refuses every button.
2. On the settings page pick **Roku TV**, enter the address (such as `192.168.1.40`), press **Test connection** and **Save**. The test names the TV that answered.
3. Open `/control`. The TV's panel is there, and follows the TV every 5 seconds: what is on screen is selected in the Input list.

Foreground uses Roku's External Control Protocol on port 8060; the page never talks to the TV. The Input list holds the TV's inputs (HDMI, Live TV, by the names given on the TV) and then its apps. Roku has no way to read or set a volume level, so volume is buttons, and holding one repeats it like a remote. To turn the TV on from the panel, turn on **Fast TV start** on the TV (Settings, System, Power); without it a TV that is off does not answer.

Like the rest of the control page, the TV's controls have no login.

### Raspberry Pi temperature and fan

When Foreground runs on a Raspberry Pi, the control page shows the CPU temperature, and it can switch the Pi's fan by temperature so it stays quiet while the Pi is cool.

The fan must be one that can be switched: it has a third (control) wire besides red and black, like the official Raspberry Pi 4 Case Fan, whose blue wire goes on pin 8 (GPIO 14). A fan on only two wires is always on, and software cannot change that.

1. Give the container the Pi's GPIO device. Next to `docker-compose.yml`, make a file called `docker-compose.override.yml` (Docker Compose reads it by itself, and git ignores it, so pulling never clashes with it):

   ```yaml
   services:
     foreground:
       devices:
         - /dev/gpiochip0:/dev/gpiochip0
   ```

   Then `docker compose up -d`. The temperature needs nothing: a container can read it already.
2. If the Pi's own fan setting is on (`dtoverlay=gpio-fan` in `/boot/firmware/config.txt`, which `raspi-config`'s Fan option writes), remove that line and reboot: the Pi holds the pin, and Foreground cannot switch it.
3. On the settings page pick **Fan**, choose **Celsius** or **Fahrenheit**, tick **Switch the fan by temperature**, check the pin, and set **On at** and **Off at** (65 °C and 55 °C, or 149 °F and 131 °F, to start). Save. The unit is also how the control page shows the temperature; switching it converts the numbers already typed.

On the control page the panel shows the temperature, whether the fan runs, and **Auto**, **On** and **Off**. Auto starts the fan at the on temperature and stops it at the off temperature, which is lower, so it does not flick on and off. On and Off hold until you change them or Foreground restarts. Whatever is chosen, the fan runs at 80 °C (176 °F) and above (where a Pi 4 starts slowing itself down), and Auto runs it when the temperature cannot be read. While Foreground is stopped (during an update, say) the pin is left alone, so the fan most likely stays as it was last set.

In `foreground.yaml` it is:

```yaml
temperature_unit: C   # C or F: how temperatures are shown, and the unit of on_at and off_at
fan:
  pin: 14      # GPIO number of the control wire
  on_at: 65    # whole degrees
  off_at: 55   # lower than on_at
```

GPIO 14 is also the Pi's serial port; switching the fan from it ends a serial console on that port. Like the rest of the control page, the fan's controls have no login.

## Sending events

Outside devices bring widgets to life by posting events:

```
POST /api/events/<widget-id>
Authorization: Bearer <EVENT_TOKEN>
Content-Type: application/json

{"event": "<name>", "data": { ... }}
```

Try it with `curl`:

```bash
TOKEN=change-me
HOST=http://localhost:8080

# A track was recognized
curl -X POST $HOST/api/events/now-playing \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"event":"track","data":{"title":"So What","artist":"Miles Davis","album":"Kind of Blue","art_url":null}}'

# Sound is playing: brings now-playing to the foreground for 5 minutes
curl -X POST $HOST/api/events/now-playing \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"event":"audio","data":{"matched":true}}'

# In a meeting: brings Focus to the foreground
curl -X POST $HOST/api/events/status \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"event":"status","data":{"meeting":{"title":"Design review","ends_at":"2026-12-01T15:00:00-06:00"}}}'

# Free again
curl -X POST $HOST/api/events/status \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"event":"status","data":{}}'
```

### Events the built-in widgets accept

**`now-playing`**

| Event | Data | Meaning |
| --- | --- | --- |
| `audio` | `{"matched": true or false, "title", "artist", "position": seconds}` | Sound was heard. Send one for every sample that contains sound. `matched` says whether a track was recognized. Three misses in a row mark the track as unconfirmed. `title` and `artist` are optional and only read with `"matched": true`: the song the sample matched, announced or not. Send them when you can; they confirm or correct a guessed next song (see [Guessing the next song](#guessing-the-next-song)). `position` is optional and only read with `"matched": true`: how many seconds into that song (or, without `title`, the current track) playback is at the moment of sending. Lyrics follow it, and a position for a song other than the one on show is ignored. |
| `quiet` | `{"for": seconds}` | The sound has stayed under the capture device's silence threshold this long (record-pi sends it after a second). |
| `sound` | `{"after": seconds}` | The sound is back after that long under the threshold. `after` is left out the first time sound is heard. A `sound` 30 seconds or less after the quiet began is a gap between songs. |
| `track` | `{"title", "artist", "album", "art_url", "duration"}` | The recognized track changed. `title` and `artist` are required. `duration` is optional: the track's length in seconds. The `collection` widget logs it when the record's track list gives none. |

**`visualizer`**

| Event | Data | Meaning |
| --- | --- | --- |
| `levels` | `{"rate": 20, "frames": [{"l": "<base64>", "r": "<base64>", "hi": 0.12}]}` | The live sound, from record-pi. Each frame is 23 ms of sound: `l` and `r` are 128 signed bytes in base64, each channel's waveform averaged down (full scale is 127), and `hi` (0 to 1) is how much treble there is, added back as noise. `rate` is frames a second; a batch's frames are shown that far apart. Frames that are not 128 bytes are skipped. The events go to the page as they are and do not take the screen. |

**`claude-usage`**

| Event | Data | Meaning |
| --- | --- | --- |
| `statusline` | The JSON Claude Code gives its status line, as it is | Sent by `foreground-usage.sh`. Foreground keeps `rate_limits.five_hour` and `rate_limits.seven_day` (`used_percentage`, `resets_at`), the session's id, name and model, its tokens in context, `prompt_cache.hit_ratio` and its time spent waiting on Claude, and drops the rest (folders, cost) before the event reaches any page. |

**`status`** (the Focus widget): one event, `status`. Every field is optional. Send it on every change and at least once a minute. After 3 minutes of silence the widget shows "unknown" and lets go of the screen. You only need this event if something other than Home Assistant reports for you; see [Focus](#focus).

```json
{
  "mic_live": false,
  "meeting": {"title": "Design review", "ends_at": "2026-12-01T15:00:00-06:00"},
  "next_meeting": {"title": "Standup", "starts_at": "2026-12-02T09:00:00-06:00"},
  "custom": {"text": "Focus until 3", "color": "#e0a030", "expires_at": "2026-12-01T15:00:00-06:00"},
  "timer": {"ends_at": "2026-12-01T14:25:00-06:00", "paused": false}
}
```

The widget takes the screen when `mic_live` is true, when `meeting` is present and the microphone is unknown, or when `meeting.title` or `custom.text` contains one of the `focus_keywords` (default: `focus`, ignoring case). Any other custom status shows on the card without taking the screen. `custom.color` is a `#RRGGBB` colour, or one of `warn`, `good`, `bad` and `accent` for a colour of the theme.

**The microphone outranks the calendar.** `"mic_live": true` is "in a meeting", with or without a `meeting`, so a quick unscheduled call counts. `"mic_live": false` is free even while `meeting` is present, so a meeting that ends early frees the screen at once. Leave `mic_live` out, or send `null`, when the reporter cannot read the microphone; only then does `meeting` decide.

**Focus time outranks the microphone.** A `meeting` whose `title` contains one of the `focus_keywords` is "busy", whatever `mic_live` says.

### Home Assistant

Foreground reads [Home Assistant](https://www.home-assistant.io) directly. Set the connection up once: on the settings page pick **Home Assistant**, enter its address (port 8123 is assumed) and a long-lived access token, press **Test connection**, and save. Create the token in Home Assistant under your profile, Security, Long-lived access tokens.

Three widgets use it today:

- **Cameras** shows the cameras you tick and takes the screen on a ring or motion. See [Cameras](#cameras).
- **Calendar** lists the events of the calendars you tick in its **Calendars** setting. With more than one, each row carries a small marker in its calendar's colour. **Days ahead** sets how far it looks (2 by default). Add the widget again for a second, separate agenda.
- **Focus** reads one entity to tell when you are busy, and the calendars you choose for meetings. See below.

Calendars and cameras are picked from a drop-down of what your Home Assistant has, once the connection is saved. The busy entity's id is typed in; find it in Home Assistant under Settings, Devices & services, Entities. Foreground only reads from Home Assistant and never changes anything there.

### Cameras

The **Cameras** widget shows Home Assistant cameras on a card and takes the screen when someone is at the door. Set up [Home Assistant](#home-assistant) first, then on the settings page add **Cameras** and tick your cameras in its **Cameras** drop-down. Add the widget again for a second group of cameras with its own rule.

- **Pictures.** Foreground asks Home Assistant for each camera's current picture (its camera proxy, with the stored token) and passes it on, so the token never reaches the display. The card asks every **New picture every** seconds (3 by default); full screen, every second. A camera Home Assistant cannot give a picture for shows "No picture" and is asked again every 10 seconds.
- **Takeover.** **Take the screen on** picks what takes the screen: `both` (the doorbell or motion), `ring`, `motion` or `none`. Whatever is picked, the card marks the camera that saw something. The screen is held for **Take the screen for** seconds (30 by default) from the latest ring or motion, with that camera alone and a **Doorbell** or **Motion** tag. Its priority is 70: a meeting or Focus status (80) stays on screen, and a ring covers a playing record (50). Dismiss on the control page sends it back; a new ring comes back even then, more motion does not.
- **Which sensors.** Left empty, **Doorbell and motion sensors** uses the doorbell and motion entities on each chosen camera's own device in Home Assistant (UniFi Protect, Reolink, Ring, Nest and Frigate add them there). Tick others to use those instead, such as a motion sensor by the door; each is matched to the camera on its device, else in its area, else the first camera. A doorbell is an `event` entity of the doorbell class, or a binary sensor whose id ends in `_doorbell`, `_ding`, `_visitor`, `_ring`, `_chime` or `_press`; motion is an `event` of the motion class, or a binary sensor of the motion, occupancy or moving class. Foreground reads them every 2 seconds.
- **Sleep.** A takeover always wins over a sleep time, so motion at night lights the screen. Pick `ring` if that is not wanted.

Devices and areas are read through Home Assistant's template API, which needs a token of an administrator. Without it, every sensor is still offered, but none is found on its own: tick them.

### Focus

The Focus widget (id `status`) says whether you can be interrupted, and takes the screen when you cannot. The first of these that applies is what it shows:

1. **Busy**: an event with a focus word in its title is under way on a meeting calendar.
2. **In a meeting**: the busy entity says you are on a call. Or an event is under way on a meeting calendar, and the busy entity cannot be read or is not set.
3. **Your own status**, set by hand.
4. **A timer**, counting down.
5. **Done**, for two minutes after a timer finishes.
6. **Free.**

Busy, a meeting, and a status set with *Take the screen* go fullscreen. A timer never does.

| Busy entity | Calendar right now | Shows |
| --- | --- | --- |
| any | event with a focus word | Busy |
| on a call | meeting, or nothing | In a meeting |
| not on a call | meeting | Free |
| unreadable or not set | meeting | In a meeting |

**On a call, from Home Assistant.** Enter a **Busy entity**: one whose state tells that you are on a call, such as a camera or microphone `binary_sensor`. *Busy when the state is* `any_of` with the state `on` suits those. For a sensor that names the microphone in use and reads `Inactive` otherwise (the macOS companion app's "Active audio input"), choose `none_of` and list `Inactive`. Foreground asks Home Assistant for the entity every 3 seconds. While it can be read, a plain meeting on the calendar has no say: a call with nothing scheduled is "in a meeting", and a meeting that ends early, or that you never joined, is free as soon as the microphone is released.

**Meetings.** Tick the calendars whose events count under **Meeting calendars**. They are separate from the calendars the Calendar widget shows, so a family calendar can be on the screen without marking you as in a meeting. Whole-day events never count. The calendars are read once a minute. Home Assistant does not say whether you accepted an invitation, so every event on a ticked calendar counts, declined ones too.

**Focus time.** An event whose title contains one of the **Focus words** (default: `focus`, ignoring case) shows Busy for as long as it lasts, whether or not you are on a call. If a meeting is booked over it, Busy still wins. The word may be anywhere in the title, so "Focus group interview" counts too; pick words you only use for focus time.

**By hand.** On the control page, the Focus row has a panel:

- **Status:** type up to 24 characters, pick a colour and how long it lasts (until cleared, 30 minutes, 1 hour or 2 hours), and choose whether it takes the screen. **Clear** removes it.
- **Timer:** 5, 10, 15, 25 or 60 minutes at a tap, or your own number of minutes, with an optional label. **Pause**, **Resume** and **Stop** appear while it runs.

Both need nothing else: no Home Assistant and no reporter. They are kept in `data/status/manual.json`, so they survive a restart. The same things can be done by script:

```bash
# Set a status for 30 minutes
curl -X POST $HOST/api/widgets/status/manual -H "Content-Type: application/json" \
  -d '{"text":"Deep work","color":"warn","minutes":30,"take_screen":true}'

# Clear it
curl -X DELETE $HOST/api/widgets/status/manual

# Start a 25-minute timer; "pause", "resume" and "stop" need only the action
curl -X POST $HOST/api/widgets/status/timer -H "Content-Type: application/json" \
  -d '{"action":"start","seconds":1500,"label":"Tea"}'
```

`color` is `warn`, `good`, `bad` or `accent`. Like the control page, these addresses have no login.

**Unknown.** If a busy entity or meeting calendar is set and Home Assistant has not answered for 3 minutes (**Lost contact after**), the widget shows "unknown" and lets go of the screen, unless you have set a status by hand. With nothing set up to report, it simply shows free.

**Coming from status-pi?** Earlier versions asked a [status-pi](https://github.com/allaboutduncan/status-pi) for all of this. Foreground now does it itself: set up the Home Assistant connection, then enter in Focus the same entity and busy rule your status-pi used, and its calendar under **Meeting calendars** and in the Calendar widget. The old `address` and `token` settings are ignored.

### Last.fm

The `lastfm` widget shows what a Last.fm account is playing.

**It needs Last.fm Pro.** Since 1 December 2026 Last.fm only answers reading requests, which is all this widget makes, for API keys whose account has a Pro subscription; creating a new key needs Pro too. With a key from a free account the card reads "Last.fm is unavailable". If you listen on Spotify, the [Spotify](#spotify) widget does the same job without Last.fm.

It needs two things in its settings:

- **Username:** the account to follow. Its recent tracks must be public (Last.fm → Settings → Privacy → leave "Hide recent listening information" off).
- **API key:** from [last.fm/api/account/create](https://www.last.fm/api/account/create), on an account with Last.fm Pro. Any application name will do, and only the API key is used. It stays on the server and is never sent to the screen.

What it does:

- **A track is playing:** title, artist, album, cover and a progress bar, over a blurred copy of the cover.
- **Nothing is playing:** it steps through the last `recent_count` tracks, `carousel_seconds` each. Set `recent_count` to 0 to show "Nothing playing" instead.
- **Take the screen while a song plays** (`take_screen`) is off by default. When on, the widget goes fullscreen at priority 40, below status and the record player, and gives the screen back when the music stops.

**Progress is worked out, not reported.** Last.fm says which track is playing but not how far through it is. The widget times a track from the moment it first sees it (within `poll_seconds`, 10 by default), and switches to the exact start time once Last.fm records the scrobble, usually halfway through. A track already playing when Foreground starts shows a moving band instead of a position until then, and so does a track whose length Last.fm does not know. Pausing is invisible to Last.fm, so the bar keeps moving through a pause.

The screen's browser loads covers from Last.fm's image servers, so it needs internet access.

### Jellyfin

The `jellyfin` widget looks and behaves like the Last.fm one, fed by your Jellyfin server. Its settings:

- **Address:** your server, such as `192.168.1.20` (port 8096 is assumed) or `https://jellyfin.example.com`.
- **API key:** create one in Jellyfin under Dashboard → API Keys. It stays on the Foreground server and is never sent to the screen.
- **User** (optional): show only this user's playback and recent items. Left empty, the widget shows whatever is playing on the server, and recent items come from the first user Jellyfin lists.

What it does:

- **Something is playing:** songs show title, artist and album; episodes show title, series and season and episode numbers; films show title and year. Progress is the real position reported by the player, and a pause shows as "Paused" with the bar stopped.
- **Nothing is playing:** it steps through the last `recent_count` items played, `carousel_seconds` each. Set `recent_count` to 0 to show "Nothing playing" instead.
- **Take the screen while something plays** (`take_screen`) is off by default. When on, the widget goes fullscreen at priority 40 while playback is running, and gives the screen back on pause or stop.
- **Several players at once:** one that is playing wins over one that is paused, then the most recently active.

The screen's browser loads covers straight from the Jellyfin address, so that address must be reachable from the screen as well as from the Foreground server.

### Spotify

The `spotify` widget looks and behaves like the Last.fm and Jellyfin ones, fed straight from Spotify. Spotify needs an app of your own and a one-time sign-in:

1. **Create an app** at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard). Any name will do; choose "Web API". The account that owns the app needs Spotify Premium.
2. **Add yourself as a user.** In the app's settings, under User Management, add the name and email of each Spotify account you want to follow (up to 5).
3. **Save the client ID and client secret** from the app in the Spotify widget's settings. Both stay on the server and are never sent to the screen.
4. **Open "Connect to Spotify"**, the link under the widget's settings. The page shows a Redirect URI. Add it to the app in Spotify's dashboard, exactly as written.
5. **Press Connect to Spotify** and approve. Spotify opens in a new tab.
   - **On a plain `http://` address** (most home installs), the tab ends on an address starting with `http://127.0.0.1` that does not load. That is expected: Spotify only returns to `https://` addresses or to `127.0.0.1`. Copy the whole address from the address bar, paste it into the box on the connect page and press Finish.
   - **On an `https://` address** (Foreground behind your own domain), the Redirect URI is your own address, and the sign-in returns to Foreground and finishes by itself.

What it does:

- **Something is playing:** title, artist, album, cover and an exact progress bar, over a blurred copy of the cover. Podcast episodes show the show's name.
- **Paused:** the bar stops. After 5 minutes paused, the widget shows recent tracks instead; Spotify goes on reporting a paused track for hours.
- **Nothing is playing:** it steps through the last `recent_count` tracks, `carousel_seconds` each. Spotify's history holds music only, not podcasts. Set `recent_count` to 0 to show "Nothing playing" instead.
- **Take the screen while something plays** (`take_screen`) is off by default. When on, the widget goes fullscreen at priority 40 and gives the screen back when playback pauses or stops.

Things to know:

- **The sign-in lapses after about 6 months.** Spotify does not extend it. The card then reads "Connect to Spotify in Settings"; connect again the same way.
- **More than one account:** add another Spotify widget, give each one a different **Account name** (`account`), and connect each. Placements with the same client ID and account name share one sign-in.
- **"Spotify will not serve this account"** on the card means Spotify answered 403: the account is not under the app's User Management, or the app's owner has no Premium.
- The screen's browser loads covers from Spotify's image servers, so it needs internet access.

### Lyrics

Turn on **Show lyrics** in the `now-playing` widget's settings (`lyrics: true`) and the fullscreen view shows the current track's lyrics in place of recent plays.

- **Where they come from:** [LRCLIB](https://lrclib.net), a free lyrics database that needs no account or key. The Foreground server looks each new track up there, so LRCLIB is sent the track's title and artist. Nothing is looked up while the setting is off.
- **Following the music:** when LRCLIB has timed lyrics and the capture device sends `position` with its `audio` events, the current line is highlighted and kept in view. Each new `position` corrects the timing; after 90 seconds without one, the highlight is dropped until the next.
- **Without timings:** plain lyrics are shown and move through the text in step with `position` and the track's length.
- **Nothing found, or an instrumental:** recent plays stay where they were.

Expect lines to be a second or two off. A turntable that runs slightly fast or slow drifts between samples, and a different pressing or version of a song can have different timings from the one LRCLIB holds.

### Guessing the next song

Recognizing a song takes record-pi 20 to 50 seconds: it samples every 30 seconds and waits for two samples to agree before it replaces a song on screen. With the record matched in the [Record collection](#record-collection) and **Guess the next song** on (`guess_next`, on by default), Now Playing does not wait: it shows the next song on the side, and starts its lyrics from the first line, the moment the gap before it ends.

- **The gap.** record-pi reports when the sound drops under its silence threshold (`quiet`) and when it comes back (`sound`). Sound back within 30 seconds is a gap between songs (a fade-out counts as quiet once it passes the threshold, so a gap can last 15 seconds or more). A gap ends the song on show when it begins within the song's last fifth or within 30 seconds of its listed length, from the record's track list or else LRCLIB; with no length known, after 90 seconds of the song. A quiet spell earlier in a song changes nothing, and longer quiet is the needle up.
- **Songs that run together.** With no gap, the next song is shown 5 seconds after the song on show passes its listed length, while sound goes on.
- **The recognizer has the last word.** One match naming the guessed song confirms it; two matches in a row naming another song take it back. A sample with no match does neither, so a record the recognizer barely knows still steps through its track list.
- **Only within a side.** After a side's last song nothing is guessed: a new side, or a new record, waits for the recognizer.
- **Looks the same.** A guessed song is shown like any other. Its lyrics are looked up while the song before it plays. It joins the recent plays, and is logged to Coda, only once the recognizer names it; the row then carries the time the song began, not the time it was recognized.
- **Needs** the `collection` widget with the record's track list, and a record-pi that sends `quiet` and `sound` (December 2026 or later). Without either, Now Playing works as before.

### Record collection

The `collection` widget connects the record player to a collection you keep in [Coda](https://coda.io) (Superhuman Docs). The full setup guide, with every table, column and formula, is in [`foreground/widgets/collection/README.md`](foreground/widgets/collection/README.md). If your records are on Discogs, the [Discogs Collection Sync Pack](https://coda.io/packs/discogs-collection-sync-56765) for Coda will fill the collection table for you.

In short: It listens to the songs posted to `now-playing`, so it needs that widget placed and something driving it, such as [record-pi](https://github.com/allaboutduncan/record-pi).

**What it does**

- **Matches songs to records** by track title and artist, using each record's track list. A record by the song's artist beats a compilation. A song on two of your records goes to the one already playing, then to the album the song was identified from; with nothing to choose by, it is logged without a record.
- **Logs every song** as a row in a songs table. A song is only believed after it has stood for 40 seconds, so a wrong first guess that is corrected is never logged.
- **Counts plays.** One play is one sitting with a record: the second different song from a record counts it (`songs_for_play`), and the record is not counted again until it has gone unheard for `session_hours`. Both sides in one evening are one play.
- **Logs each song's length** in seconds (`Seconds`, named by `length_column`), so Coda can total the time listened. It comes from the record's track list, else a `duration` posted with the track, else [LRCLIB](https://lrclib.net) (`look_up_lengths`, which sends LRCLIB the title and artist); a song with no length found is logged without one.
- **Keeps going when Coda is down.** Songs wait in the widget's data folder and are sent in order when Coda answers again.

**The Coda doc**

| Table | Columns the widget uses |
| --- | --- |
| Records (`records_table`) | Read: `Album`, `Artist`, `Track List` (one track a line, like `A1: Title (3:10)`), `Cover` (an image), the key column, `Plays`, `Last Played` |
| Songs Played (`songs_table`) | Written: `Played At` (date and time), `Title`, `Artist`, `Album`, the key column, `Position`, `New Play` (checkbox), `Seconds` (number; optional) |

The key column (`key_column`, `Discogs ID` by default) holds something unique to each record and exists in both tables. The widget only reads the records table and adds rows to the songs table; Coda does the counting with three formula columns:

| Table | Column | Formula |
| --- | --- | --- |
| Songs Played | `Record` | `Records.Filter([Discogs ID] = thisRow.[Discogs ID] AND thisRow.[Discogs ID].IsNotBlank()).First()` |
| Records | `Plays` | `[Songs Played].Filter(Record = thisRow AND [New Play]).Count()` |
| Records | `Last Played` | `[Songs Played].Filter(Record = thisRow).[Played At].Max()` |

Because the count is a formula over the log, you can correct history in Coda: untick `New Play` or delete a row and the record's figures follow.

**Settings:** an API token from your Coda account settings (it can be limited to the one doc, with read and write access) and the doc's address. The token stays on the server and is never sent to the screen.

**On screen:** while a record from the collection plays, a muted record turning with its cover as the label and the groove of the song lit, the position and title of the song, its play count and when it was last played. Otherwise the record at rest with the size of the collection on its label, the most recently played records, and the most played as well when fullscreen. The widget never takes the screen by itself.

### Lights

The `lights` widget colours lights to match the album cover of whatever is playing. It is built for Govee lights through [govee2mqtt](https://github.com/wez/govee2mqtt), and works with any light that Home Assistant's MQTT discovery announces in the JSON schema with RGB colour.

![The Lights card in the Dusk theme, as a wide and a tall card](docs/images/lights-dusk.png)

![The MQTT broker and the Lights widget's settings on the settings page](docs/images/lights-settings.png)

**What it does**

- **Follows what plays.** The record player (through `now-playing`), Spotify, Jellyfin and Last.fm. When several play, the one that started last wins. `sources` limits the list.
- **Picks a colour from the cover.** The cover's most common colour, at full strength. When that is black, white or grey, the most vivid colour on the cover instead; a cover with no colour at all gives a warm white.
- **Changes once per cover**, with a fade of `fade_seconds` (2 by default). Tracks from the same album keep the colour.
- **Keeps each light's brightness.** Brightness is never sent, only the colour.
- **Leaves lights that are off alone.** Only chosen lights that are on are coloured, so it never turns on a light in an empty room.
- **Puts the lights back** once nothing has played for `idle_seconds` (60 by default): each light gets the colour, colour temperature or scene it had before. A light you turned off meanwhile stays off. Switching sync off or unticking a light puts it back at once.
- **Moves with the record.** Lights with a microphone of their own, such as Govee's H618A string lights, can switch to their music mode while the record player plays, so they pulse with the record. Tick them under **Move with the record**. Each gets one command when the record starts (`{"state": "ON", "effect": "Music: Energic"}`), and the light follows the music by itself from then on. `music_mode` picks the mode (Energic by default); the modes each light has are listed beside it. A quiet spell, such as turning the record over, keeps the music mode, and the light is put back like any other once `idle_seconds` pass. While Spotify, Jellyfin or Last.fm leads, a light ticked under both lists takes the cover's colour, and one ticked only here is put back.
- It runs on the server, so it works whether or not the card is on the screen.

**Music modes need Govee's cloud.** govee2mqtt lists a light's music modes (as effects named `Music: <mode>`) only when it has a Govee API key, and sets them through Govee's cloud API: its LAN control knows scenes but not music modes. So give govee2mqtt an API key (`GOVEE_API_KEY`, asked for in the Govee Home app under Profile, Settings, Apply for API Key) and keep LAN control on for colours. It is one cloud command per record, far under Govee's rate limit. Govee sets the mode with its own colours (govee2mqtt sends `autoColor`), so the cover's colour is not used in music mode. The microphone hears the room, so the lights need to be within earshot of the speakers.

**Setting it up**

1. Run [govee2mqtt](https://github.com/wez/govee2mqtt) against your MQTT broker (as a Home Assistant add-on or a container), and check your lights show up in Home Assistant.
2. **Prefer LAN control.** In the Govee Home app, open each light's settings and switch on **LAN Control**. govee2mqtt then uses the LAN for that light on its own and falls back to Govee's cloud only when it must; the cloud is slower and rate limited, which a fade (four commands a second) can run into. govee2mqtt needs UDP ports 4001 to 4003 to reach the lights, so run its container with host networking. If you cannot turn on LAN control, set `fade_seconds` to 0 so each change is one command.
3. Open the settings page (`/settings`). Under **MQTT broker**, enter the broker's address (such as `192.168.1.10`, or `192.168.1.10:1884` for a port other than 1883), user and password, press **Test connection**, then **Save**. Foreground connects at once; no restart is needed. The broker is kept under `connections:` in `foreground.yaml`. The password is never sent back to a page: the field shows only that one is stored, and leaving it empty keeps it. A changed address needs the password typed again, so nobody on the network can have it sent to a server of their own.
4. In the **Lights** widget's settings on the same page, tick the lights to sync under **Lights to sync**, then **Save**. The list comes from the broker; if it is empty, wait a few seconds and open it again. Tick lights that should follow the record with their own microphone under **Move with the record**. **Sync the lights to the music** switches all of it on and off.
5. Optionally place the card: `- {id: lights, col: 1, row: 1}`.

Older setups can give the broker as `GOVEE_MQTT_HOST`, `GOVEE_MQTT_PORT`, `GOVEE_MQTT_USER`, `GOVEE_MQTT_PASSWORD` and `GOVEE_MQTT_DISCOVERY_PREFIX` in the container's environment. They are read only while no broker is saved on the settings page. Anything saved on the control page's old Lights panel (before this moved to the settings page) is no longer read: enter the broker and tick the lights again.

On connecting, Foreground publishes `online` to `homeassistant/status`, as Home Assistant does when it starts. That makes govee2mqtt announce its lights and their state again, because it does not keep them on the broker. Other integrations that watch that topic, such as Zigbee2MQTT, announce theirs again too, which is harmless.

### Visualizer

The `visualizer` widget plays [MilkDrop](https://www.geisswerks.com/milkdrop/) presets full screen while music plays. MilkDrop itself (and [MilkDrop 3](https://github.com/milkdrop2077/MilkDrop3)) is a Windows program built on DirectX, which a browser cannot run, so Foreground uses [Butterchurn](https://github.com/jberg/butterchurn), the WebGL port of MilkDrop 2 that runs the same `.milk` presets. Butterchurn and 16 presets are bundled in `foreground/static/milkdrop/`, so nothing is loaded from the internet.

**Butterchurn or pulsr.** Set **Visualizer** (`engine`) to `pulsr` and records are drawn by [pulsr](https://github.com/1337raspberry/pulsrweb) instead: the sound as rows of lines, made into landscapes, a turning record, an oscilloscope and so on. It is bundled too, in `foreground/static/pulsr/`, with the 16 looks of its own lighter build; its heavy 3D scenes are left out. pulsr is for records: while Spotify is what plays, Butterchurn draws. Butterchurn also takes over when pulsr has drawn nothing for 30 seconds.

**One preset or all of them.** Each has its own setting: **Butterchurn preset** (`preset`) and **pulsr look** (`pulsr_look`). `cycle`, the default, changes the picture every `preset_seconds`; a name stays on that one. While Butterchurn cycles, `mood` says among which presets.

**When it shows.** Nothing, until you switch it on: in the Visualizer's settings on the settings page, tick **Show while Spotify plays** and pick when to **Show while a record plays**. It does not need a place on the grid.

- **Spotify** (`spotify`): while the Spotify widget reports a track playing and not paused.
- **A record** (`records`), heard through `now-playing` for 90 seconds after each `track` or `audio` event:
  - `no-lyrics`: only when Now Playing has no lyrics for the track: its **Show lyrics** setting is off, or LRCLIB had none. While lyrics are being looked up, and when some are found, Now Playing keeps the screen.
  - `always`: in place of Now Playing, lyrics or not.
  - `off` (the default): never for records.
- When both play, the one that started last is named in the caption. The visualizer's priority is 55: above Now Playing (50), below Cameras (70) and Focus (80), so a doorbell or a meeting still wins. It lets go about 10 seconds after the music stops. **Dismiss** keeps it off until the music stops and starts again.
- **Show** on the control page brings it up with nothing playing: a quiet drift, or with pulsr the signal it makes up itself.
- **During a sleep time**: pick **Visualizer** as the sleep screen (see [Sleep schedule](#sleep-schedule)).

**What it hears.** A record, live, when [record-pi](https://github.com/allaboutduncan/record-pi) sends it: record-pi keeps the turntable's input open, splits it, and posts 20 frames a second of the sound itself to the visualizer (`levels` events, below; `foreground.live_audio` in record-pi's config). The presets then move with the record, about 0.1 to 0.2 seconds behind. Anything else, Spotify included (it plays on another device, so its sound never reaches the Pi), and a record when record-pi sends nothing, drives the presets with a beat made up in the page: a kick on each beat, a hi-hat between and a slow swell, at a tempo that wanders between 96 and 124 bpm, easing off when the music stops. That moves like music, not with it. The page switches between the two by itself: live frames win while they keep coming, and the made-up beat takes over 0.4 seconds after they stop. pulsr works from the same live sound, which is coarser than what it hears on its own site: the lowest notes blur together, and everything above 2.7 kHz moves as one. Without it, pulsr draws a signal of its own after 4 seconds.

**On a Raspberry Pi 4.** The Pi 4's graphics chip runs Butterchurn's WebGL 2, but not at full 1080p: `quality` draws the picture at 40% (`low`), 60% (`medium`, the default) or 100% (`high`) of the screen and scales it up, at up to 30 frames a second. On the card it draws only while music plays, at 15 frames a second and low quality (pulsr, which goes no lower than 50%, draws at 50%, 75% or 100%), and it stops whenever another widget holds the screen. If the picture stutters on the TV, pick `low`; Chromium also needs its GPU on (check `chrome://gpu` shows WebGL2 as hardware accelerated). `mood: calm` picks the slow presets the sleep screen uses.

The caption (cover, source, title and artist) fades out 20 seconds after each new track on the full screen, so nothing stands still on the TV. `caption: false` hides it.

### Claude usage

The `claude-usage` widget shows how much of your Claude plan's limits you have used, like the Usage panel in Claude: the 5-hour limit and the weekly limit for all models, each with a bar and when it resets, and the latest Claude Code session.

**Where the numbers come from.** Claude Code gives its [status line](https://code.claude.com/docs/en/statusline) command a description of the session, and for Pro and Max plans that includes the 5-hour and weekly limits (`rate_limits`). A small script, `foreground-usage.sh`, set as Claude Code's status line on your own computer, posts it to Foreground. Nothing on the Foreground side signs in to Anthropic, and your Claude sign-in never leaves your computer.

**Setting it up.** On the settings page, add the Claude usage widget, save, and follow **Set up Claude Code** under it. That page gives the two steps with your Foreground's address filled in:

1. Save the script: `curl -o ~/.claude/foreground-usage.sh http://<foreground>:8080/api/widgets/claude-usage/foreground-usage.sh` (in Git Bash on Windows).
2. In `~/.claude/settings.json`: `"statusLine": {"type": "command", "command": "bash ~/.claude/foreground-usage.sh http://<foreground>:8080 <EVENT_TOKEN>"}`.

The script needs bash and curl, posts in the background so a sleeping Foreground never holds up Claude Code, and prints a short status line of its own (`5h 6% · week 11%`). If you already have a status line, put its command in `FOREGROUND_STATUSLINE` (in the `env` block of `settings.json`) and it keeps showing instead.

**What to expect.**

- The numbers change when Claude Code runs its status line, which is after each answer. While you are not using Claude Code they stay as they were, with "Updated ... ago" under them; after an hour they are dimmed. Usage in the Claude apps or on claude.ai counts toward the same limits but shows here only after Claude Code next answers.
- Once a window's reset time passes with no report since, its bar empties and says when it reset.
- Several sessions, or several computers, can report at once: each window keeps the highest figure reported for it, and the session shown is the one that reported last.
- Claude Code does not report a running total of tokens for the session, so the session's first figure is the tokens in its context now. "Active" is the time spent waiting on Claude's answers.
- Claude Code reports nothing until its first answer in a session, and nothing for plans without these limits.

**Backgrounds.** `clay` (Claude's terracotta, with a large spark), `paper` (Claude's warm cream, clay bars) and `night` (near-black with a clay glow) look the same in every theme, with figures in a bundled serif. `theme` is a plain card in your Foreground theme, with the bar turning to the theme's caution colour at 80% and its alert colour at 100%.

### Companions

- **[record-pi](https://github.com/allaboutduncan/record-pi)**: a Raspberry Pi service that listens to a turntable, identifies the record with Shazam, and posts `audio` (with `position`) and `track` events to `now-playing`.

Anything else that can make an HTTP request can drive these widgets too, including Home Assistant automations.

## Styling

- Pick a theme and an appearance as described above.
- Put your own CSS in `config/custom.css`. It loads last on both pages and inside every widget.

```css
/* Recolour everything */
:root { --fg-accent: #e0a030; }

/* Restyle one widget */
html[data-widget="clock"] { --fg-font: Georgia, serif; }
```

See [docs/theming.md](docs/theming.md) for every token and hook.

## Writing a widget

A widget is a folder with a `widget.yaml` and an `index.html`. A Python `backend.py` is optional. Drop the folder into `./widgets` and restart.

```
widgets/
  hello/
    widget.yaml
    index.html
```

See [docs/widgets.md](docs/widgets.md) for the full guide.

> **Trust warning.** A widget's `backend.py` runs inside the Foreground container with the same permissions as Foreground itself. Only install widgets from people you trust, and read the code first.

## Running the screen in kiosk mode on Windows

One way to make a Windows machine show Foreground with nobody touching it:

1. **Start Docker at sign-in.** In Docker Desktop settings, turn on "Start Docker Desktop when you sign in". The container restarts on its own because of `restart: unless-stopped`.
2. **Open the browser in kiosk mode at sign-in.** Create a shortcut to Chrome or Edge with these arguments and place it in the Startup folder (press Win+R, type `shell:startup`):

   ```
   "C:\Program Files\Google\Chrome\Application\chrome.exe" --kiosk http://localhost:8080/ --noerrdialogs --disable-session-crashed-bubble
   ```

3. **Sign in automatically** if the machine should recover from a restart by itself.
4. **Stop the screen sleeping** in Windows power settings.

If the browser opens before the container is ready it shows an error page. Reload it, or delay the shortcut with a small script that waits a few seconds first.

The display page hides the mouse pointer and shifts the grid by a few pixels every five minutes to reduce burn-in.

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Unit tests
pytest --ignore=tests/e2e

# Browser tests (need Chromium: `playwright install chromium`, or use an installed Chrome)
pytest tests/e2e
pytest tests/e2e --browser-channel chrome

# Run locally without Docker
FOREGROUND_CONFIG_DIR=./config FOREGROUND_WIDGETS_DIR=./widgets FOREGROUND_DATA_DIR=./data \
  EVENT_TOKEN=dev flask --app foreground run --port 8080

# Build the image and check it end to end
bash tests/docker_smoke.sh
```

The server must run with exactly one worker process, because focus state and the event bus live in memory. The container's entrypoint takes care of this.

## License

MIT. See [LICENSE](LICENSE). Widgets may carry their own licenses.
