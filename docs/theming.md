# Theming Foreground

Foreground ships with three themes. Each has a dark and a light palette. Everything is styled through named CSS variables called tokens, so you can restyle the whole display, or a single widget, from one file.

## Themes

| Theme | Config value | Look |
| --- | --- | --- |
| Dusk (default) | `dusk` | Borderless, deeply rounded cards on a blue-grey ground with one warm accent. Light type weights and tinted status cards. |
| Instrument | `instrument` | Hairline-framed panels on near-black, each with a header strip showing its name and grid position. Monospaced numerals and one lime accent. |
| Marquee | `marquee` | Square blocks with tight gaps and big condensed capitals. The status card fills with its state's colour. |

## Choosing a theme and an appearance

There are two choices:

- **Theme**: Dusk, Instrument or Marquee.
- **Appearance**: Dark, Light or Auto. Auto follows the light or dark preference of the browser showing the page.

Ways to set them, in order of precedence:

1. The settings page at `/settings`. Picking a theme previews it on that page. Save applies it to the display at once.
2. `config/foreground.yaml`: `theme: instrument` and `appearance: light`.
3. `docker-compose.yml`, for a fresh install: `FOREGROUND_THEME` and `FOREGROUND_APPEARANCE`.

The defaults are `dusk` and `dark`.

Configs written before themes existed used `theme: dark`, `theme: light` or `theme: auto`. Those still work and are read as the appearance. The same goes for `FOREGROUND_THEME`.

## Your own styles: `config/custom.css`

This file loads last on the display page, the control page, the settings page, and inside every widget. Anything in it wins over the theme. Reload the page after editing it.

Recolour everything by changing a token:

```css
:root { --fg-accent: #e0a030; }
```

Change a token for one palette only:

```css
:root[data-theme="light"] { --fg-bg: #f7f3ea; }
```

Change something for one theme only:

```css
:root[data-style="marquee"] { --fg-gap: 8px; }
```

Restyle one widget. Inside a widget, the `<html>` element carries the widget's name:

```css
html[data-widget="clock"] { --fg-font: Georgia, serif; }
html[data-widget="now-playing"] .np-title { text-transform: uppercase; }
```

Restyle the frame around one card on the display page:

```css
.fg-card[data-widget="now-playing"] { border: 2px solid var(--fg-accent); }
```

Change the fullscreen transition speed:

```css
:root { --fg-transition: 800ms ease-in-out; }
```

## Tokens

| Token | Meaning |
| --- | --- |
| `--fg-bg` | Screen background behind the grid |
| `--fg-surface` | Card background |
| `--fg-surface-raised` | Raised areas inside a card, rows and buttons on the control page |
| `--fg-border` | Card and divider lines |
| `--fg-text` | Primary text |
| `--fg-text-muted` | Secondary text |
| `--fg-accent` | Highlights and active controls |
| `--fg-good` | Positive status, such as "free" |
| `--fg-warn` | Caution status, such as "focus" or "in a meeting" |
| `--fg-bad` | Negative status, such as "busy" or a failed widget |
| `--fg-on-status` | Text drawn on top of a status colour or the accent |
| `--fg-shadow` | Card shadow |
| `--fg-radius` | Card corner radius |
| `--fg-gap` | Space between cards and around the grid |
| `--fg-font` | Main type family |
| `--fg-font-display` | Headline type family. Same as the main one except in Marquee. |
| `--fg-font-mono` | Monospace type family |
| `--fg-transition` | Timing of the fullscreen transition |

Colour tokens have a value for each palette of each theme. The rest have one value per theme.

### Weather backdrop tokens

The weather widget draws a background that matches the conditions. Its colours are the same in every theme, so they are set once in `theme.css`. A theme or `custom.css` can override any of them. Each look is a gradient from one colour to another.

| Token | Look |
| --- | --- |
| `--fg-weather-clear-from`, `--fg-weather-clear-to` | Clear day |
| `--fg-weather-clear-night-from`, `--fg-weather-clear-night-to` | Clear night |
| `--fg-weather-partly-cloudy-from`, `--fg-weather-partly-cloudy-to` | Partly cloudy day |
| `--fg-weather-partly-cloudy-night-from`, `--fg-weather-partly-cloudy-night-to` | Partly cloudy night |
| `--fg-weather-cloudy-from`, `--fg-weather-cloudy-to` | Cloudy day |
| `--fg-weather-cloudy-night-from`, `--fg-weather-cloudy-night-to` | Cloudy night |
| `--fg-weather-fog-from`, `--fg-weather-fog-to` | Fog |
| `--fg-weather-rain-from`, `--fg-weather-rain-to` | Rain |
| `--fg-weather-heavy-rain-from`, `--fg-weather-heavy-rain-to` | Heavy rain |
| `--fg-weather-storm-from`, `--fg-weather-storm-to` | Thunderstorm |
| `--fg-weather-snow-from`, `--fg-weather-snow-to` | Snowy day |
| `--fg-weather-snow-night-from`, `--fg-weather-snow-night-to` | Snowy night |
| `--fg-weather-sleet-from`, `--fg-weather-sleet-to` | Sleet and freezing rain |
| `--fg-weather-text` | Primary text on the backdrop |
| `--fg-weather-text-muted` | Secondary text on the backdrop |
| `--fg-weather-shape` | Clouds, halos and rain streaks, and the surfaces and lines a theme draws on the backdrop |
| `--fg-weather-flake` | Snowflakes |
| `--fg-weather-sun` | The sun |
| `--fg-weather-moon` | The moon |

While the backdrop is drawn, the weather widget points `--fg-text`, `--fg-text-muted`, `--fg-accent`, `--fg-warn`, `--fg-border` and `--fg-surface` at these tokens inside its own page, and sets `--fg-shadow` to none, so every theme's weather styling stays readable on the gradient.

### Sleep tokens

The display's sleep screens (see "Sleep schedule" in the README) are dark in both appearances, so each theme sets these once, outside its dark and light palettes. `theme.css` holds fallbacks.

| Token | Meaning |
| --- | --- |
| `--fg-sleep-bg` | Behind every sleep screen; all of the Black screen. Pure black in every theme. |
| `--fg-sleep-sky-from`, `--fg-sleep-sky-to` | The Starfield's night sky, a gradient from top to bottom |
| `--fg-sleep-star` | The Starfield's stars |
| `--fg-sleep-logo-1`, `--fg-sleep-logo-2`, `--fg-sleep-logo-3`, `--fg-sleep-logo-4` | The colours of the glow behind the Logo, taken in turn at each bounce; the logo itself keeps its own colours. Each theme uses its dark accent, good, warn and bad, so the Logo looks the same in the light appearance. |

The starfield is drawn on a canvas, which reads its three colours once each time it is shown.

| Token | Meaning |
| --- | --- |
| `--fg-sleep-visualizer-opacity` | How bright the Visualizer sleep screen is, from 0 to 1 (0.6 in `theme.css`). It is the visualizer's own colours, dimmed. |

### Visualizer tokens

MilkDrop draws its own bright colours in every theme and appearance, so the `visualizer` widget's caption is light text on a dark shade whatever the palette. Set once in `theme.css`; a theme or `custom.css` can override them.

| Token | Meaning |
| --- | --- |
| `--fg-viz-bg` | Behind the visualizer while it draws |
| `--fg-viz-scrim` | The shade under the caption, a gradient up from the bottom |
| `--fg-viz-text` | The caption's title |
| `--fg-viz-text-muted` | The caption's source and artist |

### Claude usage tokens

The `claude-usage` widget's three backgrounds use Claude's own colours, the same in every theme and appearance. They are set once in `theme.css`; a theme or `custom.css` can override them. On those backgrounds the widget points `--fg-text`, `--fg-text-muted` and `--fg-border` at these tokens inside its own page. The fourth background, `theme`, uses the theme's tokens.

| Token | Meaning |
| --- | --- |
| `--fg-claude-clay`, `--fg-claude-clay-deep` | The clay background, a gradient into the deep one at a corner; the bars on paper and night |
| `--fg-claude-clay-light` | The large spark on the clay background |
| `--fg-claude-paper`, `--fg-claude-paper-deep` | The paper background, a gradient; the text and bars on clay and night |
| `--fg-claude-ink`, `--fg-claude-ink-muted` | Primary and secondary text on paper |
| `--fg-claude-ink-line` | Bar tracks and lines on paper |
| `--fg-claude-night`, `--fg-claude-night-raised` | The night background, a gradient |
| `--fg-claude-glow` | The clay glow in a corner of the night background |
| `--fg-claude-on-clay-muted`, `--fg-claude-on-clay-line` | Secondary text, and bar tracks and lines, on clay |
| `--fg-claude-on-night-muted`, `--fg-claude-on-night-line` | Secondary text, and bar tracks and lines, on night |
| `--fg-claude-serif` | The serif the percentages and figures are set in on the three Claude backgrounds: Source Serif 4, bundled |

The display page also uses a few internal variables that it sets itself. They are not meant to be overridden: `--fg-columns`, `--fg-rows`, `--fg-shift-x` and `--fg-shift-y`.

## Stable hooks

These class names and attributes do not change between releases, so your CSS keeps working.

**On every page and inside every widget** (on the `<html>` element)

| Attribute | Values | Meaning |
| --- | --- | --- |
| `data-theme` | `dark`, `light` | The palette in use. Auto is already resolved to one of the two. |
| `data-style` | `dusk`, `instrument`, `marquee` | The theme |
| `data-appearance` | `dark`, `light`, `auto` | The appearance as chosen. Pages only, not widgets. |

**Inside a widget** (on the widget's own `<html>` element)

- `data-widget="<widget id>"`
- `data-view="card"`, `"fullscreen"` or `"hidden"`

**Inside a widget's panel on the control page** (on the panel's own `<html>` element)

- `data-panel="<widget id>"`, in place of `data-widget`, so rules for the widget's card do not reach its panel
- `data-view="panel"`

**On the display page**

| Hook | What it is |
| --- | --- |
| `.fg-grid` | The grid of cards |
| `.fg-card` | The frame around one widget |
| `.fg-card[data-widget="..."]` | The frame for a named widget |
| `.fg-card[data-instance="..."]` | The frame for one placement, such as `clock-2` |
| `.fg-card[data-state="..."]` | `card`, `fullscreen`, `hidden` or `failed` |
| `.fg-card-header` | A strip at the top of each card. Hidden unless the theme shows it; Instrument does. |
| `.fg-card-name` | The widget's name, inside the header |
| `.fg-card-cell` | The card's grid position and size, such as `1,2 · 2×1` |
| `.fg-card-priority` | The widget's priority, such as `Priority 50` |
| `.fg-overlay` | Holds fullscreen cards for widgets that are not on the grid |
| `.fg-failures` | The strip listing widgets that failed to load |
| `.fg-sleep` | The sleep layer. It covers everything else while the screen is asleep and nothing holds it, and fades in and out. |
| `.fg-sleep-sky` | The canvas the Starfield is drawn on, inside `.fg-sleep`. Shown only for the Starfield. |
| `.fg-sleep-milk` | Holds the canvas the Visualizer sleep screen is drawn on, inside `.fg-sleep`. Shown only for the Visualizer, at `--fg-sleep-visualizer-opacity`. |
| `.fg-sleep-logo` | The drifting Foreground logo, inside `.fg-sleep`: one `<img>` (`/static/brand/foreground-logo.png`, transparent). Shown only for the Logo. It is moved with `transform`, and its `color`, taken from the `--fg-sleep-logo-*` tokens, tints the glow behind the picture, so style the picture's size (`.fg-sleep-logo img`, 32vh tall), not its position or colour. |
| `data-sleep` on `<html>` | `black`, `logo`, `starfield` or `visualizer` while a sleep screen is shown; absent when awake and during a takeover. A browser without WebGL 2 shows the Starfield for the Visualizer, and then says `starfield`. |

To show the header strip in another theme, add to `custom.css`:

```css
.fg-card-header { display: flex; justify-content: space-between; padding: 8px 16px; }
```

**On the control and settings pages**

| Hook | What it is |
| --- | --- |
| `.fg-control` | The page container |
| `.fg-control-row` | One widget's row, with `data-instance` and `data-widget` |
| `.fg-control-row[data-state="..."]` | `grid`, `claiming`, `holding` or `failed` |
| `.fg-control-text` | The name and the state line of a row |
| `.fg-control-panel` | A widget's own panel under its row: an iframe, with `data-widget`. The classes below are inside it. |
| `.fg-panel-title` | A heading inside a panel |
| `.fg-panel-row` | One line of fields and buttons inside a panel. A `label` in it holds a field; `label.fg-panel-check` holds a checkbox. |
| `.fg-panel-note` | A line of text inside a panel, with `data-kind="bad"` when it reports a failure |
| `.fg-control-problems` | The list of config problems |
| `.fg-control-layout` | Holds `.fg-control` and `.fg-control-devices`. Has `data-devices` (how many) while any device is set up; then on a screen 900px or wider the devices sit in a column to the right of the widget list, and under it on a phone. |
| `.fg-control-devices` | The column of device panels: an `aside`, hidden while no device is set up |
| `.fg-device` | One device's panel, with `data-device` (`yamaha`, `roku` or `pi`). Inside: `.fg-device-title` (its name in an `h2`, and its power button), `.fg-device-row` (one line of a label and its controls) and `.fg-device-note` (what went wrong, with `data-kind="bad"`; empty and hidden otherwise). A button that is on (power, mute) has `aria-pressed="true"`. |
| `.fg-device[data-device="yamaha"]` | The Yamaha receiver. `data-yam` is `on`, `standby`, `offline` or `loading`. Its parts: `.yam-model`, `.yam-power`, `.yam-body`, `.yam-label`, `.yam-input` (a select; an option shown only because it is in use, though not chosen on the settings page, has `data-hidden="true"`), `.yam-volume-text`, `.yam-mute`, `.yam-down`, `.yam-volume` (a range), `.yam-up`, `.yam-program` (a select), and `.yam-tone` (a `details`: `.yam-tone-summary` with `.yam-tone-text`, then `.yam-bass`, `.yam-bass-text`, `.yam-treble`, `.yam-treble-text`), hidden when the receiver has no tone control. |
| `.fg-device[data-device="roku"]` | The Roku TV. `data-roku` is `on`, `off`, `offline` or `loading`. Its parts: `.roku-name` (the TV's name, in the `h2`), `.roku-power`, `.roku-body`, `.roku-label`, `.roku-source` (a select of inputs, then apps), `.roku-volume` (a row of `.roku-key` buttons: volume down, `.roku-mute`, volume up) and `.roku-pad` (nine `.roku-key` buttons, the middle one `.roku-ok`). Each `.roku-key` has `data-key`, the Roku key it sends. |
| `.fg-device[data-device="pi"]` | The Raspberry Pi Foreground runs on, shown when it has a CPU temperature to read or a fan to switch. `data-pi` is `ready`, `offline` or `loading`; `data-fan` is `on`, `off` or `none` (not switched by Foreground, or its pin cannot be driven); `data-heat` is `cool`, `warm` (at or above the fan's on temperature) or `hot` (at the 80 °C safety limit). Its parts: `.pi-name` (in the `h2`), `.pi-body`, `.pi-label`, `.pi-row-temp` with `.pi-temp`, and `.pi-row-fan` (hidden without fan control) with `.pi-fan-state` and `.pi-modes`, three `.pi-mode` buttons with `data-mode` (`auto`, `on`, `off`), the chosen one `aria-pressed="true"`. |
| `.fg-btn` | Any button |
| `.fg-btn--show` | A widget's Show button |
| `.fg-btn--dismiss` | The Dismiss button |
| `.fg-btn--wake` | The Wake button, shown only while the screen is asleep. It sits at the end of the line that says what is on screen (`.fg-control-holder`, inside `.fg-control-status`), not in the header. |
| `.fg-settings-list` | The settings page's list: Look, Grid, Schedule, Fan, each connection, each widget in use, Add widget |
| `.fg-settings-item` | One row of that list. A widget's row has `data-widget` and `data-mode` (`grid` or `fullscreen`); a connection's row has `data-connection`; the open one has `aria-current="true"`; one that overlaps another or leaves the grid has `data-clash` |
| `.fg-settings-item-name`, `.fg-settings-item-detail` | A row's name, and where the widget shows |
| `.fg-settings-detail` | Holds the panel of the row that is open |
| `.fg-settings-card` | One panel of the settings page |
| `.fg-settings-connection` | A connection's panel, with `data-connection` |
| `.fg-btn--test`, `.fg-settings-test` | A connection's Test button and the line that says how it went, with `data-kind` `ok` or `bad` |
| `.fg-settings-pick` | A setting picked from Home Assistant: a `details` element holding `.fg-settings-pick-summary` (what is chosen) and `.fg-settings-pick-options`, with one `.fg-settings-pick-option` per entity (`.fg-settings-pick-name`, `.fg-settings-pick-id`; `data-missing` when Home Assistant no longer has it). `.fg-settings-pick-note` says why the ids are typed instead. |
| `.fg-settings-inputs` | The receiver's inputs on its connection panel: `.fg-settings-inputs-tools` (Show all, Show none), then `.fg-settings-inputs-list` with one `.fg-settings-input` per input, carrying `data-input` (the receiver's id), `data-shown` (`true` or `false`) and `data-missing` when the receiver did not list it. Inside: the tick box, `.fg-settings-input-own` (the receiver's name) and `.fg-settings-input-name` (the user's name, a text box) |
| `.fg-settings-setup` | A widget's link to its own setup page, inside its card |
| `.fg-theme-option` | One theme in the picker, with `data-theme` and `aria-pressed` |
| `.fg-theme-swatch`, `.fg-theme-name`, `.fg-theme-description`, `.fg-theme-inuse` | Parts of a theme option |
| `.fg-segment`, `.fg-segment-btn` | The appearance picker and its buttons, with `data-appearance` and `aria-pressed` |

## Built-in widget class names

Each built-in widget uses its own prefix. These are safe to target from `custom.css`.

| Widget | Classes |
| --- | --- |
| `clock` | `.clock-time` (holding `.clock-hm`, `.clock-seconds`, `.clock-ampm`), `.clock-date` (holding `.clock-weekday`, `.clock-sep`, `.clock-day`). Also `data-clock-seconds` and `data-clock-hour12` on `<html>`, `true` or `false`. |
| `weather` | `.weather-main`, `.weather-label`, `.weather-now`, `.weather-temp`, `.weather-summary`, `.weather-range` (holding `.weather-high` and `.weather-low`, each with `.weather-range-label` and `.weather-range-value`), `.weather-stale`, `.weather-error`, `.weather-days` (rows holding `.day-name`, `.day-summary`, `.day-high`, `.day-low`), `.weather-backdrop` (holding three `.weather-shape`). Also on `<html>`: `data-weather-backdrop` (`on` while the backdrop is drawn, else `off`; absent until the first forecast arrives), `data-condition` (`clear`, `partly-cloudy`, `cloudy`, `fog`, `rain`, `heavy-rain`, `sleet`, `snow`, `storm` or `unknown`) and `data-daylight` (`day` or `night`). The last two are absent while there is no forecast. |
| `cameras` | `.cam-grid` (holding one `.cam-feed` per camera; `data-count` is how many), `.cam-feed` (a `<figure>` holding `.cam-image`, the picture, `.cam-lost`, "No picture", and `.cam-label` with `.cam-name` and `.cam-badge`, which reads Doorbell or Motion), `.cam-empty`. `.cam-feed` carries `data-camera` (the entity id), `data-cam-state` (`loading`, `live` or `lost`: the last picture stays, dimmed), `data-cam-alert` (`ring`, `motion` or empty: something was seen here lately) and `data-cam-focused` (`true` for the camera shown alone). `<html>` carries `data-cam-state` (`cameras`, `setup`, `error` or `loading`), `data-fit` (`cover` or `contain`) and, while a ring or motion holds the screen, `data-cam-alert` and `data-cam-focus` (the camera's entity id); full screen, only the focused feed is shown. |
| `calendar` | `.cal-main`, `.cal-title`, `.cal-next` (holding `.cal-next-label`, `.cal-next-name`, `.cal-next-time`; shown when fullscreen), `.cal-stale`, `.cal-empty`, `.cal-list` (holding `.cal-day` headings and `.cal-event` rows, each row with `.cal-mark`, `.cal-time`, `.cal-name`, `.cal-end`). Rows carry `data-current`, `data-all-day`, `data-extra` (beyond the card's limit) and `data-clipped` (does not fit), each `true` or `false`; `data-calendar`, the number of the calendar the event came from, counted from 1 in the order of the `calendars` setting; and `data-mark`, `1` to `4`, which picks the colour of `.cal-mark` (a fifth calendar starts over at 1). `<html>` has `data-calendars`: `many` when the widget reads more than one calendar, otherwise `one`, and the marks show only for `many`. |
| `jellyfin` | The same parts as `lastfm`, with `jf-` in place of `lfm-`: `.jf-bg`, `.jf-bg-layer`, `.jf-shade`, `.jf-body`, `.jf-art`, `.jf-art-img`, `.jf-art-none`, `.jf-info`, `.jf-label`, `.jf-eq`, `.jf-label-text`, `.jf-title`, `.jf-artist`, `.jf-album`, `.jf-progress`, `.jf-bar`, `.jf-fill`, `.jf-times`, `.jf-elapsed`, `.jf-duration`, `.jf-dots`, `.jf-dot`, `.jf-empty`, and the class `jf-in`. `<html>` carries `data-jf-state`: `playing`, `paused`, `recent`, `idle`, `setup`, `error` or `loading`. |
| `spotify` | The same parts as `jellyfin`, with `sp-` in place of `jf-` (`.sp-bg`, `.sp-bg-layer`, `.sp-shade`, `.sp-body`, `.sp-art`, `.sp-art-img`, `.sp-art-none`, `.sp-info`, `.sp-label`, `.sp-eq`, `.sp-label-text`, `.sp-title`, `.sp-artist`, `.sp-album`, `.sp-progress`, `.sp-bar`, `.sp-fill`, `.sp-times`, `.sp-elapsed`, `.sp-duration`, `.sp-dots`, `.sp-dot`, `.sp-empty`, and the class `sp-in`). `<html>` carries `data-sp-state`: `playing`, `paused`, `recent`, `idle`, `setup` (no client ID and secret), `connect` (nobody signed in), `error` or `loading`. Its connect page uses the settings page's classes plus `.sp-connect-status` (with `data-connected`), `.sp-connect-message`, `.sp-connect-steps`, `.sp-connect-redirect`, `.sp-connect-link`, `.sp-connect-paste`, `.sp-connect-finish` and `.sp-connect-note`; its `<html>` carries `data-sp-connect`: `paste`, `direct` or `loading`. |
| `stocks` | `.stk-chart` (an SVG behind the text holding `.stk-chart-area`, `.stk-chart-base` and `.stk-chart-line`: the day's prices as a line with a fill under it, and a dashed line at the previous close; it carries the same `data-direction` as `.stk-body`, which sets its colour, and is hidden when there are no prices for the day), `.stk-body` (holding `.stk-head` with `.stk-symbol` and `.stk-name`, then `.stk-price`, `.stk-change` and `.stk-dots`), `.stk-change` (holding `.stk-arrow`, `.stk-amount` and `.stk-percent`), `.stk-dots` (holding `.stk-dot`, the current one with `data-on="true"`; empty with one stock), `.stk-empty`. `<html>` carries `data-stk-state`: `quotes`, `setup` (no symbols), `error` (no price has arrived) or `loading`. `.stk-body` carries `data-direction`: `up`, `down`, `flat` or `none` (no quote for this symbol), which picks the colour of `.stk-change` (`--fg-good` for up, `--fg-bad` for down); and `data-stale`, `true` while the price on screen is the last one from before Yahoo stopped answering, otherwise `false`. `.stk-body` gets the class `stk-in` each time a different stock is drawn. |
| `lastfm` | `.lfm-bg` (holding two `.lfm-bg-layer`, the blurred cover; the one showing has `data-on="true"`), `.lfm-shade` (the tint over it), `.lfm-body`, `.lfm-art` (holding `.lfm-art-img` and `.lfm-art-none`), `.lfm-info`, `.lfm-label` (holding `.lfm-eq` and `.lfm-label-text`), `.lfm-title`, `.lfm-artist`, `.lfm-album`, `.lfm-progress` (holding `.lfm-bar`, `.lfm-fill`, `.lfm-times`, `.lfm-elapsed`, `.lfm-duration`; `data-progress` is `known` or `unknown`), `.lfm-dots` (holding `.lfm-dot`, the current one with `data-on="true"`), `.lfm-empty`. `<html>` carries `data-lfm-state`: `playing`, `recent`, `idle`, `setup`, `error` or `loading`. `.lfm-body` gets the class `lfm-in` each time a new track is drawn. |
| `collection` | The record, drawn twice: in `.col-cover` while one plays and in `.col-idle-record` when none does. Each holds `.col-record` (the disc, which turns while a record plays; it holds `.col-grooves`, an SVG of one `.col-groove` band per track on the side, each with `data-state` `current` or `other`, and fine `.col-groove-line` rings; `.col-record-label`; and, in `.col-cover`, `.col-spindle`), `.col-sheen` (the still reflection over it) and `.col-arm` (the tonearm, an SVG whose `.col-arm-body` swings; `data-arm` is `on` or `parked`). `.col-now` holds `.col-cover`, whose label holds `.col-cover-img` and `.col-cover-none`, and `.col-info` with `.col-label`, `.col-album`, `.col-artist`, `.col-track`, `.col-figures`, `.col-plays`, `.col-last`), `.col-idle` (holding `.col-idle-record`, whose label holds `.col-record-count` and `.col-record-unit`, the size of the collection, and `.col-idle-main` with `.col-head` with `.col-heading` and `.col-total`, and `.col-lists` with two `.col-list`, `data-list` being `recent` or `most`, each holding `.col-list-title` and `.col-rows` of `.col-row` with `.col-row-album`, `.col-row-artist`, `.col-row-figure`), `.col-empty`, `.col-waiting`. `<html>` carries `data-col-state`: `playing`, `idle`, `empty`, `setup`, `error` or `loading`. `.col-now` gets the class `col-in` each time a new record is drawn. |
| `now-playing` | `.np-cover` (holding `.np-record`, the disc, with `.np-grooves`, `.np-record-label` holding `.np-art`, and `.np-spindle`; `.np-sheen`, the still reflection over it; and `.np-sleeve`, the album art as a whole cover, holding `.np-sleeve-img`, shown only fullscreen by the `record_image` setting), `.np-text`, `.np-meta` (holding `.np-label`, `.np-ago`, `.np-unconfirmed`), `.np-title` (the title without its credits, shrunk by the page to fit two lines; an inline `font-size` is the page's), `.np-credit` (credits taken off the title, such as `feat. Anthe` or `2011 Remaster`, joined with ` · `), `.np-artist`, `.np-album`, `.np-empty`, `.np-recent`, `.np-history-title`, `.np-history` (rows holding `.np-h-title`, `.np-h-artist`, `.np-h-ago`), `.np-lyrics` (holding `.np-lines`, which holds one `.np-line` per line of lyrics; each line's `data-state` is `past`, `current` or `next`). `<html>` carries `data-np-lyrics` (`off`, `loading`, `none`, `synced` or `plain`) `data-np-sync` (`on` while the page knows where in the track playback is, else `off`) `data-np-image` (the `record_image` setting: `spinning`, `cover` or `combo`), `data-np-art` (`on` while there is album art that loaded) and `data-np-spin` (`on` while the record turns: a track is shown and a track or `audio` event came in the last 5 minutes, else `off`). |
| `status` | `.status-tag`, `.status-word`, `.status-detail` (holding `.status-line1`, `.status-line2`), plus `data-status` on `<html>`: `busy`, `meeting`, `focus`, `timer`, `done`, `free` or `unknown`. The state's colour is the variable `--status-color`. Its panel on the control page (`html[data-panel="status"]`) has `.status-panel-text`, `.status-panel-color`, `.status-panel-minutes`, `.status-panel-screen`, `.status-panel-set`, `.status-panel-clear`, `.status-panel-now`, `.status-panel-presets`, `.status-panel-timer-minutes`, `.status-panel-timer-label`, `.status-panel-start`, `.status-panel-left`, `.status-panel-pause`, `.status-panel-resume`, `.status-panel-stop` and `.status-panel-error`. |
| `lights` | `.lt-body` (holding `.lt-swatch`, the colour the lights take, and `.lt-text` with `.lt-label`, `.lt-word`, `.lt-detail` (the track and where it plays) and `.lt-count`). The colour is the variable `--lt-color` on `<html>`, set only while there is one. `<html>` carries `data-lights`: `synced` (lights carry the colour, or are in their music mode), `ready` (a colour, but no chosen light is on), `idle` (nothing playing), `off` (sync switched off), `unset` (no broker set up), `offline` (the broker cannot be reached) or `loading`. It has no control panel: its broker and lights are set on the settings page. |
| `claude-usage` | `.cu-spark` (the twelve-rayed star, an SVG; large on clay and night, small in a corner on paper and theme), `.cu-body` (holding `.cu-head` with `.cu-title`, `.cu-dot` and `.cu-plan`, then `.cu-limits`, `.cu-session` and `.cu-updated`), `.cu-limits` (two `.cu-limit`, side by side when fullscreen), `.cu-limit` (holding `.cu-limit-top` with `.cu-label` and `.cu-percent`, then `.cu-bar` with `.cu-fill`, then `.cu-reset`; `data-limit` is `five_hour` or `seven_day`, `data-level` is `ok`, `high` (80% or more) or `full`, `data-reset` is `true` once its reset time has passed with no report since, and `data-missing` is `true` while Claude Code has not reported it), `.cu-session` (holding `.cu-session-title` and `.cu-stats`, a `dl` of three `.cu-stat` with `data-stat` `tokens`, `cache` or `active`; hidden on a short card), `.cu-empty` (holding `.cu-empty-title` and `.cu-empty-help`). The bar colours are the variables `--cu-fill` and `--cu-track`, and the figures' face is `--cu-font`. `<html>` carries `data-cu-bg` (`clay`, `paper`, `night` or `theme`), `data-cu-state` (`usage`, `waiting` or `loading`) and `data-cu-stale` (`true` when the last report is over an hour old). Its setup page uses the settings page's classes plus `.cu-setup-status` (with `data-heard`), `.cu-setup-steps`, `.cu-setup-code` and `.cu-setup-note`. |
| `iframe` | `.embed`, `.embed-error` |
| `stream` | `.stream-media` (the one `<img>` or `<video>`), `.stream-error`, plus on `<html>`: `data-fit` (`contain` or `cover`) and `data-stream` (`loading`, `playing` or `error`) |
| `slideshow` | `.slideshow-image`, `.slideshow-empty` |
| `visualizer` | `.viz-stage` (holding `.viz-canvas`, the picture: a `<canvas>` for Butterchurn, an `<iframe>` that also has `.viz-pulsr` for pulsr; a new one each time drawing starts), `.viz-caption` (what plays, at the bottom over `--fg-viz-scrim`: `.viz-art`, the cover, and `.viz-text` holding `.viz-source`, `Spotify` or `Record`, `.viz-title` and `.viz-artist`), `.viz-idle` (holding `.viz-idle-name` and `.viz-idle-note`, shown while nothing is drawn). On `<html>`: `data-viz` (`playing`, `quiet`, drawing with nothing playing after a Show, `idle` or `unsupported`, a browser without WebGL 2), `data-viz-engine` (`butterchurn`, `pulsr`, or empty while nothing is drawn), `data-viz-caption` (`on` or `off`; full screen, the caption fades 20 seconds after each new track) `data-viz-source` (`spotify`, `now-playing` or empty) and `data-viz-live` (`true` while the live sound from record-pi drives the picture, else `false`; `.viz-canvas` then carries `data-live` too). The picture itself is MilkDrop's or pulsr's and takes no theme colours. |

## How themes are built

- `static/theme.css` holds the base: fallback values for every token, and the reset for widget pages.
- Each theme is one stylesheet in `static/themes/`, such as `static/themes/dusk.css`. It sets the tokens for both palettes and restyles the pages and the built-in widgets through the hooks and classes above. Themes change CSS only. The pages and widgets have the same markup in every theme.
- Load order on every page and inside every widget: base tokens, the page's or widget's own styles, the theme, then `custom.css`.
- Theme palettes are written as `:root:where([data-theme="dark"])`. The `:where()` keeps their specificity as low as a plain `:root`, which is why a plain `:root { ... }` rule in `custom.css` overrides every theme.

## Fonts

Each theme bundles its typefaces, so the display needs no internet access. The files are in `static/fonts/`, and their licences are in `static/fonts/LICENSES.md`. All are under the SIL Open Font License.

| Theme | Fonts |
| --- | --- |
| Dusk | Figtree, DM Mono |
| Instrument | IBM Plex Sans, IBM Plex Mono |
| Marquee | Barlow, Barlow Condensed, Space Mono |

The `claude-usage` widget also bundles Source Serif 4 for its Claude backgrounds.

## Rules for widget authors

- Use tokens for every colour. Do not hard-code colours.
- Size with `vmin`, `vw` and `vh`, which are relative to the card inside a widget.
- Bundle fonts with your widget or use the theme's fonts through `--fg-font`, `--fg-font-display` and `--fg-font-mono`. The screen may have no internet access.
- Leave the page background transparent so the card frame shows through.
- A third-party widget that uses the tokens follows every theme's colours, fonts and radius. The per-widget layouts in the built-in themes apply to built-in widgets only.
