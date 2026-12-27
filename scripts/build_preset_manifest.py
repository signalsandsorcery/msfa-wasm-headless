#!/usr/bin/env python3
"""
Clean-Room Algorithmic FM Preset Generator & Schema-v1 Manifest Builder
for msfa-wasm-headless (Apache-2.0).

Synthesizes 48 original 155-byte unpacked VCED 6-operator FM patches from
first-principles carrier/modulator harmonic & inharmonic ratios across all
32 classic 6-operator FM algorithms (1..32). Zero third-party or 1983 factory
ROM data is copied or referenced.

DX7 is a trademark of Yamaha Corporation; independent FM synthesis engine
not affiliated with or endorsed by Google or Yamaha.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Exact carrier operator indices (op 0 = OP6 .. op 5 = OP1) for algorithms 1..32,
# matching `algorithms[32]` in `app/src/main/jni/fm_core.cc` where `(flags & 3) == 0`.
ALG_CARRIERS: dict[int, tuple[int, ...]] = {
    1: (3, 5),
    2: (3, 5),
    3: (2, 5),
    4: (2, 5),
    5: (1, 3, 5),
    6: (1, 3, 5),
    7: (3, 5),
    8: (3, 5),
    9: (3, 5),
    10: (2, 5),
    11: (2, 5),
    12: (3, 5),
    13: (3, 5),
    14: (3, 5),
    15: (3, 5),
    16: (5,),
    17: (5,),
    18: (5,),
    19: (1, 2, 5),
    20: (2, 4, 5),
    21: (1, 2, 4, 5),
    22: (1, 2, 3, 5),
    23: (1, 2, 4, 5),
    24: (1, 2, 3, 4, 5),
    25: (1, 2, 3, 4, 5),
    26: (2, 4, 5),
    27: (2, 4, 5),
    28: (0, 3, 5),
    29: (1, 3, 4, 5),
    30: (0, 3, 4, 5),
    31: (1, 2, 3, 4, 5),
    32: (0, 1, 2, 3, 4, 5),
}

CATEGORY_TO_ROLE: dict[str, str] = {
    "E. Pianos": "keys",
    "FM Basses": "bass",
    "Bells & Mallets": "pluck",
    "FM Brass": "brass",
    "Pads & Strings": "pad",
    "FM Leads": "lead",
    "Plucks & Clavs": "arp",
}


@dataclass(frozen=True)
class OpSpec:
    rates: tuple[int, int, int, int]
    levels: tuple[int, int, int, int]
    out_level: int
    coarse: int = 1
    fine: int = 0
    detune: int = 7
    vel_sens: int = 2
    rate_scale: int = 2
    right_depth: int = 0
    right_curve: int = 0
    left_depth: int = 0
    left_curve: int = 0
    break_pt: int = 39
    ams: int = 0
    mode: int = 0


@dataclass(frozen=True)
class PatchRecipe:
    name: str
    short_name: str
    category: str
    algorithm: int  # 1..32
    feedback: int   # 0..7
    ops: tuple[OpSpec, OpSpec, OpSpec, OpSpec, OpSpec, OpSpec]  # op 0 (OP6) .. op 5 (OP1)
    lfo_speed: int = 34
    lfo_delay: int = 38
    lfo_pmd: int = 0
    lfo_amd: int = 0
    lfo_sync: int = 0
    lfo_wave: int = 4  # 0=Tri, 1=SawDn, 2=SawUp, 3=Sq, 4=Sine, 5=S&H
    lfo_pms: int = 2
    pitch_rates: tuple[int, int, int, int] = (99, 99, 99, 99)
    pitch_levels: tuple[int, int, int, int] = (50, 50, 50, 50)
    transpose: int = 24
    comment: str = ""


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "unnamed"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clamp(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


def encode_unpacked_155(recipe: PatchRecipe) -> bytes:
    """Encode a PatchRecipe into a 155-byte unpacked VCED single-voice binary."""
    buf = bytearray(155)

    carriers = ALG_CARRIERS[recipe.algorithm]
    carrier_levels = [recipe.ops[c].out_level for c in carriers]
    if max(carrier_levels) < 80:
        raise ValueError(
            f"Patch {recipe.name!r} (alg {recipe.algorithm}) has low carrier output: {carrier_levels}"
        )

    for idx, op in enumerate(recipe.ops):
        off = idx * 21
        for i in range(4):
            buf[off + i] = clamp(op.rates[i], 0, 99)
            buf[off + 4 + i] = clamp(op.levels[i], 0, 99)
        buf[off + 8] = clamp(op.break_pt, 0, 99)
        buf[off + 9] = clamp(op.left_depth, 0, 99)
        buf[off + 10] = clamp(op.right_depth, 0, 99)
        buf[off + 11] = clamp(op.left_curve, 0, 3)
        buf[off + 12] = clamp(op.right_curve, 0, 3)
        buf[off + 13] = clamp(op.rate_scale, 0, 7)
        buf[off + 14] = clamp(op.ams, 0, 3)
        buf[off + 15] = clamp(op.vel_sens, 0, 7)
        buf[off + 16] = clamp(op.out_level, 0, 99)
        buf[off + 17] = clamp(op.mode, 0, 1)
        buf[off + 18] = clamp(op.coarse, 0, 31)
        buf[off + 19] = clamp(op.fine, 0, 99)
        buf[off + 20] = clamp(op.detune, 0, 14)

    for i in range(4):
        buf[126 + i] = clamp(recipe.pitch_rates[i], 0, 99)
        buf[130 + i] = clamp(recipe.pitch_levels[i], 0, 99)

    buf[134] = clamp(recipe.algorithm - 1, 0, 31)
    buf[135] = clamp(recipe.feedback, 0, 7)
    buf[136] = 1  # osc key sync
    buf[137] = clamp(recipe.lfo_speed, 0, 99)
    buf[138] = clamp(recipe.lfo_delay, 0, 99)
    buf[139] = clamp(recipe.lfo_pmd, 0, 99)
    buf[140] = clamp(recipe.lfo_amd, 0, 99)
    buf[141] = clamp(recipe.lfo_sync, 0, 1)
    buf[142] = clamp(recipe.lfo_wave, 0, 5)
    buf[143] = clamp(recipe.lfo_pms, 0, 7)
    buf[144] = clamp(recipe.transpose, 0, 48)

    ascii_name = recipe.short_name.encode("ascii", errors="replace")[:10].ljust(10, b" ")
    buf[145:155] = ascii_name
    return bytes(buf)


def build_recipes() -> list[PatchRecipe]:
    """Programmatically define 48 clean-room FM patches spanning all 32 algorithms."""

    def ep_carrier(out: int = 95, coarse: int = 1, fine: int = 0, det: int = 7, r3: int = 26, r4: int = 60, vel: int = 2) -> OpSpec:
        return OpSpec((98, 66, r3, r4), (99, 88, 0, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=3)

    def ep_mod(out: int = 72, coarse: int = 1, fine: int = 0, det: int = 7, r2: int = 58, l2: int = 72, r3: int = 30, vel: int = 5) -> OpSpec:
        return OpSpec((98, r2, r3, 64), (99, l2, 0, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=4, right_depth=18)

    def tine_mod(out: int = 70, coarse: int = 14, fine: int = 0, det: int = 7, vel: int = 6) -> OpSpec:
        return OpSpec((99, 78, 46, 70), (99, 38, 0, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=5, right_depth=28)

    def bass_carrier(out: int = 97, coarse: int = 1, det: int = 7, r3: int = 40, l3: int = 68, r4: int = 72) -> OpSpec:
        return OpSpec((99, 74, r3, r4), (99, 88, l3, 0), out, coarse, 0, det, vel_sens=2, rate_scale=2)

    def bass_mod(out: int = 80, coarse: int = 1, fine: int = 0, det: int = 7, r2: int = 68, l2: int = 62, l3: int = 34, vel: int = 5) -> OpSpec:
        return OpSpec((99, r2, 44, 74), (99, l2, l3, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=3, right_depth=16)

    def bell_carrier(out: int = 94, coarse: int = 1, fine: int = 0, det: int = 7, r3: int = 22, r4: int = 38) -> OpSpec:
        return OpSpec((99, 58, r3, r4), (99, 86, 0, 0), out, coarse, fine, det, vel_sens=3, rate_scale=3)

    def bell_mod(out: int = 76, coarse: int = 3, fine: int = 41, det: int = 7, r2: int = 50, r3: int = 24, vel: int = 5) -> OpSpec:
        return OpSpec((99, r2, r3, 44), (99, 68, 0, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=4, right_depth=22)

    def brass_carrier(out: int = 94, coarse: int = 1, fine: int = 0, det: int = 7, r1: int = 72, r4: int = 58) -> OpSpec:
        return OpSpec((r1, 64, 48, r4), (99, 92, 86, 0), out, coarse, fine, det, vel_sens=2, rate_scale=2)

    def brass_mod(out: int = 79, coarse: int = 1, fine: int = 0, det: int = 7, r1: int = 66, l1: int = 98, l2: int = 82, l3: int = 74, vel: int = 4) -> OpSpec:
        return OpSpec((r1, 60, 44, 58), (l1, l2, l3, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=2, right_depth=15)

    def pad_carrier(out: int = 92, coarse: int = 1, fine: int = 0, det: int = 7, r1: int = 42, r4: int = 40) -> OpSpec:
        return OpSpec((r1, 50, 40, r4), (96, 92, 88, 0), out, coarse, fine, det, vel_sens=1, rate_scale=1)

    def pad_mod(out: int = 68, coarse: int = 2, fine: int = 0, det: int = 7, r1: int = 38, l3: int = 72) -> OpSpec:
        return OpSpec((r1, 46, 36, 42), (94, 84, l3, 0), out, coarse, fine, det, vel_sens=3, rate_scale=1, right_depth=14)

    def lead_carrier(out: int = 95, coarse: int = 1, fine: int = 0, det: int = 7, r1: int = 88, r4: int = 62) -> OpSpec:
        return OpSpec((r1, 70, 50, r4), (99, 92, 86, 0), out, coarse, fine, det, vel_sens=2, rate_scale=2)

    def lead_mod(out: int = 78, coarse: int = 2, fine: int = 0, det: int = 7, r1: int = 86, l2: int = 80, l3: int = 70, vel: int = 4) -> OpSpec:
        return OpSpec((r1, 66, 48, 62), (99, l2, l3, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=2, right_depth=16)

    def pluck_carrier(out: int = 95, coarse: int = 1, fine: int = 0, det: int = 7, r2: int = 66, r3: int = 42, r4: int = 66) -> OpSpec:
        return OpSpec((99, r2, r3, r4), (99, 70, 0, 0), out, coarse, fine, det, vel_sens=3, rate_scale=4)

    def pluck_mod(out: int = 76, coarse: int = 2, fine: int = 0, det: int = 7, r2: int = 76, r3: int = 52, vel: int = 5) -> OpSpec:
        return OpSpec((99, r2, r3, 70), (99, 44, 0, 0), out, coarse, fine, det, vel_sens=vel, rate_scale=4, right_depth=20)

    recipes: list[PatchRecipe] = [
        # ==================== 1. E. Pianos (8 -> role: keys) ====================
        PatchRecipe(
            "Crystal Tines", "CRYSTAL EP", "E. Pianos", 5, 3,
            (ep_mod(70, 1, 0, 7), ep_carrier(95, 1, 0, 6), ep_mod(66, 2, 0, 7), ep_carrier(90, 1, 1, 8), tine_mod(70, 14), ep_carrier(84, 1, 0, 7, r3=38)),
            lfo_speed=30, lfo_delay=30, lfo_pmd=4, comment="Three-pair tine electric piano with 14:1 bell transient",
        ),
        PatchRecipe(
            "Warm Suitcase", "SUITCASE  ", "E. Pianos", 6, 4,
            (ep_mod(74, 1, 0, 7, r2=50, l2=78), ep_carrier(96, 1, 0, 6, r3=24), ep_mod(62, 3, 0, 7), ep_carrier(88, 1, 0, 8, r3=24), tine_mod(58, 7), ep_carrier(78, 2, 0, 7, r3=40)),
            lfo_speed=26, lfo_delay=20, lfo_pmd=5, comment="Warm bark electric piano with 3:1 midrange bite",
        ),
        PatchRecipe(
            "Stage Reed", "STAGE REED", "E. Pianos", 7, 5,
            (ep_mod(68, 3, 0, 7), ep_mod(74, 1, 0, 7), tine_mod(60, 5), ep_carrier(95, 1, 0, 6, r3=28), ep_mod(66, 2, 0, 8), ep_carrier(88, 1, 1, 8, r3=30)),
            comment="Reedy electric piano using branched modulator stack",
        ),
        PatchRecipe(
            "Glass Wurli", "GLAS WURLI", "E. Pianos", 1, 4,
            (ep_mod(60, 4), ep_mod(66, 2), ep_mod(72, 1), ep_carrier(94, 1, 0, 6), tine_mod(68, 9), ep_carrier(85, 1, 0, 8, r3=36)),
            comment="4-operator harmonic cascade body paired with 9:1 chime",
        ),
        PatchRecipe(
            "Velvet Dyno", "VELVET EP ", "E. Pianos", 19, 3,
            (ep_mod(70, 2), ep_carrier(92, 1, 0, 5), ep_carrier(92, 1, 1, 9), tine_mod(62, 12), ep_mod(68, 2), ep_carrier(84, 1, 0, 7, r3=36)),
            lfo_speed=28, lfo_pmd=5, comment="Dual chorus body carriers with bright studio top",
        ),
        PatchRecipe(
            "Amber Choir Keys", "AMBER KEYS", "E. Pianos", 29, 3,
            (ep_mod(70, 2), ep_carrier(93, 1, 0, 6), tine_mod(64, 8), ep_carrier(84, 1, 0, 8, r3=34), ep_carrier(78, 2, 0, 5, r3=22), ep_carrier(74, 4, 0, 9, r3=28)),
            comment="Hybrid FM tine piano blended with pure organ drawbars",
        ),
        PatchRecipe(
            "Midnight Ballad", "MIDNITE EP", "E. Pianos", 2, 3,
            (tine_mod(58, 11), ep_mod(64, 3), ep_mod(70, 1), ep_carrier(93, 1, 1, 8, r3=22), ep_mod(72, 1), ep_carrier(94, 1, 0, 6, r3=22)),
            lfo_speed=29, lfo_delay=35, lfo_pmd=5, comment="Lush sustain ballad electric piano across Algorithm 2",
        ),
        PatchRecipe(
            "Drawbar Lounge", "LOUNGE ORG", "E. Pianos", 32, 4,
            (
                OpSpec((96, 70, 50, 62), (99, 92, 88, 0), 86, 0, 0, 7),
                OpSpec((96, 70, 50, 62), (99, 94, 90, 0), 95, 1, 0, 6),
                OpSpec((96, 70, 50, 62), (99, 90, 86, 0), 88, 2, 0, 8),
                OpSpec((96, 70, 50, 62), (99, 86, 82, 0), 82, 3, 0, 7),
                OpSpec((96, 70, 50, 62), (99, 84, 78, 0), 78, 4, 0, 6),
                OpSpec((98, 76, 54, 66), (99, 76, 68, 0), 72, 8, 0, 8),
            ),
            lfo_speed=36, lfo_delay=12, lfo_pmd=6, comment="Six-carrier additive tonewheel organ on Algorithm 32",
        ),

        # ==================== 2. FM Basses (7 -> role: bass) ====================
        PatchRecipe(
            "Solid Sub Bass", "SOLID BASS", "FM Basses", 16, 6,
            (bass_mod(74, 1, l2=70, l3=46), bass_mod(80, 1, l2=66, l3=40), bass_mod(68, 3, l2=42, l3=0), bass_mod(74, 2, l2=52, l3=20), bass_mod(70, 0, l2=76, l3=58), bass_carrier(98, 0, r3=42, l3=72)),
            comment="Deep single-carrier multi-branch sub bass on Algorithm 16",
        ),
        PatchRecipe(
            "Rubber Funk Bass", "RUBBR FUNK", "FM Basses", 17, 6,
            (bass_mod(72, 2, r2=74, l2=46, l3=12), bass_mod(78, 1, r2=70, l2=58, l3=24), bass_mod(68, 4, r2=82, l2=30, l3=0), bass_mod(74, 2, r2=76, l2=48, l3=10), bass_mod(80, 1, r2=66, l2=64, l3=32), bass_carrier(97, 0, r3=46, l3=64)),
            comment="Snappy velocity-sensitive funk bass on Algorithm 17",
        ),
        PatchRecipe(
            "Slap Snap Bass", "SLAP SNAP ", "FM Basses", 18, 7,
            (bass_mod(70, 7, r2=84, l2=26, l3=0, vel=6), bass_mod(74, 3, r2=80, l2=40, l3=0, vel=5), bass_mod(80, 1, r2=72, l2=58, l3=26), bass_mod(78, 1, r2=68, l2=64, l3=38), bass_mod(68, 2, r2=76, l2=44, l3=14), bass_carrier(97, 0, r3=44, l3=62)),
            comment="Percussive string-slap transient into warm sub fundamental",
        ),
        PatchRecipe(
            "Fretless Growl", "FRETLESS  ", "FM Basses", 8, 6,
            (bass_mod(66, 3, r2=54, l2=68, l3=44), bass_mod(76, 1, r2=52, l2=74, l3=54), bass_mod(80, 1, det=8, r2=56, l2=72, l3=50), bass_carrier(95, 0, det=6, r3=34, l3=76), bass_mod(70, 2, r2=58, l2=62, l3=36), bass_carrier(90, 1, det=8, r3=36, l3=70)),
            lfo_speed=33, lfo_delay=36, lfo_pmd=6, comment="Expressive singing fretless FM bass on Algorithm 8",
        ),
        PatchRecipe(
            "Electro Pluck Bass", "ELECTRO BS", "FM Basses", 14, 6,
            (bass_mod(78, 2, r2=78, l2=36, l3=0), bass_mod(72, 3, r2=80, l2=32, l3=0), bass_mod(82, 1, r2=72, l2=54, l3=18), bass_carrier(97, 0, r3=50, l3=54), bass_mod(74, 1, r2=74, l2=48, l3=12), bass_carrier(91, 0, det=8, r3=50, l3=54)),
            comment="Tight synthwave sequenced FM bass on Algorithm 14",
        ),
        PatchRecipe(
            "Acid Alloy Bass", "ACID ALLOY", "FM Basses", 15, 7,
            (bass_mod(74, 4, r2=76, l2=44, l3=0, vel=6), bass_mod(76, 2, r2=72, l2=52, l3=16, vel=5), bass_mod(83, 1, r2=68, l2=62, l3=28), bass_carrier(96, 0, r3=46, l3=60), bass_mod(80, 1, r2=70, l2=60, l3=24), bass_carrier(90, 1, det=6, r3=48, l3=54)),
            comment="Resonant metallic FM bass bite on Algorithm 15",
        ),
        PatchRecipe(
            "Sub Organ Bass", "SUB ORGAN ", "FM Basses", 31, 5,
            (
                bass_mod(74, 1, r2=66, l2=68, l3=52),
                bass_carrier(96, 0, r3=40, l3=82),
                bass_carrier(90, 1, det=6, r3=40, l3=80),
                bass_carrier(82, 2, det=8, r3=44, l3=70),
                bass_carrier(72, 3, r3=48, l3=56),
                bass_carrier(66, 4, r3=54, l3=40),
            ),
            comment="Deep garage organ sub bass on Algorithm 31",
        ),

        # ==================== 3. Bells & Mallets (7 -> role: pluck) ====================
        PatchRecipe(
            "Tubular Chime", "TUBULAR   ", "Bells & Mallets", 10, 2,
            (bell_mod(76, 3, 41), bell_mod(70, 7, 13), bell_carrier(95, 1, 0, 6, r3=18, r4=34), bell_mod(68, 5, 27), bell_mod(74, 2, 0), bell_carrier(91, 2, 0, 8, r3=22, r4=36)),
            comment="Inharmonic metallic cathedral chime on Algorithm 10",
        ),
        PatchRecipe(
            "Rosewood Marimba", "MARIMBA   ", "Bells & Mallets", 26, 2,
            (bell_mod(74, 4, 0, r2=78, r3=56), bell_mod(68, 10, 0, r2=86, r3=66), bell_carrier(96, 1, 0, 7, r3=46, r4=62), bell_mod(66, 3, 0, r2=80, r3=58), bell_carrier(88, 2, 0, 6, r3=52, r4=64), bell_carrier(80, 1, 0, 8, r3=48, r4=62)),
            comment="Hollow wooden 4:1 + 10:1 harmonic mallet strike on Algorithm 26",
        ),
        PatchRecipe(
            "Jazz Vibraphone", "VIBRAPHONE", "Bells & Mallets", 11, 1,
            (bell_mod(72, 4, 0, r2=62, r3=32), bell_mod(64, 9, 0, r2=78, r3=48), bell_carrier(95, 1, 0, 6, r3=24, r4=42), bell_mod(62, 7, 0, r2=74, r3=44), bell_mod(68, 3, 0, r2=64, r3=34), bell_carrier(90, 1, 1, 8, r3=24, r4=42)),
            lfo_speed=31, lfo_delay=8, lfo_pmd=6, comment="Motorized jazz vibraphone with 4:1 harmonic bar resonance",
        ),
        PatchRecipe(
            "Celesta Music Box", "MUSIC BOX ", "Bells & Mallets", 12, 1,
            (bell_mod(70, 5, 0, r2=66, r3=36), bell_mod(66, 8, 14, r2=72, r3=42), bell_mod(62, 11, 7, r2=80, r3=50), bell_carrier(94, 2, 0, 6, r3=30, r4=46), bell_mod(68, 6, 0, r2=68, r3=38), bell_carrier(90, 2, 1, 8, r3=30, r4=46)),
            comment="Delicate high-register celesta tine box on Algorithm 12",
        ),
        PatchRecipe(
            "Thumb Kalimba", "KALIMBA   ", "Bells & Mallets", 13, 3,
            (bell_mod(74, 6, 22, r2=82, r3=58), bell_mod(68, 9, 10, r2=86, r3=64), bell_mod(64, 3, 0, r2=74, r3=50), bell_carrier(96, 1, 0, 7, r3=40, r4=58), bell_mod(66, 2, 0, r2=70, r3=46), bell_carrier(88, 1, 0, 8, r3=42, r4=58)),
            comment="Metallic tine click decaying into pure resonant gourd tone",
        ),
        PatchRecipe(
            "Temple Bowl", "TEMPL BOWL", "Bells & Mallets", 20, 2,
            (bell_mod(72, 2, 76, r2=42, r3=18), bell_mod(66, 5, 43, r2=46, r3=20), bell_carrier(93, 1, 0, 5, r3=16, r4=28), bell_mod(70, 1, 41, r2=40, r3=18), bell_carrier(91, 1, 1, 7, r3=16, r4=28), bell_carrier(87, 2, 2, 9, r3=18, r4=30)),
            lfo_speed=22, lfo_delay=20, lfo_pmd=5, comment="Long meditative singing bowl shimmer on Algorithm 20",
        ),
        PatchRecipe(
            "Crystal Glock", "GLOCKENSPL", "Bells & Mallets", 28, 2,
            (bell_carrier(84, 4, 0, 7, r3=32, r4=48), bell_mod(68, 7, 15, r2=70, r3=40), bell_mod(74, 3, 50, r2=64, r3=34), bell_carrier(95, 2, 0, 6, r3=28, r4=44), bell_mod(68, 6, 0, r2=68, r3=38), bell_carrier(90, 2, 1, 8, r3=28, r4=44)),
            comment="Bright orchestral glockenspiel bars on Algorithm 28",
        ),

        # ==================== 4. FM Brass (6 -> role: brass) ====================
        PatchRecipe(
            "Poly Synth Brass", "POLY BRASS", "FM Brass", 22, 6,
            (brass_mod(82, 1, 0, 7, r1=64), brass_carrier(94, 1, 0, 5, r1=70), brass_carrier(92, 1, 1, 7, r1=68), brass_carrier(88, 2, 0, 9, r1=66), brass_mod(76, 1, 0, 7, r1=74), brass_carrier(90, 1, 0, 6, r1=72)),
            lfo_speed=34, lfo_delay=44, lfo_pmd=8, pitch_rates=(96, 86, 99, 99), pitch_levels=(52, 50, 50, 50),
            comment="Classic multi-carrier analog-style FM poly brass on Algorithm 22",
        ),
        PatchRecipe(
            "Imperial Fanfare", "FANFARE   ", "FM Brass", 3, 6,
            (brass_mod(76, 2, 0, 7, r1=68), brass_mod(81, 1, 0, 6, r1=64), brass_carrier(95, 1, 0, 5, r1=72), brass_mod(72, 3, 0, 7, r1=70), brass_mod(79, 1, 0, 8, r1=66), brass_carrier(94, 1, 1, 9, r1=70)),
            lfo_speed=35, lfo_delay=40, lfo_pmd=9, pitch_rates=(95, 84, 99, 99), pitch_levels=(52, 50, 50, 50),
            comment="Dual 3-operator horn stacks with subtle lip pitch envelope",
        ),
        PatchRecipe(
            "Warm Flugelhorn", "FLUGELHORN", "FM Brass", 4, 5,
            (brass_mod(68, 2, r1=60, l2=74, l3=64), brass_mod(76, 1, r1=58, l2=78, l3=70), brass_carrier(95, 1, 0, 6, r1=64), brass_mod(64, 2, r1=62, l2=68, l3=58), brass_mod(73, 1, r1=60, l2=74, l3=66), brass_carrier(91, 1, 0, 8, r1=64)),
            lfo_speed=33, lfo_delay=36, lfo_pmd=10, comment="Mellow expressive brass solo/section on Algorithm 4",
        ),
        PatchRecipe(
            "Octave Brass Swell", "OCT BRASS ", "FM Brass", 9, 6,
            (brass_mod(72, 2, r1=54), brass_mod(78, 1, r1=52), brass_mod(70, 3, r1=56), brass_carrier(94, 1, 0, 6, r1=58), brass_mod(80, 1, r1=54), brass_carrier(90, 2, 1, 8, r1=56)),
            lfo_speed=32, lfo_delay=46, lfo_pmd=8, comment="Slow-blooming octave brass swell on Algorithm 9",
        ),
        PatchRecipe(
            "Punchy Horn Stab", "HORN STAB ", "FM Brass", 23, 7,
            (brass_mod(83, 1, r1=82, l2=78, l3=68), brass_carrier(95, 1, 0, 5, r1=86), brass_carrier(92, 1, 1, 9, r1=84), brass_mod(78, 2, r1=84, l2=72, l3=58), brass_carrier(89, 2, 0, 7, r1=86), brass_carrier(82, 0, 0, 7, r1=86)),
            pitch_rates=(97, 88, 99, 99), pitch_levels=(53, 50, 50, 50), comment="Tight funk horn section stab on Algorithm 23",
        ),
        PatchRecipe(
            "Cinema Low Brass", "LOW BRASS ", "FM Brass", 24, 7,
            (brass_mod(84, 1, r1=56, l2=82, l3=76), brass_carrier(95, 0, 0, 5, r1=60), brass_carrier(92, 1, 0, 7, r1=60), brass_carrier(88, 1, 1, 9, r1=58), brass_carrier(80, 0, 1, 8, r1=62), brass_carrier(76, 2, 0, 6, r1=58)),
            lfo_speed=30, lfo_delay=48, lfo_pmd=7, comment="Wide cinematic trombone and tuba ensemble on Algorithm 24",
        ),

        # ==================== 5. Pads & Strings (7 -> role: pad) ====================
        PatchRecipe(
            " Lush Ensemble Pad", "LUSH PAD  ", "Pads & Strings", 21, 5,
            (pad_mod(70, 1, 0, 7, r1=38), pad_carrier(93, 1, 0, 4, r1=42, r4=38), pad_carrier(91, 1, 1, 10, r1=40, r4=38), pad_mod(72, 2, 0, 7, r1=36), pad_carrier(89, 2, 0, 5, r1=44, r4=40), pad_carrier(89, 1, 2, 9, r1=38, r4=36)),
            lfo_speed=28, lfo_delay=28, lfo_pmd=8, comment="Four-carrier detuned stereo-like ensemble pad on Algorithm 21",
        ),
        PatchRecipe(
            "Solina String Machine", "STRING MAC", "Pads & Strings", 25, 6,
            (pad_mod(76, 1, 0, 7, r1=46), pad_carrier(93, 1, 0, 5, r1=48, r4=42), pad_carrier(91, 2, 1, 9, r1=46, r4=42), pad_carrier(84, 1, 1, 8, r1=44, r4=40), pad_carrier(80, 2, 0, 6, r1=44, r4=40), pad_carrier(74, 4, 1, 10, r1=42, r4=38)),
            lfo_speed=35, lfo_delay=10, lfo_pmd=9, comment="Vintage divide-down ensemble strings on Algorithm 25",
        ),
        PatchRecipe(
            "Aurora Glass Choir", "AURORA PAD", "Pads & Strings", 30, 4,
            (pad_carrier(88, 1, 0, 6, r1=36, r4=36), pad_mod(66, 4, 0, 7, r1=34), pad_mod(70, 2, 0, 7, r1=36), pad_carrier(92, 2, 1, 8, r1=38, r4=36), pad_carrier(84, 3, 0, 5, r1=34, r4=36), pad_carrier(78, 5, 0, 9, r1=32, r4=34)),
            lfo_speed=25, lfo_delay=32, lfo_pmd=7, comment="Formant-tinted airy glass choir pad on Algorithm 30",
        ),
        PatchRecipe(
            "Warm Analog Cloud", "WARM CLOUD", "Pads & Strings", 5, 5,
            (pad_mod(72, 1, 0, 7, r1=36), pad_carrier(93, 1, 0, 5, r1=40, r4=36), pad_mod(68, 1, 1, 7, r1=38), pad_carrier(92, 1, 1, 9, r1=38, r4=36), pad_mod(62, 2, 0, 7, r1=34), pad_carrier(85, 0, 0, 7, r1=42, r4=38)),
            lfo_speed=26, lfo_delay=30, lfo_pmd=6, comment="Warm sub-reinforced analog drift pad",
        ),
        PatchRecipe(
            "Bowed Cello Section", "CELLO SECT", "Pads & Strings", 3, 6,
            (pad_mod(68, 3, 0, 7, r1=48), pad_mod(76, 1, 0, 6, r1=46), pad_carrier(94, 1, 0, 5, r1=50, r4=44), pad_mod(64, 2, 0, 7, r1=46), pad_mod(74, 1, 1, 8, r1=44), pad_carrier(92, 0, 0, 9, r1=48, r4=44)),
            lfo_speed=33, lfo_delay=34, lfo_pmd=8, comment="Rosin-textured bowed low strings section",
        ),
        PatchRecipe(
            "Starlight Shimmer", "STARLIGHT ", "Pads & Strings", 19, 3,
            (pad_mod(66, 7, 1, 7, r1=32, l3=62), pad_carrier(88, 2, 0, 5, r1=36, r4=34), pad_carrier(88, 2, 1, 9, r1=34, r4=34), pad_mod(62, 3, 0, 7, r1=38), pad_mod(70, 1, 0, 7, r1=40), pad_carrier(94, 1, 0, 7, r1=40, r4=36)),
            lfo_speed=24, lfo_delay=26, lfo_pmd=7, comment="Slow evolving harmonic overtone pad",
        ),
        PatchRecipe(
            "Horizon Fifths Pad", "FIFTHS PAD", "Pads & Strings", 22, 4,
            (pad_mod(70, 1, 0, 7, r1=38), pad_carrier(93, 1, 0, 5, r1=40, r4=38), pad_carrier(90, 1, 1, 9, r1=40, r4=38), pad_carrier(84, 3, 0, 7, r1=36, r4=36), pad_mod(66, 2, 0, 7, r1=38), pad_carrier(86, 2, 0, 6, r1=40, r4=38)),
            lfo_speed=27, lfo_delay=30, lfo_pmd=6, comment="Open fifths ambient horizon pad",
        ),

        # ==================== 6. FM Leads (7 -> role: lead) ====================
        PatchRecipe(
            "Fusion Sync Lead", "SYNC LEAD ", "FM Leads", 1, 7,
            (lead_mod(74, 5, r1=92, l2=74, l3=58), lead_mod(78, 3, r1=90, l2=78, l3=64), lead_mod(82, 2, r1=88, l2=82, l3=72), lead_carrier(95, 1, 0, 6, r1=92), lead_mod(76, 1, r1=90), lead_carrier(92, 1, 1, 8, r1=92)),
            lfo_speed=37, lfo_delay=34, lfo_pmd=12, comment="Searing harmonic-sync fusion solo lead",
        ),
        PatchRecipe(
            "Jazz Fusion Lead", "FUSION LD ", "FM Leads", 7, 6,
            (lead_mod(72, 2, r1=90), lead_mod(78, 1, r1=88), lead_mod(70, 4, r1=94, l2=58, l3=36), lead_carrier(95, 1, 0, 6, r1=92), lead_mod(74, 2, r1=88), lead_carrier(91, 2, 1, 8, r1=90)),
            lfo_speed=36, lfo_delay=32, lfo_pmd=11, comment="Articulate jazz-rock expressive FM lead",
        ),
        PatchRecipe(
            "Cyber Saw Lead", "CYBER SAW ", "FM Leads", 16, 7,
            (lead_mod(76, 1, r1=94), lead_mod(82, 1, r1=92), lead_mod(72, 3, r1=94, l2=66, l3=48), lead_mod(76, 2, r1=92), lead_mod(70, 4, r1=96, l2=54, l3=30), lead_carrier(97, 1, 0, 7, r1=95)),
            lfo_speed=38, lfo_delay=36, lfo_pmd=10, comment="Aggressive bright sawtooth-spectrum FM lead",
        ),
        PatchRecipe(
            "Velvet Flute Lead", "VELVT FLUT", "FM Leads", 11, 3,
            (lead_mod(66, 2, r1=68, l2=68, l3=60), lead_mod(58, 7, r1=84, l2=30, l3=0), lead_carrier(95, 1, 0, 6, r1=70), lead_mod(56, 5, r1=82, l2=26, l3=0), lead_mod(64, 2, r1=68, l2=64, l3=56), lead_carrier(91, 2, 0, 8, r1=70)),
            lfo_speed=35, lfo_delay=28, lfo_pmd=11, comment="Breathy chiff attack into lyrical woodwind solo lead",
        ),
        PatchRecipe(
            "Square Chiptune Lead", "SQUARE LD ", "FM Leads", 6, 2,
            (lead_mod(78, 2, r1=96, l2=86, l3=84), lead_carrier(95, 1, 0, 6, r1=96), lead_mod(74, 4, r1=96, l2=74, l3=70), lead_carrier(88, 1, 1, 8, r1=96), lead_mod(68, 6, r1=96, l2=58, l3=50), lead_carrier(80, 2, 0, 7, r1=96)),
            lfo_speed=40, lfo_delay=30, lfo_pmd=9, comment="Odd-harmonic 1:2 FM hollow square-wave lead",
        ),
        PatchRecipe(
            "Glass Whistle Lead", "WHISTLE LD", "FM Leads", 28, 3,
            (lead_carrier(95, 2, 0, 7, r1=74), lead_mod(60, 5, r1=86, l2=32, l3=16), lead_mod(66, 2, r1=72, l2=62, l3=52), lead_carrier(90, 1, 0, 6, r1=74), lead_mod(62, 3, r1=74, l2=54, l3=44), lead_carrier(86, 2, 1, 8, r1=72)),
            lfo_speed=36, lfo_delay=24, lfo_pmd=12, comment="Pure singing sine-plus-chiff whistle lead",
        ),
        PatchRecipe(
            "Overdrive Guitar Lead", "OVERDRIVE ", "FM Leads", 4, 7,
            (lead_mod(78, 3, r1=92, l2=76, l3=64), lead_mod(84, 1, r1=90, l2=84, l3=76), lead_carrier(95, 1, 0, 6, r1=94), lead_mod(74, 2, r1=92, l2=74, l3=62), lead_mod(82, 1, r1=90, l2=82, l3=74), lead_carrier(93, 1, 1, 8, r1=94)),
            lfo_speed=36, lfo_delay=38, lfo_pmd=13, comment="High-feedback screaming sustained guitar lead",
        ),

        # ==================== 7. Plucks & Clavs (6 -> role: arp) ====================
        PatchRecipe(
            "Funky Clavinet", "FUNK CLAV ", "Plucks & Clavs", 27, 6,
            (pluck_mod(78, 3, r2=74, r3=48), pluck_mod(74, 7, r2=82, r3=58), pluck_carrier(96, 1, 0, 6, r2=64, r3=40), pluck_mod(80, 2, r2=72, r3=46), pluck_carrier(92, 1, 1, 8, r2=64, r3=40), pluck_carrier(82, 2, 0, 7, r2=68, r3=44)),
            comment="Crisp asymmetric pickup clavinet snap on Algorithm 27",
        ),
        PatchRecipe(
            "Digital Harpsichord", "HARPSICHRD", "Plucks & Clavs", 10, 6,
            (pluck_mod(76, 4, r2=76, r3=50), pluck_mod(74, 6, r2=80, r3=56), pluck_carrier(94, 1, 0, 6, r2=62, r3=36), pluck_mod(74, 3, r2=78, r3=52), pluck_mod(78, 2, r2=72, r3=48), pluck_carrier(91, 2, 1, 8, r2=64, r3=38)),
            comment="Baroque 8-foot + 4-foot plucked quill harpsichord",
        ),
        PatchRecipe(
            "Koto Silk Pluck", "SILK KOTO ", "Plucks & Clavs", 14, 5,
            (pluck_mod(76, 5, 12, r2=82, r3=58), pluck_mod(72, 2, 0, r2=78, r3=52), pluck_mod(80, 1, 0, r2=72, r3=46), pluck_carrier(96, 1, 0, 7, r2=62, r3=38), pluck_mod(72, 3, 0, r2=76, r3=50), pluck_carrier(88, 1, 1, 8, r2=64, r3=40)),
            pitch_rates=(98, 86, 99, 99), pitch_levels=(53, 50, 50, 50), comment="Plucked bridge twang with micro-pitch attack bend",
        ),
        PatchRecipe(
            "Nylon Arp Guitar", "NYLON ARP ", "Plucks & Clavs", 15, 4,
            (pluck_mod(70, 3, r2=78, r3=54), pluck_mod(68, 4, r2=82, r3=58), pluck_mod(76, 1, r2=70, r3=44), pluck_carrier(96, 1, 0, 6, r2=60, r3=34), pluck_mod(72, 2, r2=74, r3=48), pluck_carrier(90, 1, 0, 8, r2=62, r3=36)),
            comment="Warm acoustic nylon arpeggio pluck",
        ),
        PatchRecipe(
            "Neon Synth Pluck", "NEON PLUCK", "Plucks & Clavs", 23, 5,
            (pluck_mod(80, 2, r2=76, r3=50), pluck_carrier(94, 1, 0, 5, r2=66, r3=42), pluck_carrier(94, 1, 1, 9, r2=66, r3=42), pluck_mod(76, 3, r2=78, r3=54), pluck_carrier(88, 2, 0, 7, r2=68, r3=46), pluck_carrier(82, 0, 0, 7, r2=68, r3=46)),
            comment="Punchy detuned electronic arpeggio pluck",
        ),
        PatchRecipe(
            "Crystal Harp Arp", "CRYSTL HRP", "Plucks & Clavs", 26, 2,
            (pluck_mod(72, 3, r2=74, r3=46), pluck_mod(66, 8, r2=84, r3=60), pluck_carrier(95, 1, 0, 6, r2=58, r3=30, r4=48), pluck_mod(68, 4, r2=76, r3=48), pluck_carrier(90, 2, 1, 8, r2=60, r3=32, r4=48), pluck_carrier(84, 1, 0, 7, r2=56, r3=28, r4=48)),
            comment="Sparkling harp pluck designed for fast arpeggios",
        ),
    ]

    # Fix accidental leading whitespace if any
    cleaned = [
        PatchRecipe(
            name=r.name.strip(),
            short_name=r.short_name,
            category=r.category,
            algorithm=r.algorithm,
            feedback=r.feedback,
            ops=r.ops,
            lfo_speed=r.lfo_speed,
            lfo_delay=r.lfo_delay,
            lfo_pmd=r.lfo_pmd,
            lfo_amd=r.lfo_amd,
            lfo_sync=r.lfo_sync,
            lfo_wave=r.lfo_wave,
            lfo_pms=r.lfo_pms,
            pitch_rates=r.pitch_rates,
            pitch_levels=r.pitch_levels,
            transpose=r.transpose,
            comment=r.comment,
        )
        for r in recipes
    ]

    if len(cleaned) != 48:
        raise AssertionError(f"Expected 48 recipes, got {len(cleaned)}")

    used_algs = {r.algorithm for r in cleaned}
    missing_algs = set(range(1, 33)) - used_algs
    if missing_algs:
        raise AssertionError(f"Recipes missed algorithms: {sorted(missing_algs)}")

    return cleaned


def main() -> int:
    root_dir = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Generate 48 clean-room 155-byte FM presets and Schema-v1 preset-manifest.json."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=root_dir / "wasm" / "patches",
        help="Directory where patches_factory/<Category>/<Name>.dx7 files live",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=root_dir / "build-wasm" / "preset-manifest.json",
        help="Output path for Schema-v1 preset-manifest.json",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Emit minified JSON",
    )
    args = parser.parse_args()

    data_dir = args.data_dir.resolve()
    factory_dir = data_dir / "patches_factory"
    factory_dir.mkdir(parents=True, exist_ok=True)

    recipes = build_recipes()
    presets: list[dict[str, Any]] = []
    role_counts: dict[str, int] = {}

    for recipe in recipes:
        raw = encode_unpacked_155(recipe)
        cat_dir = factory_dir / recipe.category
        cat_dir.mkdir(parents=True, exist_ok=True)
        patch_file = cat_dir / f"{recipe.name}.dx7"
        patch_file.write_bytes(raw)

        rel_path = patch_file.relative_to(data_dir).as_posix()
        role = CATEGORY_TO_ROLE[recipe.category]
        role_counts[role] = role_counts.get(role, 0) + 1
        preset_id = f"factory/{slugify(recipe.category)}/{slugify(recipe.name)}"

        presets.append(
            {
                "id": preset_id,
                "name": recipe.name,
                "source": "factory",
                "folder": recipe.category,
                "category": recipe.category,
                "role": role,
                "author": "Signals & Sorcery",
                "comment": recipe.comment,
                "fxpPath": rel_path,
                "sizeBytes": len(raw),
                "sha256": sha256_bytes(raw),
                "hasFxpHeader": False,
                "algorithm": recipe.algorithm,
                "feedback": recipe.feedback,
                "requiredAssets": [],
                "usesAudioInput": False,
                "shuffleEligible": True,
            }
        )

    manifest = {
        "schemaVersion": 1,
        "engine": "msfa-dx7-wasm",
        "bootPack": {
            "embeddedInWasm": [],
            "recommendedMemfsAssets": [],
        },
        "stats": {
            "totalPresets": len(presets),
            "shuffleEligible": len(presets),
            "externalAssetCount": 0,
            "parseErrors": 0,
            "roles": dict(sorted(role_counts.items())),
        },
        "assets": {},
        "presets": presets,
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as fh:
        if args.compact:
            json.dump(manifest, fh, separators=(",", ":"), ensure_ascii=False)
        else:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
            fh.write("\n")

    print(
        f"Generated {len(presets)} clean-room 155-byte FM patches across 32 algorithms -> "
        f"{args.output} ({args.output.stat().st_size / 1024:.1f} KB), roles={manifest['stats']['roles']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
