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
| Gyro Log | OFF / ON | Writes a `.JSONL` file for Gyroflow beside each MOV clip. Only with the SD card pack, see [Gyro log and full-frame 3K 60p](#gyro-log-and-full-frame-3k-60p-experimental) | MOV 6K 3:2 and 3K 60p only; needs an SDXC card and a wait before switching off |
| Full-frame 3K 60p | OFF / ON | MOV `4K 60p 420/10-L` records 2976×1984 from the full sensor width. Only with the SD card pack | Live view looks squeezed; the menu still shows the stock text |

- All five start at the stock value or OFF. **The last two do nothing without `S9KVID.DAT` from the SD card pack**: they stay OFF when you choose ON. DISP shows a short help text, and the items can be added to My Menu. They are shown in Chinese when the camera is set to Simplified Chinese, otherwise in English.
- **A choice is ignored while pictures are still being processed.** The old value stays and the camera shows no message; wait for the card light to go out and choose again.
- A new RAW bit depth takes effect with the next ordinary photo. An SH burst taken right after the change may still be stored in the previous layout.
- All five switches are global and do not follow C1–C3. The photo menu is hidden in video mode, but features stay as they were.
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

> **The base is not part of this project.** Install and remove it by its own instructions. It writes the camera's flash and **can brick the camera**; we cannot help with that. Our card pack does not write flash, only RAM and a few small files on the SD card.
> The calling interface follows that project's published packs. It has been **tried with the real base on one camera only**: the menu loads and the three photo features work. That was the previous version with three rows; the present one with five has not been tried on a camera.

1. Make sure the menu itself works on your camera first, using `uv run up.py`.
2. Copy the files from `card/` to the root of the SD card (table below). `S9KVID.DAT` is only needed for gyro log and 3K 60p. A card holds only one `S9AUTO.BIN`, so this **cannot be combined with that project's own menu or other autostart packs**.
3. Switch off, leave the battery out for at least a minute, put it back and switch on normally. Give it a few seconds before opening the menu. After a shorter wait the menu loaded by computer may still be there, so you cannot tell whether the card did it.

| File on the card | From | For |
|---|---|---|
| `S9AUTO.BIN` | `card/` | the loader, started by the base. Required |
| `S9KIT.DAT` | `card/` | the menu and the three photo items. Required |
| `S9KVID.DAT` | `card/` | gyro log and full-frame 3K 60p. Optional |
| `S9KIT.CFG` | written by the camera | remembered settings |
| `S9KVID.TXT` | written by the camera | what the video part did, see [S9KVID.TXT](#s9kvidtxt) |
| `DCIM/nnn_PANA/Pnnnnnnn.JSONL` | written by the camera | gyro data of the MOV with the same name |

- **Settings are remembered.** A change in the menu is saved to `S9KIT.CFG` (16 bytes) on the card and read back at the next start after a full power loss. Wait a second or two before switching off.
- The settings belong to the card: copy this file along when you change cards. Without a card, or with a locked or full one, nothing is saved but the change still applies; insert a card and confirm an option in the menu once more to save it.
- A start without `S9KVID.DAT` keeps the saved choices for gyro log and 3K 60p; they apply again once the file is back.
- Without a valid `S9KIT.CFG` the starting values apply, all off by default. To change them for the three photo items: `uv run build/build_card.py --dat --on raw14,bracket,jpegfix` (leave out what you do not want), then copy the new `S9KIT.DAT`.
- When updating, replace all files from `card/` together. A menu loaded by computer does not save settings to the card.
- The firmware and every old value are checked first. On any mismatch nothing is written and the camera starts as usual, without the extra rows.
- The video part (`S9KVID.DAT`) is checked and loaded separately. If the five rows are missing in that start, for example because `S9KIT.DAT` is damaged or the camera menu stayed open, gyro log and 3K 60p stay OFF, since you could not see or change them. The saved choices are kept for the next start.
- It does not load on top of single packs such as `bracket` or `jpegfix`. While the photo menu is open or a picture is being processed, it waits for a while.
- **If the camera misbehaves at start: switch off, take out the card and the battery, wait a minute and start without the card.**
- To stop using it, delete these files and take the battery out once more. Formatting the card deletes them too.

## Gyro log and full-frame 3K 60p (experimental)

> **Not tried on any camera yet.** Everything below comes from tests on an emulated CPU and an emulated camera, and from reports of the original authors. The gyro log is based on MIT code by wlxz-v and contributors (@yshui1), the 3K values on work by @Roadless; see `third_party/LICENSE.wlxz-v`.

Both rows need the SD card pack with `S9KVID.DAT`. They start OFF and are remembered on the card. Change them with the dial on P, A, S or M and the card light off; on Creative Video the camera does not let you. They act in video mode.

### Gyro log

Writes a `.JSONL` with gyro, stabiliser position and readout time beside each MOV clip. Open the clip in **Gyroflow (Omni) 1.3.0**, which picks up the file by itself; you still need a lens profile. According to the author, Gyroflow 1.6.3 rejects these files.

| Setting | Must be |
|---|---|
| SD card | **SDXC** (over 32 GB, exFAT). On smaller cards the camera refuses the file name |
| Rec. File Format | MOV |
| Rec Quality | 6K 3:2 (5952×3968) at 29.97p, 25p, 24.00p or 23.98p, or the 3K 60p below. Other modes get no file |
| E-Stabilization and Boost I.S. | **OFF** |
| Crop Zoom, Hybrid Zoom, Live Cropping, Segmented File Recording | OFF |
| Folder / File Settings | stock |
| Body stabilisation | ON or OFF, both are fine |

- **Before switching off or changing the card:** wait at least 10 s after the last clip, then until the card light has been off for 5 s. Clips that are not written yet lose their file. The help text on the camera is the short form of this rule. How long writing takes on a real camera is not known yet.
- The files are written only while nothing is being recorded and no photo is processed. Up to 8 clips, together 148 s, can wait. A longer clip gets a file for its first 148 s only.
- Do not take photos during a clip.

### Full-frame 3K 60p

The stock camera crops 4K 60p to APS-C. With this row ON, the entry `4K 60p 420/10-L` records 2976×1984 at 59.94p from the full sensor width instead. Only this entry changes, and only while it is selected in video mode; photos and all other modes use the stock values.

1. Set System Frequency to 59.94 Hz. With the dial on P, A, S or M, switch the row ON.
2. Turn the dial to Creative Video. Choose Rec. File Format MOV and Rec Quality `4K 60p 420/10-L`. The menu keeps its stock text.
3. Look at the live view. The whole 3:2 picture squeezed into 16:9 means it is on. The normal, cropped picture means it is not: **turn the dial to M, wait for the card light to go out, and turn it back once.**

- **After every start the dial has to be turned to video once.** So switch the camera on with the dial on a photo position, wait about 15 s if the battery was out, then turn it.
- Do not turn the dial or change the quality during a recording.
- **Photos.** Turn the dial to M before you switch the camera off. If it was switched off on 3K 60p, wait about 5 s after switching on before the first photo. Do not turn the dial during a long exposure. These are precautions until the camera tests have been done: with the 3K values in place, 16:9 and APS-C photos would get the wrong size.
- 4:2:2, MP4, 50 Hz and Live Cropping are not supported and stay stock. So does a clip started with REC on a photo position.
- Not examined: Pixel/Pixel (leave it off) and in-camera RAW Processing (only with the dial on a photo position).
- To stop using it, switch the row OFF or choose another quality.

### S9KVID.TXT

The camera shows no messages for these two rows. The reasons are in this file in the root of the card, for example:

```
S9KVID 1 stage=2 gyro=1 k60=1 applied=1 why=0 reselect=0 recset=0 mem=ok
clip=P1037704 result=0 frames=405 maxgap=2.0 ms=4004 drift=0 timing=estimated waiting=0 written=1 refused=0 missed=0
```

| Word | Meaning |
|---|---|
| `gyro`, `k60` | the two rows, 1 = ON |
| `applied` | 1 = full-frame 3K 60p is in place now |
| `why` | why it is not: 1 row OFF, 2 a photo was being processed, 3 Live Cropping is ON, 4 a camera value was unexpected (nothing was changed, row set to OFF), 5 a value was lost and stock restored, 6 already selected before, turn the dial once, 7 another mode or a photo position, 8 our code in memory was changed, see `mem=bad`. 0 with `applied=0` and `(not checked yet)`: just started |
| `reselect=1` | choose the quality again before recording |
| `recset` | how often dial or quality changed the mode during a recording |
| `mem=bad` | our code in memory was changed. **Stop testing**, take out the card and the battery. No more gyro files are written, and 3K 60p is not applied any more, even if you switch the row ON again |
| `freed=1` | something left over from switching off was cleared. Harmless; higher numbers after each switching off are normal too |
| `rounds`, `changed`, `rec`, `first` | only from the `--check` build: rounds of comparing the memory (must be above 0), changed places (**must be 0**), seconds of recording seen, first changed address |
| `clip`, `result` | the last finished clip. 0 = `.JSONL` written, otherwise a code below, with the reason in words |
| `waiting` | clips not written yet. `written`, `refused` and `missed` count since loading |
| `maxgap`, `drift`, `ms` | longest gap between two samples (ms, normally 2.0), clock error (µs), time from the end of the clip to the finished file |
| `cut=1`, `clamped`, `guessed=1` | memory was full, only the first part is logged; values out of range (faster than 134°/s); file number was guessed |
| `timing=estimated` | timing is calculated, not measured (next section) |

`result`: 1 mode not supported, 2 logging disabled for this mode in `video_profiles.json`, 3 start of the clip not seen or clip too short, 4 frame rate does not fit, 5 no stabiliser data, 6 samples missing or clock off, 7 no MOV with this number, 8 card error or not SDXC, 9 file number changed during the clip, 10 E-Stabilization, Boost, a video zoom or Live Cropping was on, 11 card full or writing failed, 12 another card, `S9KVID.TXT` was changed, or the camera was switched off before it had written that file for the first time. The limits behind 4 and 6 were chosen without a camera.

If the file is missing or old after a cold start, the video part was not loaded.

### Estimated timing and how to measure it

Gyroflow needs to know how long the sensor takes to read one picture and when the first picture was exposed:

| Mode | Readout | Start offset | Where from |
|---|---|---|---|
| 6K 29.97p | 25.0 ms | 17.5 ms | measured by the logger's author on one camera |
| 6K 23.98p | 25.0 ms | 17.5 ms | the same values; two clips in sync by eye, by the author |
| 6K 25p, 24.00p | 25.1 ms | 17.7 ms | **calculated** |
| 3K 59.94p | 12.4 ms | 11.0 ms | **calculated**; the offset may be wrong by 7 ms or more. The picture area is also unconfirmed: a clip by the patch's author hints at 2 % |

Clips with calculated timing may look out of sync in Gyroflow. Keep them; the `.JSONL` can be corrected later.

1. Switch Gyro Log ON. Body stabilisation, E-Stabilization and Boost all OFF, 18 mm, 1/250 s or faster, a distant still scene with detail from top to bottom and little sky.
2. Record two clips of 30 s: one swinging left and right, one swinging up and down, about once a second and 15–20° wide. Steady turning gives no result. For 3K 60p record the same two in 6K without touching the zoom; they show the picture area.
3. Copy each MOV with its `.JSONL` and run:
   ```sh
   uv run tools/measure_timing.py A.MOV B.MOV C.MOV D.MOV
   ```
   If the clips agree within 1 ms, run it again with `--write` to store the values in `build/video_profiles.json`.
4. Correct older clips with `uv run tools/fix_jsonl.py FOLDER` (`--dry-run` only shows the changes, `--undo` takes them back). Keep each `.JSONL.orig` beside its `.JSONL`.
5. For new clips run `python build/build_video.py` and copy the new `card/S9KVID.DAT`. This needs GNU binutils for aarch64; put their prefix in `CROSS`, for example `aarch64-linux-gnu-`.

The normal `S9KVID.DAT` is enough for this. There are two test builds, both need `--out DIR`: `--raw` also writes `.GCSV` and `.IBS`, which is only needed for a mode with `"jsonl": false`; `--check` records nothing and watches whether anything else uses the logger's memory.

## Undo

For stock behaviour alone, switch the items off and take one ordinary photo. To remove the menu as well, either:

- switch off and leave the battery out for at least a minute (easiest; with the SD card pack, first take the card out or delete `S9AUTO.BIN`, `S9KIT.DAT` and `S9KVID.DAT` from it), or
- **repeat steps 1–3 of First use** (needed after every reconnect, otherwise the computer does not find the camera), then run `uv run s9kit.py restore`. It takes up to two minutes; do not unplug meanwhile. This is refused while `S9KVID.DAT` is loaded: then take out the card and the battery instead.

## Checking the result

- **menu**: with all items off, find the five rows and take a normal picture. Take one single shot and one burst, wait for the card light to go out, and make sure the options can be changed; **if they never change, stop using it** and take the battery out. Then switch the camera off and on and look again. Rows that are gone after a longer time off are normal: load again. **If they are gone right after a quick off and on, stop using it** and take the battery out.
- **first shot after a change**: choose 14bit, touch nothing else, take one picture and check its bit depth. If it is still 12, switch Photo Style once and try again. The same applies to JPEG Table Fix.
- **bracket**: in A mode at a fixed aperture, shoot `3•1/3`. Shutter speeds should differ by 4×, for example 1/100, 1/400, 1/25. `3•2/3` gives 8×, `5•1/3` about 2.8× per step. Stay clear of the shutter speed limits.
- **14-bit**: `exiftool -BitsPerSample FILE.RW2` should print 14. If it prints 12, switch off and on once. Under flickering LED light at 1/2000 s, the number of bands should nearly double. Lightroom shows these files too bright, see [14-bit RAW in Lightroom](#14-bit-raw-in-lightroom).
- **jpegfix**: compare the same scene before and after for block artefacts.
- **gyro log**: a `.JSONL` with the name of the clip beside the MOV, `result=0` and `mem=ok` in `S9KVID.TXT`.
- **3K 60p**: the clip has 2976×1984 pixels at 59.94p. Then take a photo in 3:2, one in 16:9 and one in APS-C; sizes and picture must be as before.

If anything looks wrong, switch off and leave the battery out for at least a minute. With the SD card pack, take the card out as well.

## 14-bit RAW in Lightroom

Lightroom shows 14-bit files from the S9 about 2 stops too bright. The files are correct: they state 14 bits, black 512 and white 16383, and decoders that use these values show the right brightness. The stock S9 only writes 12-bit RAW, so Lightroom very likely uses fixed 12-bit levels for this model. That is an inference; its code is not public.

`uv run fix14.py FOLDER` makes copies in a folder `lr14` next to the originals, with the model name changed to DC-S5M2 (S5II), a model with native 14-bit RAW. 12-bit files are skipped. Image data, shooting data and lens correction data stay as they are. `--in-place` changes the originals, `--undo` takes that back.

- Lightroom then lists the S5II as the camera, and its colours for that model may differ slightly.
- Checked: one 14-bit file with its model name changed by exiftool opens normally in Lightroom. Files written by `fix14.py` decode to the same pixels as the originals, but have not been opened in Lightroom yet.
- A DNG made with dnglab 0.9.0 needs its white level corrected to 16383 and loses the lens correction data.
- For photos that should go straight into Lightroom, use 12bit.

## Safeguards

- Nothing is written unless model, version, four firmware check points and every old value match.
- The echo of each command is compared before Enter is sent, so a lost character cannot reach a wrong address.
- Every write is read back. A failure or Ctrl-C triggers an undo, and an incomplete undo is reported. After a pulled cable nothing can be undone on the spot; see [Undo](#undo).
- The menu is not loaded or removed while the camera shows its menu or is still processing pictures.
- Calibration and settings memory cannot be written, and there is no force option.
- 3K 60p: all 38 values are compared before the first one is written, and never while a photo is processed or a clip is recorded, nor after our own code was found changed. They are put back when the mode is left, or, if that happens during a recording, right after it. If the camera was switched off with them in place, they are checked again before the first frame.
- Gyro log: a clip that fails a check gets no `.JSONL`; the MOV is never touched.
- Restore records and the console log are kept in `state/`.

## What has been verified

- **On a real camera (one, reported by the owner):** the previous version with three rows: loading by the SD card pack, 14-bit RAW, Wide Bracketing, JPEG Table Fix.
- **Only on a computer:** everything new in this version: the menu with five rows, remembered settings, gyro log, full-frame 3K 60p, `S9KVID.TXT` and the timing tools.

| | Matches the 2.1 image | Original function executed | Whole firmware in emulator | Real-camera reports from other projects | This project on a real camera |
|---|---|---|---|---|---|
| camera menu | ✅ | ✅ equals stock when off and the matching single pack when on; for RAW, every partly written state equals stock | ✅ rows, switching, help, touch, My Menu, both languages and power off/on; touch was only tried on the three photo rows. Cannot produce photos | none | ✅ reported by the owner: loaded by the SD card pack, the three photo features work (previous version with three rows); no measurements recorded |
| bracket | ✅ | ✅ nine steps | ✅ all three steps chosen in the menu; the computed offsets are as designed | none | ✅ reported by the owner: works when switched on in the menu; shutter speeds of the frames not checked |
| jpegfix | ✅ | — | ✅ no errors; cannot produce photos | the luma table equals a published patch whose author reports success; the chroma order is our own | ✅ tables in the JPEG are in the corrected order |
| raw14 | ✅ | — | ✅ no errors; cannot produce photos | two authors report success, no public raw files | ✅ 14-bit files decode normally; bands on a flickering screen are 1.92× as dense as in a 12-bit shot at the same settings, matching the slower readout (52 / 27 ms = 1.93) |
| raw14auto | ✅ | ✅ selector, 20 mode values and every partly written state | ✅ no errors; drive modes chosen in the menu give the expected mode values; cannot produce photos | none | pending |
| SD card pack | ✅ | — | ✅ loads at a cold start, all 525 words compared; a test stub stands in for the base. Saving a changed setting to the card, reading it back at the next cold start, and changing one without a card all work. Damaged files, foreign values, repeated loading and undo were tested offline with stand-ins for the stock functions | none | ✅ reported by the owner: loads the menu with the real base, the three photo features work (previous version). The present version and remembered settings: pending |
| gyro log | ✅ | ✅ parts: file, text and quality functions; the `.JSONL` equals the author's PC version | ✅ loads at a cold start, the row can be switched and is saved; the camera's own file system wrote the file of a made-up clip correctly, under another name because the emulator's card is FAT32. No gyro, no recording there | the author reports clips in sync at 6K 29.97p and 23.98p, with his own loader | **nothing yet** |
| 3K 60p | ✅ | ✅ quality, Live Cropping, recording and photo size functions, together with the real card files | ✅ row and saved setting; all values change when the dial goes to video, and back again at M (the `4K 60p 420/10-L` quality was set directly for this, not chosen in the menu). Records nothing | the author reports a clip at 50p with a larger set of changes; we know of none at 59.94p | **nothing yet** |
| timing tools | — | — | — ; tested with generated clips only | none | **nothing yet** |
| loader | — | ✅ full load, status and restore against the original console code | fault tests on a simulated serial port; for the menu, a cut at every single write followed by restore | none | pending |

## Development

```sh
pip install pyserial                 # plus unicorn for the original-console and SD card pack tests, numpy and ffmpeg for the timing tools
tests/run.sh                         # or: tests/run.sh video60, for tests with that word in their name
```

The last line counts passed, skipped and failed tests. A skipped test was **not run**; the reason is beside it. For the comparison with the gyro author's own program, set `GYRO_REF` to a copy of [wlxz-v/lumix-s9-mod](https://github.com/wlxz-v/lumix-s9-mod).

`build/` regenerates and checks the packs from your own unpacked 2.1 partitions: set `S9_IMAGE_DIR` and run `build/build_packs.py`, `build/build_menu.py`, `build/build_card.py` and `build/build_video.py` (needs binutils for aarch64; after a menu change `card/` must be rebuilt), then `build/check_*.py` (see `build/image.py`). Without an image, `test_real_shell` is skipped. This repository contains no firmware and does not explain how to unpack it.

## Credits

- [wnanbei/lumix-s9](https://github.com/wnanbei/lumix-s9): the serial mode switch tool (MIT, in `third_party/`) and an independent reproduction of 14-bit RAW.
- [wlxz-v/lumix-s9-mod](https://github.com/wlxz-v/lumix-s9-mod) (MIT) and its contributor @blink1xxxx1: the 14-bit RAW locations and the original finding of the JPEG table defect; the gyro logger, its timing method and values (@yshui1); the 3K values (@Roadless). Licence in `third_party/LICENSE.wlxz-v`.
- [Hesperus Emulator](https://github.com/hesperus-project/hesperus-emulator): used to run the whole firmware on a computer.

## Licence

[MIT](LICENSE). Not affiliated with Panasonic; LUMIX is its trademark.
