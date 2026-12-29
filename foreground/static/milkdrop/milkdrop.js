/* Foreground's MilkDrop player: Butterchurn on a canvas, fed by a made-up beat, rotating presets.
   Needs butterchurn.min.js and presets.js loaded first. Used by the visualizer widget and the
   display's Visualizer sleep screen.

     var player = FgMilkdrop.start(canvas, {mood: "lively", quality: "medium", presetSeconds: 40, fps: 30});
     player.setOptions({preset: "Geiss - Aurora"});   // one preset, kept; "cycle" (the default) changes them by mood
     player.setPlaying(true);    // a steady beat; false is a quiet drift
     player.setOptions({quality: "low", fps: 15});
     player.feed({rate: 20, frames: [{l: "<base64>", r: "<base64>", hi: 0.1}]});   // the live sound, from record-pi
     player.stop();

   The presets move to the real sound when record-pi sends it (its `levels` events on the visualizer):
   each frame is a channel's waveform at 128 points (the bass and middle) and how much treble there is,
   which is added back as noise. Without them (Spotify plays on another device, or record-pi sends
   nothing) the presets are driven by a signal made here: a kick on each beat, a hi-hat between, and a
   slow swell, at a tempo that wanders between 96 and 124 bpm. */
(function () {
  "use strict";

  var SAMPLES = 1024;               // what Butterchurn's audio processor reads per frame
  var RATE = 44100;
  var QUALITY = {                   // canvas size against the element, and the warp mesh
    low: { scale: 0.4, mesh: [24, 18] },
    medium: { scale: 0.6, mesh: [32, 24] },
    high: { scale: 1, mesh: [48, 36] },
  };

  var LIVE_POINTS = 128;            // per channel in each live frame
  var LIVE_FOR_MS = 400;            // a live frame this old, with none newer, means the sound has stopped
  var LIVE_QUEUE = 12;

  /* Signed bytes from base64, or null when it is not LIVE_POINTS of them. */
  function points(text) {
    if (typeof text !== "string" || text.length > 400) {
      return null;
    }
    var raw;
    try {
      raw = window.atob(text);
    } catch (e) {
      return null;
    }
    if (raw.length !== LIVE_POINTS) {
      return null;
    }
    var out = new Int8Array(LIVE_POINTS);
    for (var i = 0; i < LIVE_POINTS; i++) {
      var b = raw.charCodeAt(i);
      out[i] = b > 127 ? b - 256 : b;
    }
    return out;
  }

  /* The live frames from record-pi, each shown at its own moment: a batch's frames are 1/rate apart. */
  function Live() {
    this.queue = [];
    this.lastAt = -Infinity;     // when the newest frame was due
    this.current = null;
  }

  Live.prototype.feed = function (batch, now) {
    if (!batch || !Array.isArray(batch.frames)) {
      return;
    }
    var rate = Math.max(5, Math.min(60, Number(batch.rate) || 20));
    var start = Math.max(now, this.queue.length ? this.queue[this.queue.length - 1].at + 1000 / rate : now);
    var frames = batch.frames.slice(0, 10);
    for (var i = 0; i < frames.length; i++) {
      var frame = frames[i] || {};
      var l = points(frame.l);
      var r = points(frame.r);
      if (!l || !r) {
        continue;
      }
      var hi = Math.max(0, Math.min(1, Number(frame.hi) || 0));
      this.queue.push({ at: start + i * 1000 / rate, l: l, r: r, hi: hi });
    }
    while (this.queue.length > LIVE_QUEUE) {
      this.queue.shift();     // fell behind: skip to the newest
    }
  };

  /* The frame due now, or null when nothing has come lately. */
  Live.prototype.at = function (now) {
    while (this.queue.length && this.queue[0].at <= now) {
      this.current = this.queue.shift();
      this.lastAt = this.current.at;
    }
    return now - this.lastAt <= LIVE_FOR_MS ? this.current : null;
  };

  /* Butterchurn's 1024 bytes from 128 points: drawn between the points, with the treble as noise. */
  function expand(source, hi, out) {
    var step = LIVE_POINTS / SAMPLES;
    for (var i = 0; i < SAMPLES; i++) {
      var x = i * step;
      var a = Math.floor(x);
      var b = Math.min(LIVE_POINTS - 1, a + 1);
      var value = source[a] + (source[b] - source[a]) * (x - a) + (Math.random() * 2 - 1) * hi * 127;
      out[i] = 128 + Math.max(-127, Math.min(127, Math.round(value)));
    }
  }

  function engine() {
    var lib = window.butterchurn;
    if (lib && typeof lib.createVisualizer !== "function" && lib.default) {
      lib = lib.default;
    }
    return lib && typeof lib.createVisualizer === "function" ? lib : null;
  }

  function supported() {
    if (!engine() || !window.fgMilkdropPresets) {
      return false;
    }
    try {
      var probe = document.createElement("canvas");
      return !!(probe.getContext("webgl2") && (window.AudioContext || window.webkitAudioContext));
    } catch (e) {
      return false;
    }
  }

  /* One frame of the made-up signal, as unsigned bytes around 128. */
  function Signal() {
    this.left = new Uint8Array(SAMPLES);
    this.right = new Uint8Array(SAMPLES);
    this.beat = 0;          // beats since the start
    this.bpm = 110;
    this.target = 110;
    this.phase = [0, 0, 0];
    this.level = 0;         // eases between quiet and playing so a change does not jolt
  }

  Signal.prototype.fill = function (seconds, playing, calm) {
    if (Math.random() < seconds / 20) {
      this.target = 96 + Math.random() * 28;        // the tempo drifts every so often
    }
    this.bpm += (this.target - this.bpm) * Math.min(1, seconds / 4);
    this.beat += seconds * this.bpm / 60;
    var want = playing ? 1 : 0;
    this.level += (want - this.level) * Math.min(1, seconds * 1.5);

    var into = this.beat % 1;                        // 0 on the beat
    var bar = (this.beat % 4) / 4;
    var drive = calm ? 0 : this.level;
    var kick = drive * Math.exp(-7 * into) * (Math.floor(this.beat) % 4 === 0 ? 1 : 0.8);
    var hat = drive * Math.exp(-16 * ((into + 0.5) % 1)) * 0.45;
    var swell = calm
      ? 0.22 + 0.14 * Math.sin(this.beat * 0.09) + 0.06 * Math.sin(this.beat * 0.023)
      : 0.10 + 0.25 * this.level * (0.5 + 0.5 * Math.sin(bar * Math.PI * 2));
    var bassHz = calm ? 48 : 55;
    var midHz = calm ? 220 + 40 * Math.sin(this.beat * 0.05) : 330;
    var step = 2 * Math.PI / RATE;
    for (var i = 0; i < SAMPLES; i++) {
      var a = this.phase[0] + step * bassHz * i;
      var b = this.phase[1] + step * midHz * i;
      var c = this.phase[2] + step * midHz * 1.5 * i;
      var noise = Math.random() * 2 - 1;
      var base = kick * 0.95 * Math.sin(a) + swell * Math.sin(b);
      var l = base + hat * noise + swell * 0.4 * Math.sin(c);
      var r = base + hat * (Math.random() * 2 - 1) + swell * 0.4 * Math.sin(c + 0.8);
      this.left[i] = 128 + Math.max(-127, Math.min(127, Math.round(l * 100)));
      this.right[i] = 128 + Math.max(-127, Math.min(127, Math.round(r * 100)));
    }
    var advance = 2 * Math.PI * seconds;
    this.phase[0] = (this.phase[0] + advance * bassHz) % (2 * Math.PI);
    this.phase[1] = (this.phase[1] + advance * midHz) % (2 * Math.PI);
    this.phase[2] = (this.phase[2] + advance * midHz * 1.5) % (2 * Math.PI);
  };

  function start(canvas, options) {
    var settings = {
      mood: "lively", preset: "cycle", quality: "medium", presetSeconds: 40, blendSeconds: 5, fps: 30, playing: true,
    };
    var lib = engine();
    var presets = window.fgMilkdropPresets || {};
    var audio = new (window.AudioContext || window.webkitAudioContext)();   // never started: nothing is played
    var signal = new Signal();
    var live = new Live();
    var liveLeft = new Uint8Array(SAMPLES);
    var liveRight = new Uint8Array(SAMPLES);
    var visualizer = null;
    var frame = null;
    var lastFrame = null;
    var lastPreset = 0;
    var shown = null;
    var size = [0, 0];
    var stopped = false;

    function names() {
      var set = presets[settings.mood] || presets.lively || {};
      return Object.keys(set);
    }

    /* The set the one kept preset is in, or null while they change. */
    function kept() {
      return Object.keys(presets).map(function (mood) { return presets[mood]; }).filter(function (set) {
        return Object.prototype.hasOwnProperty.call(set, settings.preset);
      })[0] || null;
    }

    function pick(blend) {
      var own = kept();
      if (own) {
        if (shown !== settings.preset) { load(own, settings.preset, blend); }
        return;
      }
      var list = names();
      if (!list.length) {
        return;
      }
      var choices = list.filter(function (name) { return name !== shown; });
      var name = (choices.length ? choices : list)[Math.floor(Math.random() * (choices.length || list.length))];
      load(presets[settings.mood] || presets.lively, name, blend);
    }

    function load(set, name, blend) {
      try {
        visualizer.loadPreset(set[name], blend);
        shown = name;
        canvas.dataset.preset = name;
      } catch (error) {
        if (window.console) { console.warn("[foreground] MilkDrop preset failed", name, error); }
      }
    }

    function measure() {
      var quality = QUALITY[settings.quality] || QUALITY.medium;
      var width = Math.max(64, Math.round((canvas.clientWidth || 640) * quality.scale));
      var height = Math.max(48, Math.round((canvas.clientHeight || 360) * quality.scale));
      if (width === size[0] && height === size[1]) {
        return;
      }
      size = [width, height];
      canvas.width = width;
      canvas.height = height;
      visualizer.setRendererSize(width, height, { meshWidth: quality.mesh[0], meshHeight: quality.mesh[1] });
    }

    function step(now) {
      if (stopped) {
        return;
      }
      frame = window.requestAnimationFrame(step);
      if (lastFrame !== null && now - lastFrame < 1000 / settings.fps - 2) {
        return;
      }
      var seconds = lastFrame === null ? 1 / settings.fps : Math.min((now - lastFrame) / 1000, 0.25);
      lastFrame = now;
      measure();
      if (now - lastPreset > settings.presetSeconds * 1000) {
        lastPreset = now;
        pick(settings.blendSeconds);
      }
      var heard = live.at(now);
      var left = signal.left;
      var right = signal.right;
      if (heard) {
        expand(heard.l, heard.hi, liveLeft);
        expand(heard.r, heard.hi, liveRight);
        left = liveLeft;
        right = liveRight;
        canvas.dataset.live = "true";
      } else {
        signal.fill(seconds, settings.playing, settings.mood === "calm");
        delete canvas.dataset.live;
      }
      visualizer.render({
        audioLevels: { timeByteArray: left, timeByteArrayL: left, timeByteArrayR: right },
        elapsedTime: seconds,
      });
    }

    function setOptions(changes) {
      Object.keys(changes || {}).forEach(function (key) {
        if (changes[key] !== undefined && changes[key] !== null) {
          settings[key] = changes[key];
        }
      });
      settings.presetSeconds = Math.max(5, Number(settings.presetSeconds) || 40);
      settings.fps = Math.max(5, Math.min(60, Number(settings.fps) || 30));
      size = [0, 0];      // the quality may have changed
    }

    setOptions(options);
    visualizer = lib.createVisualizer(audio, canvas, { width: 64, height: 48, pixelRatio: 1, textureRatio: 1 });
    measure();
    pick(0);
    lastPreset = performance.now();
    frame = window.requestAnimationFrame(step);

    return {
      setPlaying: function (playing) { settings.playing = playing === true; },
      feed: function (batch) { live.feed(batch, performance.now()); },
      hearing: function () { return live.at(performance.now()) !== null; },
      setOptions: function (changes) {
        var mood = settings.mood;
        var preset = settings.preset;
        setOptions(changes);
        if (settings.mood !== mood || settings.preset !== preset) {
          lastPreset = performance.now();
          pick(settings.blendSeconds);
        }
      },
      next: function () { lastPreset = performance.now(); pick(settings.blendSeconds); },
      preset: function () { return shown; },
      stop: function () {
        stopped = true;
        if (frame !== null) {
          window.cancelAnimationFrame(frame);
          frame = null;
        }
        if (audio && audio.close) {
          audio.close().catch(function () {});
        }
        var gl = canvas.getContext("webgl2");
        var lose = gl && gl.getExtension("WEBGL_lose_context");
        if (lose) { lose.loseContext(); }   // give the GPU memory back; a new canvas is used next time
      },
    };
  }

  window.FgMilkdrop = { supported: supported, start: start, Live: Live, moods: ["lively", "calm"] };
})();
