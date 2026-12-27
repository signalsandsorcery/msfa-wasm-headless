# MSFA Headless WebAssembly FM Engine

A headless (zero-UI, zero-JNI, zero-Java) WebAssembly port of Google's
[`music-synthesizer-for-android`](https://github.com/google/music-synthesizer-for-android)
6-operator FM C++ synthesis engine (`Dx7Note`, `FmCore`, `FmOpKernel`, `Env`, `PitchEnv`,
`Lfo`, `Controllers`), maintained by Signals & Sorcery behind `WEB_INSTRUMENT_ABI_V1`
(`0x46574901`).

> **License & Attribution (Apache License 2.0 §4).**
> Original FM synthesis core Copyright 2012–2016 Google Inc. (`music-synthesizer-for-android`,
> authored by Raph Levien and contributors), licensed under the **Apache License, Version 2.0**
> (see [`COPYING`](../COPYING) and [`NOTICE`](../NOTICE)).
> Headless WebAssembly C ABI wrapper, 16-voice polyphonic voice allocator, AudioWorklet
> module, and clean-room programmatic FM patch generator Copyright 2026 Signals & Sorcery
> contributors, distributed under the **Apache License, Version 2.0**.
>
> **Trademark Disclaimer.** DX7 is a trademark of Yamaha Corporation; independent FM
> synthesis engine not affiliated with or endorsed by Google or Yamaha.

## Build & Verify

```bash
source /path/to/emsdk/emsdk_env.sh
./scripts/build-wasm.sh
python3 scripts/build_preset_manifest.py
node scripts/smoke-test-wasm.mjs
```

Build outputs in `build-wasm/wasm/`:
- `msfa_headless.wasm` — Pure C++ 6-operator FM synthesis module (fixed 16 MB heap, `ALLOW_MEMORY_GROWTH=0`, SIMD128 enabled).
- `msfa_headless.mjs` — ES module factory (`createMsfaHeadless`).
- `msfa_headless.worklet.mjs` — `AudioWorkletGlobalScope` registration under `globalThis.webInstruments["msfa-dx7-wasm"]`.

## Supported Preset Formats (`wasm_synth_load_preset`)

`wasm_synth_load_preset(handle, bytes, len)` accepts:
1. **155-byte unpacked single voice (VCED)** (or 156 bytes including the 6-bit operator enable mask; also accepts 163-byte single-voice VCED SysEx `F0 43 0s 00 01 1B ... F7`).
2. **128-byte packed single voice (VMEM)**.
3. **4,104-byte standard 32-voice `.syx` SysEx cartridge** (`F0 43 0s 09 20 00 <4096 bytes> <checksum> F7`) or **4,096-byte raw 32-voice VMEM bank**:
   - Selects voice `0` by default and caches all 32 voices so MIDI Program Change (`0xC0`, `0..31`) switches voices immediately.
   - Optional voice-index header prefixes before a 4,104-byte `.syx` (or 4,096-byte bank):
     - 8-byte `"DX7V"` + `uint32_le` voice index (`0..31`)
     - 4-byte `"DX7"` + `uint8` voice index (`0..31`)
     - 1-byte `uint8` voice index (`0..31`) before `0xF0 0x43 ...`
4. Any of the above wrapped in a 60-byte VST2 `.fxp` chunk header (`CcnK` / `FPCh`).

## `WEB_INSTRUMENT_ABI_V1` Exports

| Export | Signature | Description |
|---|---|---|
| `wasm_synth_get_block_size` | `() -> i32` | Returns `64` (2 calls per 128-frame Web Audio quantum). |
| `wasm_synth_create` | `(sample_rate: f32) -> handle` | Creates a 16-voice polyphonic FM instance. |
| `wasm_synth_destroy` | `(handle)` | Destroys the instance. |
| `wasm_synth_stage_asset` | `(rel_path, bytes, len) -> i32` | Validates safe relative path and stages asset bytes. |
| `wasm_synth_refresh_assets` | `(handle)` | Asset refresh hook (no-op for pure FM). |
| `wasm_synth_set_polyphony` | `(handle, voices)` | Sets voice limit (`1..16`, default `16`). |
| `wasm_synth_load_preset` | `(handle, bytes, len) -> i32` | Loads 155B unpacked, 128B packed, or 4104B `.syx` preset. |
| `wasm_synth_midi_event` | `(handle, status, d1, d2)` | Delivers Note On/Off, CC (7/10/11/64/120/123), PC, Pitch Bend. |
| `wasm_synth_process_32` | `(handle, out_l, out_r)` | Renders 64 stereo `f32` frames into module memory. |
| `wasm_synth_last_error` | `() -> ptr` | Last error message, or `""`. |
| `wasm_synth_source_info` | `() -> ptr` | `"Apache-2.0 https://github.com/signalsandsorcery/msfa-wasm-headless <commit>"`. |

## Clean-Room Preset Library

`scripts/build_preset_manifest.py` programmatically synthesizes **48 original 155-byte FM patches**
from mathematical carrier/modulator ratios and envelope curves across all 32 classic 6-operator
algorithms (zero third-party or 1983 factory ROM data), organized into:
- `E. Pianos` → `keys`
- `FM Basses` → `bass`
- `Bells & Mallets` → `pluck`
- `FM Brass` → `brass`
- `Pads & Strings` → `pad`
- `FM Leads` → `lead`
- `Plucks & Clavs` → `arp`
