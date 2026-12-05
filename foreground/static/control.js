/* Control page: lists every widget with its state, and sends Show, Dismiss and Wake.
   A widget whose manifest names a control page gets that page as a panel under its row. */
(function () {
  "use strict";

  var list = document.querySelector(".fg-control-list");
  var layout = document.querySelector(".fg-control-layout");
  var devices = document.querySelector(".fg-control-devices");
  var problems = document.querySelector(".fg-control-problems");
  var dismiss = document.querySelector(".fg-btn--dismiss");
  var holderLine = document.querySelector(".fg-control-holder");
  var wake = document.querySelector(".fg-btn--wake");

  var instances = [];
  var rows = {};   // instance_id -> row element
  var bootId = null;
  var panels = [];  // the widgets' own panels: iframes under their rows
  var look = { theme: "dark", style: "dusk" };
  var focus = { holder: null, pinned: null, claims: [] };
  var sleep = { asleep: false, until: null };   // from /api/state and core/sleep events

  var STATE_TEXT = { grid: "On the grid", claiming: "Wants the screen", holding: "On screen now", failed: "Failed to load" };

  function resolveTheme(configured) {
    if (configured === "auto") {
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    return configured === "light" ? "light" : "dark";
  }

  function fetchState() {
    return fetch("/api/state", { cache: "no-store" }).then(function (r) { return r.json(); });
  }

  function send(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }).then(fetchState).then(applyState);
  }

  function stateOf(instance, focus) {
    if (instance.status !== "ok") { return "failed"; }
    if (focus.holder === instance.instance_id) { return "holding"; }
    var claiming = focus.claims.some(function (claim) { return claim.instance_id === instance.instance_id; });
    return claiming ? "claiming" : "grid";
  }

  function detailText(instance, state) {
    if (state === "failed") { return instance.error || STATE_TEXT.failed; }
    if (!instance.placed) {
      return state === "grid" ? "Not on the grid" : STATE_TEXT[state] + " (not on the grid)";
    }
    return STATE_TEXT[state];
  }

  /* A panel is as tall as what it holds. */
  function fitPanel(frame) {
    var page = frame.contentDocument;
    // The body, not the document: a document is never shorter than the frame it is in, so it could not shrink.
    if (page && page.body) { frame.style.height = Math.ceil(page.body.getBoundingClientRect().height) + "px"; }
  }

  function buildPanel(instance) {
    var frame = document.createElement("iframe");
    frame.className = "fg-control-panel";
    frame.title = instance.control.label;
    frame.dataset.widget = instance.widget_id;
    frame.addEventListener("load", function () {
      fitPanel(frame);
      if (window.ResizeObserver && frame.contentDocument && frame.contentDocument.body) {
        new ResizeObserver(function () { fitPanel(frame); }).observe(frame.contentDocument.body);
      }
    });
    frame.src = "/widgets/" + encodeURIComponent(instance.widget_id) + "/control?instance=" + encodeURIComponent(instance.instance_id);
    panels.push(frame);
    return frame;
  }

  /* A panel's page says hello through the widget SDK and is told how to look, as on the display. */
  window.addEventListener("message", function (event) {
    if (event.origin !== window.location.origin || !event.data || event.data.type !== "fg:hello") { return; }
    panels.forEach(function (frame) {
      if (frame.contentWindow === event.source) {
        frame.contentWindow.postMessage({ type: "fg:init", view: "panel", theme: look.theme, style: look.style }, window.location.origin);
      }
    });
  });

  function buildRows() {
    list.textContent = "";
    rows = {};
    panels = [];
    instances.forEach(function (instance) {
      var row = document.createElement("li");
      row.className = "fg-control-row";
      row.dataset.instance = instance.instance_id;
      row.dataset.widget = instance.widget_id;

      var text = document.createElement("div");
      text.className = "fg-control-text";
      var name = document.createElement("div");
      name.className = "fg-control-name";
      name.textContent = instance.name + (instance.instance_id !== instance.widget_id ? " (" + instance.instance_id + ")" : "");
      var detail = document.createElement("div");
      detail.className = "fg-control-detail";
      text.appendChild(name);
      text.appendChild(detail);
      row.appendChild(text);

      if (instance.status === "ok") {
        var show = document.createElement("button");
        show.type = "button";
        show.className = "fg-btn fg-btn--show";
        show.textContent = "Show";
        show.addEventListener("click", function () {
          send("/api/control/show", { instance_id: instance.instance_id });
        });
        row.appendChild(show);
      }
      if (instance.control) { row.appendChild(buildPanel(instance)); }
      rows[instance.instance_id] = row;
      list.appendChild(row);
    });
  }

  /* One section per device set up on the settings page, in the right-hand column. Its own script fills it. */
  function buildDevices(names) {
    devices.textContent = "";
    var registry = window.fgDevices || {};
    names.forEach(function (name) {
      if (typeof registry[name] !== "function") { return; }
      var section = document.createElement("section");
      section.className = "fg-device";
      section.dataset.device = name;
      devices.appendChild(section);
      try { registry[name](section); } catch (e) { section.remove(); }
    });
    devices.hidden = devices.children.length === 0;
    if (devices.hidden) { delete layout.dataset.devices; } else { layout.dataset.devices = String(devices.children.length); }
  }

  function applyState(state) {
    takeSleep(state.sleep);
    applyFocus(state.focus);
  }

  function takeSleep(state) {
    if (state && typeof state === "object") { sleep = { asleep: state.asleep === true, until: state.until || null }; }
  }

  /* The line at the top: what is on screen, and while asleep until when. */
  function renderStatus() {
    var holder = instances.filter(function (i) { return i.instance_id === focus.holder; })[0];
    var asleep = "asleep until " + (sleep.until || "the end of the sleep time");
    if (holder) {
      var text = "On screen: " + holder.name + (focus.pinned ? " (pinned)" : "");
      holderLine.textContent = sleep.asleep ? text + " · " + asleep : text;
    } else {
      holderLine.textContent = sleep.asleep ? asleep.charAt(0).toUpperCase() + asleep.slice(1) : "Showing the grid";
    }
    wake.hidden = !sleep.asleep;
  }

  function applyFocus(newFocus) {
    focus = newFocus;
    instances.forEach(function (instance) {
      var row = rows[instance.instance_id];
      var state = stateOf(instance, focus);
      row.dataset.state = state;
      row.querySelector(".fg-control-detail").textContent = detailText(instance, state);
    });
    dismiss.disabled = !focus.holder;
    renderStatus();
  }

  function showProblems(items) {
    problems.textContent = "";
    items.forEach(function (text) {
      var item = document.createElement("li");
      item.textContent = text;
      problems.appendChild(item);
    });
    problems.hidden = items.length === 0;
  }

  dismiss.addEventListener("click", function () { send("/api/control/dismiss"); });
  wake.addEventListener("click", function () { send("/api/control/wake"); });

  function openStream() {
    var source = new EventSource("/api/stream");
    var dropped = false;
    source.onopen = function () {
      window.fgStreamOpen = true;
      if (dropped) {
        dropped = false;
        fetchState().then(function (state) {
          if (state.boot_id !== bootId) { window.location.reload(); return; }
          applyState(state);
        }).catch(function () {});
      }
    };
    source.onerror = function () { dropped = true; window.fgStreamOpen = false; };
    source.onmessage = function (event) {
      var message;
      try { message = JSON.parse(event.data); } catch (e) { return; }
      if (message.topic === "core" && message.event === "reload") {
        window.location.reload();  // widgets were changed on the settings page
        return;
      }
      if (message.topic === "core" && message.event === "focus") {
        // Claims can change without the holder changing, so read the full state.
        fetchState().then(applyState).catch(function () { applyFocus(message.data); });
      }
      if (message.topic === "core" && message.event === "sleep") {
        takeSleep(message.data);
        renderStatus();
      }
      if (message.topic !== "core") {
        panels.forEach(function (frame) {
          if (frame.dataset.widget === message.topic && frame.contentWindow) {
            frame.contentWindow.postMessage({ type: "fg:event", event: message.event, data: message.data }, window.location.origin);
          }
        });
      }
    };
  }

  function start() {
    fetchState().then(function (state) {
      bootId = state.boot_id;
      document.documentElement.dataset.theme = resolveTheme(state.appearance);
      look = { theme: resolveTheme(state.appearance), style: state.theme };
      instances = state.instances;
      buildRows();
      buildDevices(state.devices || []);
      showProblems(state.problems);
      applyState(state);
      openStream();
    }).catch(function () {
      window.setTimeout(start, 3000);  // server not up yet: keep trying
    });
  }

  start();
})();
