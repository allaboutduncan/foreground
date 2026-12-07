/* Display page: builds the grid, owns the one event stream, applies focus and sleep, guards against burn-in. */
(function () {
  "use strict";

  var BURN_IN_SECONDS = 300;
  var BURN_IN_OFFSETS = [[0, 0], [4, 0], [4, 4], [0, 4]];

  var grid = document.querySelector(".fg-grid");
  var overlay = document.querySelector(".fg-overlay");
  var failures = document.querySelector(".fg-failures");

  var theme = "dark";   // the palette in use: "dark" or "light"
  var style = document.documentElement.dataset.style || "dusk";   // the theme: dusk, instrument or marquee
  var instances = {};   // instance_id -> instance from /api/state
  var cards = {};       // instance_id -> .fg-card element
  var holder = null;
  var bootId = null;
  var RETRY_MS = 3000;
  var sleep = { asleep: false, show: "black" };   // from /api/state and core/sleep events
  // /?sleep=black|logo|starfield|visualizer shows that sleep screen whatever the schedule and focus say.
  var forced = (function () {
    var kind = new URLSearchParams(window.location.search).get("sleep");
    return window.fgSleep && window.fgSleep.kinds.indexOf(kind) >= 0 ? kind : null;
  })();

  function resolveTheme(configured) {
    if (configured === "auto") {
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    return configured === "light" ? "light" : "dark";
  }

  function fetchState() {
    return fetch("/api/state", { cache: "no-store" }).then(function (r) { return r.json(); });
  }

  function frameOf(card) {
    return card.querySelector("iframe");
  }

  function post(card, message) {
    var frame = frameOf(card);
    if (frame && frame.contentWindow) {
      frame.contentWindow.postMessage(message, window.location.origin);
    }
  }

  function makeCard(instance, state) {
    var card = document.createElement("div");
    card.className = "fg-card";
    card.dataset.widget = instance.widget_id;
    card.dataset.instance = instance.instance_id;
    card.dataset.state = state;
    card.appendChild(makeHeader(instance));
    var frame = document.createElement("iframe");
    frame.title = instance.name;
    frame.src = "/widgets/" + encodeURIComponent(instance.widget_id) + "/?instance=" + encodeURIComponent(instance.instance_id);
    card.appendChild(frame);
    cards[instance.instance_id] = card;
    return card;
  }

  /* A header strip for each card. Hidden unless the theme shows it (Instrument does). */
  function makeHeader(instance) {
    var header = document.createElement("div");
    header.className = "fg-card-header";
    var name = document.createElement("span");
    name.className = "fg-card-name";
    name.textContent = instance.name;
    var cell = document.createElement("span");
    cell.className = "fg-card-cell";
    if (instance.placed) {
      var span = instance.width > 1 || instance.height > 1 ? " \u00b7 " + instance.width + "\u00d7" + instance.height : "";
      cell.textContent = instance.col + "," + instance.row + span;
    }
    var priority = document.createElement("span");
    priority.className = "fg-card-priority";
    priority.textContent = "Priority " + instance.priority;
    header.appendChild(name);
    header.appendChild(cell);
    header.appendChild(priority);
    return header;
  }

  function makeFailedCard(instance) {
    var card = document.createElement("div");
    card.className = "fg-card";
    card.dataset.widget = instance.widget_id;
    card.dataset.instance = instance.instance_id;
    card.dataset.state = "failed";
    var title = document.createElement("div");
    title.className = "fg-card-title";
    title.textContent = instance.name + " failed to load";
    var error = document.createElement("div");
    error.className = "fg-card-error";
    error.textContent = instance.error || "";
    error.title = instance.error || "";
    card.appendChild(title);
    card.appendChild(error);
    return card;
  }

  function build(state) {
    theme = resolveTheme(state.appearance);
    style = state.theme;
    document.documentElement.dataset.theme = theme;
    grid.style.setProperty("--fg-columns", state.grid.columns);
    grid.style.setProperty("--fg-rows", state.grid.rows);
    state.instances.forEach(function (instance) {
      instances[instance.instance_id] = instance;
      if (instance.status !== "ok") {
        failures.appendChild(makeFailedCard(instance));
        return;
      }
      if (!instance.placed) {
        return;  // created in the overlay the first time it holds the screen
      }
      var card = makeCard(instance, "card");
      card.style.gridColumn = instance.col + " / span " + instance.width;
      card.style.gridRow = instance.row + " / span " + instance.height;
      grid.appendChild(card);
    });
  }

  /* Animate a placed card between its grid cell and the full screen (measure, invert, play). */
  function animate(card, change) {
    var first = card.getBoundingClientRect();
    change();
    var last = card.getBoundingClientRect();
    if (!first.width || !first.height || !last.width || !last.height) {
      return;
    }
    card.style.transition = "none";
    card.style.transform =
      "translate(" + (first.left - last.left) + "px," + (first.top - last.top) + "px) " +
      "scale(" + first.width / last.width + "," + first.height / last.height + ")";
    card.getBoundingClientRect();  // force the inverted position to apply before playing
    card.style.transition = "transform var(--fg-transition)";
    card.style.transform = "none";
    var done = function () {
      card.style.transition = "";
      card.style.transform = "";
      card.removeEventListener("transitionend", done);
    };
    card.addEventListener("transitionend", done);
    window.setTimeout(done, 1000);
  }

  function setState(card, state) {
    if (card.dataset.state === state) {
      return;
    }
    var placed = card.parentNode === grid;
    var movesSize = placed && (state === "fullscreen" || card.dataset.state === "fullscreen");
    if (movesSize) {
      animate(card, function () { card.dataset.state = state; });
    } else {
      card.dataset.state = state;
    }
    post(card, { type: "fg:view", view: state });
  }

  function applyFocus(newHolder) {
    holder = newHolder || null;
    if (holder && !cards[holder] && instances[holder] && instances[holder].status === "ok") {
      overlay.appendChild(makeCard(instances[holder], "hidden"));
    }
    Object.keys(cards).forEach(function (instanceId) {
      var card = cards[instanceId];
      var inOverlay = card.parentNode === overlay;
      if (instanceId === holder) {
        setState(card, "fullscreen");
      } else if (holder || inOverlay) {
        setState(card, "hidden");
      } else {
        setState(card, "card");
      }
    });
    applySleep();
  }

  /* The sleep layer is shown while asleep and nothing holds the screen: a takeover wins. */
  function applySleep() {
    if (!window.fgSleep) {
      return;
    }
    if (forced) {
      window.fgSleep.show(forced);
    } else if (sleep.asleep && !holder) {
      window.fgSleep.show(sleep.show);
    } else {
      window.fgSleep.hide();
    }
  }

  function takeSleep(state) {
    if (state && typeof state === "object") {
      sleep = { asleep: state.asleep === true, show: state.show };
    }
  }

  function onStreamMessage(event) {
    var message;
    try {
      message = JSON.parse(event.data);
    } catch (e) {
      return;
    }
    if (message.topic === "core") {
      if (message.event === "focus") {
        applyFocus(message.data.holder);
      } else if (message.event === "sleep") {
        takeSleep(message.data);
        applySleep();
      } else if (message.event === "reload") {
        window.location.reload();  // the layout or a widget's settings were saved on the settings page
      }
      return;
    }
    Object.keys(cards).forEach(function (instanceId) {
      var card = cards[instanceId];
      if (card.dataset.widget === message.topic) {
        post(card, { type: "fg:event", event: message.event, data: message.data });
      }
    });
  }

  function openStream() {
    var source = new EventSource("/api/stream");
    var dropped = false;
    source.onopen = function () {
      window.fgStreamOpen = true;
      if (dropped) {
        dropped = false;
        fetchState().then(function (state) {
          if (state.boot_id !== bootId) {
            window.location.reload();  // the server restarted: layout and widgets may have changed
            return;
          }
          takeSleep(state.sleep);
          applyFocus(state.focus.holder);
        }).catch(function () {});
      }
    };
    source.onerror = function () {
      dropped = true;
      window.fgStreamOpen = false;
    };
    source.onmessage = onStreamMessage;
  }

  /* A widget's SDK says hello when it loads; answer with its current view and the theme. */
  window.addEventListener("message", function (event) {
    if (event.origin !== window.location.origin || !event.data || event.data.type !== "fg:hello") {
      return;
    }
    Object.keys(cards).forEach(function (instanceId) {
      var frame = frameOf(cards[instanceId]);
      if (frame && frame.contentWindow === event.source) {
        event.source.postMessage(
          { type: "fg:init", view: cards[instanceId].dataset.state, theme: theme, style: style },
          window.location.origin
        );
      }
    });
  });

  function startBurnInGuard() {
    var step = 0;
    window.setInterval(function () {
      step = (step + 1) % BURN_IN_OFFSETS.length;
      grid.style.setProperty("--fg-shift-x", BURN_IN_OFFSETS[step][0] + "px");
      grid.style.setProperty("--fg-shift-y", BURN_IN_OFFSETS[step][1] + "px");
    }, BURN_IN_SECONDS * 1000);
  }

  function start() {
    fetchState().then(function (state) {
      bootId = state.boot_id;
      build(state);
      openStream();
      takeSleep(state.sleep);
      applyFocus(state.focus.holder);
      startBurnInGuard();
    }).catch(function () {
      window.setTimeout(start, RETRY_MS);  // server not up yet: keep trying
    });
  }

  applySleep();   // a preview shows at once, before the state arrives
  start();
})();
