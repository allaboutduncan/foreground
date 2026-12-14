/* The Yamaha receiver's panel on the control page: power, input, volume and mute, sound program, tone.
   Everything goes through Foreground (/api/devices/yamaha); the page never talks to the receiver.
   The inputs come as the settings page left them: only the ones chosen, under the user's names.
   The section carries data-yam: "on", "standby", "offline" or "loading". */
(function () {
  "use strict";

  var POLL_MS = 3000;
  var SEND_MS = 200;   // a dragged slider is sent at most this often

  function make(tag, className, text) {
    var element = document.createElement(tag);
    if (className) { element.className = className; }
    if (text !== undefined) { element.textContent = text; }
    return element;
  }

  function slider(className, label) {
    var input = make("input", className);
    input.type = "range";
    input.setAttribute("aria-label", label);
    return input;
  }

  function stepButton(className, text, label) {
    var button = make("button", "fg-btn " + className, text);
    button.type = "button";
    button.setAttribute("aria-label", label);
    return button;
  }

  function build(section) {
    section.dataset.yam = "loading";

    var title = make("div", "fg-device-title");
    var name = make("h2", "yam-model", "Receiver");
    var power = make("button", "fg-btn yam-power", "Power");
    power.type = "button";
    power.setAttribute("aria-pressed", "false");
    title.appendChild(name);
    title.appendChild(power);
    section.appendChild(title);

    var body = make("div", "yam-body");

    var inputRow = make("label", "fg-device-row yam-row-input");
    inputRow.appendChild(make("span", "yam-label", "Input"));
    var input = make("select", "yam-input");
    inputRow.appendChild(input);
    body.appendChild(inputRow);

    var volumeHead = make("div", "fg-device-row yam-row-volume");
    volumeHead.appendChild(make("span", "yam-label", "Volume"));
    var volumeText = make("span", "yam-volume-text", "");
    volumeHead.appendChild(volumeText);
    var mute = make("button", "fg-btn yam-mute", "Mute");
    mute.type = "button";
    mute.setAttribute("aria-pressed", "false");
    volumeHead.appendChild(mute);
    body.appendChild(volumeHead);

    var volumeRow = make("div", "fg-device-row yam-row-slider");
    var down = stepButton("yam-down", "−", "Volume down");
    var volume = slider("yam-volume", "Volume");
    var up = stepButton("yam-up", "+", "Volume up");
    volumeRow.appendChild(down);
    volumeRow.appendChild(volume);
    volumeRow.appendChild(up);
    body.appendChild(volumeRow);

    var programRow = make("label", "fg-device-row yam-row-program");
    programRow.appendChild(make("span", "yam-label", "Sound"));
    var program = make("select", "yam-program");
    programRow.appendChild(program);
    body.appendChild(programRow);

    var tone = make("details", "yam-tone");
    var toneSummary = make("summary", "yam-tone-summary");
    toneSummary.appendChild(make("span", "yam-label", "Tone"));
    var toneText = make("span", "yam-tone-text", "");
    toneSummary.appendChild(toneText);
    tone.appendChild(toneSummary);
    var tones = {};
    [["bass", "Bass"], ["treble", "Treble"]].forEach(function (pair) {
      var row = make("div", "fg-device-row yam-row-" + pair[0]);
      row.appendChild(make("span", "yam-label", pair[1]));
      var range = slider("yam-" + pair[0], pair[1]);
      var text = make("span", "yam-" + pair[0] + "-text", "");
      row.appendChild(range);
      row.appendChild(text);
      tone.appendChild(row);
      tones[pair[0]] = { range: range, text: text };
    });
    body.appendChild(tone);
    section.appendChild(body);

    var note = make("p", "fg-device-note", "Asking the receiver…");
    note.setAttribute("aria-live", "polite");
    section.appendChild(note);

    var state = null;
    var held = {};        // sliders being dragged or with a send pending: not overwritten by a poll
    var timers = {};
    var listKeys = {};    // what each select holds now, so a poll does not rebuild an open one
    var inFlight = 0;

    function fill(select, items, chosen) {
      var key = JSON.stringify(items);
      if (listKeys[select.className] !== key) {
        select.textContent = "";
        items.forEach(function (item) {
          var option = make("option", "", item.name);
          option.value = item.id;
          if (item.hidden) { option.dataset.hidden = "true"; }   // in use, though not chosen for the list
          select.appendChild(option);
        });
        listKeys[select.className] = key;
      }
      var known = items.some(function (item) { return item.id === chosen; });
      select.value = known ? chosen : "";
      if (!known) { select.selectedIndex = -1; }
    }

    function setRange(range, limits, value) {
      range.min = limits.min;
      range.max = limits.max;
      range.step = limits.step;
      if (!held[range.className]) { range.value = value; }
    }

    function show(answer) {
      if (!answer || answer.set === false) {
        section.dataset.yam = "offline";
        note.textContent = (answer && answer.error) || "Set up the receiver on the settings page.";
        note.dataset.kind = "bad";
        return;
      }
      if (!answer.ok) {
        section.dataset.yam = "offline";
        note.textContent = answer.error || "The receiver did not answer.";
        note.dataset.kind = "bad";
        setEnabled(false, false);
        return;
      }
      state = answer;
      section.dataset.yam = answer.power ? "on" : "standby";
      name.textContent = answer.model;
      power.setAttribute("aria-pressed", answer.power ? "true" : "false");
      power.textContent = answer.power ? "On" : "Off";
      power.setAttribute("aria-label", answer.power ? "Power: on. Switch to standby" : "Power: standby. Switch on");
      fill(input, answer.inputs, answer.input);
      fill(program, answer.programs, answer.program);
      program.parentNode.hidden = answer.programs.length === 0;
      setRange(volume, answer.volume, answer.volume.value);
      volumeText.textContent = answer.volume.text;
      mute.setAttribute("aria-pressed", answer.mute ? "true" : "false");
      mute.textContent = answer.mute ? "Muted" : "Mute";
      tone.hidden = !answer.tone;
      if (answer.tone) {
        ["bass", "treble"].forEach(function (which) {
          setRange(tones[which].range, answer.tone, answer.tone[which].value);
          tones[which].text.textContent = answer.tone[which].text;
        });
        toneText.textContent = "Bass " + answer.tone.bass.text + " · Treble " + answer.tone.treble.text;
      }
      note.textContent = answer.power ? "" : "In standby.";
      note.dataset.kind = "";
      setEnabled(true, answer.power);
    }

    function setEnabled(reachable, on) {
      power.disabled = !reachable;
      [input, program, volume, down, up, mute, tones.bass.range, tones.treble.range].forEach(function (control) {
        control.disabled = !(reachable && on);
      });
    }

    function ask() {
      if (inFlight) { return; }
      fetch("/api/devices/yamaha", { cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(show)
        .catch(function () { show({ set: true, ok: false, error: "Could not reach Foreground." }); });
    }

    function send(action, value) {
      inFlight += 1;
      return fetch("/api/devices/yamaha", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: action, value: value })
      })
        .then(function (r) { return r.json(); })
        .then(function (answer) {
          inFlight -= 1;
          if (answer && answer.set) { show(answer); return; }
          note.textContent = (answer && answer.error) || "The receiver did not take that.";
          note.dataset.kind = "bad";
        })
        .catch(function () {
          inFlight -= 1;
          note.textContent = "Could not reach Foreground.";
          note.dataset.kind = "bad";
        });
    }

    /* A slider sends while it is dragged, at most every SEND_MS, and once more when let go. */
    function wire(range, action) {
      function flush() {
        timers[action] = null;
        send(action, Number(range.value)).then(function () {
          if (!timers[action]) { held[range.className] = false; }
        });
      }
      range.addEventListener("input", function () {
        held[range.className] = true;
        if (!timers[action]) { timers[action] = window.setTimeout(flush, SEND_MS); }
      });
    }

    wire(volume, "volume");
    wire(tones.bass.range, "bass");
    wire(tones.treble.range, "treble");

    function nudge(direction) {
      if (!state) { return; }
      var limits = state.volume;
      var next = Math.min(limits.max, Math.max(limits.min, Number(volume.value) + direction * 2 * limits.step));
      volume.value = next;
      send("volume", next);
    }

    down.addEventListener("click", function () { nudge(-1); });
    up.addEventListener("click", function () { nudge(1); });
    power.addEventListener("click", function () { if (state) { send("power", !state.power); } });
    mute.addEventListener("click", function () { if (state) { send("mute", !state.mute); } });
    input.addEventListener("change", function () { send("input", input.value); });
    program.addEventListener("change", function () { send("program", program.value); });

    setEnabled(false, false);
    ask();
    window.setInterval(function () { if (!document.hidden) { ask(); } }, POLL_MS);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { ask(); } });
  }

  window.fgDevices = window.fgDevices || {};
  window.fgDevices.yamaha = build;
})();
