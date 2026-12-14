/* Settings page: add and remove widgets, place them on the grid, and fill in their settings.
   A list shows what is in use; the picked item's panel sits beside it, or in its place on a phone.
   The forms are built from each widget's widget.yaml. Save writes foreground.yaml and applies it at once. */
(function () {
  "use strict";

  // "off" is a mode too, but not one to pick: Remove sets it, and Add widget undoes it.
  var MODE_TEXT = { grid: "On the grid", fullscreen: "Full screen only" };

  var page = document.querySelector(".fg-settings");
  var list = document.querySelector(".fg-settings-list");
  var backButton = document.querySelector(".fg-settings-back");
  var lookCard = document.querySelector(".fg-settings-look");
  var gridCard = document.querySelector(".fg-settings-grid");
  var container = document.querySelector(".fg-settings-widgets");
  var problems = document.querySelector(".fg-control-problems");
  var message = document.querySelector(".fg-settings-message");
  var saveButton = document.querySelector(".fg-btn--save");
  var columnsInput = document.querySelector(".fg-settings-columns");
  var rowsInput = document.querySelector(".fg-settings-rows");
  var map = document.querySelector(".fg-settings-map");

  var themeOptions = document.querySelector(".fg-theme-options");
  var appearanceOptions = document.querySelector(".fg-segment");
  var lookNote = document.querySelector(".fg-look-note");
  var themeLink = document.getElementById("fg-theme-link");

  var look = { theme: "dusk", appearance: "dark" };    // what the pickers show now
  var saved = { theme: "dusk", appearance: "dark" };   // what the display is using
  var themes = [];
  var appearances = [];

  var widgets = [];   // from /api/settings: what each widget is and which settings it takes
  var entries = [];   // the working copy: one per placement, in the order they are saved
  var selected = "look";   // the open panel: "look", "grid", "schedule", "fan", "add", one of the connections or one of the entries
  var connections = [];    // from /api/settings: Home Assistant and the like, with their fields
  var typed = {};          // the working copy: connection id -> { field key: text }

  // The sleep schedule. Days are kept in this order, and sent as the server names them.
  var DAYS = [["mon", "M", "Monday"], ["tue", "T", "Tuesday"], ["wed", "W", "Wednesday"], ["thu", "T", "Thursday"],
              ["fri", "F", "Friday"], ["sat", "S", "Saturday"], ["sun", "S", "Sunday"]];
  var schedule = { show: "black", times: [] };   // the working copy: { show, times: [{ start, end, days }] }
  var shows = [];          // from /api/settings: black, logo and starfield, with a name and a description
  var serverTime = "";     // the server's clock when the page was loaded, "HH:MM"

  // The Raspberry Pi's fan: the working copy of { enabled, pin, on_at, off_at }, and what the server reads now.
  var fan = { enabled: false, pin: 14, on_at: 65, off_at: 55, unit: "C" };
  var fanInfo = { celsius: null };   // the CPU temperature when the page was loaded, in °C

  function resolveTheme(configured) {
    if (configured === "auto") {
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    return configured === "light" ? "light" : "dark";
  }

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined) { node.textContent = text; }
    return node;
  }

  function say(text, kind) {
    message.textContent = text;
    message.dataset.kind = kind || "";
  }

  function showProblems(items) {
    problems.textContent = "";
    items.forEach(function (text) { problems.appendChild(make("li", "", text)); });
    problems.hidden = items.length === 0;
  }

  /* Show the picked theme on this page straight away. The display changes on Save. */
  function previewLook() {
    document.documentElement.dataset.style = look.theme;
    document.documentElement.dataset.appearance = look.appearance;
    document.documentElement.dataset.theme = resolveTheme(look.appearance);
    var href = "/static/themes/" + look.theme + ".css";
    if (themeLink && themeLink.getAttribute("href") !== href) { themeLink.setAttribute("href", href); }
  }

  function renderLook() {
    themeOptions.textContent = "";
    themes.forEach(function (theme) {
      var option = make("button", "fg-theme-option");
      option.type = "button";
      option.dataset.theme = theme.id;
      option.setAttribute("aria-pressed", theme.id === look.theme ? "true" : "false");

      var swatch = make("span", "fg-theme-swatch");
      swatch.setAttribute("aria-hidden", "true");
      swatch.style.setProperty("--swatch-surface", theme.swatch.surface);
      swatch.style.setProperty("--swatch-border", theme.swatch.border);
      swatch.style.setProperty("--swatch-accent", theme.swatch.accent);
      swatch.style.setProperty("--swatch-radius", theme.swatch.radius);
      option.appendChild(swatch);

      var text = make("span", "fg-theme-text");
      text.appendChild(make("span", "fg-theme-name", theme.name));
      text.appendChild(make("span", "fg-theme-description", theme.description));
      option.appendChild(text);
      if (theme.id === saved.theme) { option.appendChild(make("span", "fg-theme-inuse", "In use")); }

      option.addEventListener("click", function () {
        look.theme = theme.id;
        previewLook();
        renderLook();
      });
      themeOptions.appendChild(option);
    });

    appearanceOptions.textContent = "";
    appearances.forEach(function (appearance) {
      var button = make("button", "fg-segment-btn", appearance.name);
      button.type = "button";
      button.dataset.appearance = appearance.id;
      button.title = appearance.description;
      button.setAttribute("aria-pressed", appearance.id === look.appearance ? "true" : "false");
      button.addEventListener("click", function () {
        look.appearance = appearance.id;
        previewLook();
        renderLook();
      });
      appearanceOptions.appendChild(button);
    });

    var row = list.querySelector('[data-item="look"] .fg-settings-item-detail');
    if (row) { row.textContent = themeName(); }

    var changed = look.theme !== saved.theme || look.appearance !== saved.appearance;
    lookNote.textContent = changed ? "This page is previewing your choice. Save to apply it to the display." : "";
  }

  function themeName() {
    var theme = themes.filter(function (t) { return t.id === look.theme; })[0];
    return theme ? theme.name : "";
  }

  function gridSize() {
    return { columns: Math.max(1, Number(columnsInput.value) || 1), rows: Math.max(1, Number(rowsInput.value) || 1) };
  }

  function cellsOf(entry) {
    var cells = [];
    for (var c = entry.col; c < entry.col + entry.width; c++) {
      for (var r = entry.row; r < entry.row + entry.height; r++) { cells.push(c + "," + r); }
    }
    return cells;
  }

  /* The first empty cell, reading left to right and top to bottom. Cell 1,1 when the grid is full. */
  function firstFreeCell() {
    var size = gridSize();
    var taken = {};
    entries.forEach(function (entry) {
      if (entry.mode === "grid") { cellsOf(entry).forEach(function (cell) { taken[cell] = true; }); }
    });
    for (var r = 1; r <= size.rows; r++) {
      for (var c = 1; c <= size.columns; c++) {
        if (!taken[c + "," + r]) { return { col: c, row: r }; }
      }
    }
    return { col: 1, row: 1 };
  }

  function defaultSettings(widget) {
    var settings = {};
    widget.settings.forEach(function (spec) { settings[spec.key] = spec.default; });
    return settings;
  }

  function newEntry(widget, mode) {
    var entry = { widget_id: widget.id, mode: mode, col: null, row: null, width: 1, height: 1, priority: null, settings: defaultSettings(widget) };
    if (mode === "grid") { putOnGrid(entry); }
    return entry;
  }

  function putOnGrid(entry) {
    if (entry.col === null || entry.row === null) {
      var cell = firstFreeCell();
      entry.col = cell.col;
      entry.row = cell.row;
    }
    entry.width = entry.width || 1;
    entry.height = entry.height || 1;
  }

  function entriesOf(widget) {
    return entries.filter(function (entry) { return entry.widget_id === widget.id; });
  }

  function titleOf(widget, entry) {
    var siblings = entriesOf(widget);
    return siblings.length > 1 ? widget.name + " " + (siblings.indexOf(entry) + 1) : widget.name;
  }

  // -- the small picture of the grid ---------------------------------------

  function placed() {
    return entries.filter(function (entry) { return entry.mode === "grid" && entry.col >= 1 && entry.row >= 1; });
  }

  /* The placements that overlap another or reach outside the grid. Saving would be refused. */
  function clashing() {
    var size = gridSize();
    var owners = {};
    placed().forEach(function (entry) {
      cellsOf(entry).forEach(function (cell) { owners[cell] = (owners[cell] || 0) + 1; });
    });
    return placed().filter(function (entry) {
      var outside = entry.col + entry.width - 1 > size.columns || entry.row + entry.height - 1 > size.rows;
      return outside || cellsOf(entry).some(function (cell) { return owners[cell] > 1; });
    });
  }

  function widgetOf(entry) {
    return widgets.filter(function (w) { return w.id === entry.widget_id; })[0];
  }

  function drawMap() {
    var size = gridSize();
    var clashes = clashing();
    map.textContent = "";
    map.style.gridTemplateColumns = "repeat(" + size.columns + ", 1fr)";
    map.style.gridTemplateRows = "repeat(" + size.rows + ", 1fr)";
    placed().forEach(function (entry) {
      var box = make("div", "", titleOf(widgetOf(entry), entry));
      box.style.gridColumn = entry.col + " / span " + entry.width;
      box.style.gridRow = entry.row + " / span " + entry.height;
      if (clashes.indexOf(entry) !== -1) { box.dataset.clash = "true"; }
      if (entry === selected) { box.dataset.selected = "true"; }
      box.addEventListener("click", function () { select(entry); });
      map.appendChild(box);
    });
  }

  // -- the list of what is in use ------------------------------------------

  function inUse(entry) { return entry.mode !== "off"; }

  function whereText(entry) {
    if (entry.mode !== "grid") { return MODE_TEXT.fullscreen; }
    var text = entry.col + "," + entry.row;
    if (entry.width > 1 || entry.height > 1) { text += " · " + entry.width + "×" + entry.height; }
    return text;
  }

  function buildItem(name, detail, target) {
    var item = make("button", "fg-settings-item");
    item.type = "button";
    item.appendChild(make("span", "fg-settings-item-name", name));
    item.appendChild(make("span", "fg-settings-item-detail", detail));
    if (target === selected) { item.setAttribute("aria-current", "true"); }
    item.addEventListener("click", function () { select(target); });
    return item;
  }

  function renderList() {
    var size = gridSize();
    var clashes = clashing();
    list.textContent = "";
    [["look", "Look", themeName()], ["grid", "Grid", size.columns + " × " + size.rows]].forEach(function (part) {
      var item = buildItem(part[1], part[2], part[0]);
      item.dataset.item = part[0];
      list.appendChild(item);
    });
    var sleepItem = buildItem("Schedule", scheduleText(), "schedule");
    sleepItem.dataset.item = "schedule";
    list.appendChild(sleepItem);
    var fanItem = buildItem("Fan", fanText(), "fan");
    fanItem.dataset.item = "fan";
    list.appendChild(fanItem);
    connections.forEach(function (connection) {
      var item = buildItem(connection.name, isSetUp(connection) ? "Set up" : "Not set up", connection);
      item.dataset.item = "connection";
      item.dataset.connection = connection.id;
      list.appendChild(item);
    });
    list.lastChild.dataset.groupEnd = "true";   // the widgets follow, after a gap
    var addItem = buildItem("+ Add widget", "", "add");
    addItem.dataset.item = "add";
    list.appendChild(addItem);
    widgets.forEach(function (widget) {
      entriesOf(widget).filter(inUse).forEach(function (entry) {
        var item = buildItem(titleOf(widget, entry), whereText(entry), entry);
        item.dataset.widget = widget.id;
        item.dataset.mode = entry.mode;
        if (clashes.indexOf(entry) !== -1) { item.dataset.clash = "true"; }
        list.insertBefore(item, addItem);
      });
    });
  }

  /* Open a panel. On a phone the panel takes the place of the list until Back. */
  function select(target) {
    selected = target;
    page.dataset.pane = "detail";
    render();
    window.scrollTo(0, 0);
  }

  // -- one setting field ---------------------------------------------------

  var zonesListed = false;

  function timeZoneList() {
    if (!zonesListed && window.Intl && Intl.supportedValuesOf) {
      var list = make("datalist");
      list.id = "fg-time-zones";
      Intl.supportedValuesOf("timeZone").forEach(function (zone) {
        var option = make("option");
        option.value = zone;
        list.appendChild(option);
      });
      document.body.appendChild(list);
      zonesListed = true;
    }
    return zonesListed ? "fg-time-zones" : null;
  }

  // -- a list picked from what Home Assistant has -----------------------------

  var entityLists = {};   // domain -> promise of { ok, entities, error }; asked once per load of the page's data

  function entityList(domain) {
    if (!entityLists[domain]) {
      entityLists[domain] = fetch("/api/connections/home_assistant/entities?domain=" + encodeURIComponent(domain), { cache: "no-store" })
        .then(function (response) { return response.json(); })
        .catch(function () { return { ok: false, entities: [], error: "Could not reach Foreground." }; });
    }
    return entityLists[domain];
  }

  var optionLists = {};   // widget/path -> promise of { ok, entities, error }, from the widget's own backend

  function optionList(widgetId, path, fresh) {
    var key = widgetId + "/" + path;
    if (fresh || !optionLists[key]) {
      optionLists[key] = fetch("/api/widgets/" + encodeURIComponent(widgetId) + "/" + path, { cache: "no-store" })
        .then(function (response) { return response.json(); })
        .catch(function () { return { ok: false, entities: [], error: "Could not reach Foreground." }; });
    }
    return optionLists[key];
  }

  /* A setting whose manifest says format: "entity:<domain>" (ticked from Home Assistant) or
     "options:<path>" (ticked from what the widget's backend lists at that path). A drop-down of tick
     boxes when the list can be had; otherwise the ids are typed, with a line saying why. */
  function buildEntityField(entry, spec) {
    var own = spec.format.indexOf("options:") === 0;
    var source = own ? "the widget" : "Home Assistant";
    var field = make("div", "fg-settings-field");
    field.dataset.setting = spec.key;
    var caption = spec.label || spec.key;
    var body = make("div");
    field.appendChild(body);
    if (spec.help) { field.appendChild(make("div", "fg-settings-help", spec.help)); }

    function chosen() {
      return Array.isArray(entry.settings[spec.key]) ? entry.settings[spec.key] : [];
    }

    function typed(why) {
      var label = make("label", "", caption);
      var input = make("input");
      input.type = "text";
      input.value = chosen().join(", ");
      input.addEventListener("input", function () { readField(entry, spec, input); });
      label.appendChild(input);
      body.textContent = "";
      body.appendChild(label);
      body.appendChild(make("div", "fg-settings-help fg-settings-pick-note", why));
    }

    function picker(entities, pending) {
      var wasOpen = !!body.querySelector("details[open]");
      var names = {};
      entities.forEach(function (entity) { names[entity.id] = entity.name; });
      var offered = entities.slice();
      chosen().forEach(function (id) {   // chosen earlier and gone from the list: still shown, so it can be unticked
        if (!names.hasOwnProperty(id)) { offered.push({ id: id, name: id, missing: true }); }
      });

      var details = make("details", "fg-settings-pick");
      details.open = wasOpen;
      var summary = make("summary", "fg-settings-pick-summary");
      summary.setAttribute("aria-label", caption);
      details.appendChild(summary);
      var options = make("div", "fg-settings-pick-options");
      details.appendChild(options);

      function describe() {
        var picked = chosen();
        summary.textContent = picked.length ? picked.map(function (id) { return names[id] || id; }).join(", ") : "None chosen";
      }

      offered.forEach(function (entity) {
        var option = make("label", "fg-settings-pick-option");
        if (entity.missing) { option.dataset.missing = "true"; }
        var box = make("input");
        box.type = "checkbox";
        box.value = entity.id;
        box.checked = chosen().indexOf(entity.id) !== -1;
        box.addEventListener("change", function () {
          // Kept in the order they were chosen: the calendar widget numbers its calendars that way.
          var picked = chosen().filter(function (id) { return id !== entity.id; });
          if (box.checked) { picked.push(entity.id); }
          entry.settings[spec.key] = picked;
          describe();
        });
        option.appendChild(box);
        option.appendChild(make("span", "fg-settings-pick-name", entity.name));
        option.appendChild(make("span", "fg-settings-pick-id", entity.missing ? (own ? "not found now" : "not in " + source) : (entity.detail || entity.id)));
        options.appendChild(option);
      });
      if (!offered.length) {
        options.appendChild(make("div", "fg-settings-help",
          pending ? "Still looking. This can take about 20 seconds." : (own ? "None found yet." : "Home Assistant has none.")));
      }
      describe();

      body.textContent = "";
      body.appendChild(make("div", "fg-settings-pick-caption", caption));
      body.appendChild(details);
    }

    body.appendChild(make("div", "fg-settings-pick-caption", caption));
    body.appendChild(make("div", "fg-settings-help", "Asking " + source + "…"));   // nothing to type into yet: it would be replaced
    /* A widget can answer pending: true while its list may still fill (govee2mqtt, for one, announces its
       lights 15 seconds after it is asked). The list is asked for again every 5 seconds, for up to a minute,
       while the field is on the page. */
    var tries = 0;
    function ask(fresh) {
      var asked = own ? optionList(entry.widget_id, spec.format.slice("options:".length), fresh)
                      : entityList(spec.format.slice("entity:".length));
      asked.then(function (result) {
        if (!result.ok) { typed(result.error || source + " could not be asked."); return; }
        var again = own && result.pending === true && tries < 12;
        picker(result.entities, again);
        if (again) {
          tries += 1;
          setTimeout(function () { if (document.body.contains(field)) { ask(true); } }, 5000);
        }
      });
    }
    ask(false);
    return field;
  }

  function buildField(entry, spec) {
    if (spec.type === "list" && /^(entity:[a-z0-9_]+|options:[A-Za-z0-9_\/-]+)$/.test(spec.format || "")) { return buildEntityField(entry, spec); }
    var value = entry.settings[spec.key];
    var field = make("div", "fg-settings-field");
    field.dataset.setting = spec.key;
    var label = make("label");
    var caption = (spec.label || spec.key) + (spec.required ? " (required)" : "");
    var input;

    if (spec.type === "bool") {
      field.classList.add("fg-settings-field--check");
      input = make("input");
      input.type = "checkbox";
      input.checked = value === true;
      input.addEventListener("change", function () { entry.settings[spec.key] = input.checked; });
      label.appendChild(input);
      label.appendChild(document.createTextNode(caption));
    } else {
      if (spec.choices.length) {
        input = make("select");
        spec.choices.forEach(function (choice) {
          var option = make("option", "", String(choice));
          option.value = String(choice);
          input.appendChild(option);
        });
        input.value = String(value);
      } else {
        input = make("input");
        if (spec.type === "int" || spec.type === "float") {
          input.type = "number";
          input.step = spec.type === "int" ? "1" : "any";
        } else {
          input.type = spec.secret ? "password" : "text";
          if (spec.secret) { input.autocomplete = "off"; }
          if (spec.format === "timezone" && timeZoneList()) { input.setAttribute("list", "fg-time-zones"); }
        }
        if (value !== null && value !== undefined) {
          input.value = spec.type === "list" && Array.isArray(value) ? value.join(", ") : String(value);
        }
      }
      input.addEventListener("input", function () { readField(entry, spec, input); });
      input.addEventListener("change", function () { readField(entry, spec, input); });
      label.appendChild(document.createTextNode(caption));
      label.appendChild(input);
    }
    field.appendChild(label);
    if (spec.help) { field.appendChild(make("div", "fg-settings-help", spec.help)); }
    return field;
  }

  /* Store what was typed with the type the widget asked for. An empty box means "use the default". */
  function readField(entry, spec, input) {
    var text = input.value.trim();
    var choice = spec.choices.filter(function (c) { return String(c) === input.value; })[0];
    if (spec.choices.length) {
      entry.settings[spec.key] = choice;
    } else if (spec.type === "int" || spec.type === "float") {
      if (text === "" || isNaN(Number(text))) { delete entry.settings[spec.key]; } else { entry.settings[spec.key] = Number(text); }
    } else if (spec.type === "list") {
      entry.settings[spec.key] = text.split(",").map(function (item) { return item.trim(); }).filter(Boolean);
    } else if (text === "" && (spec.required || spec.default === null)) {
      delete entry.settings[spec.key];
    } else {
      entry.settings[spec.key] = text;
    }
  }

  // -- a connection --------------------------------------------------------

  function isConnection(target) { return connections.indexOf(target) !== -1; }

  function isEntry(target) { return typeof target === "object" && !isConnection(target); }

  function storedValue(connection, key) {
    return connection.fields.filter(function (field) { return field.key === key; })[0].value;
  }

  /* A stored secret still counts while the address it belongs to is unchanged. */
  function addressChanged(connection) {
    return (typed[connection.id].url || "").trim() !== storedValue(connection, "url");
  }

  function isSetUp(connection) {
    return connection.fields.every(function (field) {
      if (typed[connection.id][field.key] || !field.required) { return true; }
      return field.secret && field.set && !addressChanged(connection);
    });
  }

  function buildConnectionCard(connection) {
    var values = typed[connection.id];
    var card = make("section", "fg-settings-card fg-settings-connection");
    card.dataset.connection = connection.id;
    card.appendChild(make("h2", "", connection.name));
    var secrets = [];

    function hint() {
      secrets.forEach(function (pair) {
        var kept = pair.field.set && !addressChanged(connection);
        pair.input.placeholder = kept ? "Saved. Leave empty to keep it." : (pair.field.set ? "Enter it again for the new address." : "");
      });
    }

    connection.fields.forEach(function (field) {
      var box = make("div", "fg-settings-field");
      box.dataset.setting = field.key;
      var label = make("label", "", field.label);
      var input = make("input");
      input.type = field.secret ? "password" : "text";
      if (field.secret) {
        input.autocomplete = "off";
        secrets.push({ field: field, input: input });
      }
      input.value = values[field.key] || "";
      input.addEventListener("input", function () {
        values[field.key] = input.value.trim();
        hint();
        renderList();
      });
      label.appendChild(input);
      box.appendChild(label);
      if (field.help) { box.appendChild(make("div", "fg-settings-help", field.help)); }
      card.appendChild(box);
    });
    hint();

    var test = make("button", "fg-btn fg-btn--test", "Test connection");
    test.type = "button";
    var result = make("p", "fg-settings-test");
    result.setAttribute("aria-live", "polite");
    test.addEventListener("click", function () {
      test.disabled = true;
      result.textContent = "Trying…";
      result.dataset.kind = "";
      fetch("/api/connections/" + encodeURIComponent(connection.id) + "/test", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(values)
      })
        .then(function (response) { return response.json(); })
        .then(function (answer) {
          result.textContent = answer.ok ? (answer.detail || connection.name) + " answered." : (answer.error || "It did not work.");
          result.dataset.kind = answer.ok ? "ok" : "bad";
        })
        .catch(function () {
          result.textContent = "Could not reach Foreground.";
          result.dataset.kind = "bad";
        })
        .then(function () { test.disabled = false; });
    });
    card.appendChild(test);
    card.appendChild(result);
    if (connection.id === "yamaha") { card.appendChild(buildInputsField(connection)); }
    return card;
  }

  /* The receiver's inputs: which ones the control page offers (values.shown, null for all of them) and
     names of the user's own (values.names). The list is the saved receiver's; the receiver is still
     sent its own id. */
  function buildInputsField(connection) {
    var values = typed[connection.id];
    var field = make("div", "fg-settings-field fg-settings-inputs");
    field.dataset.setting = "inputs";
    field.appendChild(make("div", "fg-settings-pick-caption", "Inputs"));
    field.appendChild(make("div", "fg-settings-help",
      "Tick the inputs the control page offers, and give any of them a name of your own. " +
      "The input in use is shown even when it is not ticked."));
    var body = make("div");
    body.appendChild(make("div", "fg-settings-help", "Asking the receiver…"));
    field.appendChild(body);

    function names() { return values.names || {}; }

    function setName(id, text, own) {
      var next = Object.assign({}, names());
      text = text.trim();
      if (text && text !== own) { next[id] = text; } else { delete next[id]; }
      values.names = Object.keys(next).length ? next : null;
    }

    function draw(inputs, why) {
      body.textContent = "";
      if (why) { body.appendChild(make("div", "fg-settings-help fg-settings-pick-note", why)); }
      var listed = {};
      inputs.forEach(function (input) { listed[input.id] = true; });
      var offered = inputs.slice();
      // Named or ticked earlier and not on the receiver's list now: still shown, so they can be changed.
      Object.keys(names()).concat(values.shown || []).forEach(function (id) {
        if (!listed[id]) { listed[id] = true; offered.push({ id: id, name: id, missing: true }); }
      });
      if (!offered.length) { return; }
      var all = offered.map(function (input) { return input.id; });

      var tools = make("div", "fg-settings-inputs-tools");
      var showAll = make("button", "fg-btn", "Show all");
      var showNone = make("button", "fg-btn", "Show none");
      showAll.type = showNone.type = "button";
      tools.appendChild(showAll);
      tools.appendChild(showNone);
      body.appendChild(tools);

      var rows = make("div", "fg-settings-inputs-list");
      var boxes = [];
      offered.forEach(function (input) {
        var row = make("div", "fg-settings-input");
        row.dataset.input = input.id;
        if (input.missing) { row.dataset.missing = "true"; }
        var box = make("input");
        box.type = "checkbox";
        box.setAttribute("aria-label", "Show " + input.name);
        var own = make("span", "fg-settings-input-own", input.name);
        if (input.missing) { own.title = "Not found on the receiver now"; }
        var name = make("input", "fg-settings-input-name");
        name.type = "text";
        name.maxLength = 40;
        name.placeholder = input.name;
        name.value = names()[input.id] || "";
        name.setAttribute("aria-label", "Name for " + input.name);
        name.addEventListener("input", function () { setName(input.id, name.value, input.name); });
        box.addEventListener("change", function () {
          var shown = (values.shown || all).filter(function (id) { return id !== input.id; });
          if (box.checked) { shown.push(input.id); }
          // Every input ticked is the same as no choice: one the receiver gains later is offered too.
          values.shown = all.every(function (id) { return shown.indexOf(id) !== -1; }) ? null
            : all.filter(function (id) { return shown.indexOf(id) !== -1; });
          tick();
        });
        row.appendChild(box);
        row.appendChild(own);
        row.appendChild(name);
        rows.appendChild(row);
        boxes.push({ id: input.id, box: box, row: row });
      });
      body.appendChild(rows);

      function tick() {
        boxes.forEach(function (pair) {
          var on = !values.shown || values.shown.indexOf(pair.id) !== -1;
          pair.box.checked = on;
          pair.row.dataset.shown = on ? "true" : "false";
        });
      }
      showAll.addEventListener("click", function () { values.shown = null; tick(); });
      showNone.addEventListener("click", function () { values.shown = []; tick(); });
      tick();
    }

    fetch("/api/devices/yamaha/inputs", { cache: "no-store" })
      .then(function (response) { return response.json(); })
      .catch(function () { return { ok: false, inputs: [], error: "Could not reach Foreground." }; })
      .then(function (answer) {
        draw(answer.inputs || [], answer.ok ? "" : (answer.error || "The receiver could not be asked."));
      });
    return field;
  }

  // -- the open panel ------------------------------------------------------

  function buildCard(widget, entry) {
    var card = make("section", "fg-settings-card");
    card.dataset.widget = widget.id;
    card.dataset.mode = entry.mode;

    var head = make("div", "fg-settings-head");
    head.appendChild(make("h2", "", titleOf(widget, entry)));
    var mode = make("select", "fg-settings-mode");
    mode.setAttribute("aria-label", "Where " + titleOf(widget, entry) + " shows");
    Object.keys(MODE_TEXT).forEach(function (key) {
      var option = make("option", "", MODE_TEXT[key]);
      option.value = key;
      mode.appendChild(option);
    });
    mode.value = entry.mode;
    head.appendChild(mode);
    card.appendChild(head);

    var position = make("div", "fg-settings-row fg-settings-position");
    [["col", "Column"], ["row", "Row"], ["width", "Width"], ["height", "Height"]].forEach(function (pair) {
      var label = make("label", "", pair[1] + " ");
      var input = make("input");
      input.type = "number";
      input.min = "1";
      input.dataset.field = pair[0];
      input.value = entry[pair[0]] === null ? "" : entry[pair[0]];
      input.addEventListener("input", function () {
        var number = Math.floor(Number(input.value));
        if (number >= 1) { entry[pair[0]] = number; renderList(); drawMap(); }
      });
      label.appendChild(input);
      position.appendChild(label);
    });
    position.hidden = entry.mode !== "grid";
    card.appendChild(position);
    if (entry.mode === "grid") { card.appendChild(map); }   // the picture, next to the numbers it shows

    mode.addEventListener("change", function () {
      entry.mode = mode.value;
      if (entry.mode === "grid") { putOnGrid(entry); }
      render();
      container.querySelector(".fg-settings-mode").focus();
    });

    widget.settings.forEach(function (spec) { card.appendChild(buildField(entry, spec)); });

    // A page of the widget's own (a sign-in, say). Only a saved, switched-on placement has an address for it.
    if (widget.setup && entry.instance_id) {
      var setup = make("a", "fg-settings-setup", widget.setup.label);
      setup.href = "/api/widgets/" + encodeURIComponent(widget.id) + "/" +
        String(widget.setup.path).split("/").map(encodeURIComponent).join("/") + "?instance=" + encodeURIComponent(entry.instance_id);
      setup.target = "_blank";
      setup.rel = "noopener";
      card.appendChild(setup);
    }

    var remove = make("button", "fg-btn fg-btn--remove", "Remove");
    remove.type = "button";
    remove.addEventListener("click", function () {
      if (entriesOf(widget).length === 1) {
        entry.mode = "off";   // kept in the file, switched off, so its settings are there if it is added back
      } else {
        entries.splice(entries.indexOf(entry), 1);
      }
      select("add");
    });
    card.appendChild(remove);
    return card;
  }

  /* Put a widget into use and open its panel. */
  function addWidget(widget) {
    var mine = entriesOf(widget);
    var entry = mine.filter(function (candidate) { return !inUse(candidate); })[0];
    if (entry) {
      entry.mode = "grid";   // removed earlier: it comes back with its settings, where it was
      putOnGrid(entry);
    } else {
      entry = newEntry(widget, "grid");
      // Keep a widget's entries together: the file order decides which is "<id>-2".
      var at = mine.length ? entries.indexOf(mine[mine.length - 1]) + 1 : entries.length;
      entries.splice(at, 0, entry);
    }
    select(entry);
  }

  // -- the sleep schedule ----------------------------------------------------

  function showName(id) {
    var show = shows.filter(function (s) { return s.id === id; })[0];
    return show ? show.name : id;
  }

  function scheduleText() {
    var count = schedule.times.length;
    if (!count) { return "Off"; }
    return count + (count === 1 ? " sleep time" : " sleep times") + " · " + showName(schedule.show);
  }

  /* Update the Schedule row of the list without rebuilding the panel being typed in. */
  function renderScheduleItem() {
    var detail = list.querySelector('[data-item="schedule"] .fg-settings-item-detail');
    if (detail) { detail.textContent = scheduleText(); }
  }

  function newSleepTime() {
    return { start: "22:00", end: "07:00", days: DAYS.map(function (day) { return day[0]; }) };
  }

  function buildSleepTime(time) {
    var row = make("div", "fg-schedule-time");
    var start = make("input", "fg-schedule-start");
    start.type = "time";
    start.value = time.start;
    start.setAttribute("aria-label", "Start");
    var end = make("input", "fg-schedule-end");
    end.type = "time";
    end.value = time.end;
    end.setAttribute("aria-label", "End");
    [[start, "start"], [end, "end"]].forEach(function (pair) {
      var read = function () { time[pair[1]] = pair[0].value; renderScheduleItem(); };
      pair[0].addEventListener("input", read);
      pair[0].addEventListener("change", read);
    });
    var span = make("span", "fg-schedule-span");
    span.appendChild(start);
    span.appendChild(make("span", "fg-schedule-to", "to"));
    span.appendChild(end);
    row.appendChild(span);

    var days = make("div", "fg-schedule-days");
    days.setAttribute("role", "group");
    days.setAttribute("aria-label", "Days it starts on");
    DAYS.forEach(function (day) {
      var button = make("button", "fg-segment-btn fg-schedule-day", day[1]);
      button.type = "button";
      button.dataset.day = day[0];
      button.setAttribute("aria-label", day[2]);
      button.setAttribute("aria-pressed", time.days.indexOf(day[0]) >= 0 ? "true" : "false");
      button.addEventListener("click", function () {
        var on = time.days.indexOf(day[0]) < 0;
        time.days = DAYS.map(function (d) { return d[0]; }).filter(function (id) {
          return id === day[0] ? on : time.days.indexOf(id) >= 0;
        });
        button.setAttribute("aria-pressed", on ? "true" : "false");
      });
      days.appendChild(button);
    });
    row.appendChild(days);

    var remove = make("button", "fg-btn fg-schedule-remove", "Remove");
    remove.type = "button";
    remove.setAttribute("aria-label", "Remove this sleep time");
    remove.addEventListener("click", function () {
      schedule.times.splice(schedule.times.indexOf(time), 1);
      render();
    });
    row.appendChild(remove);
    return row;
  }

  function buildScheduleCard() {
    var card = make("section", "fg-settings-card fg-settings-schedule");
    card.appendChild(make("h2", "", "Schedule"));
    card.appendChild(make("h2", "fg-settings-section-title", "Show while asleep"));

    var picker = make("div", "fg-segment fg-schedule-shows");
    picker.setAttribute("role", "group");
    picker.setAttribute("aria-label", "Show while asleep");
    var note = make("p", "fg-schedule-show-note");
    var preview = make("a", "fg-control-link fg-schedule-preview", "Preview");
    preview.target = "_blank";
    preview.rel = "noopener";

    function choose() {
      Array.prototype.forEach.call(picker.children, function (button) {
        button.setAttribute("aria-pressed", button.dataset.show === schedule.show ? "true" : "false");
      });
      var show = shows.filter(function (s) { return s.id === schedule.show; })[0];
      note.textContent = show ? show.description : "";
      preview.href = "/?sleep=" + encodeURIComponent(schedule.show);
      renderScheduleItem();
    }

    shows.forEach(function (show) {
      var button = make("button", "fg-segment-btn", show.name);
      button.type = "button";
      button.dataset.show = show.id;
      button.title = show.description;
      button.addEventListener("click", function () {
        schedule.show = show.id;
        choose();
      });
      picker.appendChild(button);
    });
    card.appendChild(picker);
    var about = make("div", "fg-schedule-about");
    about.appendChild(note);
    about.appendChild(preview);
    card.appendChild(about);
    choose();

    card.appendChild(make("h2", "fg-settings-section-title", "Sleep times"));
    schedule.times.forEach(function (time) { card.appendChild(buildSleepTime(time)); });
    var add = make("button", "fg-btn fg-schedule-add", "Add a sleep time");
    add.type = "button";
    add.addEventListener("click", function () {
      schedule.times.push(newSleepTime());
      render();
    });
    card.appendChild(add);
    card.appendChild(make("p", "fg-settings-help fg-schedule-note",
      "Times follow the server's clock, now " + serverTime + ". Anything that takes the full screen still shows during sleep."));
    return card;
  }

  // -- the Raspberry Pi's fan -------------------------------------------------

  function inUnit(celsius, unit) { return unit === "F" ? celsius * 9 / 5 + 32 : celsius; }
  function toCelsius(value, unit) { return unit === "F" ? (value - 32) * 5 / 9 : value; }

  function fanText() {
    var u = " °" + fan.unit;
    return fan.enabled ? "On at " + fan.on_at + u + " · off at " + fan.off_at + u : "Off";
  }

  function renderFanItem() {
    var detail = list.querySelector('[data-item="fan"] .fg-settings-item-detail');
    if (detail) { detail.textContent = fanText(); }
  }

  function buildFanCard() {
    var card = make("section", "fg-settings-card fg-settings-fan");
    var u = " °" + fan.unit;
    var safety = Math.round(inUnit(80, fan.unit));
    card.appendChild(make("h2", "", "Fan"));
    card.appendChild(make("div", "fg-settings-help",
      fanInfo.celsius === null
        ? "Foreground cannot read a CPU temperature here. On a Raspberry Pi it reads it by itself."
        : "The CPU is at " + inUnit(fanInfo.celsius, fan.unit).toFixed(1) + u + " now."));

    card.appendChild(make("h2", "fg-settings-section-title", "Temperatures in"));
    var units = make("div", "fg-segment fg-fan-units");
    units.setAttribute("role", "group");
    units.setAttribute("aria-label", "Temperatures in");
    [["C", "Celsius (°C)"], ["F", "Fahrenheit (°F)"]].forEach(function (pair) {
      var button = make("button", "fg-segment-btn", pair[1]);
      button.type = "button";
      button.dataset.unit = pair[0];
      button.setAttribute("aria-pressed", fan.unit === pair[0] ? "true" : "false");
      button.addEventListener("click", function () {
        if (fan.unit === pair[0]) { return; }
        // The numbers typed keep their heat: 65 °C becomes 149 °F.
        ["on_at", "off_at"].forEach(function (key) {
          if (fan[key] !== null) { fan[key] = Math.round(inUnit(toCelsius(fan[key], fan.unit), pair[0])); }
        });
        fan.unit = pair[0];
        render();
      });
      units.appendChild(button);
    });
    card.appendChild(units);
    card.appendChild(make("div", "fg-settings-help", "Also how the control page shows the temperature."));

    var check = make("div", "fg-settings-field fg-settings-field--check");
    check.dataset.setting = "enabled";
    var checkLabel = make("label");
    var enabled = make("input");
    enabled.type = "checkbox";
    enabled.checked = fan.enabled;
    checkLabel.appendChild(enabled);
    checkLabel.appendChild(document.createTextNode("Switch the fan by temperature"));
    check.appendChild(checkLabel);
    check.appendChild(make("div", "fg-settings-help",
      "For a fan with a third (control) wire, such as the official Pi 4 Case Fan. A fan on two wires always runs."));
    card.appendChild(check);

    var numbers = [];
    [["pin", "GPIO pin", "The control wire's pin as a GPIO number. The official case fan uses GPIO 14 (pin 8).", 0, 27],
     ["on_at", "On at (°" + fan.unit + ")", "In Auto the fan starts at this temperature.", Math.round(inUnit(30, fan.unit)) + 1, safety],
     ["off_at", "Off at (°" + fan.unit + ")", "And stops once it is down to this one. Keep it a few degrees lower so the fan does not flick on and off.", Math.round(inUnit(30, fan.unit)), safety - 1]
    ].forEach(function (spec) {
      var box = make("div", "fg-settings-field");
      box.dataset.setting = spec[0];
      var label = make("label", "", spec[1]);
      var input = make("input");
      input.type = "number";
      input.step = "1";
      input.min = String(spec[3]);
      input.max = String(spec[4]);
      input.value = String(fan[spec[0]]);
      input.addEventListener("input", function () {
        var value = parseInt(input.value, 10);
        fan[spec[0]] = isNaN(value) ? null : value;
        renderFanItem();
      });
      label.appendChild(input);
      box.appendChild(label);
      box.appendChild(make("div", "fg-settings-help", spec[2]));
      card.appendChild(box);
      numbers.push(input);
    });
    card.appendChild(make("div", "fg-settings-help",
      "Whatever is chosen here or on the control page, the fan runs at " + safety + u + " and above. " +
      "The container needs the Pi's GPIO device: see Raspberry Pi temperature and fan in the README."));

    function lock() { numbers.forEach(function (input) { input.disabled = !fan.enabled; }); }
    enabled.addEventListener("change", function () { fan.enabled = enabled.checked; lock(); renderFanItem(); });
    lock();
    return card;
  }

  function buildAddCard() {
    var card = make("section", "fg-settings-card fg-settings-add");
    card.appendChild(make("h2", "", "Add widget"));
    var offered = 0;
    widgets.forEach(function (widget) {
      var used = entriesOf(widget).some(inUse);
      if (used && !widget.multiple) { return; }
      var add = make("button", "fg-btn fg-btn--add", used ? "Another " + widget.name : widget.name);
      add.type = "button";
      add.dataset.widget = widget.id;
      add.addEventListener("click", function () { addWidget(widget); });
      card.appendChild(add);
      offered += 1;
    });
    if (!offered) { card.appendChild(make("p", "fg-settings-help", "Every installed widget is in use.")); }
    return card;
  }

  function render() {
    if (isEntry(selected) && (entries.indexOf(selected) === -1 || !inUse(selected))) { selected = "add"; }
    renderList();
    lookCard.hidden = selected !== "look";
    gridCard.hidden = selected !== "grid";
    container.textContent = "";   // this lets go of the map too, if a widget's panel held it
    if (selected === "grid") { gridCard.appendChild(map); }
    if (selected === "schedule") { container.appendChild(buildScheduleCard()); }
    if (selected === "fan") { container.appendChild(buildFanCard()); }
    if (selected === "add") { container.appendChild(buildAddCard()); }
    if (isConnection(selected)) { container.appendChild(buildConnectionCard(selected)); }
    if (isEntry(selected)) { container.appendChild(buildCard(widgetOf(selected), selected)); }
    drawMap();
  }

  function load(view) {
    themes = view.themes;
    appearances = view.appearances;
    saved = { theme: view.theme, appearance: view.appearance };
    look = { theme: view.theme, appearance: view.appearance };
    previewLook();
    renderLook();
    // The entries are about to be replaced (a save answers with the file as it now stands):
    // remember which placement is open by its widget and its place among that widget's entries.
    var open = isEntry(selected) ? { id: selected.widget_id, index: entriesOf({ id: selected.widget_id }).indexOf(selected) } : null;
    var openConnection = isConnection(selected) ? selected.id : null;
    connections = view.connections;
    entityLists = {};   // the connection may have just been saved: ask Home Assistant again
    optionLists = {};   // and widgets, whose lists can depend on a connection too
    typed = {};
    connections.forEach(function (connection) {
      typed[connection.id] = {};
      connection.fields.forEach(function (field) { typed[connection.id][field.key] = field.value; });
      Object.keys(connection.extras || {}).forEach(function (key) {
        typed[connection.id][key] = JSON.parse(JSON.stringify(connection.extras[key]));   // null when not set
      });
      if (connection.id === openConnection) { selected = connection; }
    });
    schedule = JSON.parse(JSON.stringify({ show: view.sleep.show, times: view.sleep.times }));
    shows = view.sleep.shows;
    serverTime = view.sleep.server_time;
    fan = { enabled: view.fan.enabled, pin: view.fan.pin, on_at: view.fan.on_at, off_at: view.fan.off_at, unit: view.fan.unit };
    fanInfo = { celsius: view.fan.temperature === null ? null : toCelsius(view.fan.temperature, view.fan.unit) };
    widgets = view.widgets;
    columnsInput.value = view.grid.columns;
    rowsInput.value = view.grid.rows;
    entries = view.entries.map(function (entry) { return JSON.parse(JSON.stringify(entry)); });
    if (open) { selected = entriesOf(open)[open.index] || "add"; }
    widgets.forEach(function (widget) {
      if (entriesOf(widget).length === 0) {
        // Not in the file yet. Today such a widget can still take the full screen, unless it is
        // missing a setting it cannot work without.
        var usable = !widget.settings.some(function (spec) { return spec.required && spec.default === null; });
        entries.push(newEntry(widget, usable ? "fullscreen" : "off"));
      }
    });
    var notes = view.problems.slice();
    if (notes.length) { notes.push("Entries with a problem are not shown below, and saving removes them from foreground.yaml."); }
    showProblems(notes);
    render();
  }

  function save() {
    if (schedule.times.some(function (time) { return !time.days.length; })) {
      select("schedule");
      say("Pick at least one day for each sleep time.", "bad");
      return;
    }
    if (schedule.times.some(function (time) { return !time.start || !time.end; })) {
      select("schedule");
      say("Give each sleep time a start and an end.", "bad");
      return;
    }
    if (fan.enabled && (fan.pin === null || fan.on_at === null || fan.off_at === null || fan.off_at >= fan.on_at)) {
      select("fan");
      say("Give the fan a pin, and an off temperature below its on temperature.", "bad");
      return;
    }
    saveButton.disabled = true;
    say("Saving…");
    var body = {
      theme: look.theme,
      appearance: look.appearance,
      grid: gridSize(),
      connections: typed,
      sleep: schedule,
      fan: fan,
      widgets: entries.map(function (entry) {
        return {
          widget_id: entry.widget_id, mode: entry.mode, col: entry.col, row: entry.row,
          width: entry.width, height: entry.height, priority: entry.priority, settings: entry.settings
        };
      })
    };
    fetch("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (response) {
        return response.json().then(function (answer) { return { ok: response.ok, answer: answer }; });
      })
      .then(function (result) {
        if (!result.ok) {
          showProblems(result.answer.problems || [result.answer.error || "Could not save."]);
          say("Not saved. Fix the problems listed below.", "bad");
          return;
        }
        load(result.answer);
        say("Saved. The display is updating.", "ok");
      })
      .catch(function () { say("Could not reach Foreground. Nothing was saved.", "bad"); })
      .then(function () { saveButton.disabled = false; });
  }

  saveButton.addEventListener("click", save);
  [columnsInput, rowsInput].forEach(function (input) {
    input.addEventListener("input", function () { renderList(); drawMap(); });
  });
  backButton.addEventListener("click", function () {
    page.dataset.pane = "list";
    var current = list.querySelector('[aria-current="true"]');
    if (current) { current.focus(); }
  });

  function start() {
    fetch("/api/settings", { cache: "no-store" })
      .then(function (response) { return response.json(); })
      .then(load)
      .catch(function () { window.setTimeout(start, 3000); });  // server not up yet: keep trying
  }

  start();
})();
