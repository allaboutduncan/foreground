/* Foreground widget SDK. Load it from a widget's index.html: <script src="/static/sdk.js"></script>
   It applies the theme and the user's custom.css, and exposes the global `Foreground`.
   A widget's control panel (the page its manifest names under "control") loads it too. */
(function () {
  "use strict";

  var params = new URLSearchParams(window.location.search);
  var match = window.location.pathname.match(/\/widgets\/([^\/]+)\//);
  var widgetId = match ? decodeURIComponent(match[1]) : null;
  var instanceId = params.get("instance") || widgetId;
  var root = document.documentElement;
  // The widget's panel on the control page, not its card: it is marked data-panel instead of
  // data-widget, so what a theme does to the card is not done to the form.
  var panel = /\/widgets\/[^\/]+\/control$/.test(window.location.pathname);

  var info = null;            // set once ready
  var readyCallbacks = [];
  var viewCallbacks = [];
  var eventCallbacks = {};    // event name -> [fn]
  var embedded = window.parent !== window;
  var initialised = false;

  if (panel) { root.dataset.panel = widgetId || ""; } else { root.dataset.widget = widgetId || ""; }

  function addStylesheet(href) {
    var link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    document.head.appendChild(link);
  }

  function safely(fn, arg) {
    try {
      fn(arg);
    } catch (error) {
      if (window.console) { console.error("[foreground] widget callback failed", error); }
    }
  }

  function resolveTheme(configured) {
    if (configured === "auto") {
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    return configured === "light" ? "light" : "dark";
  }

  function init(view, theme, style) {
    if (initialised) { return; }
    initialised = true;
    style = /^[a-z0-9-]+$/.test(style || "") ? style : "dusk";
    if (panel) { view = "panel"; }
    root.dataset.theme = theme;     // the palette: "dark" or "light"
    root.dataset.style = style;     // the theme: dusk, instrument or marquee
    root.dataset.view = view;
    addStylesheet("/static/theme.css");
    if (panel) { addStylesheet("/static/control.css"); }   // buttons and fields as on the control page
    addStylesheet("/static/themes/" + style + ".css");
    addStylesheet("/custom.css");   // last, so the user's rules win
    fetch("/api/instances/" + encodeURIComponent(instanceId) + "/settings", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : { settings: {} }; })
      .catch(function () { return { settings: {} }; })
      .then(function (body) {
        info = { instanceId: instanceId, widgetId: widgetId, view: root.dataset.view, theme: theme, style: style, settings: body.settings || {} };
        readyCallbacks.splice(0).forEach(function (fn) { safely(fn, info); });
      });
  }

  window.addEventListener("message", function (event) {
    if (event.source !== window.parent || event.origin !== window.location.origin || !event.data) {
      return;
    }
    var message = event.data;
    if (message.type === "fg:init") {
      init(message.view, message.theme, message.style);
    } else if (message.type === "fg:view") {
      if (panel) { return; }
      root.dataset.view = message.view;
      if (info) { info.view = message.view; }
      viewCallbacks.forEach(function (fn) { safely(fn, message.view); });
    } else if (message.type === "fg:event") {
      (eventCallbacks[message.event] || []).forEach(function (fn) { safely(fn, message.data); });
    }
  });

  function standalone() {
    // Opened directly in a browser tab, not inside the display page.
    fetch("/api/state", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (state) { init("fullscreen", resolveTheme(state.appearance), state.theme); })
      .catch(function () { init("fullscreen", "dark", "dusk"); });
  }

  if (embedded) {
    window.parent.postMessage({ type: "fg:hello" }, window.location.origin);
    window.setTimeout(function () { if (!initialised) { standalone(); } }, 500);
  } else {
    standalone();
  }

  function focusCall(action) {
    return fetch("/api/focus/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instance_id: instanceId })
    });
  }

  window.Foreground = {
    instanceId: instanceId,
    widgetId: widgetId,

    /* fn({instanceId, widgetId, view, theme, settings}) once the widget is set up. */
    ready: function (fn) {
      if (info) { safely(fn, info); } else { readyCallbacks.push(fn); }
    },

    /* fn(data) each time this widget receives the named event. */
    on: function (event, fn) {
      (eventCallbacks[event] = eventCallbacks[event] || []).push(fn);
    },

    /* fn(view) when the view changes: "card", "fullscreen" or "hidden". */
    onView: function (fn) {
      viewCallbacks.push(fn);
    },

    /* Ask for the screen, using this widget's priority and release time. */
    claim: function () { return focusCall("claim"); },

    release: function () { return focusCall("release"); },

    /* Fetch JSON from this widget's backend: Foreground.api("forecast").
       The instance id is added as ?instance=. Rejects on a non-2xx answer. */
    api: function (path, options) {
      var url = "/api/widgets/" + encodeURIComponent(widgetId) + "/" + String(path).replace(/^\//, "");
      url += (url.indexOf("?") === -1 ? "?" : "&") + "instance=" + encodeURIComponent(instanceId);
      return fetch(url, options || { cache: "no-store" }).then(function (r) {
        if (!r.ok) { throw new Error("Foreground.api " + path + " answered " + r.status); }
        return r.json();
      });
    }
  };
})();
