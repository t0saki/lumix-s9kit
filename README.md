# lumix-s9kit

[中文](README_CN.md)

Small in-memory feature packs for the LUMIX S9 on firmware 2.1, and the tool that loads them.

Only for the **DC-S9 with firmware 2.1 (internal 0210)**. Packs are written to the camera's RAM, never to flash.

> **Not yet run on a real camera.** See [What has been verified](#what-has-been-verified). For the first session, follow [First use](#first-use-look-dont-change) in order. Use at your own risk; it may affect your warranty.

## Packs

| Pack | Effect | How to use | Cost |
|---|---|---|---|
| `bracket` | Menu `3•1/3` → 3 shots ±2 EV<br>`3•2/3` → 3 shots ±3 EV<br>`5•1/3` → 5 shots 0/±1.5/±3 EV | Use exposure bracketing as usual and pick that step | The menu text and diagram **still show the old step**; those three stock steps are unavailable while loaded, the other six are unchanged |
| `jpegfix` | Puts the JPEG quantisation tables in the right order (a stock defect) | Switch Photo Style once after loading | JPEG only; the visible difference should be small |
| `raw14` (experimental) | 14-bit sensor readout for stills | Switch Photo Style once after loading | Readout goes from about 27 to 52 ms, so rolling shutter roughly doubles. Not for bursts, action or LED light |

## When packs go away

- **Switching off with the power lever may not remove them.** In an emulator they survive off/on; on a real camera this is unconfirmed.
- **To return to stock:** switch off and leave the battery out for at least a minute, or connect again and run `restore`.
- Return to stock before a firmware update. The tool refuses to work with any other version.

## Setup (Mac, once)

Install [uv](https://docs.astral.sh/uv/) and run `brew install libusb`. You need a USB-C data cable, a charged battery and a backup of your card.

The tool's messages are currently in Chinese.

## First use: look, don't change

1. Camera off, cable unplugged. Hold **Playback + AF-ON + Down** while switching on, then plug in USB.
2. Switch USB to serial mode. Continue only if both commands finish without an error:
   ```sh
   uv run --with pyusb --with pyserial third_party/s9_usb.py probe
   uv run --with pyusb --with pyserial third_party/s9_usb.py enable-console --confirm
   ```
3. **Leave the camera on**, unplug USB and plug it in again.
4. Check the camera without changing any feature:
   ```sh
   uv run s9kit.py listen
   uv run s9kit.py status
   ```
   `status` should report all three packs as `原厂` (stock) and end with `USB 模式已恢复正常` (USB mode is back to normal).
5. Switch off with the lever, unplug, switch on, and check shooting, playback, LUMIX Lab and USB.

> **Do not switch off before you see `USB 模式已恢复正常`.** The camera saves serial mode at power-off, and normal USB then stops working. Every command except `listen` restores it automatically once the model is confirmed, and warns if it could not; then run `uv run s9kit.py usb-normal`.
> If the camera was already switched off in serial mode: switch it on, connect, run `usb-normal`, then **switch off with the lever** so the setting is saved. Pulling the battery may not be enough.

## Loading a pack

Repeat steps 1–3, then start with one pack:

```sh
uv run s9kit.py load bracket
```

When USB mode is back to normal, **leave the camera on, unplug and shoot**. The card is not available while connected.

Several packs: `load bracket jpegfix raw14`. Undo: `restore` (all) or `restore raw14`.

## Checking the result

- **bracket**: in A mode at a fixed aperture, shoot `3•1/3`. Shutter speeds should differ by 4×, for example 1/100, 1/400, 1/25. `3•2/3` gives 8×, `5•1/3` about 2.8× per step. Stay clear of the shutter speed limits.
- **raw14**: `exiftool -BitsPerSample FILE.RW2` should print 14. If it prints 12, switch off and on once. Under flickering LED light at 1/2000 s, the number of bands should nearly double. Check that your raw converter shows normal colours.
- **jpegfix**: compare the same scene before and after for block artefacts.

If anything looks wrong, switch off and leave the battery out for at least a minute.

## Safeguards

- Nothing is written unless model, version, four firmware check points and every old value match.
- The echo of each command is compared before Enter is sent, so a lost character cannot reach a wrong address.
- Every write is read back. A failure, a pulled cable or Ctrl-C triggers an undo, and an incomplete undo is reported.
- Calibration and settings memory cannot be written, and there is no force option.
- Restore records and the console log are kept in `state/`.

## What has been verified

| | Matches the 2.1 image | Original function executed | Whole firmware in emulator | Real-camera reports from other projects | This project on a real camera |
|---|---|---|---|---|---|
| bracket | ✅ | ✅ nine steps | ✅ all three steps chosen in the menu; the computed offsets are as designed | none | pending |
| jpegfix | ✅ | — | ✅ no errors; cannot produce photos | the luma table equals a published patch whose author reports success; the chroma order is our own | pending |
| raw14 | ✅ | — | ✅ no errors; cannot produce photos | two authors report success, no public raw files | pending |
| loader | — | ✅ full load, status and restore against the original console code | fault tests on a simulated serial port | none | pending |

## Development

```sh
pip install pyserial                 # plus unicorn for the original-console tests
tests/run.sh
```

`build/` regenerates and checks the packs from your own unpacked 2.1 partitions: set `S9_IMAGE_DIR` and run `build/build_packs.py` and `build/check_bracket.py` (see `build/image.py`). Without an image, `test_real_shell` is skipped. This repository contains no firmware and does not explain how to unpack it.

## Credits

- [wnanbei/lumix-s9](https://github.com/wnanbei/lumix-s9): the serial mode switch tool (MIT, in `third_party/`) and an independent reproduction of 14-bit RAW.
- [wlxz-v/lumix-s9-mod](https://github.com/wlxz-v/lumix-s9-mod) (MIT) and its contributor @blink1xxxx1: the 14-bit RAW locations and the original finding of the JPEG table defect.
- [Hesperus Emulator](https://github.com/hesperus-project/hesperus-emulator): used to run the whole firmware on a computer.

## Licence

[MIT](LICENSE). Not affiliated with Panasonic; LUMIX is its trademark.
