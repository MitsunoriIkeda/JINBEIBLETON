"""
Articulation & Synth Patch Engine for JINBEIBLETON v2.0.
1. Zero-preset Ableton native synth sound design recipes (Wavetable, Drift, Operator, Drum Rack)
   + FX chains so AI agents can sculpt Reese Bass, Sub Bass, Chill Rhodes, Dramatic Strings,
   Plucks, and Pads in real time without pre-made presets.
2. Film-score Strings Articulation processor: adds Keyswitches (Legato, Sustain, Spiccato,
   Pizzicato, Tremolo), legato note overlaps, and exports high-resolution MIDI files with
   smooth CC1 (Modulation/Dynamics) & CC11 (Expression) swells.
"""

import math
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from mido import Message, MetaMessage, MidiFile, MidiTrack, bpm2tempo


# Standard Kontakt / Spitfire / NI Orchestra Keyswitch Map (C0 = MIDI 24 or C-1 = MIDI 12; configurable)
DEFAULT_KEYSWITCH_MAP: Dict[str, int] = {
    "sustain": 24,    # C0
    "legato": 24,     # C0
    "staccato": 26,   # D0
    "spiccato": 26,   # D0
    "pizzicato": 28,  # E0
    "tremolo": 29,    # F0
    "marcato": 31,    # G0
}


SYNTH_PATCH_RECIPES: Dict[str, Dict[str, Any]] = {
    "reese_bass": {
        "fallback_instrument": "Wavetable",
        "color_index": 13,
        "volume_db": -6.5,
        "device_parameters": [
            {"parameter_name": "Osc 1 Pos", "value": 0.65, "normalized": True},
            {"parameter_name": "Osc 2 On", "value": 1.0, "normalized": True},
            {"parameter_name": "Osc 2 Pos", "value": 0.68, "normalized": True},
            {"parameter_name": "Sub On", "value": 1.0, "normalized": True},
            {"parameter_name": "Sub Gain", "value": 0.65, "normalized": True},
            {"parameter_name": "Filter 1 Freq", "value": 0.34, "normalized": True},
            {"parameter_name": "Filter 1 Res", "value": 0.24, "normalized": True},
            {"parameter_name": "Amp Attack", "value": 0.08, "normalized": True},
            {"parameter_name": "Amp Sustain", "value": 0.88, "normalized": True},
            {"parameter_name": "Amp Release", "value": 0.25, "normalized": True},
            {"parameter_name": "Unison Amount", "value": 0.58, "normalized": True},
        ],
        "fx_chain": [
            {
                "name": "Chorus-Ensemble",
                "parameters": [{"parameter_name": "Dry/Wet", "value": 0.32, "normalized": True}],
            },
            {
                "name": "Saturator",
                "parameters": [
                    {"parameter_name": "Drive", "value": 0.35, "normalized": True},
                    {"parameter_name": "Dry/Wet", "value": 0.65, "normalized": True},
                ],
            },
        ],
    },
    "sub_bass": {
        "fallback_instrument": "Operator",
        "color_index": 13,
        "volume_db": -6.0,
        "device_parameters": [
            {"parameter_name": "Filter Freq", "value": 0.24, "normalized": True},
            {"parameter_name": "A Sustain", "value": 0.9, "normalized": True},
        ],
        "fx_chain": [
            {
                "name": "Saturator",
                "parameters": [{"parameter_name": "Drive", "value": 0.22, "normalized": True}],
            }
        ],
    },
    "chill_keys": {
        "fallback_instrument": "Electric",
        "color_index": 11,
        "volume_db": -7.5,
        "device_parameters": [
            {"parameter_name": "Cutoff", "value": 0.42, "normalized": True},
            {"parameter_name": "Release", "value": 0.40, "normalized": True},
        ],
        "fx_chain": [
            {
                "name": "Chorus-Ensemble",
                "parameters": [{"parameter_name": "Dry/Wet", "value": 0.28, "normalized": True}],
            },
            {
                "name": "Reverb",
                "parameters": [{"parameter_name": "Dry/Wet", "value": 0.26, "normalized": True}],
            },
        ],
    },
    "dramatic_strings": {
        "fallback_instrument": "Wavetable",
        "color_index": 25,
        "volume_db": -6.5,
        "device_parameters": [
            {"parameter_name": "Osc 1 Pos", "value": 0.55, "normalized": True},
            {"parameter_name": "Osc 2 On", "value": 1.0, "normalized": True},
            {"parameter_name": "Osc 2 Pos", "value": 0.50, "normalized": True},
            {"parameter_name": "Filter 1 Freq", "value": 0.58, "normalized": True},
            {"parameter_name": "Filter 1 Res", "value": 0.12, "normalized": True},
            {"parameter_name": "Amp Attack", "value": 0.36, "normalized": True},
            {"parameter_name": "Amp Sustain", "value": 0.85, "normalized": True},
            {"parameter_name": "Amp Release", "value": 0.48, "normalized": True},
            {"parameter_name": "Unison Amount", "value": 0.62, "normalized": True},
        ],
        "fx_chain": [
            {
                "name": "Reverb",
                "parameters": [
                    {"parameter_name": "Decay Time", "value": 0.52, "normalized": True},
                    {"parameter_name": "Dry/Wet", "value": 0.38, "normalized": True},
                ],
            }
        ],
    },
    "synth_lead": {
        "fallback_instrument": "Drift",
        "color_index": 11,
        "volume_db": -7.0,
        "device_parameters": [
            {"parameter_name": "Cutoff", "value": 0.62, "normalized": True},
            {"parameter_name": "Resonance", "value": 0.20, "normalized": True},
            {"parameter_name": "Attack", "value": 0.05, "normalized": True},
            {"parameter_name": "Release", "value": 0.28, "normalized": True},
        ],
        "fx_chain": [
            {
                "name": "Delay",
                "parameters": [{"parameter_name": "Dry/Wet", "value": 0.22, "normalized": True}],
            },
            {
                "name": "Reverb",
                "parameters": [{"parameter_name": "Dry/Wet", "value": 0.25, "normalized": True}],
            },
        ],
    },
    "lush_pad": {
        "fallback_instrument": "Wavetable",
        "color_index": 48,
        "volume_db": -9.0,
        "device_parameters": [
            {"parameter_name": "Osc 1 Pos", "value": 0.45, "normalized": True},
            {"parameter_name": "Filter 1 Freq", "value": 0.46, "normalized": True},
            {"parameter_name": "Amp Attack", "value": 0.48, "normalized": True},
            {"parameter_name": "Amp Release", "value": 0.55, "normalized": True},
            {"parameter_name": "Unison Amount", "value": 0.55, "normalized": True},
        ],
        "fx_chain": [
            {
                "name": "Chorus-Ensemble",
                "parameters": [{"parameter_name": "Dry/Wet", "value": 0.35, "normalized": True}],
            },
            {
                "name": "Reverb",
                "parameters": [{"parameter_name": "Dry/Wet", "value": 0.45, "normalized": True}],
            },
        ],
    },
    "drums_punch": {
        "fallback_instrument": "Drum Rack",
        "color_index": 1,
        "volume_db": -4.5,
        "device_parameters": [],
        "fx_chain": [
            {
                "name": "Drum Buss",
                "parameters": [
                    {"parameter_name": "Drive", "value": 0.28, "normalized": True},
                    {"parameter_name": "Crunch", "value": 0.22, "normalized": True},
                    {"parameter_name": "Dry/Wet", "value": 0.65, "normalized": True},
                ],
            }
        ],
    },
}


def get_patch_recipe(patch_style: str) -> Dict[str, Any]:
    key = (patch_style or "").lower().strip()
    if key in SYNTH_PATCH_RECIPES:
        return SYNTH_PATCH_RECIPES[key]
    if "reese" in key or "リーズ" in key or "dnb_bass" in key:
        return SYNTH_PATCH_RECIPES["reese_bass"]
    if "sub" in key or "808" in key or "bass" in key:
        return SYNTH_PATCH_RECIPES["sub_bass"]
    if "string" in key or "orch" in key or "ストリングス" in key or "劇伴" in key:
        return SYNTH_PATCH_RECIPES["dramatic_strings"]
    if "rhodes" in key or "chill" in key or "key" in key or "piano" in key:
        return SYNTH_PATCH_RECIPES["chill_keys"]
    if "pad" in key or "ambient" in key:
        return SYNTH_PATCH_RECIPES["lush_pad"]
    if "drum" in key or "beat" in key:
        return SYNTH_PATCH_RECIPES["drums_punch"]
    return SYNTH_PATCH_RECIPES["synth_lead"]


def apply_strings_articulation_and_export_cc_midi(
    notes: List[Dict[str, Any]],
    bpm: float = 120.0,
    clip_length_beats: float = 32.0,
    include_keyswitches: bool = True,
    expression_arc: str = "cinematic_swell",
) -> Tuple[List[Dict[str, Any]], str]:
    """
    Enhances string/orchestral notes with:
    1. Articulation-specific duration/overlap shaping (legato overlap, spiccato crispness)
    2. Optional Keyswitch trigger notes slightly ahead of articulation transitions
    3. Full expressive .mid export containing smooth CC1 (Modulation) & CC11 (Expression) swells!
    Returns (processed_notes_for_live_clip, public_midi_url).
    """
    sorted_notes = sorted(
        notes,
        key=lambda n: float(n.get("time", n.get("start_time", 0.0))),
    )
    processed: List[Dict[str, Any]] = []
    last_articulation = None

    for idx, raw in enumerate(sorted_notes):
        t = max(0.0, float(raw.get("time", raw.get("start_time", 0.0))))
        dur = max(0.1, float(raw.get("duration", 1.0)))
        pitch = max(0, min(127, int(raw.get("pitch", 60))))
        vel = max(1, min(127, int(raw.get("velocity", 88))))
        art = str(raw.get("articulation", "")).lower().strip()
        if not art:
            art = "spiccato" if dur <= 0.4 else "legato"

        # Insert keyswitch note 0.04 beats before articulation change (only for 3rd-party orchestral libs)
        if include_keyswitches and art != last_articulation and art in DEFAULT_KEYSWITCH_MAP:
            ks_pitch = DEFAULT_KEYSWITCH_MAP[art]
            if pitch > 35:  # Avoid colliding if bass note itself is in C0 octave
                ks_time = max(0.0, t - 0.04)
                processed.append({
                    "pitch": ks_pitch,
                    "time": ks_time,
                    "duration": 0.12,
                    "velocity": 100,
                    "muted": False,
                })
            last_articulation = art

        # Shape note length for articulation realism
        if art in ("legato", "sustain"):
            shaped_dur = dur + 0.05  # Slight overlap triggers true legato transitions
        elif art in ("spiccato", "staccato"):
            shaped_dur = min(dur, 0.22)
            vel = min(127, int(vel * 1.08))
        elif art == "pizzicato":
            shaped_dur = min(dur, 0.30)
        else:
            shaped_dur = dur

        processed.append({
            "pitch": pitch,
            "time": t,
            "duration": shaped_dur,
            "velocity": vel,
            "muted": False,
        })

    # Export expressive .mid with CC1 (Modulation/Dynamics) & CC11 (Expression)
    ticks_per_beat = 480
    mid = MidiFile(ticks_per_beat=ticks_per_beat)
    track = MidiTrack()
    mid.tracks.append(track)
    track.append(MetaMessage("set_tempo", tempo=bpm2tempo(max(40.0, float(bpm))), time=0))

    events: List[Tuple[int, str, int, int]] = []
    for n in processed:
        on_tick = max(0, int(round(n["time"] * ticks_per_beat)))
        off_tick = max(on_tick + 15, int(round((n["time"] + n["duration"]) * ticks_per_beat)))
        events.append((on_tick, "note_on", n["pitch"], n["velocity"]))
        events.append((off_tick, "note_off", n["pitch"], 0))

    # Generate 1/8-beat smooth CC1 & CC11 dynamic arc across the clip
    steps = max(8, int(clip_length_beats * 2))
    for s in range(steps + 1):
        beat_pos = (s / float(steps)) * clip_length_beats
        tick = int(round(beat_pos * ticks_per_beat))
        phase = s / float(steps)
        if expression_arc == "climax_build":
            curve = 0.32 + 0.66 * (phase ** 1.3)
        else:
            # Natural dramatic phrase breathing + overall cinematic arch
            phrase_wave = 0.5 * (1.0 - math.cos(2.0 * math.pi * (beat_pos / 8.0)))
            arch = math.sin(math.pi * min(1.0, max(0.05, phase)))
            curve = 0.35 + 0.40 * phrase_wave + 0.23 * arch
        cc1_val = max(25, min(125, int(round(curve * 124))))
        cc11_val = max(45, min(127, int(round((0.5 + 0.5 * curve) * 126))))
        events.append((tick, "cc", 1, cc1_val))
        events.append((tick, "cc", 11, cc11_val))

    events.sort(key=lambda e: (e[0], 0 if e[1] == "note_off" else 1))
    current_tick = 0
    for tick, kind, a, b in events:
        delta = max(0, tick - current_tick)
        current_tick = tick
        if kind == "note_on":
            track.append(Message("note_on", note=a, velocity=b, time=delta))
        elif kind == "note_off":
            track.append(Message("note_off", note=a, velocity=0, time=delta))
        elif kind == "cc":
            track.append(Message("control_change", control=a, value=b, time=delta))

    script_dir = Path(__file__).resolve().parent
    out_dir = (script_dir / "../../client/public/samples").resolve()
    if not (out_dir.parent.exists() and os.access(str(out_dir.parent), os.W_OK)):
        out_dir = Path.home() / ".jinbeibleton" / "samples"
    out_dir.mkdir(parents=True, exist_ok=True)
    midi_name = f"strings_expr_{int(time.time())}.mid"
    mid.save(str(out_dir / midi_name))

    return processed, f"/samples/{midi_name}"
