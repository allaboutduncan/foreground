# Foreground

A self-hosted Flask service for an always-on screen. It shows a grid of widget cards, and any
widget can take the full screen when a trigger fires (a record plays, a meeting starts, a
schedule fires). Widgets are folders. Outside devices drive widgets by posting events over a
token-protected HTTP API. Runs as one Docker container on a trusted home or office network.

Read `README.md` for user-facing behavior, `docs/widgets.md` for the widget contract and
`docs/theming.md` for tokens and CSS hooks. Do not duplicate their content here.

## Commands

```bash
pip install -e ".[dev]"

pytest --ignore=tests/e2e                    # unit tests, about 3 seconds
pytest tests/e2e --browser-channel chrome    # browser tests, uses installed Chrome
pytest tests/e2e                             # same, after `playwright install chromium`

# Run locally without Docker
FOREGROUND_CONFIG_DIR=./config FOREGROUND_WIDGETS_DIR=./widgets FOREGROUND_DATA_DIR=./data \
  EVENT_TOKEN=dev flask --app foreground run --port 8080

bash tests/docker_smoke.sh                   # builds the image and checks it end to end
```

Run the unit suite before every commit. Run the browser suite when touching anything under
`foreground/static/`, `foreground/templates/` or a widget's `index.html`.

## Layout

| Path | Responsibility |
| --- | --- |
| `foreground/__init__.py` | `create_app()`: wires everything together |
| `foreground/manifest.py` | Parse and validate one `widget.yaml` |
| `foreground/config.py` | Parse `foreground.yaml`, resolve theme. Never raises. |
| `foreground/connections.py` | Connections widgets share (`ctx.connection`): the Home Assistant client, parsing of `connections:` |
| `foreground/arbiter.py` | Focus rules: claims, priority, ttl, pin, unpin, dismiss. Pure logic. |
| `foreground/sleep.py` | Sleep times: parsing of `sleep:`, whether one is running, `SleepState` |
| `foreground/bus.py` | In-process pub/sub with bounded per-subscriber queues |
| `foreground/registry.py` | Discover widgets, load backends, build instances, dispatch events |
| `foreground/context.py` | The `ctx` object handed to a widget backend |
| `foreground/scheduler.py` | APScheduler wrapper |
| `foreground/routes/api.py` | JSON API: state, events, stream, control, focus |
| `foreground/yamaha.py` | The Yamaha receiver client (`yamaha` connection): MusicCast and YNC APIs, one state |
| `foreground/routes/yamaha.py` | `/api/devices/yamaha`: the receiver panel's state and actions |
| `foreground/roku.py` | The Roku TV client (`roku` connection): ECP on port 8060 |
| `foreground/routes/roku.py` | `/api/devices/roku`: the TV panel's state, keys, power and launch |
| `foreground/pi.py` | The Raspberry Pi: CPU temperature, `fan:` parsing, `Fan` (switches a GPIO pin through `/dev/gpiochip0`) |
| `foreground/routes/pi.py` | `/api/devices/pi`: the Pi panel's state and fan mode |
| `foreground/routes/pages.py` | Display page, control page, widget files, `custom.css` |
| `foreground/static/` | `theme.css` (base tokens), `sdk.js` (widget SDK), `sleep.js` (the display's sleep screens), display, control and settings page JS and CSS, `devices/` (one script per device panel on the control page) |
| `foreground/static/milkdrop/` | Butterchurn (MilkDrop in WebGL 2, vendored), 16 chosen presets, `milkdrop.js` (`window.FgMilkdrop`: render loop, made-up beat, preset rotation), `LICENSE.md` |
| `foreground/static/pulsr/` | `app/` (pulsr's wallpaper build, vendored, never edited), `pulsr.js` (`window.FgPulsr`: the same player interface as `FgMilkdrop`, on that build), `LICENSE.md` (the pinned commit and how to upgrade) |
| `foreground/static/themes/` | One stylesheet per theme: `dusk.css`, `instrument.css`, `marquee.css` |
| `foreground/static/brand/` | The Foreground logo (`foreground-logo.png`, transparent, the Logo sleep screen) and the favicons made from its icon; `/favicon.ico` is served from here |
| `foreground/static/fonts/` | Bundled theme fonts (OFL) and their `LICENSES.md` |
| `foreground/widgets/` | Built-in widgets: clock, iframe, weather, stocks, calendar, cameras, lastfm, jellyfin, spotify, now-playing, collection, status, stream, slideshow, lights, visualizer, claude-usage |
| `tests/fixtures/widgets/` | Test widgets, including two that fail on purpose |
| `tests/mqtt_fake.py` | A small MQTT broker and a govee2mqtt stand-in for the Lights tests |

## Rules that must hold

- **One worker.** Focus state and the event bus live in memory. gunicorn runs `--workers 1`
  with threads. Never add workers or move state out of process without redesigning both.
- **A broken widget never stops the app.** Bad manifests, backends that raise, and routes that
  cannot be registered mark that one widget failed. Keep every widget-loading path inside a
  try that ends in "failed", not in a crash.
- **A bad config never stops the app.** `load_config` collects problems and returns.
- **Theme tokens only.** Every colour, gap, radius and font comes from a `--fg-*` variable.
  `theme.css` holds the fallbacks; each file in `static/themes/` sets the real values. No
  literal colours in widget HTML or page CSS; a test enforces this for widgets. Literal
  colours belong in theme files only.
- **Themes restyle with CSS alone.** A theme is one stylesheet that sets tokens for dark and
  light and restyles pages and built-in widgets through their documented classes. It is loaded
  after the page's own CSS and inside every widget, before `custom.css`. Widgets keep
  theme-neutral markup and layout; when a theme needs a new element, add it to the widget
  for all themes and document its class.
- **Two words, two meanings.** "Theme" is the design (`dusk`, `instrument`, `marquee`):
  config key `theme`, HTML attribute `data-style`. "Appearance" is `dark`, `light` or `auto`:
  config key `appearance`, HTML attribute `data-appearance`. `data-theme` is the palette in
  use, always `dark` or `light`, and is a stable hook that must keep that meaning.
- **Fonts are bundled.** Themes load fonts from `static/fonts/` only, never from the internet.
- **Stable hooks are a public contract.** The class names and `data-*` attributes listed in
  `docs/theming.md` cannot be renamed or removed. A design pass replaces stylesheets only.
- **No frontend build step and no JS framework.** Plain HTML, CSS and JavaScript.
- **Widget iframes are never reloaded** when a card changes view. Animations must carry
  through the fullscreen transition.
- **The display page owns the only event stream** and forwards events into widget iframes
  with `postMessage`. Widgets do not open their own stream.
- **DOM writes use `textContent`**, never `innerHTML`, for anything from events or settings.
  URLs from events or settings are scheme-checked before use.
- **Docs cannot drift.** `tests/test_docs.py` checks that every token, SDK function, `ctx`
  member and hook is documented. Update the docs in the same change as the code.

## Conventions

- Tests first: write the failing test, watch it fail, then implement.
- Conventional commit prefixes: `feat:`, `fix:`, `docs:`, `test:`, `chore:`.
- Runtime dependencies stay minimal: Flask, gunicorn, PyYAML, APScheduler, tzdata. Widgets
  that need more list them in their own `requirements.txt`; a built-in's is installed by the
  Dockerfile and repeated in the `dev` extra so its tests run. A built-in imports those packages
  inside functions, so a missing one is shown on its card instead of failing the widget.
- Built-in widgets follow the same contract as third-party ones. If a built-in needs a core
  feature, add it to `ctx` or the SDK and document it.
- Shell scripts keep LF line endings (`.gitattributes`). The server is deployed from a
  Windows machine, and CRLF breaks the container entrypoint.
- Module-level `clock` and `opener` in widget backends exist so tests can replace them.

## Key behavior to keep in mind

- Focus: highest priority active claim holds the screen, ties go to the most recent claim,
  Show pins above everything, Dismiss suppresses a claim until it ends and a new one starts.
- Event order: backend handlers, then frontends, then manifest event triggers.
- Priorities: status 80, cameras 70, visualizer 55, now-playing 50, lastfm, jellyfin and spotify 40 (they claim only when `take_screen` is on), others 0.
- `/api/state` carries `boot_id`. Pages reload themselves when it changes after a reconnect.
- Schedule triggers run in the container's `TZ`.
- Home Assistant is a connection (`connections.py`; the MQTT broker is the other), entered once on the settings page and stored under
  `connections:` in `foreground.yaml`. Widgets get a client with `ctx.connection("home_assistant")`; it is
  REST only, polled, with `urllib`. The token is never sent to a page (`GET /api/settings` reports only
  `set`), an empty token on save keeps the stored one, and a changed address drops it, so nobody on the
  network can have it sent to a server of their own.
- `status` is shown as **Focus** but keeps its id, hooks (`.status-*`, `data-status`) and event. Its facts
  come from Home Assistant (`busy_entity` every 3 seconds, `meeting_calendars` once a minute) or from a
  posted `status` event; whichever reported last wins. A busy entity that reads true is
  "meeting" (on a call, scheduled or not) and one that reads false is free even with a meeting under way;
  a meeting only makes the state "meeting" by itself when the entity is unreadable or unset. Above all of
  that, a calendar event whose title contains one of `focus_keywords` is "busy" whatever the entity says,
  and `meetings()` names that event when several are under way. Home Assistant gives no attendee
  response, so declined events count like accepted ones. On top
  of those sit a status and a timer set by hand (`POST /api/widgets/status/manual` and `/timer`, kept in
  `data/status/manual.json`). Order: busy, meeting, hand-set status, timer, done, free. "unknown" needs a
  source that has gone quiet and nothing set by hand. Deciding, claiming and emitting happen under one
  lock (`apply()`): three threads feed it.
- A widget's manifest can name a control page (`control: {label, page}`). The control page shows it in an
  iframe under the widget's rows and forwards the widget's events into it. The SDK marks that page
  `data-panel` and `data-view="panel"` instead of `data-widget`, so card styling stays off it.
- `cameras` shows Home Assistant cameras (`format: "entity:camera"`). Pictures come through its `/snapshot` route
  (`HomeAssistant.image()`, camera proxy, the stored token), shared per camera for a second and only for a placement's
  own cameras; the page fetches them as blobs and swaps them into the one `<img>` per camera. Triggers are polled every
  2 s (`poll`); the `triggers` setting (`options:triggers`) or, when empty, the doorbell and motion entities on a chosen
  camera's device. Devices and areas come from one template (`HomeAssistant.render()`, read every 10 minutes, a
  minute after a failure), else `/api/states` with no devices. `kind()`: an `event` of class doorbell or motion, a
  binary sensor ending `_doorbell`/`_ding`/`_visitor`/`_ring`/`_chime`/`_press(ed)` (ring) or of class motion,
  occupancy or moving. A binary sensor fires off to on; an event entity on a new state (not after `unavailable`);
  the first answer only teaches. Each fire emits `alert` `{instance, kind, camera, takeover}`; a takeover claims for
  `takeover_seconds`, and a ring claims with `renew=True` (`FocusArbiter.claim`), which lifts a Dismiss. Classes `cam-`.
- `calendar` reads the entities in its `calendars` setting through the connection and merges them; an
  event's `calendar` is its calendar's place in that setting, counted from 1.
- `lastfm` needs a Last.fm Pro account behind its API key since 1 December 2026: it only calls read
  methods (`user.getRecentTracks`, `track.getInfo`), and those are no longer free.
- `lastfm` polls Last.fm from the backend (the API key never reaches a page) and emits `changed`;
  the frontend then asks for `/state`. Last.fm gives no playback position: the start time is the
  scrobble's once one exists for this play, otherwise when the track was first seen, otherwise unknown.
- `jellyfin` is the same design as `lastfm` with `jf-` classes; its page was derived from the Last.fm
  page, so a change to one usually belongs in both, and each theme styles both. It reads `/Sessions`
  (real position and pause) and `/Items` for recent plays; covers load in the browser from the server.
- `spotify` is the third copy of that design, with `sp-` classes; a change to one page usually belongs
  in all three, and `tests/test_widget_spotify.py` checks each theme styles it as it styles Jellyfin.
  It signs in with OAuth through its own connect page (`/api/widgets/spotify/connect`, linked from
  the settings page by the manifest's `setup` key). Spotify redirects only to https or to
  `http://127.0.0.1`, so on plain http the user pastes the redirected address back. The refresh token
  lives in the widget's data folder under client ID and the `account` setting, not the instance id,
  because instance ids shift. The secret and tokens never reach a page, `/state` or a log line.
  A track paused for 5 minutes counts as nothing playing.
- `stocks` asks Yahoo Finance's chart endpoint from the backend, one request per symbol (the batch quote
  endpoint answers 401) and with the `User-Agent` `Mozilla/5.0` (Yahoo answers 429 to urllib's own and to a full Chrome one sent from Python). Quotes are
  cached per symbol for `refresh_minutes` and shared by placements; a failure is remembered for 60 seconds
  (so an outage is not retried by every request) and keeps the last quote, marked
  stale, and an unknown symbol (404) is remembered as such. The day's change is the price against
  `chartPreviousClose`. The page shows a currency only for a code of three capitals: an index has none,
  and Yahoo writes pence as `GBp`, which a browser would read as pounds. A price under 10 keeps up to four
  decimals, so a currency pair's move shows. The same answer carries the day's prices in
  5-minute steps (`interval=5m`); the backend sends them as `points`, each `[0 to 1 through the session, price]`,
  and the page draws them as an SVG behind the text (`.stk-chart`). The session's length is Yahoo's trading
  period but its start is the day's first price, because after the close Yahoo names the next session.
  Yahoo is asked outside the shared lock, one request per
  symbol at a time. Classes are `stk-`.
- `stream` is frontend only, like `iframe`: the display's browser loads the address itself, into one `<img>`
  (MJPEG, or a snapshot reloaded every `refresh` seconds with a `_fg` cache-buster) or one `<video>` (muted,
  looping). `kind: auto` is video for a path ending in a video extension, image otherwise. The element is
  made once and never replaced; when it cannot load, the page shows "No signal" and asks again every 10
  seconds. Chrome reports nothing when a running MJPEG stream ends (no `error`, and the resource timing
  entry is written at the first frame), so only `refresh` notices one: the next request is made `refresh`
  seconds after the last picture arrived, never on a fixed interval. A video whose position has not
  moved between two 10-second checks counts as failed.
  Its state is `data-stream` on `<html>`, not `data-state`, which belongs to cards and control rows.
- Sleep: the server decides. `SleepState` (in `sleep.py`, built in `create_app()`) is ticked every second and on
  each `/api/state`; its answer `{asleep, show, until}` is in `/api/state` and published as `core` / `sleep`. The
  display shows its `.fg-sleep` layer when `asleep && !holder`, so a takeover always wins; `/?sleep=<kind>` forces it.
  When a sleep time starts, `on_start` calls `FocusArbiter.unpin()`, which drops a Show pin and leaves claims alone.
  Wake (`POST /api/control/wake`) is held in memory and lasts until a later start. A sleep time's `days` are the
  days it starts on; times are `HH:MM` text or a whole number of minutes (PyYAML reads unquoted `22:30` as 1350),
  and a save rewrites them as `HH:MM`. Time is the container's `TZ`, read through `sleep.clock`, which tests replace.
- `now-playing` is driven by [record-pi](https://github.com/allaboutduncan/record-pi), a separate repo for
  a Raspberry Pi; the event formats in `README.md` are the contract between the two. With `lyrics` on, the
  backend looks a new track up at LRCLIB (`/api/search` by title and artist, timed lyrics preferred, then
  the same album) on its own thread (`spawn`, which tests replace) and emits `lyrics`; the page then asks
  `/lyrics`. An `audio` event's `position` is kept with the time it arrived and the track it belongs to,
  and is trusted for 90 seconds. The page takes `position` from a forwarded `audio` event only when it names
  no `title`; a named match's position reaches the page as the backend's `position` event, sent only when it is
  for the song on show. It also reads `/lyrics`, and times it with its own clock. Lyrics show fullscreen only.
- `now-playing` guesses the next song on a side (`guess_next`, on by default). record-pi posts `quiet` and `sound`
  `{after}`; sound back within 30 s (`GAP_LONGEST`) is a gap, and `gap_ends_song()` decides whether it ended the song on
  show (last fifth or 30 s of its length, else 90 s in). With no gap, `run_on()` (the 1 s tick, module `tick`) moves on 5 s
  past the listed end while `hearing`. Guessing needs `hearing` reported and an `audio` event within 90 s. The side comes
  from `ctx.read("collection", "next?title=&artist=&album=")` (`next_on_side()`, kept 2 minutes). A guess is shown and
  timed from its gap, its lyrics fetched ahead, but stored in history only when a `track` names it (`same_song()`), with
  `played_at` its start; one named match confirms it, `AGAINST_NEEDED` (2) others in a row drop it. `/lyrics` reports
  `guess {confirmed, age}`; the visualizer keeps its last record decision for an unconfirmed guess under 10 s. A new
  side is never guessed (Phillip, 2026-12-09) and a guess looks like any song. The collection stamps a row with Now
  Playing's `played_at` when it names the same song and is under 5 minutes old, so Played At is the gap.
- `collection` and `now-playing` draw the same muted record (the cover or art as its label, vinyl mixed from
  `--fg-text` and `--fg-surface-raised`, 33 1/3 rpm); a change to one usually belongs in both. `collection`'s
  `current.side` is `{track, tracks}` from `side_of()` (positions sharing the letters of the matched one), and the
  page draws one groove band per track and lights the playing one. Now Playing turns its record while a track
  is shown and a `track` or `audio` event came within 5 minutes (`data-np-spin`). Fullscreen only, its
  `record_image` setting (`data-np-image`) swaps in `.np-sleeve`: `cover` over the record when there is art,
  `combo` beside a record shifted out of its right side; the card always shows the record.
  The page splits credits off a title (`splitTitle()`: a trailing `(...)`, `[...]` or ` - ...` that starts
  `feat.`/`ft.`/`with`/`from` or names a remaster, live, edit, mix and the like) into `.np-credit`, and
  `fitTitle()` shrinks `.np-title` to two lines (to 45% of the theme's size, then cut). Display only: the
  stored title, history and the collection's matching keep the whole title.
- `ctx.listen(widget_id, event, handler)` lets one widget's backend hear events posted to another; listeners
  run after the widget's own handlers and are dropped when the listening widget fails.
- `collection` listens to `now-playing`'s `track` events. A song is pending until it has stood 40 seconds (a
  guess replaced sooner is dropped), then stored in `data/collection/plays.sqlite3`, matched to a record
  (`match()`: title plus artist through the Track List column; own records beat compilations; ties go to
  the record already playing, then the album named), given a sitting, and sent to Coda as one row. Each row carries the song's length in seconds (`length_column`, `Seconds`):
  the matched track list's `(3:10)`, else a `duration` posted with the `track` event, else LRCLIB (`look_up_lengths`, asked once
  per song, outside the lock), else none. A 400 on a row with the length is sent again without it, and the column is left out
  until the collection is next read (`no_length_column`). Rows
  wait unsent while Coda is down. A records table synced by the Discogs Collection Sync Pack is read as it is: `PACK_NAMES` maps the widget's column names to the Pack's (`Title`, `Tracklist`, `Cover Image`, `Release Id`), compared without case or spacing, and a filled column of the widget's own name wins; those Pack names come from the Pack's source and have not been seen in a synced table. It never writes the records table: `Plays` and `Last Played` are Coda
  formulas over the songs table. The recent list is newest first by the time in Coda's `Last Played` (a date and time, though shown as a date; `[:10]` alone tied a day's records in table order), then by the songs logged here when Coda gives a date alone. Counts shown at once are local (`state["local"]`, trusted 15 minutes);
  the collection is re-read every 10 minutes. Network work runs on its own thread (`spawn`) or the
  5-second timer, one round at a time (`working`), never in the event's thread.
  Its setup guide (tables, columns, formulas) is `foreground/widgets/collection/README.md`; keep it in step
  with the backend. Its tests use a stand-in for Coda; it has run against a real Coda doc once, on
  2026-12-02, where reading the collection, matching, covers and logging rows were reported working.
- `ctx.read(widget_id, path)` reads another widget's `GET` route in process (through `app.test_client()`,
  kept on `registry.app`); `None` on an error status. `lights` uses it to follow spotify, jellyfin and lastfm.
- `lights` colours MQTT lights from the cover of what plays. Everything is set on the settings page, not
  the control page (which is for show and dismiss only). The broker is the `mqtt` connection (`connections.py`,
  `Mqtt`: host, port, user, password, prefix, `ping()`; only the address is required), with the same
  write-only password rule as the Home Assistant token. Without it, `GOVEE_MQTT_HOST`,
  `_PORT`, `_USER`, `_PASSWORD`, `_DISCOVERY_PREFIX` from the environment are used (Phillip's compose edits
  kept conflicting on pull, so they left docker-compose.yml). Every tick compares the broker in use with the
  one wanted and reconnects when they differ; callbacks from an old client are ignored. Lights come from Home Assistant discovery
  (`<prefix>/light/+/config`, JSON schema, RGB, with a state topic; optimistic ones such as govee2mqtt's
  segments are left out). govee2mqtt retains neither configs nor states, so on connecting the backend
  publishes `online` to `<prefix>/status`, and asks again (every 10 s, 3 times) while a light's state is
  unheard. Sources: now-playing counts as playing for 90 s after a `track` or `audio` event (heard with
  `ctx.listen`, cover from `/now`); the others through `/state` (`playing`, `track.image`, not `paused`). The
  latest to start wins. Colour (`pick()`): the most common of 12 median-cut colours, else the most vivid with
  2% of the cover, else warm white, raised to full value. Commands carry `state` and `color` only, never
  brightness; a fade is `fade_seconds` of steps 0.25 s apart, and a newer change stops an older one (`generation`).
  Only chosen lights that are on are taken; the state each had is kept and given back (scene, colour
  temperature, or colour by fade) after `idle_seconds` of nothing playing, on sync off or unticking, unless the
  light is off by then. Chosen lights (`lights`) and on/off (`sync`) are the widget's own settings; the list
  is ticked with `format: "options:lights"`, which the settings page fills from the widget's `GET /lights`. govee2mqtt announces 15 s after
  `online` (`HASS_REGISTER_DELAY`), so `/lights` answers `pending` while the list is empty or a state is unheard,
  and the page asks again every 5 s for a minute; `/lights` asks govee2mqtt again at most every 20 s.
  The list found is cached in `data/lights/lights.json`. No manual-override rule yet: Phillip has not decided one.
  Music mode: lights ticked in `music_lights` (`format: "options:music-lights"`, only lights whose discovery `effect_list` has
  `Music: <mode>` entries) get one `{"state":"ON","effect":"Music: <mode>"}` while now-playing leads (`sync["leader"]`, which
  outlives a quiet spell until `idle_seconds`), and are put back like the rest. `music_mode()` picks the setting's mode, else
  Energic, Rhythm, Dynamic, Spectrum, else the first. A light in both lists takes the cover's colour when another source leads;
  one only in `music_lights` is put back. govee2mqtt lists and sets music modes only through Govee's cloud (`GOVEE_API_KEY`);
  its LAN path cannot, and it always sends `autoColor`, so the cover colour cannot seed a music mode.
- Devices: a connection named in `DEVICES` (`connections.py`) gets a panel in the control page's right-hand column
  (`.fg-control-devices`, beside the list at 900px and up, under it on a phone) once set up; `/api/state` lists them in
  `devices`. Each panel is `static/devices/<name>.js`, which sets `window.fgDevices[name]`, and its routes are under
  `/api/devices/<name>`. Setup (address, Test connection) stays on the settings page. A client may have an
  `explain(exc)` of its own, which the test route uses in place of `connections.explain`.
- `yamaha` (the receiver): `Yamaha.ping()` returns the model, shown by the settings page's test (`detail`). The API is
  picked by asking, MusicCast (`/YamahaExtendedControl/v1`) first, then YNC XML (`/YamahaRemoteControl/ctrl`); what the
  receiver has (inputs, programs, ranges, tone) is cached per address for 10 minutes and dropped on any failure, status
  is asked on every poll (the panel polls every 3 s while visible). YNC programs come from `desc.xml`, else a fixed
  RX-V list; "Straight" is a switch of its own there. Actions are checked against the receiver's own lists and ranges.
  Phillip's receiver is an RX-V479; which API it answers is not known yet. Input names and the inputs offered are
  the connection's `names` (`{id: text}`) and `shown` (`[ids]`, absent is all), the `Kind`'s `extra_keys` (parsed by
  `yamaha.parse_inputs`, not passed to the client). The settings page edits them from `GET /api/devices/yamaha/inputs`
  (the receiver's own names); the panel's state is passed through `yamaha.arrange()`, which keeps the input in use
  (`hidden: true`). The receiver is always sent its own id.
- `roku` (the TV): ECP over plain HTTP on 8060, no sign-in. `ping()` returns the TV's name. `/state` reads
  `query/device-info` (`power-mode` `PowerOn` is on, anything else off), `query/active-app` and `query/apps` (inputs
  are `type="tvin"`, apps `appl`; menus and screensavers are left out; cached per address for 60 s). Keys are a fixed
  list (`roku.KEYS`), launch only takes an id the TV listed. A 403 means "Control by mobile apps" is off on the TV.
  ECP has no volume level, so volume is buttons (held, they repeat). The panel polls every 5 s while visible.
- `pi` (the Raspberry Pi Foreground runs on): not a connection. `/api/state` lists it in `devices`, after the connections,
  while `Fan.present()`: a temperature can be read (`pi.thermal_path`, the kernel's millidegrees; readable in a container
  as is) or a fan pin is set. The fan section is `fan: {pin, on_at, off_at}` in `foreground.yaml`, edited on the settings
  page's Fan panel; no section means Foreground switches nothing. `temperature_unit: C|F` (top level, so it outlives
  the fan section) is how pages show temperatures and the unit `on_at` and `off_at` are written in; `FanConfig.on_c`/`off_c`
  convert, and `/state` and `/api/settings` answer in the unit. `Fan` is ticked every 5 s and on each `/state`. Auto is
  on at `on_at`, off at `off_at`, unchanged between; On and Off are set on the control page, held in memory (back to Auto
  on restart). The fan runs at `SAFETY_C` (80) whatever the mode, and in Auto when no temperature can be read. The pin is
  driven with the GPIO uAPI v1 ioctls on `/dev/gpiochip0` (no package), held open while Foreground runs; the container
  needs the device (README: `docker-compose.override.yml`, git-ignored). `open_line` and `thermal_path` are module level
  for tests. A pin already claimed (`dtoverlay=gpio-fan`) answers EBUSY, explained on the panel.
- `visualizer` draws MilkDrop presets with Butterchurn (`static/milkdrop/`; MilkDrop 3 is DirectX and cannot run in a
  browser). Both sources are off by default, since every built-in runs placed or not. The backend decides and claims
  (ttl 10 s, renewed every 2 s tick): Spotify through `ctx.read("spotify", "state")`
  (playing, not paused) when `spotify` is on; a record for 90 s after a now-playing `track`/`audio` event (`ctx.listen`), when
  `records` is `always`, or `no-lyrics` and `ctx.read("now-playing", "lyrics")` is off or has `status` none (`loading`, `synced`
  and `plain` leave the screen to Now Playing). The latest source to start leads the caption. Priority 55 sits between
  now-playing and cameras on purpose. record-pi (one arecord, split) posts the record's live sound as `levels` events on
  `visualizer`, 20 frames a second in batches of 2: each channel at 128 signed-byte points (8-sample averages) plus `hi`,
  the treble as a 0..1 figure. The backend only notes them (`live` in /state); the page hands them to `player.feed()`,
  which plays each frame at its own time, upsamples to 1024 and adds `hi` as noise. Without frames for 0.4 s (Spotify
  always: its sound never reaches the Pi) `milkdrop.js` makes up a beat. Both reach Butterchurn through
  `render({audioLevels})` (an `AudioContext` is created only because Butterchurn wants one; nothing plays). The page
  draws full screen always and on the card only while playing (15 fps, low); hidden, it stops and the canvas's context is
  given back, so each start makes a new canvas. `quality` scales the canvas (0.4, 0.6, 1) for the Pi 4. The sleep screen
  `visualizer` (`sleep.py` SHOWS) loads the same scripts lazily from `sleep.js`, calm presets, no beat, dimmed by
  `--fg-sleep-visualizer-opacity`, and falls back to the Starfield without WebGL 2. Presets were picked by hand from
  butterchurn-presets 2.4.7's `presets/converted/*.json` into `presets.js` (`{lively, calm}`).
- The visualizer's `engine` is `butterchurn` or `pulsr`; `preset` and `pulsr_look` are `cycle` or one name, and their choices in
  `widget.yaml` must match `presets.js` and `LOOKS` (a test checks). pulsr draws records only: the page uses Butterchurn while
  the source is `spotify`, and after pulsr drew nothing for 30 s (until the page reloads). `pulsr.js` opens
  `app/wallpaper.html?webgl` in an iframe, works 64 bands an ear out of each `levels` frame and pushes them into
  `window.pulsrWallpaper.ring`, pulsr's debugging hook, not a promised interface: `tests/e2e/test_pulsr.py` fails if an
  upgrade drops it. pulsr reloads its own page when the graphics are lost, so the player looks the inner window up on every tick.
- `claude-usage` shows the Claude plan's 5-hour and weekly limits from Claude Code's status line JSON (`rate_limits.five_hour`,
  `.seven_day`: `used_percentage`, `resets_at` in epoch seconds; Pro/Max only, after a session's first answer). `foreground-usage.sh`
  (bash + curl, LF endings, served at `/api/widgets/claude-usage/foreground-usage.sh`), set as the status line on the user's
  computer with Foreground's address and `EVENT_TOKEN` as arguments, posts it as a `statusline` event in the background and prints
  `5h N% · week N%` (or runs `FOREGROUND_STATUSLINE`). No Anthropic credential reaches Foreground, by Phillip's choice (2026-12-15),
  over polling the undocumented OAuth usage endpoint. The handler cuts the event's dict down in place to what is kept (no folders,
  no cost), so the bus never carries the rest. Windows match when `resets_at` agree within 120 s and keep the highest percent; a
  later reset replaces, an earlier one is ignored. Kept in `data/claude-usage/usage.json`. The status line gives no running token
  total, so the session shows tokens in context; "Active" is `cost.total_api_duration_ms`. Backgrounds `clay`, `paper`, `night`
  use `--fg-claude-*` tokens (set once in `theme.css`) and the bundled Source Serif 4; `theme` is a plain card. Classes `cu-`.
- Adding a theme: add `static/themes/<name>.css`, then add the name to `THEMES`, `THEME_INFO`
  and `THEME_SWATCHES` in `config.py`. `tests/test_themes.py` checks palettes and fonts.
- Old configs with `theme: dark|light|auto` are read as the appearance; keep that working.

## Not built yet

- **A picker for the busy entity**: calendars are ticked from a list (`format: "entity:calendar"`), but the
  Focus widget's `busy_entity` can be of any domain and is still typed by hand.

## Known issues (deferred from code review)

- Each open display or control page holds one server thread (32 available).
- A non-string `instance_id` sent to control or focus routes returns 500, not 404.
- `/api/control/dismiss` accepts cross-site form posts. No Origin or Host checks anywhere.
- An oversize chunked event body returns 400, not 413.
- A user widget named like `clock-2` can collide with a second `clock` placement.
- A widget that fails during `setup` can leave `ctx.every` jobs running.
- An invalid clock `locale` stops the clock updating.
- A negative `lost_contact_seconds` leaves status on "unknown".
- `"meeting": {}` is not treated as a meeting.
- The status widget's silence check, hand-set status expiry and timer use wall-clock time, not a monotonic clock.
- `POST /api/widgets/status/manual` and `/timer` have no login, like the control page they serve.
- The Home Assistant token is kept in plain text in `foreground.yaml` (and in `foreground.yaml.bak` if it
  was typed there by hand).
- A posted `status` event and the Home Assistant poll overwrite each other's facts when both are in use.
- `POST /api/control/wake` has no login, like the other control routes.
- A Focus status set by hand with no time limit is a claim, so it holds the screen through a sleep time until cleared.
- Sleep times use wall-clock time: a clock change (DST, a corrected clock) can start or end one early or late.
- In the Marquee theme the control page's header is 13px too wide on a 400px phone (the Dismiss button).

- A LAN user can fill the Spotify sign-in's pending list: `connect/start` has no cap (entries last 10 minutes).
- A Spotify sign-in is bound to an instance id between Connect and Finish; rearranging placements in
  between can store it under another placement's `account` name.
- A failed https Spotify callback with an unknown state returns to the connect page without an
  instance; that page then shows the first placement and its Connect button is refused.
- The manifest `setup` path check accepts a trailing newline (a dead link, nothing worse).
- A stocks symbol Yahoo answers 404 for is "No quote" for `refresh_minutes`, even if it had a price before.
- The stocks page's own once-a-minute refresh has no browser test (the stale test reloads the page).
- A Yahoo answer without `meta.symbol` counts as unavailable, though the configured symbol would do.
- Lights: the settings page has no login; anyone on the network can point the widget at another broker
  (without the stored password).
- Lights: publishing `online` to `homeassistant/status` makes every discovery integration on the broker announce
  again, not only govee2mqtt.
- Lights: a fade sends four commands a second per light; a light govee2mqtt can only reach through Govee's cloud
  can hit its rate limit.
- The Roku routes have no login, like the control page.
- The Pi fan's mode route has no login, like the control page.
- The receiver routes have no login, like the control page. Volume goes as high as the receiver allows (+16.5 dB on YNC).
- A cameras takeover wins over a sleep time like any other, so motion at night lights the screen.
- The cameras routes have no login, like the control page: anyone on the network can see the chosen cameras' pictures.
- Double-clicking Finish on the Spotify connect page can show "Connected" beside "expired".
- A second Spotify poll waits for the first; with Spotify slow, a forced poll can queue behind the timer's.

## Never verified

- The Claude usage widget has only run against status line JSON shaped like Claude Code's documentation, never against a real
  Claude Code session; the reporter has not run in Git Bash on Windows.

- The visualizer, pulsr included, has only run in headless Chromium or Chrome on a desktop, never on the Pi 4's GPU or the TV. The frame rate it
  holds there at each `quality` is not known.

- The cameras widget has only run against a stand-in for Home Assistant, never a real one or a real doorbell. The
  discovery template's functions (`device_id`, `area_id`, `tojson`) are documented but the template has not been
  rendered by Home Assistant; which entities each doorbell brand creates comes from integration docs.

- The Pi fan has only run against a fake GPIO line and a fake thermal zone file. The ioctl numbers and the request's
  layout are checked against the kernel's definitions in a test, never on a Pi. What a released line does when Foreground
  stops (kept as last set, it is assumed) is not known.

- The Roku panel has only run against a stand-in shaped like Roku's ECP documentation, never against a TV. `PowerOn`
  is not in Roku's key list (Roku TVs are reported to take it); `is-tv` and the `tvin` apps are not documented either.
- The Yamaha receiver has only run against stand-ins for both APIs (`tests/yamaha_fake.py`), written from Yamaha's
  YXC specification and from what YNC clients send, never against a receiver.

- Lights music mode has only run against the govee2mqtt stand-in, never an H618A. The `Music: <mode>` names come from
  govee2mqtt's `list_scene_names`; which modes the H618A's cloud capability lists is not known.
- The Lights widget has only run against a stand-in for govee2mqtt written from its source code
  (`src/hass_mqtt/light.rs`, `src/service/hass.rs`), never against govee2mqtt or real lights. Whether its
  state's `effect` is cleared when a colour is set is not known; a stale one would be put back as a scene.
- The weather widget has only run against a hand-written sample response.
- The Last.fm widget has only run against answers shaped like Last.fm's documentation, never against
  the live API. Its larger-cover address (`/770x0/` in place of `/300x300/`) is undocumented; the page
  falls back to the 300px cover when it does not load.
- The Spotify widget and its sign-in have only run against a stand-in shaped like Spotify's
  documentation, never against Spotify. What "nothing playing" really answers is undocumented; the
  backend takes 204, an empty body and a missing item all to mean it.
- The sleep screens have only run in Chrome on a desktop, never on the TV.
- The stream widget has only run against a faked camera in the browser tests (a still PNG), never against
  a real MJPEG stream, snapshot camera or video.
- The stocks widget's tests run against a stand-in for Yahoo Finance. The endpoint is unofficial and
  undocumented; the widget ran against it once, on 2026-12-01 (a US share, an index, a London share and
  an unknown symbol), and it can change or refuse without notice.
- Lyrics have only run against a stand-in for LRCLIB shaped like what its client libraries read
  (`syncedLyrics`, `plainLyrics`, `albumName`, `duration`, `instrumental`), never against lrclib.net, and
  the `position` record-pi sends rests on Shazam's `matches[0].offset`, which has not been seen live.
- The Jellyfin widget has only run against answers shaped like Jellyfin's API documentation, never
  against a running server.
- The Home Assistant connection, the calendar widget and the status poll have only run against answers
  shaped like Home Assistant's REST documentation and the status-pi source code, never against a running
  Home Assistant. Whether `GET /api/calendars/<entity>` includes an event already under way at `start`
  is assumed, not checked.
