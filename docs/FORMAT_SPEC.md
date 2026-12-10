# Technical Specification: Roland TR-8S (`.t8k`) & TR-6S (`.t6k`) Kit Files & USB SysEx

This document describes the binary file format and USB MIDI System Exclusive (SysEx) protocol used by the **Roland TR-8S** and **Roland TR-6S** Rhythm Performers.

---

## 1. The `.t8k` and `.t6k` Binary Container Format

All integers are **little-endian** (`<I`, `<H`, `<i2`). Both `.t8k` (TR-8S) and `.t6k` (TR-6S) share the exact same container layout, chunk structures, and `T8K ` 4-byte file magic.

### 1.1 File Header (`0x40` = 64 bytes)

| Offset | Size | Type | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | 4 B | ASCII | Magic string: `"T8K "` (`54 38 4B 20`) — used by **both** `.t8k` and `.t6k` |
| `0x04` | 4 B | `uint32` | Reserved (`0`) |
| `0x08` | 4 B | `uint32` | Number of chunks (`5`) |
| `0x0C` | 4 B | `uint32` | Reserved (`0`) |
| `0x10` | 16 B | ASCII | 16 ASCII spaces (`0x20 * 16`) |
| `0x20` | 12 B | Bytes | Device ID (12 bytes) |
| `0x2C` | 12 B | Bytes | Zeroes (`0x00 * 12`) |
| `0x38` | 4 B | `uint32` | **CRC-32** of all five 32-byte chunk headers concatenated |
| `0x3C` | 4 B | `uint32` | **CRC-32** of file header bytes `0x00..0x3B` (first 60 bytes) |

### 1.2 Chunk Header (`0x20` = 32 bytes per chunk)

Every top-level chunk (`NAME`, `KIT `, `TONE`, `PCMT`, `WAVE`) starts with a 32-byte header:

| Offset | Size | Type | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | 4 B | ASCII | 4-character Chunk Tag (`"NAME"`, `"KIT "`, `"TONE"`, `"PCMT"`, `"WAVE"`) |
| `0x04` | 4 B | `uint32` | Reserved (`0`) |
| `0x08` | 4 B | `uint32` | `body_size`: Length of chunk payload in bytes |
| `0x0C` | 4 B | `uint32` | Reserved (`0`) |
| `0x10` | 4 B | `uint32` | `item_count`: `1` for `NAME`/`KIT `; `N` (user sample count) for `TONE`/`PCMT`/`WAVE` |
| `0x14` | 4 B | `uint32` | `item_size`: `16` (`NAME`), `1312` (`KIT `), `36` (`TONE`), `64` (`PCMT`), `0` (`WAVE`) |
| `0x18` | 4 B | `uint32` | `body_crc`: **CRC-32** of chunk body (`0` for `WAVE`) |
| `0x1C` | 4 B | `uint32` | `header_crc`: **CRC-32** of bytes `0x00..0x1B` (first 28 bytes of chunk header) |

### 1.3 Chunk Payloads

1. **`NAME` (`16` bytes)**
   * ASCII kit name, space-padded (`0x20`) to 16 bytes.

2. **`KIT ` (`1,312` bytes)**
   * `0x000..0x00F` (16 B): ASCII kit name, space-padded to 16 bytes.
   * `0x02A..0x034` (11 B): Pad LED color indices (`0..11`).
   * `0x184` (`388`), stride `0x34` (`52` B per pad):
     * **TR-8S (`.t8k`)** populates **11 pads** (`i = 0..10`: `BD, SD, LT, MT, HT, RS, HC, CH, OH, CC, RC`).
     * **TR-6S (`.t6k`)** populates **6 pads** (`i = 0..5`: `BD, SD, LT, HC, CH, OH`; `i = 6..10` are zeroed).
     * Inside each 52-byte pad entry:
       * Bytes `0..1` (`uint16`): Tone ID (`0..521` = built-in ACB/FM/ROM tone; `0x0270 + k` = `624 + k` = `k`-th user sample in the kit).
       * Byte `4` (`uint8`): Must be `0x00` for user samples (`0xFF` on built-in ROM tones).
   * `0x3C0` (`960`), stride `0x20` (`32` B per pad): Extended per-pad parameters.

3. **`TONE` (`36 * N` bytes)**
   * One 36-byte record per user sample:
     * `0x00..0x0F` (16 B): Sample name (ASCII, space-padded to 16 bytes).
     * `0x10` (1 B): Sample Category (`0` = `IMPORT`, `1` = `BD`, `2` = `SD`, `3` = `TOM`, ..., `20` = `OTHERS`).
     * `0x11` (1 B): `0x02` (User Sample type flag).
     * `0x12..0x23` (18 B): Zeroes (`0x00 * 18`).

4. **`PCMT` (`64 * N` bytes)**
   * One 64-byte record per user sample (where `n` is the number of sample frames per channel):
     * `0x00` (`uint32`): Left/Mono start address `addr` in sample memory (starts at `0x00D00000`, increments by `block_size`).
     * `0x04` (`uint32`): Right-channel start address (`addr + n * 2` if stereo `ch == 2`, else `addr`).
     * `0x08` (`uint32`): Byte length per channel (`n * 2`).
     * `0x0C` (`uint32`): Start frame (`0`).
     * `0x10` (`uint32`): End frame (`n - 1`).
     * `0x14` (`uint32`): Loop end frame (`n - 1`).
     * `0x18` (`uint32`): Sample rate in Hz (`44100` or `22050`).
     * `0x1C` (`uint8`): Channels (`1` = Mono, `2` = Stereo).
     * `0x1D` (`uint8`): Format constant (`0x12`).
     * `0x1E..0x1F` (2 B): `0x0000`.
     * `0x20..0x2B` (12 B): Device ID (12 bytes).
     * `0x2C..0x3F` (20 B): Zeroes (`0x00 * 20`).

5. **`WAVE` (`N` sequential `SMPL` records)**
   * Each `SMPL` record has a **16-byte header** followed by **128 KB-aligned (`0x20000`) planar 16-bit PCM audio**:
     * `0x00..0x03` (4 B): Magic `"SMPL"` (`53 4D 50 4C`).
     * `0x04..0x07` (`uint32`): `block_size` (multiple of `0x20000` = 131,072 bytes).
     * `0x08..0x0B` (`uint32`): **CRC-32** of the `block_size` bytes of zero-padded PCM audio.
     * `0x0C..0x0F` (`uint32`): **CRC-32** of header bytes `0x00..0x0B`.
     * `0x10 .. 0x10 + block_size`: 16-bit signed little-endian PCM (`int16`).
       * **Planar Stereo:** For 2-channel stereo samples, all Left channel `int16` samples come first, followed immediately by all Right channel `int16` samples, then zero-padding up to `block_size`.

---

## 2. USB MIDI System Exclusive (SysEx) Protocol

```
F0 41 <dev> <model_id (4B)> <cmd> <address (4B)> <data...> <checksum> F7
```

* **Manufacturer ID:** `0x41` (Roland)
* **Device ID (`<dev>`):** `0x10` (corresponds to `UTILITY > MIDI > Device ID = 17`, factory default)
* **Model ID (`<model_id>`):**
  * **Roland TR-8S:** `00 00 00 45`
  * **Roland TR-6S:** `00 00 00 6D`
* **Command (`<cmd>`):** `0x11` (`RQ1` Data Request) or `0x12` (`DT1` Data Set)
* **Checksum:** `(128 - (sum(address + data) % 128)) % 128`
* **Binary Payload Packing:** 7-bit packed (`7` 8-bit bytes are transmitted as `8` 7-bit MIDI bytes, where the first byte holds the MSBs of the following 7 bytes).

---

## 3. Pattern Container Format (`.t8p` & `.t6p`)

Pattern files use the same 64-byte file header and 32-byte CRC-32-protected chunk headers as kit files, with magic `"T8P "` (`54 38 50 20`). The writer emits four chunks; readers also accept files without the optional `MOTN` chunk:

1. **`NAME` (`16` bytes):** ASCII pattern name, space-padded.
2. **`PTN ` (`64` bytes):**
   * `0x00..0x0F` (16 B): Pattern name (ASCII).
   * `0x10..0x11` (`uint16`): `bpm * 10` (200..3000 for 20.0–300.0 BPM).
   * `0x12` (`uint8`): `shuffle + 50` (0..100 for -50..+50).
   * `0x13` (`uint8`): Associated kit slot (`0..127`).
   * `0x14` (`uint8`): Variation count (`8` for `A..H`).
   * `0x15` (`uint8`): Machine flag (`8` = TR-8S, `6` = TR-6S).
   * `0x18..0x1F` (`8 x uint8`): Step length (`1..32`) per variation `A..H`.
3. **`STEP` (`8 * pad_count * 32 * 4` bytes):**
   * One 4-byte record per step: flags (`bit0=trigger`, `bit1=accent`, `bit2=flam`), velocity (`0..127`), sub-step (`0..3`), and probability (`0..100`).
4. **`MOTN` (`8 * pad_count * 32 * 3` bytes):**
   * Three signed 8-bit values per step: Tune, Decay, and Ctrl motion. `-1` means no recorded value; `0..127` is the recorded value.

The current desktop pattern editor shows a 16-step grid and edits trigger state, name, BPM, variation, and length. The file format and reader/writer support up to 32 steps per variation and preserve the `MOTN` data; motion values are not currently editable in the GUI.
