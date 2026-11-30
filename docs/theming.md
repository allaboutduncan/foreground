# Theming Foreground

Foreground ships with a dark and a light theme. Everything is styled through named CSS variables called tokens, so you can restyle the whole display, or a single widget, from one file.

## Choosing a theme

- At install: set `FOREGROUND_THEME` in `docker-compose.yml` to `dark`, `light` or `auto`.
- Later: set `theme:` in `config/foreground.yaml`. The file wins over the environment variable.
- `auto` follows the browser's light or dark preference.
- The default is `dark`.

## Your own styles: `config/custom.css`

This file loads last on the display page, on the control page, and inside every widget. Anything in it wins over the built-in styles. Restart the container, or just reload the page, after editing it.

Recolour everything by changing a token:

```css
:root { --fg-accent: #e0a030; }
```

Change a token for one theme only:

```css
:root[data-theme="light"] { --fg-bg: #f7f3ea; }
```

Restyle one widget. Inside a widget, the `<html>` element carries the widget's name:

```css
html[data-widget="clock"] { --fg-font: Georgia, serif; }
html[data-widget="now-playing"] .np-title { text-transform: uppercase; }
```

Restyle the frame around one card on the display page:

```css
.fg-card[data-widget="now-playing"] { border-color: var(--fg-accent); }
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
| `--fg-shadow` | Card shadow |
| `--fg-radius` | Card corner radius |
| `--fg-gap` | Space between cards and around the grid |
| `--fg-font` | Main type family |
| `--fg-font-mono` | Monospace type family |
| `--fg-transition` | Timing of the fullscreen transition, default `400ms ease` |

Colour tokens have a value for each theme. The rest are shared.

The display page also uses a few internal variables that it sets itself. They are not meant to be overridden: `--fg-columns`, `--fg-rows`, `--fg-shift-x` and `--fg-shift-y`.

## Stable hooks

These class names and attributes do not change between releases, so your CSS keeps working.

**On every page and inside every widget**

- `<html data-theme="dark">` or `"light"`. `auto` is already resolved to one of the two.

**Inside a widget** (on the widget's own `<html>` element)

- `data-widget="<widget id>"`
- `data-view="card"`, `"fullscreen"` or `"hidden"`

**On the display page**

| Hook | What it is |
| --- | --- |
| `.fg-grid` | The grid of cards |
| `.fg-card` | The frame around one widget |
| `.fg-card[data-widget="..."]` | The frame for a named widget |
| `.fg-card[data-instance="..."]` | The frame for one placement, such as `clock-2` |
| `.fg-card[data-state="..."]` | `card`, `fullscreen`, `hidden` or `failed` |
| `.fg-overlay` | Holds fullscreen cards for widgets that are not on the grid |
| `.fg-failures` | The strip listing widgets that failed to load |

**On the control page**

| Hook | What it is |
| --- | --- |
| `.fg-control` | The page container |
| `.fg-control-row` | One widget's row, with `data-instance` and `data-widget` |
| `.fg-control-row[data-state="..."]` | `grid`, `claiming`, `holding` or `failed` |
| `.fg-control-problems` | The list of config problems |
| `.fg-btn` | Any button |
| `.fg-btn--show` | A widget's Show button |
| `.fg-btn--dismiss` | The Dismiss button |

## Built-in widget class names

Each built-in widget uses its own prefix. These are safe to target from `custom.css`.

| Widget | Classes |
| --- | --- |
| `clock` | `.clock-time`, `.clock-date` |
| `weather` | `.weather-label`, `.weather-temp`, `.weather-summary`, `.weather-range`, `.weather-days`, `.weather-stale`, `.weather-error` |
| `now-playing` | `.np-cover`, `.np-art`, `.np-record`, `.np-title`, `.np-artist`, `.np-album`, `.np-ago`, `.np-unconfirmed`, `.np-history`, `.np-empty` |
| `status` | `.status-word`, `.status-detail`, plus `data-status` on `<html>`: `busy`, `meeting`, `focus`, `free` or `unknown` |
| `iframe` | `.embed`, `.embed-error` |
| `slideshow` | `.slideshow-image`, `.slideshow-empty` |

## Rules for widget authors

- Use tokens for every colour. Do not hard-code colours.
- Size with `vmin`, `vw` and `vh`, which are relative to the card inside a widget.
- Bundle fonts with your widget or use system fonts. The screen may have no internet access.
- Leave the page background transparent so the card frame shows through.

## How the theme selectors are written

The built-in theme rules use `:root:where([data-theme="dark"])`. The `:where()` keeps their specificity as low as a plain `:root`, which is why a plain `:root { ... }` rule in `custom.css` overrides both themes.
