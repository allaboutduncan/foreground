/* The Raspberry Pi panel on the control page: the CPU temperature, whether the fan runs, and its mode.
   Temperatures arrive in the unit chosen on the settings page (°C or °F).
   The on and off temperatures are set on the settings page; here the fan is put on Auto, On or Off.
   The section carries data-pi ("ready", "offline" or "loading"), data-fan ("on", "off" or "none")
   and data-heat ("cool", "warm" at or above the fan's on temperature, "hot" at the safety limit). */
(function () {
  "use strict";

  var POLL_MS = 5000;
  var MODES = [["auto", "Auto"], ["on", "On"], ["off", "Off"]];

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined) { node.textContent = text; }
    return node;
  }


  function build(section) {
    var state = null;
    var timer = null;

    section.dataset.pi = "loading";
    section.dataset.fan = "none";

    var title = make("div", "fg-device-title");
    title.appendChild(make("h2", "pi-name", "Raspberry Pi"));

    var body = make("div", "pi-body");

    var tempRow = make("div", "fg-device-row pi-row-temp");
    tempRow.appendChild(make("span", "pi-label", "CPU"));
    var temp = make("span", "pi-temp", "–");
    tempRow.appendChild(temp);
    body.appendChild(tempRow);

    var fanRow = make("div", "fg-device-row pi-row-fan");
    fanRow.appendChild(make("span", "pi-label", "Fan"));
    var running = make("span", "pi-fan-state", "");
    fanRow.appendChild(running);
    var modes = make("div", "pi-modes");
    modes.setAttribute("role", "group");
    modes.setAttribute("aria-label", "Fan mode");
    MODES.forEach(function (mode) {
      var button = make("button", "fg-btn pi-mode", mode[1]);
      button.type = "button";
      button.dataset.mode = mode[0];
      button.setAttribute("aria-pressed", "false");
      button.addEventListener("click", function () { choose(mode[0]); });
      modes.appendChild(button);
    });
    fanRow.appendChild(modes);
    body.appendChild(fanRow);

    var note = make("p", "fg-device-note", "Reading the temperature…");
    note.setAttribute("aria-live", "polite");

    section.appendChild(title);
    section.appendChild(body);
    section.appendChild(note);

    function say(text, bad) {
      note.textContent = text || "";
      if (bad) { note.dataset.kind = "bad"; } else { delete note.dataset.kind; }
    }

    function degrees(value) { return Math.round(value) + " °" + (state.unit || "C"); }

    function explain() {
      if (state.error) { return state.error; }
      var hot = state.temperature !== null && state.temperature >= state.safety;
      if (hot) { return "Too hot: the fan runs until it is below " + degrees(state.safety) + "."; }
      if (state.mode === "auto") {
        if (state.temperature === null) { return "No temperature to read, so the fan runs."; }
        return "Auto: on at " + degrees(state.on_at) + ", off at " + degrees(state.off_at) + ".";
      }
      return "Set by hand until changed or until Foreground restarts.";
    }

    function render() {
      var buttons = modes.querySelectorAll("button");
      if (!state || state.offline) {
        section.dataset.pi = state ? "offline" : "loading";
        for (var i = 0; i < buttons.length; i++) { buttons[i].disabled = true; }
        say(state ? "Could not reach Foreground." : "Reading the temperature…", !!state);
        return;
      }
      section.dataset.pi = "ready";
      var t = state.temperature;
      temp.textContent = t === null ? "Unknown" : t.toFixed(1) + " °" + (state.unit || "C");
      section.dataset.heat = t === null ? "cool" : t >= state.safety ? "hot" : (state.controlled && t >= state.on_at) ? "warm" : "cool";
      fanRow.hidden = !state.controlled;
      if (!state.controlled) {
        section.dataset.fan = "none";
        say("To switch the fan by temperature, turn on fan control on the settings page.", false);
        return;
      }
      section.dataset.fan = state.running === true ? "on" : state.running === false ? "off" : "none";
      running.textContent = state.running === true ? "Running" : state.running === false ? "Stopped" : "Unknown";
      for (var j = 0; j < buttons.length; j++) {
        buttons[j].disabled = false;
        buttons[j].setAttribute("aria-pressed", buttons[j].dataset.mode === state.mode ? "true" : "false");
      }
      say(explain(), !!state.error);
    }

    function refresh() {
      return fetch("/api/devices/pi/state", { cache: "no-store" })
        .then(function (r) { if (!r.ok) { throw new Error(); } return r.json(); })
        .then(function (answer) { state = answer; render(); })
        .catch(function () { state = { offline: true }; render(); });
    }

    function schedule(ms) {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        if (document.visibilityState === "hidden") { schedule(POLL_MS); return; }
        refresh().then(function () { schedule(POLL_MS); });
      }, ms);
    }

    function choose(mode) {
      fetch("/api/devices/pi/mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: mode })
      })
        .then(function (r) { return r.json().then(function (answer) { return { ok: r.ok, answer: answer }; }); })
        .then(function (result) {
          if (!result.ok) { say(result.answer.error || "The fan did not take that.", true); return; }
          state = result.answer;
          render();
        })
        .catch(function () { say("Could not reach Foreground.", true); });
    }

    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") { schedule(0); }
    });

    render();
    schedule(0);
  }

  window.fgDevices = window.fgDevices || {};
  window.fgDevices.pi = build;
})();
