/* Settings page: switch widgets on and off, place them on the grid, and fill in their settings.
   The forms are built from each widget's widget.yaml. Save writes foreground.yaml and applies it at once. */
(function () {
  "use strict";

  var MODE_TEXT = { grid: "On the grid", fullscreen: "Full screen only", off: "Off" };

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
  var entries = [];   // the working copy: one per card, in the order they are saved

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

    var changed = look.theme !== saved.theme || look.appearance !== saved.appearance;
    lookNote.textContent = changed ? "This page is previewing your choice. Save to apply it to the display." : "";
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

  function drawMap() {
    var size = gridSize();
    map.textContent = "";
    map.style.gridTemplateColumns = "repeat(" + size.columns + ", 1fr)";
    map.style.gridTemplateRows = "repeat(" + size.rows + ", 1fr)";
    var owners = {};
    var onGrid = entries.filter(function (entry) { return entry.mode === "grid" && entry.col >= 1 && entry.row >= 1; });
    onGrid.forEach(function (entry) {
      cellsOf(entry).forEach(function (cell) { owners[cell] = (owners[cell] || 0) + 1; });
    });
    onGrid.forEach(function (entry) {
      var widget = widgets.filter(function (w) { return w.id === entry.widget_id; })[0];
      var box = make("div", "", titleOf(widget, entry));
      box.style.gridColumn = entry.col + " / span " + entry.width;
      box.style.gridRow = entry.row + " / span " + entry.height;
      var outside = entry.col + entry.width - 1 > size.columns || entry.row + entry.height - 1 > size.rows;
      if (outside || cellsOf(entry).some(function (cell) { return owners[cell] > 1; })) { box.dataset.clash = "true"; }
      map.appendChild(box);
    });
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

  function buildField(entry, spec) {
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

  // -- one card per entry --------------------------------------------------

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
      input.addEventListener("input", function () {
        var number = Math.floor(Number(input.value));
        if (number >= 1) { entry[pair[0]] = number; drawMap(); }
      });
      label.appendChild(input);
      position.appendChild(label);
    });
    card.appendChild(position);

    function showPosition() {
      position.hidden = entry.mode !== "grid";
      Array.prototype.forEach.call(position.querySelectorAll("input"), function (input) {
        input.value = entry[input.dataset.field] === null ? "" : entry[input.dataset.field];
      });
    }
    showPosition();

    mode.addEventListener("change", function () {
      entry.mode = mode.value;
      if (entry.mode === "grid") { putOnGrid(entry); }
      card.dataset.mode = entry.mode;
      showPosition();
      drawMap();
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

    if (entriesOf(widget).indexOf(entry) > 0) {
      var remove = make("button", "fg-btn fg-btn--remove", "Remove");
      remove.type = "button";
      remove.addEventListener("click", function () {
        entries.splice(entries.indexOf(entry), 1);
        render();
      });
      card.appendChild(remove);
    }
    return card;
  }

  function render() {
    container.textContent = "";
    widgets.forEach(function (widget) {
      entriesOf(widget).forEach(function (entry) { container.appendChild(buildCard(widget, entry)); });
      if (widget.multiple) {
        var actions = make("div", "fg-settings-actions");
        var add = make("button", "fg-btn fg-btn--add", "Add another " + widget.name);
        add.type = "button";
        add.dataset.widget = widget.id;
        add.addEventListener("click", function () {
          var mine = entriesOf(widget);
          var entry = newEntry(widget, "grid");
          // Keep a widget's entries together: the file order decides which is "<id>-2".
          entries.splice(entries.indexOf(mine[mine.length - 1]) + 1, 0, entry);
          render();
          var cards = container.querySelectorAll('.fg-settings-card[data-widget="' + widget.id + '"]');
          cards[cards.length - 1].scrollIntoView({ block: "center" });
        });
        actions.appendChild(add);
        container.appendChild(actions);
      }
    });
    drawMap();
  }

  function load(view) {
    themes = view.themes;
    appearances = view.appearances;
    saved = { theme: view.theme, appearance: view.appearance };
    look = { theme: view.theme, appearance: view.appearance };
    previewLook();
    renderLook();
    widgets = view.widgets;
    columnsInput.value = view.grid.columns;
    rowsInput.value = view.grid.rows;
    entries = view.entries.map(function (entry) { return JSON.parse(JSON.stringify(entry)); });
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
    saveButton.disabled = true;
    say("Saving…");
    var body = {
      theme: look.theme,
      appearance: look.appearance,
      grid: gridSize(),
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
  columnsInput.addEventListener("input", drawMap);
  rowsInput.addEventListener("input", drawMap);

  function start() {
    fetch("/api/settings", { cache: "no-store" })
      .then(function (response) { return response.json(); })
      .then(load)
      .catch(function () { window.setTimeout(start, 3000); });  // server not up yet: keep trying
  }

  start();
})();
