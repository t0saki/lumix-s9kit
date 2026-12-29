# lumix-s9kit

[中文](README_CN.md)

A few extra switches in the photo menu of the LUMIX S9 on firmware 2.1, and the tool that loads them.

Only for the **DC-S9 with firmware 2.1 (internal 0210)**. Changes are written to the camera's RAM, never to flash.

> **Early stage: tried on one real camera so far, and only partly.** See [What has been verified](#what-has-been-verified). For the first session, follow [First use](#first-use-look-dont-change) in order. Use at your own risk; it may affect your warranty.

## The camera menu (recommended)

Load it once from a computer, then switch features on the camera whenever you like.

Where: **MENU → Photo → Others (Photo) → last page**, below Self Timer.

![The menu, emulator screenshot in Chinese](docs/menu.png)

| Item | Options | When on | Cost |
|---|---|---|---|
| RAW Bit Depth | 12bit (stock) / 14bit | 14-bit readout for everything except burst, including bracketing, self timer and High Resolution mode | Readout goes from about 27 to 52 ms, so rolling shutter roughly doubles. Burst keeps the fast 12-bit readout, but its files use the 14-bit layout, so they are probably larger and the buffer may fill sooner |
| Wide Bracketing | OFF (stock) / ON | `3•1/3` → 3 shots ±2 EV<br>`3•2/3` → 3 shots ±3 EV<br>`5•1/3` → 5 shots 0/±1.5/±3 EV | The bracketing menu text and diagram do not change; those three stock steps are unavailable while on, the other six are unchanged |
| JPEG Table Fix | OFF (stock) / ON | Puts the JPEG quantisation tables in the right order (a stock defect) | JPEG only; the visible difference should be small |

- All three start at the stock value. DISP shows a short help text, and the items can be added to My Menu. They are shown in Chinese when the camera is set to Simplified Chinese, otherwise in English.
- **A choice is ignored while pictures are still being processed.** The old value stays and the camera shows no message; wait for the card light to go out and choose again.
- A new RAW bit depth takes effect with the next ordinary photo. An SH burst taken right after the change may still be stored in the previous layout.
- The switches are global and do not follow C1–C3. The photo menu is hidden in video mode, but features stay as they were.
- After using 14bit, avoid in-camera RAW processing for now. It has not been checked.

## Single packs

For use without the menu; switching needs the computer. They **cannot be combined with the menu**, and the tool refuses to try.

| Pack | Effect | How to use | Cost |
|---|---|---|---|
| `bracket` | Menu `3•1/3` → 3 shots ±2 EV<br>`3•2/3` → 3 shots ±3 EV<br>`5•1/3` → 5 shots 0/±1.5/±3 EV | Use exposure bracketing as usual and pick that step | The menu text and diagram **still show the old step**; those three stock steps are unavailable while loaded, the other six are unchanged |
| `jpegfix` | Puts the JPEG quantisation tables in the right order (a stock defect) | Switch Photo Style once after loading | JPEG only; the visible difference should be small |
| `raw14` (experimental) | 14-bit sensor readout for stills | Switch Photo Style once after loading | Readout goes from about 27 to 52 ms, so rolling shutter roughly doubles. Not for bursts, action or LED light |
| `raw14auto` (experimental) | 14-bit readout in every drive mode except burst, which keeps the stock 12-bit fast readout | Switch Photo Style once after loading. Use either this or `raw14`, not both | Every RAW is stored in the 14-bit layout, so burst files are probably larger and the buffer may fill sooner |

## When packs go away

- **Switching off with the power lever may not remove them.** In an emulator the menu and its settings survive off/on, so do not treat switching off as a way back to stock.
- **They are gone after the camera has been off for a longer time** (seen on a real camera; how long is not measured yet). Load them again when that happens.
- **Taking the battery out removes everything**, and you need the computer to load it again (with the SD card pack, the next start loads it).
- **To return to stock:** switch off and leave the battery out for at least a minute, or connect again and run `restore` (see [Undo](#undo)). **With the SD card pack, take the card out first**, or the next start loads the menu again. The same goes for firmware updates.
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
   `status` should report the menu and every pack as `原厂` (stock) and end with `USB 模式已恢复正常` (USB mode is back to normal). `listen` ends with a warning that serial mode is still on; that is expected, because it changes nothing.
5. Switch off with the lever, unplug, switch on, and check shooting, playback, LUMIX Lab and USB.

> **Do not switch off before you see `USB 模式已恢复正常`.** The camera saves serial mode at power-off, and normal USB then stops working. Every command except `listen` restores it automatically once the model is confirmed, and warns if it could not; then run `uv run s9kit.py usb-normal`.
> If the camera was already switched off in serial mode: switch it on, connect, run `usb-normal`, then **switch off with the lever** so the setting is saved. Pulling the battery may not be enough.

## Loading the menu

Go through First use once. After that, one command is enough; follow its prompts (in Chinese: start with the three keys held, plug in, then replug once):

```sh
uv run up.py
```

It runs steps 1–3 and `load menu` with all their checks and stops at the first problem. By hand: repeat steps 1–3, then run `uv run s9kit.py load menu`.

This takes a minute or two. Do not unplug or use the camera meanwhile. When USB mode is back to normal, **leave the camera on, unplug and shoot**. The card is not available while connected.

Single packs work the same way, for example `load bracket jpegfix` and `restore bracket`.

## Loading at power-on (SD card pack, experimental)

With the "State 8" base of [latent-venus](https://github.com/wlxz-v/latent-venus) already installed in the camera, the menu can load itself after a full power loss, without a computer.

> **The base is not part of this project.** Install and remove it by its own instructions. It writes the camera's flash and **can brick the camera**; we cannot help with that. Our card pack does not write flash, only RAM and one small file on the SD card.
> The calling interface follows that project's published packs. It has been **tried with the real base on one camera only**: the menu loads and all three features work.

1. Make sure the menu itself works on your camera first, using `uv run up.py`.
2. Copy `S9AUTO.BIN` and `S9KIT.DAT` from `card/` to the root of the SD card. A card holds only one `S9AUTO.BIN`, so this **cannot be combined with that project's own menu or other autostart packs**.
3. Switch off, leave the battery out for at least a minute, put it back and switch on normally. Give it a few seconds before opening the menu. After a shorter wait the menu loaded by computer may still be there, so you cannot tell whether the card did it.

- **Settings are remembered.** A change in the menu is saved to `S9KIT.CFG` (16 bytes) on the card and read back at the next start after a full power loss. Wait a second or two before switching off.
- The settings belong to the card: copy this file along when you change cards. Without a card, or with a locked or full one, nothing is saved but the change still applies; insert a card and confirm an option in the menu once more to save it.
- Without a valid `S9KIT.CFG` the starting values apply, all three off by default. To change them: `uv run build/build_card.py --dat --on raw14,bracket,jpegfix` (leave out what you do not want), then copy the new `S9KIT.DAT`.
- When updating, replace `S9AUTO.BIN` and `S9KIT.DAT` together. A menu loaded by computer does not save settings to the card.
- The firmware and every old value are checked first. On any mismatch nothing is written and the camera starts as usual, without the three rows.
- It does not load on top of single packs such as `bracket` or `jpegfix`. While the photo menu is open or a picture is being processed, it waits for a while.
- **If the camera misbehaves at start: switch off, take out the card and the battery, wait a minute and start without the card.**
- To stop using it, delete these files and take the battery out once more. Formatting the card deletes them too.

## Undo

For stock behaviour alone, switch the three items off and take one ordinary photo. To remove the menu as well, either:

- switch off and leave the battery out for at least a minute (easiest; with the SD card pack, first take the card out or delete `S9AUTO.BIN` and `S9KIT.DAT` from it), or
- **repeat steps 1–3 of First use** (needed after every reconnect, otherwise the computer does not find the camera), then run `uv run s9kit.py restore`. It takes up to two minutes; do not unplug meanwhile.

## Checking the result

- **menu**: with all three items off, find the rows and take a normal picture. Take one single shot and one burst, wait for the card light to go out, and make sure the options can be changed; **if they never change, stop using it** and take the battery out. Then switch the camera off and on and look again. Rows that are gone after a longer time off are normal: load again. **If they are gone right after a quick off and on, stop using it** and take the battery out.
- **first shot after a change**: choose 14bit, touch nothing else, take one picture and check its bit depth. If it is still 12, switch Photo Style once and try again. The same applies to JPEG Table Fix.
- **bracket**: in A mode at a fixed aperture, shoot `3•1/3`. Shutter speeds should differ by 4×, for example 1/100, 1/400, 1/25. `3•2/3` gives 8×, `5•1/3` about 2.8× per step. Stay clear of the shutter speed limits.
- **14-bit**: `exiftool -BitsPerSample FILE.RW2` should print 14. If it prints 12, switch off and on once. Under flickering LED light at 1/2000 s, the number of bands should nearly double. Check that your raw converter shows normal colours.
- **jpegfix**: compare the same scene before and after for block artefacts.

If anything looks wrong, switch off and leave the battery out for at least a minute. With the SD card pack, take the card out as well.

## Safeguards

- Nothing is written unless model, version, four firmware check points and every old value match.
- The echo of each command is compared before Enter is sent, so a lost character cannot reach a wrong address.
- Every write is read back. A failure or Ctrl-C triggers an undo, and an incomplete undo is reported. After a pulled cable nothing can be undone on the spot; see [Undo](#undo).
- The menu is not loaded or removed while the camera shows its menu or is still processing pictures.
- Calibration and settings memory cannot be written, and there is no force option.
- Restore records and the console log are kept in `state/`.

## What has been verified

| | Matches the 2.1 image | Original function executed | Whole firmware in emulator | Real-camera reports from other projects | This project on a real camera |
|---|---|---|---|---|---|
| camera menu | ✅ | ✅ equals stock when off and the matching single pack when on; for RAW, every partly written state equals stock | ✅ rows, switching, help, touch, My Menu, both languages and power off/on; cannot produce photos | none | ✅ reported by the owner: loaded by the SD card pack, all three features work; no measurements recorded |
| bracket | ✅ | ✅ nine steps | ✅ all three steps chosen in the menu; the computed offsets are as designed | none | ✅ reported by the owner: works when switched on in the menu; shutter speeds of the frames not checked |
| jpegfix | ✅ | — | ✅ no errors; cannot produce photos | the luma table equals a published patch whose author reports success; the chroma order is our own | ✅ tables in the JPEG are in the corrected order |
| raw14 | ✅ | — | ✅ no errors; cannot produce photos | two authors report success, no public raw files | ✅ 14-bit files decode normally; bands on a flickering screen are 1.92× as dense as in a 12-bit shot at the same settings, matching the slower readout (52 / 27 ms = 1.93) |
| raw14auto | ✅ | ✅ selector, 20 mode values and every partly written state | ✅ no errors; drive modes chosen in the menu give the expected mode values; cannot produce photos | none | pending |
| SD card pack | ✅ | — | ✅ loads at a cold start, all 353 words compared; a test stub stands in for the base. Saving a changed setting to the card, reading it back at the next cold start, and changing one without a card all work. Damaged files, foreign values, repeated loading and undo were tested offline with stand-ins for the stock functions | none | ✅ reported by the owner: loads the menu with the real base, all three features work. Remembered settings: pending |
| loader | — | ✅ full load, status and restore against the original console code | fault tests on a simulated serial port; for the menu, a cut at every single write followed by restore | none | pending |

## Development

```sh
pip install pyserial                 # plus unicorn for the original-console and SD card pack tests
tests/run.sh
```

`build/` regenerates and checks the packs from your own unpacked 2.1 partitions: set `S9_IMAGE_DIR` and run `build/build_packs.py`, `build/build_menu.py` and `build/build_card.py` (needs binutils for aarch64; after a menu change `card/` must be rebuilt), then `build/check_*.py` (see `build/image.py`). Without an image, `test_real_shell` is skipped. This repository contains no firmware and does not explain how to unpack it.

## Credits

- [wnanbei/lumix-s9](https://github.com/wnanbei/lumix-s9): the serial mode switch tool (MIT, in `third_party/`) and an independent reproduction of 14-bit RAW.
- [wlxz-v/lumix-s9-mod](https://github.com/wlxz-v/lumix-s9-mod) (MIT) and its contributor @blink1xxxx1: the 14-bit RAW locations and the original finding of the JPEG table defect.
- [Hesperus Emulator](https://github.com/hesperus-project/hesperus-emulator): used to run the whole firmware on a computer.

## Licence

[MIT](LICENSE). Not affiliated with Panasonic; LUMIX is its trademark.
