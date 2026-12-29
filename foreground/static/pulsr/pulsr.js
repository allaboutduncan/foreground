/* Foreground's pulsr player: pulsr's own wallpaper build (app/, unchanged) in an iframe, given the live
   sound from record-pi and told which look to draw. It has the same interface as FgMilkdrop's player.
   Needs milkdrop.js loaded first, for the queue of live frames. Used by the visualizer widget.

     var player = FgPulsr.start(element, {preset: "cycle", quality: "medium", presetSeconds: 40, fps: 30,
                                          onFail: function () { ... }});
     player.feed({rate: 20, frames: [{l: "<base64>", r: "<base64>", hi: 0.1}]});
     player.setOptions({preset: "sumi"});     // one look, kept; "cycle" changes it every presetSeconds
     player.stop();

   pulsr listens with a bank of filters, 64 bands an ear. A wallpaper hears nothing itself, so the bands
   are worked out here from each live frame. The frame is short (23 ms) and holds only what is under
   2.7 kHz, so notes under about 100 Hz blur together and everything above moves as one, by `hi`.
   With no live sound for 4 seconds pulsr draws a signal of its own. */
(function () {
  "use strict";

  var PAGE = "/static/pulsr/app/wallpaper.html";
  // The looks of pulsr's wallpaper build, in its own order. None is a 3D scene.
  var LOOKS = [
    "division", "borealis", "bside", "camino", "diorama", "dmg", "harmonics", "lighthole",
    "llama", "polygraph", "sillyscope", "struggler", "sumi", "tspin", "ttyworld", "vlookup",
  ];
  var RESOLUTION = { low: 50, medium: 75, high: 100 };   // percent of the screen; pulsr takes 50 at the least
  var TICK_MS = 33;
  var FAIL_AFTER_MS = 30000;       // a slow machine takes seconds to compile the first look

  var BANDS = 64;                  // an ear, as pulsr has them: 50 Hz to 16 kHz in even steps of pitch
  var LOW_HZ = 50;
  var HIGH_HZ = 16000;
  var POINTS = 128;
  var POINT_RATE = 44100 / 8;      // record-pi sends the average of every 8 samples
  var HEARD_HZ = 2600;             // above this the points say nothing, and `hi` is used
  var SILENT_DB = -100;
  // pulsr's own mapping from decibels to heights (its public/audio/level-mapper.js).
  var TILT_DB = 1;                 // an octave, about the middle band
  var RANGE_DB = 55;
  var HEADROOM_DB = 2;
  var PEAK_SEED_DB = -20;
  var PEAK_FLOOR_DB = -40;
  var PEAK_FALL_DB = 6;            // a second
  var CURVE = 0.6;
  var FRAMES_A_SECOND = 20;

  function bandHz(k) {
    return LOW_HZ * Math.pow(HIGH_HZ / LOW_HZ, k / (BANDS - 1));
  }

  /* For each band under HEARD_HZ, the windowed waves its level is read with; null for the others. */
  var waves = null;
  function makeWaves() {
    waves = [];
    for (var k = 0; k < BANDS; k++) {
      var hz = bandHz(k);
      if (hz > HEARD_HZ) {
        waves.push(null);
        continue;
      }
      var cos = new Float32Array(POINTS);
      var sin = new Float32Array(POINTS);
      for (var i = 0; i < POINTS; i++) {
        // A Hann window, scaled so that a full-scale tone comes to 1.
        var share = (0.5 - 0.5 * Math.cos(2 * Math.PI * (i + 0.5) / POINTS)) * 4 / POINTS;
        cos[i] = share * Math.cos(2 * Math.PI * hz * i / POINT_RATE);
        sin[i] = share * Math.sin(2 * Math.PI * hz * i / POINT_RATE);
      }
      waves.push({ cos: cos, sin: sin });
    }
  }

  /* Gives back take(frame, out), which fills out with pulsr's 128 levels (0 to 1, left bands and then right). */
  function levels() {
    if (!waves) { makeWaves(); }
    var peak = PEAK_SEED_DB;
    var db = new Float32Array(2 * BANDS);
    var points = new Float32Array(POINTS);

    function ear(source, hi, from) {
      var mean = 0;
      var i;
      for (i = 0; i < POINTS; i++) { mean += source[i] / POINTS; }
      var change = 0;
      for (i = 0; i < POINTS; i++) {
        points[i] = (source[i] - mean) / 128;
        if (i) { change += Math.pow(points[i] - points[i - 1], 2) / (POINTS - 1); }
      }
      // `hi` is the change from sample to sample, and the points explain some of it: a step between two
      // of them is spread over 8 samples. A little more than that is taken off, for the rounding.
      var treble = Math.max(0, hi * hi - 1.1 * change / 64) / 2;
      for (var k = 0; k < BANDS; k++) {
        var power;
        if (waves[k]) {
          var a = 0;
          var b = 0;
          for (i = 0; i < POINTS; i++) {
            a += points[i] * waves[k].cos[i];
            b += points[i] * waves[k].sin[i];
          }
          power = a * a + b * b;
        } else {
          power = treble * HEARD_HZ / bandHz(k);      // 3 dB less an octave
        }
        db[from + k] = power > 1e-10 ? 10 * Math.log10(power) : SILENT_DB;
      }
    }

    return function take(frame, out) {
      ear(frame.l, frame.hi, 0);
      ear(frame.r, frame.hi, BANDS);
      var octaves = Math.log(HIGH_HZ / LOW_HZ) / Math.LN2;
      var loudest = SILENT_DB;
      var i;
      for (i = 0; i < db.length; i++) {
        if (db[i] > SILENT_DB) { db[i] += TILT_DB * octaves * ((i % BANDS) / (BANDS - 1) - 0.5); }
        loudest = Math.max(loudest, db[i]);
      }
      peak = Math.max(loudest, peak - PEAK_FALL_DB / FRAMES_A_SECOND, PEAK_FLOOR_DB);
      var ceiling = peak + HEADROOM_DB;
      var floor = ceiling - RANGE_DB;
      for (i = 0; i < db.length; i++) {
        out[i] = db[i] <= floor ? 0 : Math.pow((Math.min(db[i], ceiling) - floor) / RANGE_DB, CURVE);
      }
      return out;
    };
  }

  function start(stage, options) {
    var settings = { preset: "cycle", quality: "medium", presetSeconds: 40, fps: 30, failAfterMs: FAIL_AFTER_MS, onFail: null };
    var live = new window.FgMilkdrop.Live();
    var take = levels();
    var target = new Float32Array(2 * BANDS);
    var given = new Float32Array(2 * BANDS);
    var lastFrame = null;
    var look = null;              // the look asked for
    var changedAt = null;         // when the look on screen came on
    var told = null;              // the inner page's pulsrWallpaper that has the options; a new one has none
    var askedAt = 0;              // when the look was asked for
    var lastShownAt = performance.now();   // when pulsr last had a look on, or was started
    var failed = false;

    function choose() {
      askedAt = performance.now();
      if (LOOKS.indexOf(settings.preset) >= 0) {
        look = settings.preset;
        return;
      }
      var others = LOOKS.filter(function (name) { return name !== look; });
      look = others[Math.floor(Math.random() * others.length)];
    }

    /* Tell the inner page everything. Safe to repeat. */
    function tell(inner) {
      inner.wallpaperPropertyListener.applyGeneralProperties({ fps: settings.fps });
      inner.wallpaperPropertyListener.applyUserProperties({
        look: { value: look },
        resolution: { value: RESOLUTION[settings.quality] || RESOLUTION.medium },
        picker: { value: false },
      });
    }

    function retell() { told = null; }

    /* The live sound, into pulsr's store of it, on the inner page's clock. Rises at once and falls a little slower. */
    function hear(inner, heard) {
      if (heard !== lastFrame) {
        lastFrame = heard;
        take(heard, target);
      }
      for (var i = 0; i < given.length; i++) {
        given[i] = target[i] >= given[i] ? target[i] : given[i] + (target[i] - given[i]) * 0.5;
      }
      var at = inner.performance.now() / 1000;
      inner.pulsrWallpaper.ring.push(at, given, 0, at);
      inner.pulsrWallpaper.idling.heard(at);
    }

    function tick() {
      var now = performance.now();
      var heard = live.at(now);
      if (heard) { frame.dataset.live = "true"; } else { delete frame.dataset.live; }
      var shown;
      try {
        var inner = frame.contentWindow;        // afresh each time: pulsr loads its page again if the graphics are lost
        var pulsr = inner.pulsrWallpaper;
        if (pulsr) {
          if (pulsr !== told) {
            tell(inner);
            told = pulsr;
          }
          if (heard) { hear(inner, heard); }
          shown = pulsr.shown();
        }
      } catch (error) {
        shown = undefined;                      // the page is between two loads
      }
      if (shown) {
        lastShownAt = now;
        if (frame.dataset.preset !== shown) {
          frame.dataset.preset = shown;
          changedAt = now;
        }
        // On to the next when this one has had its time, or when pulsr could not make the one asked for.
        var due = shown === look
          ? now - changedAt > settings.presetSeconds * 1000
          : now - askedAt > Math.max(settings.presetSeconds * 1000, settings.failAfterMs);
        if (settings.preset === "cycle" && due) {
          choose();
          retell();
        }
        return;
      }
      delete frame.dataset.preset;
      if (!failed && now - lastShownAt > settings.failAfterMs) {   // never started, or its page came back dead
        failed = true;
        if (settings.onFail) { settings.onFail(); }
      }
    }

    function setOptions(changes) {
      var before = settings.preset;
      Object.keys(changes || {}).forEach(function (key) {
        if (changes[key] !== undefined && changes[key] !== null) { settings[key] = changes[key]; }
      });
      if (LOOKS.indexOf(settings.preset) < 0) { settings.preset = "cycle"; }
      settings.presetSeconds = Math.max(5, Number(settings.presetSeconds) || 40);
      settings.fps = Math.max(5, Math.min(60, Number(settings.fps) || 30));
      if (look === null || settings.preset !== before) { choose(); }
      retell();
    }

    setOptions(options);
    var frame = document.createElement("iframe");
    frame.className = "viz-canvas viz-pulsr";
    frame.title = "pulsr";
    frame.style.border = "0";
    // ?webgl: WebGPU is only there on https and localhost, so every display takes the same road.
    frame.src = PAGE + "?webgl&look=" + encodeURIComponent(look);
    stage.appendChild(frame);
    var timer = window.setInterval(tick, TICK_MS);

    return {
      setPlaying: function () {},               // pulsr makes its own signal when it hears nothing
      feed: function (batch) { live.feed(batch, performance.now()); },
      hearing: function () { return live.at(performance.now()) !== null; },
      setOptions: setOptions,
      next: function () {
        if (settings.preset === "cycle") {
          choose();
          retell();
        }
      },
      preset: function () { return frame.dataset.preset || null; },
      stop: function () {
        window.clearInterval(timer);
        frame.remove();
      },
    };
  }

  window.FgPulsr = { LOOKS: LOOKS, levels: levels, start: start };
})();
