/* Control page: lists every widget with its state, and sends Show and Dismiss. */
(function () {
  "use strict";

  var list = document.querySelector(".fg-control-list");
  var problems = document.querySelector(".fg-control-problems");
  var dismiss = document.querySelector(".fg-btn--dismiss");
  var holderLine = document.querySelector(".fg-control-holder");

  var instances = [];
  var rows = {};   // instance_id -> row element
  var bootId = null;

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
    }).then(fetchState).then(function (state) { applyFocus(state.focus); });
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

  function buildRows() {
    list.textContent = "";
    rows = {};
    instances.forEach(function (instance) {
      var row = document.createElement("li");
      row.className = "fg-control-row";
      row.dataset.instance = instance.instance_id;
      row.dataset.widget = instance.widget_id;

      var text = document.createElement("div");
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
      rows[instance.instance_id] = row;
      list.appendChild(row);
    });
  }

  function applyFocus(focus) {
    instances.forEach(function (instance) {
      var row = rows[instance.instance_id];
      var state = stateOf(instance, focus);
      row.dataset.state = state;
      row.querySelector(".fg-control-detail").textContent = detailText(instance, state);
    });
    dismiss.disabled = !focus.holder;
    var holder = instances.filter(function (i) { return i.instance_id === focus.holder; })[0];
    holderLine.textContent = holder ? "On screen: " + holder.name + (focus.pinned ? " (pinned)" : "") : "Showing the grid";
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

  function openStream() {
    var source = new EventSource("/api/stream");
    var dropped = false;
    source.onopen = function () {
      window.fgStreamOpen = true;
      if (dropped) {
        dropped = false;
        fetchState().then(function (state) {
          if (state.boot_id !== bootId) { window.location.reload(); return; }
          applyFocus(state.focus);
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
        fetchState().then(function (state) { applyFocus(state.focus); }).catch(function () { applyFocus(message.data); });
      }
    };
  }

  function start() {
    fetchState().then(function (state) {
      bootId = state.boot_id;
      document.documentElement.dataset.theme = resolveTheme(state.appearance);
      instances = state.instances;
      buildRows();
      showProblems(state.problems);
      applyFocus(state.focus);
      openStream();
    }).catch(function () {
      window.setTimeout(start, 3000);  // server not up yet: keep trying
    });
  }

  start();
})();
