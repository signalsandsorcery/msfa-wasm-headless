// MSFA Headless WebAssembly FM engine: AudioWorklet registration (Apache-2.0)
// Copyright 2026 Signals & Sorcery contributors.
// Derived from music-synthesizer-for-android (Copyright 2012-2016 Google Inc., Apache-2.0).
// DX7 is a trademark of Yamaha Corporation; independent FM synthesis engine
// not affiliated with or endorsed by Google or Yamaha.
//
// Load this with audioWorklet.addModule() before the host's processor module.
// Registers the Emscripten factory in globalThis.webInstruments["msfa-dx7-wasm"].
import createMsfaHeadless from "./msfa_headless.mjs";

if (typeof globalThis.performance === "undefined" || typeof globalThis.performance?.now !== "function") {
  const start = Date.now();
  Object.defineProperty(globalThis, "performance", {
    value: { now: () => Date.now() - start, timeOrigin: start },
    configurable: true,
    writable: true,
  });
}
if (typeof globalThis.crypto?.getRandomValues !== "function") {
  Object.defineProperty(globalThis, "crypto", {
    value: {
      getRandomValues(view) {
        const bytes = new Uint8Array(view.buffer, view.byteOffset, view.byteLength);
        for (let i = 0; i < bytes.length; i++) bytes[i] = (Math.random() * 256) | 0;
        return view;
      },
    },
    configurable: true,
    writable: true,
  });
}

const registry = (globalThis.webInstruments ??= {});
registry["msfa-dx7-wasm"] = {
  abi: 0x46574901, // WEB_INSTRUMENT_ABI_V1
  kind: "emscripten",
  license: "Apache-2.0",
  create: createMsfaHeadless,
};
