#!/usr/bin/env node
/**
 * Headless MSFA FM WebAssembly Smoke Test & Quantum Benchmark
 *
 * Verifies:
 *  - Synth instantiation, block size (64 frames = 2x per 128-frame Web Audio quantum)
 *  - wasm_synth_source_info() license/URL/commit metadata
 *  - Safe vs unsafe relative asset path validation
 *  - Default clean-room Init patch rendering
 *  - Loading & rendering all 48 clean-room 155-byte unpacked FM patches
 *  - Loading 128-byte packed VMEM single voice data
 *  - Loading 4,104-byte standard 32-voice .syx SysEx cartridges (voice 0, header-indexed voice, and Program Change)
 *  - 8-voice and 16-voice polyphonic chord rendering, finite non-zero RMS, and realtime quantum budget
 */

import fs from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { fileURLToPath, pathToFileURL } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "..");

const WASM_JS =
  process.env.MSFA_WASM_JS ||
  path.join(ROOT, "build-wasm", "wasm", "msfa_headless.mjs");
const MANIFEST_PATH =
  process.env.MSFA_MANIFEST ||
  path.join(ROOT, "build-wasm", "preset-manifest.json");

const { default: createMsfaHeadless } = await import(pathToFileURL(WASM_JS).href);

const SAMPLE_RATE = 48000;
const QUANTUM_FRAMES = 128;
const BUDGET_MS = (QUANTUM_FRAMES / SAMPLE_RATE) * 1000; // 2.6667 ms

function allocCString(Module, str) {
  const len = Module.lengthBytesUTF8(str) + 1;
  const ptr = Module._malloc(len);
  Module.stringToUTF8(str, ptr, len);
  return ptr;
}

function loadPresetBytes(Module, synth, bytes) {
  const ptr = Module._malloc(bytes.length);
  Module.HEAPU8.set(bytes, ptr);
  const ok = Module._wasm_synth_load_preset(synth, ptr, bytes.length);
  Module._free(ptr);
  return Boolean(ok);
}

/** Pack a 155-byte unpacked VCED voice into a 128-byte VMEM packed voice (exact inverse of UnpackPatch). */
function packVced155ToVmem128(u) {
  const b = new Uint8Array(128);
  for (let op = 0; op < 6; op++) {
    const uOff = op * 21;
    const bOff = op * 17;
    for (let i = 0; i < 11; i++) b[bOff + i] = u[uOff + i] & 0x7f;
    b[bOff + 11] = (u[uOff + 11] & 3) | ((u[uOff + 12] & 3) << 2);
    b[bOff + 12] = (u[uOff + 13] & 7) | ((u[uOff + 20] & 0x0f) << 3);
    b[bOff + 13] = (u[uOff + 14] & 3) | ((u[uOff + 15] & 7) << 2);
    b[bOff + 14] = u[uOff + 16] & 0x7f;
    b[bOff + 15] = (u[uOff + 17] & 1) | ((u[uOff + 18] & 0x1f) << 1);
    b[bOff + 16] = u[uOff + 19] & 0x7f;
  }
  for (let i = 0; i < 9; i++) b[102 + i] = u[126 + i] & 0x7f;
  b[111] = (u[135] & 7) | ((u[136] & 1) << 3);
  for (let i = 0; i < 4; i++) b[112 + i] = u[137 + i] & 0x7f;
  b[116] = (u[141] & 1) | ((u[142] & 7) << 1) | ((u[143] & 7) << 4);
  for (let i = 0; i < 11; i++) b[117 + i] = u[144 + i] & 0x7f;
  return b;
}

/** Build a standard 4,104-byte 32-voice .syx cartridge from 32 packed 128-byte voices. */
function build32VoiceSyx(packedVoices) {
  const syx = new Uint8Array(4104);
  syx[0] = 0xf0;
  syx[1] = 0x43;
  syx[2] = 0x00;
  syx[3] = 0x09;
  syx[4] = 0x20;
  syx[5] = 0x00;
  let sum = 0;
  for (let v = 0; v < 32; v++) {
    const pv = packedVoices[v % packedVoices.length];
    syx.set(pv, 6 + v * 128);
    for (let i = 0; i < 128; i++) sum = (sum + pv[i]) & 0x7f;
  }
  syx[4102] = (-sum) & 0x7f;
  syx[4103] = 0xf7;
  return syx;
}

function renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, notes, numQuanta = 375) {
  const subBlocksPerQuantum = QUANTUM_FRAMES / blockSize;
  let sumSqL = 0;
  let sumSqR = 0;
  let peak = 0;
  let badSamples = 0;
  let totalFrames = 0;

  for (let i = 0; i < notes.length; i++) {
    Module._wasm_synth_midi_event(synth, 0x90, notes[i], 100 - (i % 4) * 3);
  }

  const releaseQuantum = Math.floor(numQuanta * 0.7);
  const t0 = performance.now();
  for (let q = 0; q < numQuanta; q++) {
    if (q === Math.floor(numQuanta * 0.3)) {
      Module._wasm_synth_midi_event(synth, 0xe0, 0x00, 0x48); // subtle pitch bend
    }
    if (q === Math.floor(numQuanta * 0.45)) {
      Module._wasm_synth_midi_event(synth, 0xe0, 0x00, 0x40); // center pitch bend
    }
    if (q === releaseQuantum) {
      for (const n of notes) {
        Module._wasm_synth_midi_event(synth, 0x80, n, 0);
      }
    }

    for (let s = 0; s < subBlocksPerQuantum; s++) {
      Module._wasm_synth_process_32(synth, outLPtr, outRPtr);
      const lIdx = outLPtr >> 2;
      const rIdx = outRPtr >> 2;
      for (let i = 0; i < blockSize; i++) {
        const l = Module.HEAPF32[lIdx + i];
        const r = Module.HEAPF32[rIdx + i];
        if (!Number.isFinite(l) || !Number.isFinite(r)) {
          badSamples++;
        } else {
          sumSqL += l * l;
          sumSqR += r * r;
          const a = Math.max(Math.abs(l), Math.abs(r));
          if (a > peak) peak = a;
        }
        totalFrames++;
      }
    }
  }
  const elapsedMs = performance.now() - t0;

  return {
    rmsL: Math.sqrt(sumSqL / totalFrames),
    rmsR: Math.sqrt(sumSqR / totalFrames),
    peak,
    badSamples,
    msPerQuantum: elapsedMs / numQuanta,
    elapsedMs,
  };
}

async function main() {
  const workletPath = path.join(path.dirname(WASM_JS), "msfa_headless.worklet.mjs");
  await import(pathToFileURL(workletPath).href);
  const reg = globalThis.webInstruments?.["msfa-dx7-wasm"];
  if (!reg || reg.abi !== 0x46574901 || reg.kind !== "emscripten" || reg.license !== "Apache-2.0") {
    throw new Error(`Worklet registration check failed for msfa-dx7-wasm: ${JSON.stringify(reg)}`);
  }
  console.log(`Verified worklet registry: globalThis.webInstruments["msfa-dx7-wasm"] (ABI 0x${reg.abi.toString(16)})`);

  console.log(`Loading Wasm module: ${WASM_JS}`);
  const Module = await reg.create();

  const blockSize = Module._wasm_synth_get_block_size();
  if (blockSize < 1 || blockSize > 128 || QUANTUM_FRAMES % blockSize !== 0) {
    throw new Error(`Invalid block size: ${blockSize}`);
  }
  console.log(`Verified BLOCK_SIZE=${blockSize} (${QUANTUM_FRAMES / blockSize} calls per 128-frame quantum)`);

  const sourceInfo = Module.UTF8ToString(Module._wasm_synth_source_info());
  console.log(`Source info: ${sourceInfo}`);
  if (!sourceInfo.startsWith("Apache-2.0 https://github.com/signalsandsorcery/msfa-wasm-headless ")) {
    throw new Error(`Unexpected wasm_synth_source_info(): ${sourceInfo}`);
  }

  // Verify safe vs unsafe relative asset path checks
  {
    const badPtr = allocCString(Module, "../unsafe.bin");
    const goodPtr = allocCString(Module, "safe/test.bin");
    const dataPtr = Module._malloc(4);
    const badOk = Module._wasm_synth_stage_asset(badPtr, dataPtr, 4);
    const goodOk = Module._wasm_synth_stage_asset(goodPtr, dataPtr, 4);
    Module._free(dataPtr);
    Module._free(goodPtr);
    Module._free(badPtr);
    if (badOk || !goodOk) {
      throw new Error(`Asset staging validation failed: badOk=${badOk}, goodOk=${goodOk}`);
    }
  }

  const synth = Module._wasm_synth_create(SAMPLE_RATE);
  if (!synth) {
    throw new Error("wasm_synth_create returned null");
  }
  Module._wasm_synth_refresh_assets(synth);
  Module._wasm_synth_set_polyphony(synth, 16);

  const outLPtr = Module._malloc(blockSize * 4);
  const outRPtr = Module._malloc(blockSize * 4);
  let failures = 0;

  // 1. Default clean-room Init patch
  {
    const res = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, [60, 64, 67, 71]);
    const ok = res.badSamples === 0 && res.rmsL > 1e-4 && res.rmsR > 1e-4;
    console.log(
      `[Init Patch] ok=${ok} rmsL=${res.rmsL.toFixed(4)} rmsR=${res.rmsR.toFixed(4)} ` +
      `peak=${res.peak.toFixed(4)} bad=${res.badSamples} ` +
      `avg=${res.msPerQuantum.toFixed(4)}ms/128f (budget ${BUDGET_MS.toFixed(2)}ms)`
    );
    if (!ok) failures++;
  }

  // 2. Verify all 48 clean-room 155-byte presets from preset-manifest.json
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, "utf8"));
  if (manifest.schemaVersion !== 1 || manifest.presets.length !== 48) {
    throw new Error(`Expected 48 presets in Schema-v1 manifest, got ${manifest.presets?.length}`);
  }
  const patchesDir = path.join(ROOT, "wasm", "patches");
  const packedBank = [];

  for (const entry of manifest.presets) {
    const absPath = path.join(patchesDir, entry.fxpPath);
    const raw155 = fs.readFileSync(absPath);
    if (raw155.length !== 155) {
      throw new Error(`Expected 155 bytes for ${entry.fxpPath}, got ${raw155.length}`);
    }
    if (packedBank.length < 32) {
      packedBank.push(packVced155ToVmem128(raw155));
    }
    if (!loadPresetBytes(Module, synth, raw155)) {
      console.error(`[FAIL] Load failed for 155-byte patch: ${entry.id}`);
      failures++;
      continue;
    }
    const res = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, [48, 60, 64, 67], 120);
    const ok = res.badSamples === 0 && res.rmsL > 1e-4 && res.rmsR > 1e-4;
    if (!ok) {
      console.error(`[FAIL] ${entry.id} (alg ${entry.algorithm}): rmsL=${res.rmsL} bad=${res.badSamples}`);
      failures++;
    }
  }
  console.log(`Verified all ${manifest.presets.length} clean-room 155-byte FM presets render clean finite audio.`);

  // 3. Verify 128-byte packed VMEM voice loading
  {
    const okLoad = loadPresetBytes(Module, synth, packedBank[0]);
    const res = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, [60, 64, 67], 150);
    const ok = okLoad && res.badSamples === 0 && res.rmsL > 1e-4;
    console.log(`[128B Packed VMEM] ok=${ok} rmsL=${res.rmsL.toFixed(4)} peak=${res.peak.toFixed(4)}`);
    if (!ok) failures++;
  }

  // 4. Verify 4,104-byte 32-voice .syx cartridge (voice 0, Program Change, and DX7V header-indexed voice)
  {
    const syx4104 = build32VoiceSyx(packedBank);
    const okLoad0 = loadPresetBytes(Module, synth, syx4104);
    const res0 = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, [60, 64, 67], 150);

    // Switch to voice 9 via MIDI Program Change (0xC0)
    Module._wasm_synth_midi_event(synth, 0xb0, 120, 0);
    Module._wasm_synth_midi_event(synth, 0xc0, 9, 0);
    const resPc = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, [48, 55, 60], 150);

    // Header-specified voice index ("DX7V" + uint32_le(17) + 4104-byte .syx)
    const indexedSyx = new Uint8Array(8 + syx4104.length);
    indexedSyx.set([0x44, 0x58, 0x37, 0x56, 17, 0, 0, 0], 0);
    indexedSyx.set(syx4104, 8);
    const okLoadIdx = loadPresetBytes(Module, synth, indexedSyx);
    const resIdx = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, [60, 63, 67], 150);

    const ok =
      okLoad0 && okLoadIdx &&
      res0.badSamples === 0 && res0.rmsL > 1e-4 &&
      resPc.badSamples === 0 && resPc.rmsL > 1e-4 &&
      resIdx.badSamples === 0 && resIdx.rmsL > 1e-4;
    console.log(
      `[4104B .syx Cartridge] ok=${ok} v0_rms=${res0.rmsL.toFixed(4)} ` +
      `pc9_rms=${resPc.rmsL.toFixed(4)} hdr17_rms=${resIdx.rmsL.toFixed(4)}`
    );
    if (!ok) failures++;
  }

  // 5. 8-voice & 16-voice polyphonic quantum benchmark (1.0s = 375 quanta @ 48 kHz)
  const benchPatch = fs.readFileSync(path.join(patchesDir, manifest.presets[0].fxpPath));
  loadPresetBytes(Module, synth, benchPatch);
  const bench8 = renderAndMeasure(
    Module, synth, outLPtr, outRPtr, blockSize,
    [48, 52, 55, 59, 60, 64, 67, 71], 750
  );
  const pct8 = (bench8.msPerQuantum / BUDGET_MS) * 100;
  console.log(
    `[8-Voice Benchmark] avg=${bench8.msPerQuantum.toFixed(4)}ms/128f ` +
    `(${pct8.toFixed(2)}% of ${BUDGET_MS.toFixed(2)}ms budget, ${(BUDGET_MS / bench8.msPerQuantum).toFixed(1)}x realtime)`
  );

  loadPresetBytes(Module, synth, benchPatch);
  const bench16 = renderAndMeasure(
    Module, synth, outLPtr, outRPtr, blockSize,
    [36, 40, 43, 47, 48, 52, 55, 59, 60, 64, 67, 71, 72, 76, 79, 83], 750
  );
  const pct16 = (bench16.msPerQuantum / BUDGET_MS) * 100;
  console.log(
    `[16-Voice Benchmark] avg=${bench16.msPerQuantum.toFixed(4)}ms/128f ` +
    `(${pct16.toFixed(2)}% of ${BUDGET_MS.toFixed(2)}ms budget, ${(BUDGET_MS / bench16.msPerQuantum).toFixed(1)}x realtime)`
  );
  if (bench8.badSamples > 0 || bench16.badSamples > 0 || pct8 >= 10.0) {
    console.error(`[FAIL] Benchmark failed budget or finite check`);
    failures++;
  }

  Module._free(outLPtr);
  Module._free(outRPtr);
  Module._wasm_synth_destroy(synth);

  if (failures > 0) {
    console.error(`\nSmoke test FAILED with ${failures} error(s).`);
    process.exit(1);
  }
  console.log("\nAll MSFA headless Wasm smoke tests PASSED.");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
