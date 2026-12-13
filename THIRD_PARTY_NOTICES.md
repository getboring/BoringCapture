# Third-Party Notices

**BoringCapture** is licensed under the MIT License (see [LICENSE](LICENSE)).

BoringCapture adapts design patterns, Linux V4L2/HID hardware protocols, and UX workflows inspired by the following MIT-licensed open-source projects. Their copyright notices and the MIT License text are reproduced below.

---

## Attributed MIT-Licensed Projects

1. **D35P4C1T0/capture-view** — `https://github.com/D35P4C1T0/capture-view`
   - *License:* MIT License
   - *Notice:* `Copyright (c) 2026 capture-view contributors`
   - *Patterns adapted:* V4L2 `VIDIOC_ENUM_*` mode discovery, virtual camera/mic workflow, `--doctor`, `--test-pattern`, `--no-config`, borderless PiP, and telemetry HUD.

2. **SaltedByte/TackleCast** — `https://github.com/SaltedByte/TackleCast`
   - *License:* MIT License
   - *Notice:* `Copyright (c) 2026 SaltedByte`
   - *Patterns adapted:* Bounded `RecoveryBackoff` state machine (`3s → 6s → 12s`), audio sink selection, and USB telemetry.

3. **TyRaS-SW/MPV-SW-Capture** — `https://github.com/TyRaS-SW/MPV-SW-Capture`
   - *License:* MIT License
   - *Notice:* `Copyright (c) 2026 TyRaS-SW`
   - *Patterns adapted:* Instant replay clips, audio boost with clipping indicator, and aspect ratio controls.

4. **Diclo-fenac/ps2-linux-capture** — `https://github.com/Diclo-fenac/ps2-linux-capture`
   - *License:* MIT License
   - *Notice:* `Copyright (c) 2026 Mayank Padhi`
   - *Patterns adapted:* MS2109 Linux `60/120 Hz` anti-hum band-reject DSP, 4:3 framing, and deinterlacing workflow.

5. **canwdev/web-mediadevices-player** — `https://github.com/canwdev/web-mediadevices-player`
   - *License:* MIT License
   - *Notice:* `Copyright (c) 2025 Canwdev`
   - *Patterns adapted:* Live on-screen video-frame QR/barcode scanning workflow.

6. **yume-chan/ms2109-player** — `https://github.com/yume-chan/ms2109-player`
   - *License:* MIT License
   - *Notice:* `Copyright (c) 2021 Simon Chan`
   - *Patterns adapted:* MS2109 USB descriptor & capture mode behavior research.

7. **loicyhuel/ms210x-tools** — `https://github.com/loicyhuel/ms210x-tools`
   - *License:* MIT License
   - *Notice:* `Copyright (c) 2020 Loïc Yhuel`
   - *Patterns adapted:* MS2109 `/dev/hidraw` XDATA chip ID read protocol (`0xF800 == 0xA7`).

---

## MIT License Text

```text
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
