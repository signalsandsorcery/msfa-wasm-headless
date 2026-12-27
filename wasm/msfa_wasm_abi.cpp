/*
 * MSFA Headless WebAssembly C ABI Wrapper (WEB_INSTRUMENT_ABI_V1)
 *
 * Derived from music-synthesizer-for-android (https://github.com/google/music-synthesizer-for-android)
 * Copyright 2012-2016 Google Inc. (Raph Levien and contributors)
 * Copyright 2026 Signals & Sorcery contributors
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *
 * DX7 is a trademark of Yamaha Corporation; independent FM synthesis engine
 * not affiliated with or endorsed by Google or Yamaha.
 */

#include <algorithm>
#include <array>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

#include "synth.h"
#include "aligned_buf.h"
#include "controllers.h"
#include "dx7note.h"
#include "exp2.h"
#include "freqlut.h"
#include "lfo.h"
#include "log2.h"
#include "patch.h"
#include "pitchenv.h"
#include "sin.h"

#ifdef __EMSCRIPTEN__
#include <emscripten/emscripten.h>
#define WASM_EXPORT EMSCRIPTEN_KEEPALIVE

// clang-format off
EM_JS(void, msfa_wasm_fill_random, (unsigned char *buf, int len), {
    const view = HEAPU8.subarray(buf, buf + len);
    const c = globalThis.crypto;
    if (c && typeof c.getRandomValues === "function") {
        try { c.getRandomValues(view); return; } catch (e) {}
    }
    for (let i = 0; i < len; i++) view[i] = (Math.random() * 256) | 0;
});
// clang-format on

extern "C" int getentropy(void *buffer, size_t length)
{
    if (length > 256)
    {
        errno = EIO;
        return -1;
    }
    msfa_wasm_fill_random(static_cast<unsigned char *>(buffer), static_cast<int>(length));
    return 0;
}
#else
#define WASM_EXPORT
#endif

namespace
{

constexpr int kMaxVoices = 16;
constexpr int kDefaultVoices = 16;
constexpr int kBlockSize = N; // 64 frames (native MSFA control-rate quantum, 2x per 128-frame Web Audio block)
constexpr int kBankVoices = 32;
constexpr int kPackedVoiceSize = 128;
constexpr int kUnpackedVoiceSize = 155;
constexpr int kInternalPatchSize = 156;
constexpr int kVcedSysexSize = 163;
constexpr int kRawBankSize = 4096;
constexpr int kSysexCartridgeSize = 4104;

// MSFA Q24 fixed-point audio normalization: in SynthUnit, `(val >> 4)` clips at +-(1 << 24),
// making (1 << 28) full-scale +-1.0f while leaving clean polyphonic headroom.
constexpr float kSampleScale = 1.0f / static_cast<float>(1 << 28);

bool gTablesInitialized = false;
double gLastSampleRate = 0.0;
std::string gLastError;
std::unordered_map<std::string, std::vector<uint8_t>> gStagedAssets;

template <typename F, typename R> R guarded(R onFailure, F &&fn)
{
    try
    {
        gLastError.clear();
        return fn();
    }
    catch (const std::exception &e)
    {
        gLastError = e.what();
    }
    catch (...)
    {
        gLastError = "unknown C++ exception";
    }
    return onFailure;
}

bool isSafeRelativePath(const char *rel_path)
{
    if (!rel_path || rel_path[0] == '\0')
    {
        return false;
    }
    if (rel_path[0] == '/' || rel_path[0] == '\\')
    {
        return false;
    }
    std::string p(rel_path);
    if (p.find("..") != std::string::npos)
    {
        return false;
    }
    return true;
}

inline char clampByte(int v, int lo, int hi)
{
    if (v < lo)
    {
        return static_cast<char>(lo);
    }
    if (v > hi)
    {
        return static_cast<char>(hi);
    }
    return static_cast<char>(v);
}

// Clamp every VCED parameter in an unpacked 156-byte patch to valid hardware ranges so
// table lookups in Dx7Note, Env, PitchEnv, FmCore, and Lfo are guaranteed in-bounds.
void sanitizeUnpackedPatch(char patch[kInternalPatchSize])
{
    for (int op = 0; op < 6; ++op)
    {
        const int off = op * 21;
        for (int i = 0; i < 11; ++i)
        {
            patch[off + i] = clampByte(static_cast<uint8_t>(patch[off + i]), 0, 99);
        }
        patch[off + 11] = clampByte(static_cast<uint8_t>(patch[off + 11]), 0, 3);  // left curve
        patch[off + 12] = clampByte(static_cast<uint8_t>(patch[off + 12]), 0, 3);  // right curve
        patch[off + 13] = clampByte(static_cast<uint8_t>(patch[off + 13]), 0, 7);  // rate scaling
        patch[off + 14] = clampByte(static_cast<uint8_t>(patch[off + 14]), 0, 3);  // amp mod sens
        patch[off + 15] = clampByte(static_cast<uint8_t>(patch[off + 15]), 0, 7);  // key vel sens
        patch[off + 16] = clampByte(static_cast<uint8_t>(patch[off + 16]), 0, 99); // output level
        patch[off + 17] = clampByte(static_cast<uint8_t>(patch[off + 17]), 0, 1);  // osc mode
        patch[off + 18] = clampByte(static_cast<uint8_t>(patch[off + 18]), 0, 31); // freq coarse
        patch[off + 19] = clampByte(static_cast<uint8_t>(patch[off + 19]), 0, 99); // freq fine
        patch[off + 20] = clampByte(static_cast<uint8_t>(patch[off + 20]), 0, 14); // detune
    }

    for (int i = 126; i < 134; ++i)
    {
        patch[i] = clampByte(static_cast<uint8_t>(patch[i]), 0, 99); // pitch EG R1..R4, L1..L4
    }
    patch[134] = clampByte(static_cast<uint8_t>(patch[134]), 0, 31); // algorithm 0..31
    patch[135] = clampByte(static_cast<uint8_t>(patch[135]), 0, 7);  // feedback 0..7
    patch[136] = clampByte(static_cast<uint8_t>(patch[136]), 0, 1);  // osc key sync
    patch[137] = clampByte(static_cast<uint8_t>(patch[137]), 0, 99); // LFO speed
    patch[138] = clampByte(static_cast<uint8_t>(patch[138]), 0, 99); // LFO delay
    patch[139] = clampByte(static_cast<uint8_t>(patch[139]), 0, 99); // LFO PMD
    patch[140] = clampByte(static_cast<uint8_t>(patch[140]), 0, 99); // LFO AMD
    patch[141] = clampByte(static_cast<uint8_t>(patch[141]), 0, 1);  // LFO key sync
    patch[142] = clampByte(static_cast<uint8_t>(patch[142]), 0, 5);  // LFO waveform
    patch[143] = clampByte(static_cast<uint8_t>(patch[143]), 0, 7);  // LFO pitch mod sens
    patch[144] = clampByte(static_cast<uint8_t>(patch[144]), 0, 48); // transpose (24 = C3)

    for (int i = 145; i < 155; ++i)
    {
        uint8_t ch = static_cast<uint8_t>(patch[i]);
        if (ch < 32 || ch > 126)
        {
            patch[i] = ' ';
        }
    }

    const uint8_t mask = static_cast<uint8_t>(patch[155]) & 0x3F;
    patch[155] = static_cast<char>(mask == 0 ? 0x3F : mask);
}

// Build a clean-room default 2-stack FM init patch (Algorithm 5: three 2-op pairs)
// so a freshly created instance renders a pleasant musical FM tone out of the box.
void buildCleanInitPatch(char patch[kInternalPatchSize])
{
    std::memset(patch, 0, kInternalPatchSize);

    auto setOp = [&](int op, int r1, int r2, int r3, int r4, int l1, int l2, int l3, int l4,
                     int rateScale, int velSens, int outLevel, int coarse, int fine, int detune) {
        const int off = op * 21;
        patch[off + 0] = static_cast<char>(r1);
        patch[off + 1] = static_cast<char>(r2);
        patch[off + 2] = static_cast<char>(r3);
        patch[off + 3] = static_cast<char>(r4);
        patch[off + 4] = static_cast<char>(l1);
        patch[off + 5] = static_cast<char>(l2);
        patch[off + 6] = static_cast<char>(l3);
        patch[off + 7] = static_cast<char>(l4);
        patch[off + 8] = 39; // C3 break point
        patch[off + 13] = static_cast<char>(rateScale);
        patch[off + 15] = static_cast<char>(velSens);
        patch[off + 16] = static_cast<char>(outLevel);
        patch[off + 17] = 0; // ratio mode
        patch[off + 18] = static_cast<char>(coarse);
        patch[off + 19] = static_cast<char>(fine);
        patch[off + 20] = static_cast<char>(detune);
    };

    // Algorithm 5 (index 4): [op0(fb)->op1(out)] + [op2->op3(out)] + [op4->op5(out)]
    // Pair A: warm fundamental body (1:2)
    setOp(0, 96, 58, 32, 65, 99, 78, 60, 0, 3, 4, 72, 2, 0, 7);
    setOp(1, 98, 65, 36, 62, 99, 90, 76, 0, 2, 2, 95, 1, 0, 6);
    // Pair B: gently detuned chorus body (1:1)
    setOp(2, 95, 54, 30, 64, 99, 72, 52, 0, 3, 4, 66, 1, 0, 7);
    setOp(3, 98, 64, 35, 62, 99, 88, 74, 0, 2, 2, 92, 1, 1, 8);
    // Pair C: transient bell overtone (1:7 -> 1:1)
    setOp(4, 99, 78, 48, 72, 99, 40, 0, 0, 4, 5, 68, 7, 0, 7);
    setOp(5, 99, 70, 42, 66, 99, 72, 0, 0, 3, 3, 84, 1, 0, 7);

    // Flat pitch EG
    for (int i = 0; i < 4; ++i)
    {
        patch[126 + i] = 99;
        patch[130 + i] = 50;
    }
    patch[134] = 4;  // Algorithm 5
    patch[135] = 3;  // Feedback
    patch[136] = 1;  // Osc key sync
    patch[137] = 34; // LFO speed
    patch[138] = 42; // LFO delay
    patch[139] = 6;  // Subtle delayed vibrato
    patch[140] = 0;
    patch[141] = 0;
    patch[142] = 4;  // Sine LFO
    patch[143] = 2;  // Pitch mod sens
    patch[144] = 24; // No transpose (C3)

    const char *name = "INIT FM   ";
    std::memcpy(patch + 145, name, 10);
    patch[155] = 0x3F;
    sanitizeUnpackedPatch(patch);
}

void ensureGlobalLuts(double sample_rate)
{
    if (!gTablesInitialized)
    {
        Exp2::init();
        Tanh::init();
        Sin::init();
        Log2::init();
        gTablesInitialized = true;
    }
    if (sample_rate != gLastSampleRate)
    {
        Freqlut::init(sample_rate);
        Lfo::init(sample_rate);
        PitchEnv::init(sample_rate);
        gLastSampleRate = sample_rate;
    }
}

struct VoiceSlot
{
    Dx7Note note{};
    int midi_note = -1;
    uint8_t channel = 0;
    bool keydown = false;
    bool sustained = false;
    bool live = false;
    int silent_blocks = 0;
    uint64_t age = 0;
};

class MsfaHeadlessSynth
{
  public:
    explicit MsfaHeadlessSynth(float sr) : sample_rate_(sr > 0.f ? static_cast<double>(sr) : 48000.0)
    {
        ensureGlobalLuts(sample_rate_);
        std::memset(&controllers_, 0, sizeof(controllers_));
        controllers_.values_[kControllerPitch] = 0x2000;
        controllers_.values_[7] = 127;
        controllers_.values_[10] = 64;
        controllers_.values_[11] = 127;
        updateOutputGains();

        buildCleanInitPatch(unpacked_patch_);
        std::memcpy(effective_patch_, unpacked_patch_, kInternalPatchSize);
        lfo_.reset(unpacked_patch_ + 137);
    }

    void setPolyphony(int voices)
    {
        polyphony_limit_ = std::clamp(voices, 1, kMaxVoices);
        for (int i = polyphony_limit_; i < kMaxVoices; ++i)
        {
            voices_[i].live = false;
            voices_[i].keydown = false;
            voices_[i].sustained = false;
        }
    }

    void allSoundOff()
    {
        for (auto &v : voices_)
        {
            v.live = false;
            v.keydown = false;
            v.sustained = false;
            v.silent_blocks = 0;
        }
    }

    void allNotesOff()
    {
        sustain_ = false;
        for (auto &v : voices_)
        {
            if (v.live && (v.keydown || v.sustained))
            {
                v.keydown = false;
                v.sustained = false;
                v.note.keyup();
            }
        }
    }

    bool loadPreset(const uint8_t *bytes, int len)
    {
        if (!bytes || len <= 0)
        {
            gLastError = "empty preset buffer";
            return false;
        }

        ensureGlobalLuts(sample_rate_);

        // Strip optional 60-byte VST2 FXP chunk header ("CcnK" at 0, "FPCh" at 8)
        if (len > 64 && std::memcmp(bytes, "CcnK", 4) == 0 &&
            std::memcmp(bytes + 8, "FPCh", 4) == 0)
        {
            const uint32_t chunk_be = (static_cast<uint32_t>(bytes[56]) << 24) |
                                      (static_cast<uint32_t>(bytes[57]) << 16) |
                                      (static_cast<uint32_t>(bytes[58]) << 8) |
                                      static_cast<uint32_t>(bytes[59]);
            bytes += 60;
            len -= 60;
            if (chunk_be > 0 && static_cast<int>(chunk_be) <= len)
            {
                len = static_cast<int>(chunk_be);
            }
        }

        // Check optional voice-index header prefixes before a 32-voice .syx or 4096-byte VMEM bank:
        //  1) 8-byte "DX7V" + uint32_le voice_index + (4104-byte .syx or 4096-byte VMEM)
        //  2) 4-byte "DX7"  + uint8 voice_index     + (4104-byte .syx or 4096-byte VMEM)
        //  3) 1-byte uint8 voice_index              + 4104-byte .syx
        int selected_voice = 0;
        if ((len == 8 + kSysexCartridgeSize || len == 8 + kRawBankSize) &&
            std::memcmp(bytes, "DX7V", 4) == 0)
        {
            const uint32_t idx = static_cast<uint32_t>(bytes[4]) |
                                 (static_cast<uint32_t>(bytes[5]) << 8) |
                                 (static_cast<uint32_t>(bytes[6]) << 16) |
                                 (static_cast<uint32_t>(bytes[7]) << 24);
            if (idx >= kBankVoices)
            {
                gLastError = "DX7V header voice index out of range (0..31)";
                return false;
            }
            selected_voice = static_cast<int>(idx);
            bytes += 8;
            len -= 8;
        }
        else if ((len == 4 + kSysexCartridgeSize || len == 4 + kRawBankSize) &&
                 std::memcmp(bytes, "DX7", 3) == 0)
        {
            const uint8_t idx = bytes[3];
            if (idx >= kBankVoices)
            {
                gLastError = "DX7 header voice index out of range (0..31)";
                return false;
            }
            selected_voice = static_cast<int>(idx);
            bytes += 4;
            len -= 4;
        }
        else if (len == 1 + kSysexCartridgeSize && bytes[1] == 0xF0 && bytes[2] == 0x43)
        {
            const uint8_t idx = bytes[0];
            if (idx >= kBankVoices)
            {
                gLastError = "prefix voice index out of range (0..31)";
                return false;
            }
            selected_voice = static_cast<int>(idx);
            bytes += 1;
            len -= 1;
        }

        // Case 1: 155-byte (or 156-byte) unpacked single DX7 VCED voice
        if (len == kUnpackedVoiceSize || len == kInternalPatchSize)
        {
            allSoundOff();
            std::memcpy(unpacked_patch_, bytes, kUnpackedVoiceSize);
            unpacked_patch_[155] = (len == kInternalPatchSize) ? static_cast<char>(bytes[155]) : 0x3F;
            applyUnpackedPatch();
            has_bank_ = false;
            return true;
        }

        // Case 2: 163-byte single-voice DX7 VCED SysEx (F0 43 0s 00 01 1B <155 bytes> <cs> F7)
        if (len == kVcedSysexSize && bytes[0] == 0xF0 && bytes[1] == 0x43 &&
            (bytes[2] & 0x70) == 0x00 && bytes[3] == 0x00 && bytes[4] == 0x01 &&
            bytes[5] == 0x1B && bytes[162] == 0xF7)
        {
            allSoundOff();
            std::memcpy(unpacked_patch_, bytes + 6, kUnpackedVoiceSize);
            unpacked_patch_[155] = 0x3F;
            applyUnpackedPatch();
            has_bank_ = false;
            return true;
        }

        // Case 3: 128-byte packed single DX7 VMEM voice
        if (len == kPackedVoiceSize)
        {
            allSoundOff();
            loadPackedVoice(bytes);
            has_bank_ = false;
            return true;
        }

        // Case 4: 4,104-byte standard 32-voice DX7 .syx SysEx cartridge
        if (len == kSysexCartridgeSize && bytes[0] == 0xF0 && bytes[1] == 0x43 &&
            (bytes[2] & 0x70) == 0x00 && bytes[3] == 0x09 && bytes[4] == 0x20 &&
            bytes[5] == 0x00 && bytes[kSysexCartridgeSize - 1] == 0xF7)
        {
            allSoundOff();
            loadBankData(bytes + 6, selected_voice);
            return true;
        }

        // Case 5: 4,096-byte raw 32-voice packed VMEM cartridge
        if (len == kRawBankSize)
        {
            allSoundOff();
            loadBankData(bytes, selected_voice);
            return true;
        }

        gLastError = "unsupported DX7 preset size or header";
        return false;
    }

    void midiEvent(uint8_t status, uint8_t data1, uint8_t data2)
    {
        const uint8_t msg = status & 0xF0;
        const uint8_t ch = status & 0x0F;
        const int d1 = data1 & 0x7F;
        const int d2 = data2 & 0x7F;

        switch (msg)
        {
        case 0x80:
            noteOff(d1);
            break;
        case 0x90:
            if (d2 == 0)
            {
                noteOff(d1);
            }
            else
            {
                noteOn(ch, d1, d2);
            }
            break;
        case 0xB0:
            controlChange(d1, d2);
            break;
        case 0xC0:
            if (has_bank_)
            {
                selectBankVoice(d1 & 0x1F);
            }
            break;
        case 0xE0:
            controllers_.values_[kControllerPitch] = d1 | (d2 << 7);
            break;
        default:
            break;
        }
    }

    void processBlock(float *out_l, float *out_r)
    {
        ensureGlobalLuts(sample_rate_);

        AlignedBuf<int32_t, kBlockSize> mix_buf;
        AlignedBuf<int32_t, kBlockSize> voice_buf;
        int32_t *mix = mix_buf.get();
        int32_t *vbuf = voice_buf.get();
        std::memset(mix, 0, kBlockSize * sizeof(int32_t));

        const int32_t lfo_val = lfo_.getsample();
        const int32_t lfo_delay = lfo_.getdelay();

        for (int i = 0; i < polyphony_limit_; ++i)
        {
            VoiceSlot &v = voices_[i];
            if (!v.live)
            {
                continue;
            }

            std::memset(vbuf, 0, kBlockSize * sizeof(int32_t));
            v.note.compute(vbuf, lfo_val, lfo_delay, &controllers_);

            int32_t peak_or = 0;
            for (int s = 0; s < kBlockSize; ++s)
            {
                const int32_t sample = vbuf[s];
                mix[s] += sample;
                peak_or |= (sample < 0 ? -sample : sample);
            }

            if (!v.keydown && !v.sustained)
            {
                if (peak_or == 0)
                {
                    if (++v.silent_blocks >= 2)
                    {
                        v.live = false;
                    }
                }
                else
                {
                    v.silent_blocks = 0;
                }
            }
        }

        const float scale_l = kSampleScale * gain_l_;
        const float scale_r = kSampleScale * gain_r_;

        for (int s = 0; s < kBlockSize; ++s)
        {
            const float mono = static_cast<float>(mix[s]);
            out_l[s] = std::clamp(mono * scale_l, -4.0f, 4.0f);
            out_r[s] = std::clamp(mono * scale_r, -4.0f, 4.0f);
        }
    }

  private:
    void applyUnpackedPatch()
    {
        sanitizeUnpackedPatch(unpacked_patch_);
        std::memcpy(effective_patch_, unpacked_patch_, kInternalPatchSize);
        const uint8_t mask = static_cast<uint8_t>(unpacked_patch_[155]);
        // Apply operator enable mask (bit 5 = op 0 [OP6], ..., bit 0 = op 5 [OP1])
        for (int op = 0; op < 6; ++op)
        {
            const int bit = 5 - op;
            if (((mask >> bit) & 1) == 0)
            {
                effective_patch_[op * 21 + 16] = 0;
            }
        }
        lfo_.reset(unpacked_patch_ + 137);
    }

    void loadPackedVoice(const uint8_t *packed128)
    {
        char masked[kPackedVoiceSize];
        for (int i = 0; i < kPackedVoiceSize; ++i)
        {
            masked[i] = static_cast<char>(packed128[i] & 0x7F);
        }
        UnpackPatch(masked, unpacked_patch_);
        applyUnpackedPatch();
    }

    void loadBankData(const uint8_t *bank4096, int voice_idx)
    {
        for (int v = 0; v < kBankVoices; ++v)
        {
            for (int b = 0; b < kPackedVoiceSize; ++b)
            {
                bank_[v][b] = bank4096[v * kPackedVoiceSize + b] & 0x7F;
            }
        }
        has_bank_ = true;
        selectBankVoice(voice_idx);
    }

    void selectBankVoice(int voice_idx)
    {
        current_program_ = std::clamp(voice_idx, 0, kBankVoices - 1);
        loadPackedVoice(bank_[current_program_].data());
    }

    int allocateVoice(int midi_note)
    {
        // 1. Retrigger if same MIDI note is already held
        for (int i = 0; i < polyphony_limit_; ++i)
        {
            if (voices_[i].live && voices_[i].keydown && voices_[i].midi_note == midi_note)
            {
                return i;
            }
        }

        // 2. Any inactive voice
        for (int i = 0; i < polyphony_limit_; ++i)
        {
            if (!voices_[i].live)
            {
                return i;
            }
        }

        // 3. Oldest released (neither keydown nor sustained) voice
        int best_idx = -1;
        uint64_t best_age = UINT64_MAX;
        for (int i = 0; i < polyphony_limit_; ++i)
        {
            if (!voices_[i].keydown && !voices_[i].sustained && voices_[i].age < best_age)
            {
                best_age = voices_[i].age;
                best_idx = i;
            }
        }
        if (best_idx >= 0)
        {
            return best_idx;
        }

        // 4. Oldest sustained-only voice
        best_age = UINT64_MAX;
        for (int i = 0; i < polyphony_limit_; ++i)
        {
            if (!voices_[i].keydown && voices_[i].sustained && voices_[i].age < best_age)
            {
                best_age = voices_[i].age;
                best_idx = i;
            }
        }
        if (best_idx >= 0)
        {
            return best_idx;
        }

        // 5. Steal oldest held voice
        best_age = UINT64_MAX;
        best_idx = 0;
        for (int i = 0; i < polyphony_limit_; ++i)
        {
            if (voices_[i].age < best_age)
            {
                best_age = voices_[i].age;
                best_idx = i;
            }
        }
        return best_idx;
    }

    void noteOn(uint8_t ch, int midi_note, int velocity)
    {
        bool any_keydown = false;
        for (int i = 0; i < polyphony_limit_; ++i)
        {
            if (voices_[i].live && voices_[i].keydown)
            {
                any_keydown = true;
                break;
            }
        }
        if (!any_keydown)
        {
            lfo_.keydown();
        }

        const int slot = allocateVoice(midi_note);
        VoiceSlot &v = voices_[slot];

        const int transpose = static_cast<int>(static_cast<uint8_t>(unpacked_patch_[144])) - 24;
        const int transposed_note = std::clamp(midi_note + transpose, 0, 127);

        v.note = Dx7Note{};
        v.note.init(effective_patch_, transposed_note, velocity);
        v.midi_note = midi_note;
        v.channel = ch;
        v.keydown = true;
        v.sustained = sustain_;
        v.live = true;
        v.silent_blocks = 0;
        v.age = ++note_counter_;
    }

    void noteOff(int midi_note)
    {
        for (int i = 0; i < polyphony_limit_; ++i)
        {
            VoiceSlot &v = voices_[i];
            if (v.live && v.keydown && v.midi_note == midi_note)
            {
                v.keydown = false;
                if (sustain_)
                {
                    v.sustained = true;
                }
                else
                {
                    v.note.keyup();
                }
            }
        }
    }

    void updateOutputGains()
    {
        const float vol = static_cast<float>(controllers_.values_[7]) / 127.0f;
        const float expr = static_cast<float>(controllers_.values_[11]) / 127.0f;
        const float pan = std::clamp((static_cast<float>(controllers_.values_[10]) - 64.0f) / 63.0f,
                                     -1.0f, 1.0f);
        // Equal-power pan normalized to 1.0 at center (pan == 0)
        constexpr float kPiOver4 = 0.7853981633974483f;
        constexpr float kInvCenter = 1.4142135623730951f;
        const float angle = (pan + 1.0f) * kPiOver4;
        const float amp = vol * expr;
        gain_l_ = amp * std::cos(angle) * kInvCenter;
        gain_r_ = amp * std::sin(angle) * kInvCenter;
    }

    void controlChange(int cc, int value)
    {
        controllers_.values_[cc & 0x7F] = value;
        switch (cc)
        {
        case 7:  // Channel Volume
        case 10: // Pan
        case 11: // Expression
            updateOutputGains();
            break;
        case 64: // Sustain Pedal
            sustain_ = (value >= 64);
            if (!sustain_)
            {
                for (int i = 0; i < polyphony_limit_; ++i)
                {
                    VoiceSlot &v = voices_[i];
                    if (v.live && v.sustained && !v.keydown)
                    {
                        v.sustained = false;
                        v.note.keyup();
                    }
                }
            }
            break;
        case 120: // All Sound Off
            allSoundOff();
            break;
        case 123: // All Notes Off
            allNotesOff();
            break;
        default:
            break;
        }
    }

    double sample_rate_ = 48000.0;
    int polyphony_limit_ = kDefaultVoices;
    uint64_t note_counter_ = 0;
    bool sustain_ = false;
    bool has_bank_ = false;
    int current_program_ = 0;
    float gain_l_ = 1.0f;
    float gain_r_ = 1.0f;

    std::array<VoiceSlot, kMaxVoices> voices_{};
    std::array<std::array<uint8_t, kPackedVoiceSize>, kBankVoices> bank_{};
    char unpacked_patch_[kInternalPatchSize]{};
    char effective_patch_[kInternalPatchSize]{};
    Lfo lfo_{};
    Controllers controllers_{};
};

} // namespace

extern "C"
{

    WASM_EXPORT int wasm_synth_get_block_size() { return kBlockSize; }

    WASM_EXPORT void *wasm_synth_create(float sample_rate)
    {
        if (sample_rate <= 0.f)
        {
            sample_rate = 48000.f;
        }

        return guarded(static_cast<void *>(nullptr), [sample_rate]() -> void * {
            auto inst = std::make_unique<MsfaHeadlessSynth>(sample_rate);
            return static_cast<void *>(inst.release());
        });
    }

    WASM_EXPORT void wasm_synth_destroy(void *handle)
    {
        if (!handle)
        {
            return;
        }
        auto *inst = static_cast<MsfaHeadlessSynth *>(handle);
        delete inst;
    }

    WASM_EXPORT bool wasm_synth_stage_asset(const char *rel_path, const uint8_t *bytes, int len)
    {
        if (!isSafeRelativePath(rel_path) || !bytes || len < 0)
        {
            return false;
        }
        return guarded(false, [=]() {
            gStagedAssets[std::string(rel_path)] = std::vector<uint8_t>(bytes, bytes + len);
            return true;
        });
    }

    WASM_EXPORT void wasm_synth_refresh_assets(void *handle) { (void)handle; }

    WASM_EXPORT void wasm_synth_set_polyphony(void *handle, int polyphony_limit)
    {
        if (!handle || polyphony_limit < 1)
        {
            return;
        }
        auto *inst = static_cast<MsfaHeadlessSynth *>(handle);
        inst->setPolyphony(polyphony_limit);
    }

    WASM_EXPORT bool wasm_synth_load_preset(void *handle, const uint8_t *bytes, int len)
    {
        if (!handle || !bytes || len <= 0)
        {
            return false;
        }
        auto *inst = static_cast<MsfaHeadlessSynth *>(handle);
        return guarded(false, [=]() { return inst->loadPreset(bytes, len); });
    }

    WASM_EXPORT void wasm_synth_midi_event(void *handle, uint8_t status, uint8_t data1,
                                           uint8_t data2)
    {
        if (!handle)
        {
            return;
        }
        auto *inst = static_cast<MsfaHeadlessSynth *>(handle);
        inst->midiEvent(status, data1, data2);
    }

    WASM_EXPORT void wasm_synth_process_32(void *handle, float *out_l, float *out_r)
    {
        if (!handle || !out_l || !out_r)
        {
            return;
        }
        auto *inst = static_cast<MsfaHeadlessSynth *>(handle);
        inst->processBlock(out_l, out_r);
    }

    WASM_EXPORT const char *wasm_synth_last_error() { return gLastError.c_str(); }

    WASM_EXPORT const char *wasm_synth_source_info()
    {
#ifndef MSFA_WASM_SOURCE_COMMIT
#define MSFA_WASM_SOURCE_COMMIT "unknown"
#endif
#ifndef MSFA_WASM_SOURCE_URL
#define MSFA_WASM_SOURCE_URL "https://github.com/signalsandsorcery/msfa-wasm-headless"
#endif
        return "Apache-2.0 " MSFA_WASM_SOURCE_URL " " MSFA_WASM_SOURCE_COMMIT;
    }

} // extern "C"
