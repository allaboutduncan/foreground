/* The Roku TV panel on the control page: power, input or app, volume, and a remote's arrows.
   Every request goes to Foreground (/api/devices/roku/...), which asks the TV.
   The section carries data-roku: "on", "off", "offline" or "loading". */
(function () {
  "use strict";

  var POLL_MS = 5000;
  var AFTER_COMMAND_MS = 800;   // the TV takes a moment to report what a command changed
  var REPEAT_DELAY_MS = 400;    // holding a volume button repeats it
  var REPEAT_MS = 150;

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined) { node.textContent = text; }
    return node;
  }

  function button(className, text, label) {
    var node = make("button", "fg-btn " + className, text);
    node.type = "button";
    if (label) { node.setAttribute("aria-label", label); node.title = label; }
    return node;
  }

  function post(path, body) {
    return fetch("/api/devices/roku/" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json(); });
  }

  function build(section) {
    var state = null;
    var timer = null;
    var choosing = false;   // while the list is open, a poll must not rebuild it

    section.dataset.roku = "loading";

    var title = make("div", "fg-device-title");
    var name = make("h2", "roku-name", "Roku TV");
    var power = button("roku-power", "Power", "Power");
    power.setAttribute("aria-pressed", "false");
    title.appendChild(name);
    title.appendChild(power);

    var body = make("div", "roku-body");

    var sourceRow = make("label", "fg-device-row roku-row-input");
    sourceRow.appendChild(make("span", "roku-label", "Input"));
    var source = make("select", "roku-source");
    sourceRow.appendChild(source);
    body.appendChild(sourceRow);

    var volume = make("div", "fg-device-row roku-volume");
    var down = button("roku-key", "Vol −", "Volume down");
    var mute = button("roku-key roku-mute", "Mute", "Mute");
    var up = button("roku-key", "Vol +", "Volume up");
    down.dataset.key = "VolumeDown";
    mute.dataset.key = "VolumeMute";
    up.dataset.key = "VolumeUp";
    volume.appendChild(down);
    volume.appendChild(mute);
    volume.appendChild(up);
    body.appendChild(volume);

    // A remote's middle: Back, Up, Home / Left, OK, Right / Play-pause, Down, Options.
    var pad = make("div", "roku-pad");
    [
      ["Back", "Back", "Back"], ["Up", "▲", "Up"], ["Home", "Home", "Home"],
      ["Left", "◀", "Left"], ["Select", "OK", "OK"], ["Right", "▶", "Right"],
      ["Play", "Play", "Play or pause"], ["Down", "▼", "Down"], ["Info", "✱", "Options"]
    ].forEach(function (key) {
      var node = button("roku-key", key[1], key[2]);
      node.dataset.key = key[0];
      if (key[0] === "Select") { node.classList.add("roku-ok"); }
      pad.appendChild(node);
    });
    body.appendChild(pad);

    var note = make("p", "fg-device-note", "Asking the TV…");
    note.setAttribute("aria-live", "polite");

    section.appendChild(title);
    section.appendChild(body);
    section.appendChild(note);

    function controls() { return section.querySelectorAll("button, select"); }

    function say(text, bad) {
      note.textContent = text || "";
      if (bad) { note.dataset.kind = "bad"; } else { delete note.dataset.kind; }
    }

    function fillSources() {
      if (choosing) { return; }
      source.textContent = "";
      var active = state.active || {};
      var listed = (state.sources || []).some(function (item) { return item.id === active.id; });
      if (!listed) {
        // The home screen, or something the TV does not list (a screensaver): shown, not offered.
        var here = make("option", "", active.name || "Home");
        here.value = "";
        here.disabled = true;
        here.selected = true;
        source.appendChild(here);
      }
      [["input", "Inputs"], ["app", "Apps"]].forEach(function (kind) {
        var items = (state.sources || []).filter(function (item) { return item.kind === kind[0]; });
        if (!items.length) { return; }
        var group = make("optgroup");
        group.label = kind[1];
        items.forEach(function (item) {
          var option = make("option", "", item.name);
          option.value = item.id;
          option.selected = item.id === active.id;
          group.appendChild(option);
        });
        source.appendChild(group);
      });
    }

    function render() {
      var all = controls();
      if (!state || !state.ok) {
        section.dataset.roku = state ? "offline" : "loading";
        for (var i = 0; i < all.length; i++) { all[i].disabled = true; }
        say(state ? state.error : "Asking the TV…", !!state);
        return;
      }
      var on = state.power === "on";
      section.dataset.roku = on ? "on" : "off";
      name.textContent = state.name || "Roku TV";
      power.setAttribute("aria-pressed", on ? "true" : "false");
      for (var j = 0; j < all.length; j++) { all[j].disabled = !on && all[j] !== power; }
      fillSources();
      say(on ? "" : "The TV is off.", false);
    }

    function refresh() {
      return fetch("/api/devices/roku/state", { cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(function (answer) { state = answer; render(); })
        .catch(function () { state = { ok: false, error: "Could not reach Foreground." }; render(); });
    }

    function schedule(ms) {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        if (document.visibilityState === "hidden") { schedule(POLL_MS); return; }
        refresh().then(function () { schedule(POLL_MS); });
      }, ms);
    }

    function answered(answer) {
      if (answer && !answer.ok) { say(answer.error || "The TV did not take that.", true); }
      schedule(AFTER_COMMAND_MS);
    }

    function failed() { say("Could not reach Foreground.", true); }

    function sendKey(key) { return post("key", { key: key }).then(answered, failed); }

    power.addEventListener("click", function () {
      var on = power.getAttribute("aria-pressed") !== "true";
      say(on ? "Turning on…" : "Turning off…", false);
      post("power", { on: on }).then(answered, failed);
    });

    source.addEventListener("focus", function () { choosing = true; });
    source.addEventListener("blur", function () { choosing = false; });
    source.addEventListener("change", function () {
      choosing = false;
      if (source.value) { post("launch", { id: source.value }).then(answered, failed); }
    });

    // Arrows and OK send on click. Volume repeats while held, like a remote.
    Array.prototype.forEach.call(section.querySelectorAll(".roku-pad .roku-key, .roku-mute"), function (node) {
      node.addEventListener("click", function () { sendKey(node.dataset.key); });
    });
    [down, up].forEach(function (node) {
      var hold = null;
      function stop() { window.clearTimeout(hold); window.clearInterval(hold); hold = null; }
      node.addEventListener("pointerdown", function (event) {
        if (event.button !== 0 || node.disabled) { return; }
        node.setPointerCapture(event.pointerId);
        sendKey(node.dataset.key);
        hold = window.setTimeout(function () {
          hold = window.setInterval(function () { post("key", { key: node.dataset.key }).catch(function () {}); }, REPEAT_MS);
        }, REPEAT_DELAY_MS);
      });
      ["pointerup", "pointercancel", "lostpointercapture"].forEach(function (type) { node.addEventListener(type, stop); });
      // A keyboard press is a click with no pointer before it.
      node.addEventListener("click", function (event) { if (event.detail === 0) { sendKey(node.dataset.key); } });
    });

    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") { schedule(0); }
    });

    render();
    schedule(0);
  }

  window.fgDevices = window.fgDevices || {};
  window.fgDevices.roku = build;
})();
