/* Sleep screens on the display: black, the drifting Foreground logo, a starfield or the MilkDrop visualizer.
   display.js decides when; this file only draws. window.fgSleep.show(kind) and .hide(). */
(function () {
  "use strict";

  var KINDS = ["black", "logo", "starfield", "visualizer"];
  var LOGO_SPEED = 0.06;        // of the screen height per second, along each axis
  var LOGO_COLOURS = 4;         // --fg-sleep-logo-1 to --fg-sleep-logo-4
  var STAR_COUNT = 240;
  var STAR_DRIFT = [-5, 1.5];   // pixels per second, the same for every star
  var FRAME_MS = 1000 / 30;     // about 30 frames a second is plenty
  var MILK_SCRIPTS = ["/static/milkdrop/butterchurn.min.js", "/static/milkdrop/presets.js", "/static/milkdrop/milkdrop.js"];
  var MILK_PRESET_SECONDS = 300;   // a calm preset stays five minutes, and blends slowly into the next

  var root = document.documentElement;
  var layer = document.querySelector(".fg-sleep");
  var logo = layer && layer.querySelector(".fg-sleep-logo");
  var sky = layer && layer.querySelector(".fg-sleep-sky");
  var milk = layer && layer.querySelector(".fg-sleep-milk");

  var current = null;   // the kind on screen, or null
  var frame = null;     // the pending requestAnimationFrame
  var stopResize = null;
  var player = null;    // the MilkDrop player while the Visualizer is shown
  var loading = null;   // a promise for the MilkDrop scripts, loaded the first time they are needed

  function token(name) {
    return getComputedStyle(root).getPropertyValue(name).trim();
  }

  function stop() {
    if (player) {
      player.stop();
      player = null;
      milk.textContent = "";
    }
    if (frame !== null) {
      window.cancelAnimationFrame(frame);
      frame = null;
    }
    if (stopResize) {
      stopResize();
      stopResize = null;
    }
  }

  function onResize(fn) {
    window.addEventListener("resize", fn);
    stopResize = function () { window.removeEventListener("resize", fn); };
  }

  /* The logo moves in a straight line and bounces off the edges; its halo takes the next colour each time. */
  function startLogo() {
    var colour = 1;
    var x = 0;
    var y = 0;
    var vx = 1;
    var vy = 1;
    var last = null;
    logo.style.color = "var(--fg-sleep-logo-1)";

    function bounds() {
      return [Math.max(0, window.innerWidth - logo.offsetWidth), Math.max(0, window.innerHeight - logo.offsetHeight)];
    }

    var start = bounds();
    x = Math.random() * start[0];
    y = Math.random() * start[1];
    vx = Math.random() < 0.5 ? -1 : 1;
    vy = Math.random() < 0.5 ? -1 : 1;

    function step(now) {
      frame = window.requestAnimationFrame(step);
      var seconds = last === null ? 0 : Math.min((now - last) / 1000, 0.1);
      last = now;
      var speed = LOGO_SPEED * window.innerHeight;
      var max = bounds();
      var bounced = false;
      x += vx * speed * seconds;
      y += vy * speed * seconds;
      if (x <= 0) { x = 0; if (vx < 0) { vx = 1; bounced = true; } }
      if (x >= max[0]) { x = max[0]; if (vx > 0) { vx = -1; bounced = true; } }
      if (y <= 0) { y = 0; if (vy < 0) { vy = 1; bounced = true; } }
      if (y >= max[1]) { y = max[1]; if (vy > 0) { vy = -1; bounced = true; } }
      if (bounced) {
        colour = colour % LOGO_COLOURS + 1;
        logo.style.color = "var(--fg-sleep-logo-" + colour + ")";
      }
      logo.style.transform = "translate(" + x.toFixed(1) + "px," + y.toFixed(1) + "px)";
    }

    frame = window.requestAnimationFrame(step);
  }

  /* A night-sky gradient with stars that twinkle and drift slowly one way, wrapping at the edges. */
  function startStarfield() {
    var context = sky.getContext("2d");
    var colours = { from: token("--fg-sleep-sky-from"), to: token("--fg-sleep-sky-to"), star: token("--fg-sleep-star") };
    var width = 0;
    var height = 0;
    var scale = 1;
    var gradient = null;
    var stars = [];
    var last = null;
    var drawn = null;

    function size() {
      scale = window.devicePixelRatio || 1;
      width = window.innerWidth;
      height = window.innerHeight;
      sky.width = Math.round(width * scale);
      sky.height = Math.round(height * scale);
      context.setTransform(scale, 0, 0, scale, 0, 0);
      gradient = context.createLinearGradient(0, 0, 0, height);
      gradient.addColorStop(0, colours.from);
      gradient.addColorStop(1, colours.to);
      stars = [];
      for (var i = 0; i < STAR_COUNT; i++) {
        var big = Math.random() < 0.08;
        stars.push({
          x: Math.random() * width,
          y: Math.random() * height,
          radius: big ? 1.6 + Math.random() * 1.0 : 0.7 + Math.random() * 0.9,
          brightness: 0.45 + Math.random() * 0.55,
          phase: Math.random() * Math.PI * 2,
          rate: 0.4 + Math.random() * 1.2,    // radians per second
          depth: 0.5 + Math.random() * 0.5,   // nearer stars drift a little faster
        });
      }
      draw(0, 0);
    }

    function draw(time, seconds) {
      context.globalAlpha = 1;
      context.fillStyle = gradient;
      context.fillRect(0, 0, width, height);
      context.fillStyle = colours.star;
      for (var i = 0; i < stars.length; i++) {
        var star = stars[i];
        star.x = (star.x + STAR_DRIFT[0] * star.depth * seconds + width) % width;
        star.y = (star.y + STAR_DRIFT[1] * star.depth * seconds + height) % height;
        var twinkle = 0.75 + 0.25 * Math.sin(star.phase + time * star.rate);
        context.globalAlpha = star.brightness * twinkle;
        context.beginPath();
        context.arc(star.x, star.y, star.radius, 0, Math.PI * 2);
        context.fill();
      }
      context.globalAlpha = 1;
    }

    function step(now) {
      frame = window.requestAnimationFrame(step);
      if (drawn !== null && now - drawn < FRAME_MS) {
        return;
      }
      var seconds = last === null ? 0 : Math.min((now - last) / 1000, 0.1);
      last = now;
      drawn = now;
      draw(now / 1000, seconds);
    }

    size();
    onResize(size);
    frame = window.requestAnimationFrame(step);
  }

  function loadMilkdrop() {
    if (!loading) {
      loading = MILK_SCRIPTS.reduce(function (before, src) {
        return before.then(function () {
          return new Promise(function (resolve, reject) {
            var script = document.createElement("script");
            script.src = src;
            script.onload = resolve;
            script.onerror = reject;
            document.head.appendChild(script);
          });
        });
      }, Promise.resolve());
    }
    return loading;
  }

  /* MilkDrop's calm presets drifting with no beat, dimmed by the layer. Without WebGL 2, the Starfield. */
  function startVisualizer() {
    loadMilkdrop().then(function () {
      if (current !== "visualizer") {
        return;   // woken, or another screen chosen, while the scripts loaded
      }
      if (!window.FgMilkdrop || !window.FgMilkdrop.supported()) {
        root.dataset.sleep = "starfield";
        startStarfield();
        return;
      }
      var canvas = document.createElement("canvas");
      milk.appendChild(canvas);
      player = window.FgMilkdrop.start(canvas, {
        mood: "calm", quality: "low", fps: 30, presetSeconds: MILK_PRESET_SECONDS, blendSeconds: 20, playing: false,
      });
    }).catch(function () {
      if (current === "visualizer") {
        root.dataset.sleep = "starfield";
        startStarfield();
      }
    });
  }

  function show(kind) {
    if (KINDS.indexOf(kind) < 0 || !layer || kind === current) {
      return;
    }
    stop();
    current = kind;
    root.dataset.sleep = kind;
    if (kind === "logo") {
      startLogo();
    } else if (kind === "starfield") {
      startStarfield();
    } else if (kind === "visualizer") {
      startVisualizer();
    }
  }

  function hide() {
    if (current === null) {
      return;
    }
    stop();
    current = null;
    delete root.dataset.sleep;
  }

  window.fgSleep = { kinds: KINDS.slice(), show: show, hide: hide };
})();
