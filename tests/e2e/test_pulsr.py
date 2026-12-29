"""The pulsr player on a page of its own: the live sound made into its levels, its looks, and how it fails."""
import re
import time

import pytest

from foreground import PACKAGE_DIR

SCRIPTS = ("milkdrop/butterchurn.min.js", "milkdrop/presets.js", "milkdrop/milkdrop.js", "pulsr/pulsr.js")
BLANK = '<!doctype html><title>t</title><body style="margin:0"><div id="stage" style="position:relative;width:640px;height:360px"></div>'
# One frame as record-pi makes it: 128 points a channel, 5512.5 a second, and the treble figure.
HELPERS = """
window.toneFrame = function (hz, size, hi, at) {
  var bytes = "";
  for (var i = 0; i < 128; i++) {
    bytes += String.fromCharCode(Math.round(size * Math.sin(2 * Math.PI * hz * (i / 5512.5 + (at || 0)))) & 255);
  }
  return { l: btoa(bytes), r: btoa(bytes), hi: hi };
};
window.levelsOf = function (hz, size, hi, count) {
  var live = new FgMilkdrop.Live(), take = FgPulsr.levels(), out = new Float32Array(128);
  for (var n = 0; n < count; n++) {
    live.feed({ rate: 20, frames: [toneFrame(hz, size, hi, n / 20)] }, n * 50);
    take(live.at(n * 50), out);
  }
  return Array.from(out);
};
window.play = function (hz) {
  var n = 0;
  window.playing = setInterval(function () {
    n += 2;
    player.feed({ rate: 20, frames: [toneFrame(hz, 100, 0.1, n / 20), toneFrame(hz, 100, 0.1, (n + 1) / 20)] });
  }, 100);
};
window.inner = function () { return document.querySelector("iframe.viz-pulsr").contentWindow; };
window.look = function () { try { return inner().pulsrWallpaper.shown(); } catch (e) { return undefined; } };
"""


@pytest.fixture
def bench(page, make_live):
    live = make_live()
    page.route("**/bench", lambda route: route.fulfill(content_type="text/html", body=BLANK))
    page.problems = []
    page.on("pageerror", lambda error: page.problems.append(str(error)))
    page.goto(live.url + "/bench")
    for name in SCRIPTS:
        page.add_script_tag(url=f"{live.url}/static/{name}")
    page.evaluate(HELPERS)
    return page


def start(page, **options):
    page.evaluate("""(options) => {
      window.failures = 0;
      options.onFail = function () { window.failures += 1; };
      window.player = FgPulsr.start(document.getElementById("stage"), options);
    }""", {"preset": "division", "quality": "low", "fps": 15, **options})


def drawn(page):
    page.wait_for_function("look()", timeout=30000)


# -- the levels -------------------------------------------------------------------------------------

def test_a_tone_raises_its_own_band(bench):
    left = bench.evaluate("levelsOf(440, 100, 0, 20)")[:64]
    low = left[:45]                               # the bands under 2600 Hz
    assert abs(low.index(max(low)) - 24) <= 2
    assert max(low) > 0.8 and left[50] < max(low) / 2


def test_silence_is_flat(bench):
    assert bench.evaluate("levelsOf(440, 0, 0, 5)") == [0] * 128


def test_treble_moves_the_top_bands(bench):
    levels = bench.evaluate("levelsOf(440, 0, 0.3, 5)")
    assert levels[60] > 0.3 and levels[5] == 0
    assert levels[64 + 60] > 0.3                  # the right ear too


def test_a_low_tone_does_not_count_as_treble(bench):
    # The treble figure is the change from sample to sample, which a plain 440 Hz tone has some of as well.
    levels = bench.evaluate("levelsOf(440, 100, 0.0349, 20)")
    assert levels[24] > 0.8 and levels[55] < 0.4


# -- the player -------------------------------------------------------------------------------------

def test_the_looks_are_the_ones_bundled(bench):
    looks = bench.evaluate("FgPulsr.LOOKS")
    assert len(looks) == 16 and looks[0] == "division"
    script = next((PACKAGE_DIR / "static" / "pulsr" / "app" / "assets").glob("wallpaper-*.js")).read_text(encoding="utf-8")
    lists = re.findall(r"\[((?:[`'\"][a-z0-9]{2,12}[`'\"],?){16})\]", script)
    assert looks in [re.findall(r"[a-z0-9]{2,12}", names) for names in lists]


def test_the_picture_follows_the_live_sound(bench):
    start(bench)
    drawn(bench)
    assert bench.evaluate("player.hearing()") is False
    bench.evaluate("play(110)")
    bench.wait_for_function("document.querySelector('iframe.viz-canvas.viz-pulsr').dataset.live === 'true' && player.hearing()")
    # It is really in pulsr's own store of sound, not only noted here.
    bench.wait_for_function("""() => {
      var out = new Float32Array(128);
      return inner().pulsrWallpaper.ring.read(inner().performance.now() / 1000, out) && Math.max.apply(null, out) > 0.5;
    }""")
    bench.evaluate("clearInterval(playing)")
    bench.wait_for_function("!document.querySelector('iframe.viz-pulsr').dataset.live && !player.hearing()", timeout=2000)


def test_nonsense_levels_do_not_stop_the_picture(bench):
    start(bench)
    drawn(bench)
    bench.evaluate("""() => {
      [null, {frames: "x"}, {frames: [{l: "not base64!", r: 5, hi: "loud"}]}, {rate: 1e9, frames: [null, 3]}]
        .forEach(function (bad) { player.feed(bad); });
    }""")
    bench.evaluate("play(110)")
    bench.wait_for_function("document.querySelector('iframe.viz-pulsr').dataset.live === 'true'")
    assert bench.problems == []


def test_cycle_changes_the_look(bench):
    start(bench, preset="cycle", presetSeconds=5)
    drawn(bench)
    first = bench.evaluate("look()")
    bench.wait_for_function("(first) => look() && look() !== first", arg=first, timeout=20000)
    bench.wait_for_function("document.querySelector('iframe.viz-pulsr').dataset.preset === look()")


def test_a_named_look_stays(bench):
    start(bench, preset="sumi", presetSeconds=5)
    drawn(bench)
    bench.wait_for_timeout(7000)
    assert bench.evaluate("look()") == "sumi" == bench.evaluate("player.preset()")


def test_options_reach_a_page_that_reloaded_itself(bench):
    start(bench, preset="sumi", fps=12)
    drawn(bench)
    bench.evaluate("inner().stale = true; inner().location.reload()")
    bench.wait_for_function("!inner().stale && look() === 'sumi'", timeout=30000)
    bench.wait_for_function("inner().wallpaperHost.general.fps === 12 && inner().wallpaperHost.user.picker === false")
    bench.evaluate("play(110)")
    bench.wait_for_function("""() => {
      var out = new Float32Array(128);
      return inner().pulsrWallpaper.ring.read(inner().performance.now() / 1000, out) && Math.max.apply(null, out) > 0.5;
    }""")


def test_a_player_that_cannot_start_says_so_once(bench):
    bench.route("**/assets/wallpaper-*.js", lambda route: route.abort())
    start(bench, failAfterMs=1500)
    bench.wait_for_function("window.failures === 1", timeout=5000)
    time.sleep(2)
    assert bench.evaluate("failures") == 1


def test_stop_takes_the_page_away(bench):
    start(bench)
    drawn(bench)
    bench.evaluate("player.stop()")
    assert bench.locator("iframe").count() == 0


def test_a_named_milkdrop_preset_is_held(bench):
    bench.evaluate("""() => {
      var canvas = document.createElement("canvas");
      document.getElementById("stage").appendChild(canvas);
      window.player = FgMilkdrop.start(canvas, {preset: "Geiss - Aurora", presetSeconds: 5, quality: "low"});
    }""")
    bench.wait_for_timeout(7000)
    assert bench.locator("canvas").get_attribute("data-preset") == "Geiss - Aurora"


def test_cycling_goes_on_after_a_look_that_cannot_be_made(bench):
    said = []
    bench.on("console", lambda message: said.append(message.text))
    start(bench, preset="cycle", presetSeconds=5, failAfterMs=3000)
    drawn(bench)
    first = bench.evaluate("look()")
    bench.route("**/pulsr/app/assets/**", lambda route: route.abort())     # the next look's files do not arrive
    for _ in range(150):
        if any("could not be made" in text for text in said):
            break
        bench.wait_for_timeout(100)
    else:
        pytest.fail("no look failed")
    bench.unroute("**/pulsr/app/assets/**")
    stuck = bench.evaluate("look()")
    bench.wait_for_function("(stuck) => look() && look() !== stuck", arg=stuck, timeout=20000)
    assert first and bench.evaluate("failures") == 0


def test_a_page_that_dies_after_drawing_is_reported_once(bench):
    start(bench, preset="sumi", failAfterMs=2000)
    drawn(bench)
    bench.wait_for_function("player.preset() === 'sumi'")
    bench.route("**/assets/wallpaper-*.js", lambda route: route.abort())
    bench.evaluate("inner().location.reload()")
    bench.wait_for_function("window.failures === 1", timeout=8000)
    assert bench.evaluate("player.preset()") is None
    bench.wait_for_timeout(2500)
    assert bench.evaluate("failures") == 1
