# pulsr in Foreground

[pulsr](https://github.com/1337raspberry/pulsrweb) by 1337raspberry is a music visualizer drawn with
three.js. The visualizer widget can use it in place of Butterchurn. It is bundled, so the display needs
no internet.

| File | What it is |
| --- | --- |
| `app/` | pulsr's own wallpaper build, unchanged, from commit `5b3203cf07efc57cce7c3d125de1f8657601728d` |
| `app/THIRD_PARTY_LICENSES.txt` | The licences of the code pulsr carries from others |
| `pulsr.js` | Foreground's own: opens `app/wallpaper.html`, gives it the live sound and changes the look (`window.FgPulsr`) |

To upgrade, in a clone of pulsr at the commit you want:

```
npm ci --ignore-scripts
npx vite build --config vite.wallpaper.config.js
```

Replace everything in `app/` with what is in `release/wallpaper/pulsr/`, change the commit here and in
`tests/test_widget_visualizer.py`, and run `tests/e2e/test_pulsr.py`: `pulsr.js` relies on
`window.pulsrWallpaper`, which pulsr keeps for its own checks and does not promise to keep.

## Licence of pulsr

```
MIT License

Copyright (c) 2026 1337raspberry

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
