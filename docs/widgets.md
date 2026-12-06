# Writing a Foreground widget

A widget is one folder. Two files make a complete widget. A Python backend is optional.

```
widgets/
  my-widget/
    widget.yaml        manifest (required)
    index.html         frontend (required)
    backend.py         server-side logic (optional)
    requirements.txt   extra Python packages (optional)
    static/            images, CSS, JavaScript (optional)
```

Put the folder in the `widgets` folder mounted into the container, then restart Foreground. It then has a card on the settings page, with a form built from its `settings`. The folder name is the widget's id.

A widget that fails to load never stops the display. After a restart, open display and control pages reload themselves to pick up the change. It is listed as failed on the control page, with the reason.

> **Trust.** `backend.py` runs inside the Foreground container with Foreground's own permissions. Tell your users what your backend does, and keep it small.

## The manifest: `widget.yaml`

```yaml
id: my-widget            # required. Must equal the folder name. Only a-z, 0-9 and "-".
name: My Widget          # required. Shown on the control page.
version: 0.1.0           # optional, default "0.0.0"
author: You              # optional
priority: 10             # optional, default 0. Higher wins the screen.
release_after: 300       # seconds. Required if any event trigger is listed.
multiple: true           # optional. The settings page offers "Add another My Widget".
setup: {label: Connect, path: connect}   # optional. A link to a page of your backend, on the settings page.
control: {label: Controls, page: control.html}   # optional. A page of yours shown on the control page.
triggers:
  - event: something     # claim the screen when this event arrives
  - schedule: "55 8 * * 1-5"   # claim the screen on this cron schedule (5 fields)
    hold: 600                  # seconds to hold it. Required with schedule.
settings:
  greeting: {type: str, default: "Hello"}
  url: {type: str, required: true}
  count: {type: int, default: 3, label: How many, help: Shown under the field.}
  units: {type: str, default: metric, choices: [metric, imperial]}
  api_key: {type: str, secret: true}
```

| Field | Meaning |
| --- | --- |
| `id`, `name`, `version`, `author` | Identity |
| `priority` | Who wins when several widgets want the screen. A user can override it per placement in `foreground.yaml`. |
| `triggers` | What makes the widget claim the screen without any code. See below. |
| `release_after` | How long an event-triggered claim lasts after the most recent event |
| `settings` | Options a user may set. Types: `str`, `int`, `float`, `bool`, `list`. A setting with `required: true` and no value makes the placement invalid. |
| `multiple` | Set to `true` if several copies of the widget make sense. Any widget can be placed more than once in `foreground.yaml`; this only adds the button on the settings page. |
| `setup` | A page of the widget's own that a user must visit once, such as a sign-in. `label` is the link's text and `path` is a route of your backend, relative to `/api/widgets/<id>/` (letters, digits, `-`, `_` and `/` only). The settings page shows the link under each saved, switched-on placement and opens `/api/widgets/<id>/<path>?instance=<instance id>` in a new tab. Your backend serves that page. |
| `control` | A page of the widget's own shown under its row on the control page, for things a person does by hand: set a status, start a timer, skip a slide. `label` names it for screen readers and `page` is an `.html` file in your folder. See [A panel on the control page](#a-panel-on-the-control-page). |

Each setting may also carry these optional fields. They shape its field on the settings page:

| Field | Meaning |
| --- | --- |
| `label` | The name shown instead of the key |
| `help` | One line of guidance under the field |
| `choices` | A list of allowed values. The field becomes a drop-down, and any other value makes the placement invalid. |
| `secret` | `true` for tokens and passwords. The value is typed as a password and reaches your backend through `ctx.settings()`, but is never sent to your page in `info.settings`. |
| `format` | `timezone` offers the browser's list of time zone names. On a `list` setting, `entity:<domain>` (such as `"entity:calendar"`) lets the user tick entities of that domain from their Home Assistant; your backend gets a list of entity ids, in the order they were chosen. Without the Home Assistant connection the ids are typed instead. `options:<path>` (such as `"options:lights"`) lets the user tick from a list your own backend offers: the settings page asks `GET /api/widgets/<id>/<path>`, which answers `{"ok": true, "entities": [{"id", "name", "detail"}], "error": null}` (`detail` is optional, shown after the name) or `{"ok": false, "entities": [], "error": "what to do"}`; your backend gets the chosen ids. Add `"pending": true` while the list may still change (something is still being found); the page then asks again every 5 seconds, for up to a minute, keeping what was ticked. The path is letters, digits, `-`, `_` and `/`. |

Settings are saved without a restart. The display reloads, so your page starts again with the new `info.settings`. Your backend keeps running: call `ctx.settings()` each time you need a value instead of keeping a copy from `setup`.

### Triggers

- **Event trigger.** `- event: audio` means: every time an `audio` event arrives for this widget, claim the screen for `release_after` seconds. Each new event restarts the clock, so the widget stays up while events keep coming and lets go when they stop.
- **Schedule trigger.** `- schedule: "0 9 * * 1-5"` with `hold: 120` means: at 9:00 on weekdays, claim the screen for 2 minutes. The expression is standard 5-field cron: minute, hour, day of month, month, day of week.
- **Time zone.** Schedules run in the container's time zone, which the user sets with `TZ` in `docker-compose.yml`. It is `UTC` unless they change it.
- **No triggers.** The widget only goes fullscreen when a user presses Show, or when your own code claims the screen.

A worked schedule example: to show a slideshow every evening, copy the built-in `slideshow` folder into your `widgets` folder (a user widget with the same id replaces the built-in one) and add to its `widget.yaml`:

```yaml
priority: 5
triggers:
  - schedule: "0 18 * * *"
    hold: 1800
```

## The frontend: `index.html`

Your page is loaded once, inside an iframe, and kept for both the card and the fullscreen view. It is never reloaded when the view changes, so animations keep running through the transition.

Load the SDK and use plain HTML, CSS and JavaScript. No build step is needed.

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  body { display: flex; align-items: center; justify-content: center; }
  .hello { font-size: 14vmin; color: var(--fg-accent); }
  html[data-view="fullscreen"] .hello { font-size: 20vmin; }
</style>
</head>
<body>
<div class="hello"></div>
<script src="/static/sdk.js"></script>
<script>
  Foreground.ready(function (info) {
    document.querySelector(".hello").textContent = info.settings.greeting;
  });
</script>
</body>
</html>
```

### What the SDK does for you

- Sets `data-widget`, `data-theme` (`dark` or `light`), `data-style` (the theme: `dusk`, `instrument` or `marquee`) and `data-view` on your `<html>` element.
- Loads the base tokens, then the chosen theme's stylesheet, then the user's `custom.css`, into your page.
- Makes your page background transparent so the card frame shows through, and sets the text colour and font from the theme.
- Delivers your widget's events and view changes.

### SDK reference

| Call | What it does |
| --- | --- |
| `Foreground.ready(fn)` | Calls `fn(info)` once the widget is set up. `info` is `{instanceId, widgetId, view, theme, style, settings}`. `theme` is `dark` or `light`; `style` is the theme's name. |
| `Foreground.on(event, fn)` | Calls `fn(data)` every time the named event arrives for this widget. |
| `Foreground.onView(fn)` | Calls `fn(view)` when the view changes. `view` is `"card"`, `"fullscreen"` or `"hidden"`. |
| `Foreground.claim()` | Asks for the screen, using the widget's priority and `release_after`. |
| `Foreground.release()` | Lets go of the screen. |
| `Foreground.api(path, options)` | Fetches JSON from your backend at `/api/widgets/<id>/<path>`. Adds `?instance=<instance id>` for you. Returns a promise that rejects on an error status. |

`Foreground.instanceId` and `Foreground.widgetId` are also available as plain properties.

### Views

| `data-view` | When |
| --- | --- |
| `card` | The widget is a card in the grid |
| `fullscreen` | The widget holds the screen |
| `hidden` | Another widget holds the screen. Pause animations and timers you do not need. |
| `panel` | The page is your panel on the control page, not the widget itself. It never changes. |

Style each view with CSS:

```css
html[data-view="fullscreen"] .details { display: block; }
html[data-view="hidden"] .spinner { animation-play-state: paused; }
```

Size things with `vmin`, `vw` and `vh`. Inside your iframe these are relative to the card, so the same rules work at card size and at full screen.

### Use the theme tokens

Use the `--fg-*` variables for every colour, and do not hard-code colours. Then your widget follows every theme, in dark and light, and any user's `custom.css`. See [theming.md](theming.md).

### A panel on the control page

The control page lists every widget with a Show button. A widget can add controls of its own there: name a page in the manifest with `control: {label: Controls, page: control.html}` and put that file in your folder. The control page shows it in an iframe under each of the widget's rows, as tall as its content.

```html
<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Hello controls</title></head>
<body>
<div class="fg-panel-row">
  <label>Greeting <input class="greeting" type="text"></label>
  <button type="button" class="fg-btn say">Say it</button>
</div>
<p class="fg-panel-note"></p>
<script src="/static/sdk.js"></script>
<script>
  Foreground.ready(function () {
    document.querySelector(".say").addEventListener("click", function () {
      Foreground.api("say", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ greeting: document.querySelector(".greeting").value })
      }).catch(function () {
        var note = document.querySelector(".fg-panel-note");
        note.textContent = "Could not reach Foreground.";
        note.dataset.kind = "bad";
      });
    });
  });
</script>
</body>
</html>
```

The panel loads the same SDK as the widget, so `Foreground.ready`, `Foreground.api` and `Foreground.on` work as they do in `index.html`: the panel receives your widget's events, and `?instance=` names the placement its row belongs to. Three things differ:

- `<html>` carries `data-panel="<widget id>"` instead of `data-widget`, and `data-view="panel"`. Theme rules written for your card therefore do not apply to your panel.
- The control page's stylesheet is loaded, so `.fg-btn`, `.fg-panel-row`, `.fg-panel-title` and `.fg-panel-note` look like the rest of that page in every theme. Use them instead of styling fields yourself.
- A panel does things through routes of your backend (`@ctx.blueprint.post(...)`). Like the control page itself, those routes have no login: anyone on the network can call them.

## The backend: `backend.py` (optional)

Add a backend when the widget needs to call outside services, keep data, hold secrets, or decide for itself when to take the screen.

```python
from flask import jsonify


def setup(ctx):
    counter = {"n": 0}

    def on_bump(data):
        counter["n"] += 1
        ctx.emit("count", {"n": counter["n"]})     # tell the frontends
        if counter["n"] % 10 == 0:
            ctx.claim(ttl=30)                        # take the screen for 30 seconds

    ctx.on_event("bump", on_bump)

    @ctx.blueprint.get("/count")
    def count():
        return jsonify(counter)
```

Foreground imports the file and calls `setup(ctx)` once at startup. If the import or `setup` raises, the widget is marked failed and everything else carries on.

### `ctx` reference

| Member | What it is |
| --- | --- |
| `ctx.widget_id` | This widget's id |
| `ctx.blueprint` | A Flask blueprint mounted at `/api/widgets/<id>/`. Add routes with `@ctx.blueprint.get("/path")`. |
| `ctx.data_dir` | A private folder for this widget, created on first use. Survives restarts. |
| `ctx.log` | A logger named for the widget |
| `ctx.settings(instance_id=None)` | The merged settings for one placement. Defaults to the first placement. |
| `ctx.instances()` | The instance ids of this widget's placements |
| `ctx.connection(name)` | A client for a connection set up on the settings page, or `None` when it is not set up. See [Connections](#connections). |
| `ctx.has_instance(instance_id)` | Whether an instance id belongs to this widget. Use it to validate `?instance=`. |
| `ctx.on_event(event, handler)` | Runs `handler(data)` when the event is posted to this widget through the event API |
| `ctx.listen(widget_id, event, handler)` | Runs `handler(data)` when the event is posted to *another* widget through the event API, after that widget's own handlers. Use it to react to what another widget is told, such as a track posted to `now-playing`. The data is the other widget's: read it defensively and do not change it. |
| `ctx.read(widget_id, path, instance_id=None)` | The JSON answer of another widget's `GET` route under `/api/widgets/<widget_id>/`, such as `ctx.read("spotify", "state")`. It runs in this process, with no network. `None` when that widget is not installed, has no such route, or answers with an error. Use it to follow what another widget knows without copying its code; read the answer defensively. |
| `ctx.emit(event, data)` | Sends an event to this widget's frontends. Does not run handlers or triggers. |
| `ctx.claim(ttl=None, instance_id=None, renew=False)` | Asks for the screen. `ttl` is seconds until the claim lapses and defaults to `release_after`. With neither, the claim lasts until released. Asking again while the claim is active only moves its time limit, and a claim the user dismissed stays dismissed; with `renew=True` a dismissed claim counts as a new one and shows again (the `cameras` widget renews on a second ring, not on more motion). |
| `ctx.release(instance_id=None)` | Lets go of the screen |
| `ctx.every(seconds, fn)` | Runs `fn()` repeatedly on a background thread |

Handlers and scheduled functions run on background threads. Guard shared state with a lock, and open a new database connection per call.

### Connections

A connection is an address and a secret that the user enters once on the settings page, for any widget to use. It is stored under `connections:` in `foreground.yaml`, and its secret is never sent to a page. There are two: `home_assistant` and `mqtt`.

```python
def setup(ctx):
    @ctx.blueprint.get("/door")
    def door():
        ha = ctx.connection("home_assistant")
        if ha is None:
            return {"configured": False}
        entity = ha.state("binary_sensor.front_door")   # None when the entity does not exist
        return {"configured": True, "open": bool(entity) and entity["state"] == "on"}
```

Ask for the connection each time you use it instead of keeping the client: the user can change it without a restart. The Home Assistant client has:

| Method | What it does |
| --- | --- |
| `state(entity_id)` | One entity as Home Assistant describes it (`{"state": ..., "attributes": ...}`), or `None` when it does not exist |
| `calendar_events(entity_id, start, end)` | A calendar's events between two `datetime`s, each `{"title", "start", "end", "all_day"}` with ISO times that carry a time zone. An all-day event starts and ends at midnight in the server's time zone. |
| `get(path, params=None)` | The JSON answer of any `GET` in Home Assistant's REST API, for example `get("/api/states")` |
| `render(template)` | Home Assistant's rendering of a template, as text (`POST /api/template`). Templates reach what REST does not, such as `device_id()` and `area_id()`. Needs an administrator's token. |
| `image(entity_id)` | A camera's current picture as `(bytes, content_type)`, through Home Assistant's camera proxy. Raises when the answer is not an image or is over 8 MB. Serve it from a route of yours so the token stays on the server. |
| `entities(domain)` | The entities of one domain, each `{"id", "name"}`, sorted by id |
| `ping()` | `True` when Home Assistant answers and accepts the token |

Every method raises when Home Assistant cannot be reached or refuses the token, so call them inside a `try` and show the user something useful. Calls time out after 5 seconds; make them from a route or a `ctx.every` function, never from `setup`.

`ctx.connection("mqtt")` is an MQTT broker. It holds no client of its own, since a widget that uses MQTT keeps its connection open; it tells you where the broker is and how to sign in:

| Member | What it is |
| --- | --- |
| `host`, `port` | Where the broker is (port 1883 unless the address names another) |
| `user`, `password` | The sign-in, or `None` when the broker needs none |
| `prefix` | Home Assistant's MQTT discovery prefix, `homeassistant` unless set |
| `ping()` | `True` when the broker answers and accepts the sign-in; needs the `paho-mqtt` package |

Compare these each time you use them and reconnect when they change, since the user can change the broker without a restart.

### Extra Python packages

List them in `requirements.txt` in your widget folder. They are installed when the container starts. Widgets without that file need no install step. A built-in widget's `requirements.txt` is installed when the image is built instead.

## Events

An event is a name and a JSON object. There are two ways one reaches your widget.

**From outside**, through the event API:

```
POST /api/events/<widget-id>
Authorization: Bearer <EVENT_TOKEN>
Content-Type: application/json

{"event": "bump", "data": {"by": 1}}
```

Foreground then does three things, in this order:

1. Runs your backend's handlers for that event.
2. Delivers the event to your frontends (`Foreground.on`).
3. Applies your manifest's event triggers.

**From your backend**, with `ctx.emit(event, data)`. This reaches your frontends only.

Event bodies are limited to 64 KB.

## Instances

A user can place your widget more than once, with different settings each time. Each placement is an instance with its own id: `my-widget`, `my-widget-2`, and so on.

- The frontend always knows its own instance: `info.instanceId`, and `info.settings` are that instance's settings.
- `Foreground.api` sends the instance id as `?instance=`. In the backend, read it with `request.args.get("instance")` and check it with `ctx.has_instance`.
- Events are addressed to the widget, and every instance's frontend receives them.

## Replacing a built-in widget

A folder in your `widgets` folder with the same id as a built-in widget replaces it. Copy the built-in folder from `foreground/widgets/` as a starting point.

## Walkthrough: the clock

The built-in `clock` is the smallest real widget. It has no backend.

`widget.yaml` declares five settings with defaults (the labels and help text for the settings page are left out here):

```yaml
id: clock
name: Clock
settings:
  hour12: {type: bool, default: true}
  timezone: {type: str, default: "", format: timezone}
  show_seconds: {type: bool, default: false}
  show_date: {type: bool, default: true}
  locale: {type: str, default: en-US}
```

`index.html` has two elements, a little CSS sized in `vmin`, and one script. The script waits for `Foreground.ready`, reads `info.settings`, and redraws the time every second. It sets no colours of its own: the text colour comes from the theme, and the date uses `var(--fg-text-muted)`.

A user places it twice with different settings:

```yaml
widgets:
  - {id: clock, col: 1, row: 1}
  - {id: clock, col: 2, row: 1, settings: {hour12: false, show_seconds: true}}
```

Read `foreground/widgets/clock/index.html` for the whole thing. For a widget with a backend, read `weather` (calls an outside service and caches), `now-playing` (events, storage, an event trigger) or `status` (decides in code when to claim the screen).
