"""
JINBEIBLETON v2.2.1 Section Listener, 1-Beat Harmonic Timeline & Session State Analyzer.
Allows the AI Car Team (GPT-6.3 Astra, Gemini 4, Claude 5.6, Local Ollama) to:
1. Always inspect existing Ableton session state & active tracks in any section
2. Extract 1-beat resolution chord timelines across full 16+ bar sections (with slash-bass,
   secondary dominants like F#7 in B Minor, half-bar changes, 1-beat walkdowns, and triplet feel)
3. Time-align warped Ableton audio stems via warp_markers before CQT chroma & multimodal listening
4. Lock generated MIDI notes to exact chord-change beat boundaries without clobbering non-diatonic chord tones!
"""

import asyncio
import base64
import io
import json
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx
import numpy as np

try:
    import soundfile as sf
except ImportError:
    sf = None

try:
    import librosa
except ImportError:
    librosa = None

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:
    genai = None
    genai_types = None


PITCH_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

NOTE_NAME_TO_PC: Dict[str, int] = {
    "C": 0, "B#": 0,
    "C#": 1, "DB": 1,
    "D": 2,
    "D#": 3, "EB": 3,
    "E": 4, "FB": 4,
    "F": 5, "E#": 5,
    "F#": 6, "GB": 6,
    "G": 7,
    "G#": 8, "AB": 8,
    "A": 9,
    "A#": 10, "BB": 10,
    "B": 11, "CB": 11,
}

# Chord templates: (suffix, intervals_from_root)
CHORD_TEMPLATES: List[Tuple[str, List[int]]] = [
    ("", [0, 4, 7]),
    ("m", [0, 3, 7]),
    ("m7", [0, 3, 7, 10]),
    ("maj7", [0, 4, 7, 11]),
    ("7", [0, 4, 7, 10]),
    ("sus4", [0, 5, 7]),
    ("dim", [0, 3, 6]),
    ("m7b5", [0, 3, 6, 10]),
    ("aug", [0, 4, 8]),
    ("add9", [0, 4, 7, 2]),
]

SUFFIX_TO_INTERVALS: Dict[str, List[int]] = {sfx: ivs for sfx, ivs in CHORD_TEMPLATES}
SUFFIX_TO_INTERVALS.update({
    "M7": [0, 4, 7, 11],
    "maj9": [0, 4, 7, 11, 2],
    "m9": [0, 3, 7, 10, 2],
    "9": [0, 4, 7, 10, 2],
    "sus2": [0, 2, 7],
    "dim7": [0, 3, 6, 9],
    "6": [0, 4, 7, 9],
    "m6": [0, 3, 7, 9],
})

LISTEN_KEYWORDS = [
    "聞いて", "聴いて", "視聴", "きいて", "耳コピ", "音を聞", "音を聴",
    "コード進行に合う", "コード進行に合わ", "コード進行を", "コード進行と",
    "同じコード", "一緒のコード", "コードに合う", "コードに合わ", "コード変わる",
    "コードが変わる", "既存のコード", "今のコード", "それに合わせて", "合わせて",
    "膨らま", "膨らめ", "厚みを", "やり直し", "作り直し", "listen",
]

LISTEN_SPLIT_REGEX = re.compile(
    r"(?:を|の音を|の部分を|のコード進行を|のコードを)?\s*(?:もう1回|もう一回|ちゃんと|しっかり|1回|一回|一度|ちょっと|まず)?\s*"
    r"(?:聞いてみて|聴いてみて|視聴してみて|聞いてから|聴いてから|視聴してから|聞いて|聴いて|視聴して)[、,\s]*"
)

SAME_CHORD_REF_REGEX = re.compile(
    r"(1サビ|2サビ|ラスサビ|大サビ|落ちサビ|サビ|イントロ|intro|1a|2a|aメロ|1b|2b|bメロ|cメロ|bridge|chorus|アウトロ|outro)"
    r"\s*(?:と\s*(?:同じ|一緒の)\s*コード(?:進行)?|の\s*コード(?:進行)?\s*(?:に|と|を|で))",
    re.IGNORECASE,
)

CONNECT_TO_REF_REGEX = re.compile(
    r"(1サビ|2サビ|ラスサビ|サビ|chorus|1b|bメロ)\s*に\s*(?:うまく|綺麗に|自然に)?\s*繋がる",
    re.IGNORECASE,
)

DRUM_TRACK_TOKENS = ("drum", "kick", "snare", "hat", "perc", "808 kit", "909 kit", "606 kit", "core kit", "ドラム", "キック", "スネア")
BASS_TRACK_TOKENS = ("bass", "sub", "trilian", "808 bass", "reese", "ベース")
CHORD_TRACK_TOKENS = ("pf", "piano", "key", "rhodes", "ep", "organ", "pad", "chord", "gt", "guitar", "acoustic", "ピアノ", "エレピ", "コード", "ギター")
STRINGS_TRACK_TOKENS = ("string", "orch", "bbc", "spitfire", "violin", "viola", "cello", "ストリングス", "弦")
VOCAL_LEAD_TOKENS = ("vo", "vocal", "melody", "lead", "sing", "uta", "ボーカル", "歌", "メロ")


def has_listen_intent(prompt_text: str) -> bool:
    low = (prompt_text or "").lower()
    return any(kw in low for kw in LISTEN_KEYWORDS)


def split_listen_and_target_clauses(prompt_text: str) -> Tuple[str, str]:
    """
    Separates the reference section to listen to vs the target section(s) to compose/arrange!
    Handles:
      1) 'サビを1回聞いてみて、そのコード進行に合うように1Aを作って' -> ('サビ', 'そのコード進行に合うように1Aを作って')
      2) 'サビのコード進行を聞いて、それに合わせてストリングス打ち込んで' -> ('サビ', 'それに合わせてストリングス打ち込んで')
      3) '1AとIntroはサビと同じコード進行を使ってアレンジして！1Bはサビにうまく繋がるように！'
         -> ('サビ', '1AとIntroはアレンジして！1Bはうまく繋がるように！')
    """
    txt = (prompt_text or "").strip()
    m = LISTEN_SPLIT_REGEX.search(txt)
    if m:
        before = txt[: m.start()].strip()
        after = txt[m.end() :].strip()
        return before, after

    m_same = SAME_CHORD_REF_REGEX.search(txt)
    if m_same:
        ref_sec = m_same.group(1).strip()
        stripped_target = SAME_CHORD_REF_REGEX.sub(" ", txt)
        stripped_target = CONNECT_TO_REF_REGEX.sub(" ", stripped_target)
        return ref_sec, stripped_target.strip()

    return "", txt


def classify_track_role(track_name: str, devices: Optional[Sequence[str]] = None) -> str:
    joined = f"{track_name or ''} {' '.join(devices or [])}".lower()
    if any(k in joined for k in DRUM_TRACK_TOKENS):
        return "drums"
    if any(k in joined for k in BASS_TRACK_TOKENS):
        return "bass"
    if any(k in joined for k in STRINGS_TRACK_TOKENS):
        return "strings"
    if any(k in joined for k in VOCAL_LEAD_TOKENS):
        return "vocal_or_lead"
    if any(k in joined for k in CHORD_TRACK_TOKENS):
        return "chords"
    return "harmony_or_synth"


def filter_reference_tracks(
    midi_tracks: List[Dict[str, Any]],
    audio_clips: List[Dict[str, Any]],
    exclude_track_names: Optional[Sequence[str]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Filters out previously AI-generated tracks when original human tracks exist in the section,
    preventing 'やり直して' from reading AI's own previous notes as the reference harmony!
    """
    excl_norm = {re.sub(r"\s+", "", (n or "").lower()) for n in (exclude_track_names or []) if n}

    def _is_ai_track(t_name: str) -> bool:
        raw = (t_name or "").strip()
        low_ns = re.sub(r"\s+", "", raw.lower())
        if low_ns in excl_norm:
            return True
        if raw.startswith("AI ") or "jinbei" in low_ns:
            return True
        return False

    kept_midi = [t for t in (midi_tracks or []) if not _is_ai_track(str(t.get("track_name") or ""))]
    kept_audio = [a for a in (audio_clips or []) if not _is_ai_track(str(a.get("track_name") or ""))]

    # Only apply exclusion if at least one real human harmonic MIDI track or audio stem remains
    has_human_harmonic_midi = any(
        classify_track_role(str(t.get("track_name") or ""), t.get("devices")) != "drums" and bool(t.get("notes"))
        for t in kept_midi
    )
    if has_human_harmonic_midi or kept_audio:
        return kept_midi, kept_audio
    return list(midi_tracks or []), list(audio_clips or [])


def parse_chord_symbol(chord_str: str) -> Optional[Dict[str, Any]]:
    """Parses chord symbols like 'Bm7', 'F#7', 'A/C#', 'Gmaj7', 'C#m7b5' into pitch classes."""
    s = (chord_str or "").strip()
    if not s or s in ("N.C.", "NC", "-"):
        return None
    slash_bass_pc: Optional[int] = None
    if "/" in s:
        main_part, bass_part = s.split("/", 1)
        s = main_part.strip()
        bm = re.match(r"^([A-Ga-g][#b]?)", bass_part.strip())
        if bm:
            b_tok = bm.group(1)[0].upper() + bm.group(1)[1:].upper()
            slash_bass_pc = NOTE_NAME_TO_PC.get(b_tok)

    m = re.match(r"^([A-Ga-g][#b]?)(.*)$", s)
    if not m:
        return None
    root_tok = m.group(1)[0].upper() + m.group(1)[1:].upper()
    root_pc = NOTE_NAME_TO_PC.get(root_tok)
    if root_pc is None:
        return None

    rest = m.group(2).strip()
    intervals = SUFFIX_TO_INTERVALS.get(rest)
    if intervals is None:
        low_r = rest.lower()
        if "m7b5" in low_r or "ø" in low_r:
            intervals = [0, 3, 6, 10]
        elif "maj7" in low_r or "△" in low_r:
            intervals = [0, 4, 7, 11]
        elif low_r.startswith("m") and not low_r.startswith("maj"):
            intervals = [0, 3, 7, 10] if "7" in low_r else [0, 3, 7]
        elif "sus4" in low_r:
            intervals = [0, 5, 7]
        elif "dim" in low_r:
            intervals = [0, 3, 6]
        elif "aug" in low_r:
            intervals = [0, 4, 8]
        elif "7" in low_r:
            intervals = [0, 4, 7, 10]
        else:
            intervals = [0, 4, 7]

    chord_pcs = list(dict.fromkeys([(root_pc + iv) % 12 for iv in intervals]))
    bass_pc = slash_bass_pc if slash_bass_pc is not None else root_pc
    if bass_pc not in chord_pcs:
        chord_pcs.append(bass_pc)
    return {
        "chord": chord_str.strip(),
        "root_pc": root_pc,
        "bass_pc": bass_pc,
        "chord_pcs": chord_pcs,
    }


def _score_all_chord_candidates(
    chroma_12: np.ndarray,
    bass_pc: Optional[int] = None,
    bass_is_deep: bool = False,
) -> List[Tuple[float, str, int, int, List[int]]]:
    """
    Returns sorted list of (score, chord_name, root_pc, effective_bass_pc, chord_pcs).
    """
    total = float(np.sum(chroma_12))
    if total <= 1e-6:
        return []
    norm_c = chroma_12 / (np.linalg.norm(chroma_12) + 1e-8)
    scored: List[Tuple[float, str, int, int, List[int]]] = []

    for root in range(12):
        for suffix, intervals in CHORD_TEMPLATES:
            tmpl = np.zeros(12, dtype=np.float32)
            for idx, iv in enumerate(intervals):
                weight = 1.15 if idx == 0 else (0.96 if idx in (1, 2) else 0.72)
                tmpl[(root + iv) % 12] = weight
            tmpl /= np.linalg.norm(tmpl) + 1e-8
            score = float(np.dot(norm_c, tmpl))

            # Penalize 4-note chord templates when the 4th tone isn't truly sounding
            if len(intervals) == 4 and norm_c[(root + intervals[3]) % 12] < 0.19:
                score -= 0.085
            if suffix in ("dim", "aug", "m7b5") and norm_c[(root + intervals[2]) % 12] < 0.22:
                score -= 0.06

            chord_pcs = [(root + iv) % 12 for iv in intervals]
            eff_bass = root
            c_name = f"{PITCH_NAMES[root]}{suffix}"

            if bass_pc is not None:
                if bass_pc == root:
                    score += 0.155
                elif bass_is_deep and bass_pc in chord_pcs[:3]:
                    # First/second inversion slash chord (e.g. A/C#, D/F#, G/B)
                    score += 0.075
                    eff_bass = bass_pc
                    if suffix in ("", "m", "7", "add9"):
                        c_name = f"{PITCH_NAMES[root]}{suffix}/{PITCH_NAMES[bass_pc]}"

            scored.append((score, c_name, root, eff_bass, chord_pcs))

    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def _match_chord_from_chroma(chroma_12: np.ndarray, bass_pc: Optional[int] = None) -> Tuple[str, float]:
    cands = _score_all_chord_candidates(chroma_12, bass_pc=bass_pc, bass_is_deep=False)
    if not cands:
        return "", 0.0
    return cands[0][1], cands[0][0]


def format_chord_timeline_for_prompt(chord_timeline: List[Dict[str, Any]], total_beats: float) -> Tuple[str, str]:
    """
    Formats a 1-beat accurate chord_timeline into:
    1) beat_map_text: explicit bar & beat chord schedule covering the ENTIRE section (e.g. all 16 bars / 64 beats)
    2) compact_summary: concise progression summary for UI display
    """
    if not chord_timeline:
        return "", ""

    num_bars = max(1, int(round(max(4.0, total_beats) / 4.0)))
    bar_tokens: List[str] = []
    compact_bar_chords: List[str] = []

    for bi in range(num_bars):
        b_start = bi * 4.0
        b_end = (bi + 1) * 4.0
        overlapping = [
            seg for seg in chord_timeline
            if float(seg["end_beat"]) > b_start + 0.05 and float(seg["start_beat"]) < b_end - 0.05
        ]
        if not overlapping:
            continue

        sub_parts: List[str] = []
        bar_names: List[str] = []
        for seg in overlapping:
            s_b = max(b_start, float(seg["start_beat"]))
            e_b = min(b_end, float(seg["end_beat"]))
            if e_b - s_b < 0.25:
                continue
            ch = str(seg["chord"])
            bar_names.append(ch)
            if abs(s_b - b_start) < 0.1 and abs(e_b - b_end) < 0.1:
                sub_parts.append(f"{ch}")
            else:
                sub_parts.append(f"Beat {s_b:.1f}-{e_b:.1f}: {ch}")

        if len(sub_parts) == 1 and not sub_parts[0].startswith("Beat "):
            bar_tokens.append(f"Bar {bi + 1} (Beat {b_start:.1f}-{b_end:.1f}): {sub_parts[0]}")
        elif sub_parts:
            bar_tokens.append(f"Bar {bi + 1} ({', '.join(sub_parts)})")

        if bar_names:
            compact_bar_chords.append(" → ".join(bar_names) if len(bar_names) > 1 else bar_names[0])

    beat_map_text = " | ".join(bar_tokens)

    # Compact summary for UI bubble (collapse exact half-repeats like 8+8 identical bars only in short label, NEVER in beat_map_text!)
    disp = compact_bar_chords
    half = len(disp) // 2
    if half >= 4 and len(disp) == half * 2 and disp[:half] == disp[half:]:
        compact_summary = " - ".join(disp[:half]) + " (×2)"
    else:
        compact_summary = " - ".join(disp[:16])

    return beat_map_text, compact_summary


def _detect_triplet_feel_from_notes(all_onsets: List[float]) -> bool:
    if len(all_onsets) < 8:
        return False
    triplet_hits = 0
    sixteenth_hits = 0
    for t in all_onsets:
        frac = t - np.floor(t)
        if 0.28 <= frac <= 0.39 or 0.61 <= frac <= 0.72:
            triplet_hits += 1
        elif 0.20 <= frac <= 0.27 or 0.73 <= frac <= 0.80:
            sixteenth_hits += 1
    return triplet_hits >= 4 and triplet_hits > sixteenth_hits * 1.15


def infer_chords_from_midi_tracks(
    midi_tracks: List[Dict[str, Any]],
    duration_beats: float = 32.0,
    exclude_track_names: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Analyzes 1-beat resolution chord timeline across the FULL section duration (up to 128 beats / 32 bars).
    Accurately captures half-bar (2-beat) chord changes, 1-beat bass walkdowns, slash chords, and non-diatonic dominants.
    """
    filtered_midi, _ = filter_reference_tracks(midi_tracks, [], exclude_track_names=exclude_track_names)
    num_beats = max(4, min(128, int(round(max(4.0, float(duration_beats or 32.0))))))

    beat_chromas = [np.zeros(12, dtype=np.float32) for _ in range(num_beats)]
    beat_bass_pitch: List[Optional[int]] = [None] * num_beats
    beat_lowest_pitch: List[Optional[int]] = [None] * num_beats
    global_chroma = np.zeros(12, dtype=np.float32)

    total_notes = 0
    track_names_used: List[str] = []
    all_onsets: List[float] = []
    lead_pitches: List[int] = []

    for tr in (filtered_midi or []):
        t_name = str(tr.get("track_name") or "")
        role = classify_track_role(t_name, tr.get("devices"))
        notes = tr.get("notes") or []
        if not notes:
            continue

        for n in notes:
            tb = float(n.get("time", 0.0))
            if 0.0 <= tb < num_beats:
                all_onsets.append(tb)

        if role == "drums":
            continue

        # Detect if track is mostly monophonic high melody vs polyphonic chordal/bass
        onsets_rounded = [round(float(n.get("time", 0.0)) * 2.0) for n in notes]
        simultaneous_pairs = len(onsets_rounded) - len(set(onsets_rounded))
        is_polyphonic = simultaneous_pairs >= max(2, len(notes) // 6)
        avg_pitch = float(np.mean([int(n.get("pitch", 60)) for n in notes]))

        if role == "bass" or avg_pitch < 50.0:
            role_weight = 1.45
            is_authoritative_bass = True
        elif role in ("chords", "strings") or is_polyphonic:
            role_weight = 1.35
            is_authoritative_bass = False
        elif role == "vocal_or_lead" or (not is_polyphonic and avg_pitch >= 62.0):
            role_weight = 0.50  # Keep passing melody tones from causing false chord shifts
            is_authoritative_bass = False
            lead_pitches.extend(int(n.get("pitch", 60)) for n in notes)
        else:
            role_weight = 1.0
            is_authoritative_bass = False

        track_names_used.append(t_name)

        for n in notes:
            pitch = int(n.get("pitch", 60))
            start_b = float(n.get("time", 0.0))
            dur_b = max(0.08, float(n.get("duration", 0.5)))
            vel = max(1, int(n.get("velocity", 90)))
            if start_b >= num_beats or start_b + dur_b <= 0.0:
                continue
            s_clamped = max(0.0, start_b)
            e_clamped = min(float(num_beats), start_b + dur_b)
            if e_clamped <= s_clamped:
                continue

            total_notes += 1
            pc = pitch % 12
            b_start = int(s_clamped)
            b_end = min(num_beats - 1, int(max(s_clamped, e_clamped - 0.005)))

            for bi in range(b_start, b_end + 1):
                seg_s = max(s_clamped, float(bi))
                seg_e = min(e_clamped, float(bi + 1))
                overlap = max(0.04, seg_e - seg_s)
                onset_boost = 1.18 if bi == b_start else 1.0
                reg_boost = 1.25 if pitch < 54 else 1.0
                w = overlap * (0.55 + 0.45 * (vel / 127.0)) * role_weight * onset_boost * reg_boost

                beat_chromas[bi][pc] += w
                global_chroma[pc] += w

                if beat_lowest_pitch[bi] is None or pitch < beat_lowest_pitch[bi]:  # type: ignore
                    beat_lowest_pitch[bi] = pitch
                if is_authoritative_bass and pitch < 58:
                    if beat_bass_pitch[bi] is None or pitch < beat_bass_pitch[bi]:  # type: ignore
                        beat_bass_pitch[bi] = pitch

    triplet_feel = _detect_triplet_feel_from_notes(all_onsets)
    if total_notes == 0:
        return {
            "chords": [],
            "chord_timeline": [],
            "beat_map_text": "",
            "chord_summary": "",
            "detected_key": "",
            "notes_count": 0,
            "tracks": [],
            "triplet_feel": triplet_feel,
            "lead_range": None,
        }

    # Decode 1-beat chord sequence with musical hysteresis so real 1-beat/2-beat changes lock on-beat without passing-note flicker
    beat_decoded: List[Optional[Dict[str, Any]]] = [None] * num_beats
    prev_choice: Optional[Dict[str, Any]] = None

    for bi in range(num_beats):
        c_vec = beat_chromas[bi]
        # Slightly blend immediate neighbor context (15%) only when current beat is very sparse
        if float(np.sum(c_vec)) < 0.25 and bi > 0 and float(np.sum(beat_chromas[bi - 1])) > 0.3:
            c_vec = c_vec + 0.35 * beat_chromas[bi - 1]

        low_p = beat_bass_pitch[bi] if beat_bass_pitch[bi] is not None else beat_lowest_pitch[bi]
        bass_pc = (low_p % 12) if low_p is not None else None
        bass_is_deep = (low_p is not None and low_p < 53)

        cands = _score_all_chord_candidates(c_vec, bass_pc=bass_pc, bass_is_deep=bass_is_deep)
        if not cands or cands[0][0] < 0.24:
            beat_decoded[bi] = dict(prev_choice) if prev_choice else None
            continue

        # Persistence bonus depends on metrical position:
        # Bar boundary (beat 0, 4, 8): tiny persistence (0.02) -> welcomes bar changes
        # Half-bar boundary (beat 2, 6, 10): light persistence (0.045) -> catches 2-beat changes cleanly
        # Odd beats (beat 1, 3): moderate persistence (0.085) -> ignores melody passing tones unless bass/triad genuinely changes!
        if bi % 4 == 0:
            persist_bonus = 0.02
        elif bi % 2 == 0:
            persist_bonus = 0.045
        else:
            persist_bonus = 0.085

        best_tuple = cands[0]
        if prev_choice is not None:
            best_adj_score = -99.0
            for sc, cname, rpc, bpc, cpcs in cands[:10]:
                adj = sc
                if cname == prev_choice["chord"]:
                    # Only award full persistence if bass didn't explicitly jump to a non-chord bass note
                    if bass_pc is None or bass_pc == prev_choice["bass_pc"] or not bass_is_deep:
                        adj += persist_bonus
                if adj > best_adj_score:
                    best_adj_score = adj
                    best_tuple = (sc, cname, rpc, bpc, cpcs)

        _, ch_name, root_pc, eff_bass_pc, chord_pcs = best_tuple
        choice = {
            "chord": ch_name,
            "root_pc": root_pc,
            "bass_pc": eff_bass_pc,
            "chord_pcs": chord_pcs,
        }
        beat_decoded[bi] = choice
        prev_choice = choice

    # Backfill any leading rest beats with the first detected chord
    first_valid = next((d for d in beat_decoded if d is not None), None)
    if first_valid is None:
        return {
            "chords": [],
            "chord_timeline": [],
            "beat_map_text": "",
            "chord_summary": "",
            "detected_key": _estimate_key_from_chroma(global_chroma),
            "notes_count": total_notes,
            "tracks": track_names_used,
            "triplet_feel": triplet_feel,
            "lead_range": None,
        }

    for bi in range(num_beats):
        if beat_decoded[bi] is None:
            beat_decoded[bi] = dict(first_valid)

    # Merge consecutive identical beats into exact chord_timeline segments
    chord_timeline: List[Dict[str, Any]] = []
    for bi in range(num_beats):
        cur = beat_decoded[bi]
        assert cur is not None
        if chord_timeline and chord_timeline[-1]["chord"] == cur["chord"]:
            chord_timeline[-1]["end_beat"] = float(bi + 1)
            chord_timeline[-1]["duration"] = float(bi + 1) - chord_timeline[-1]["start_beat"]
        else:
            chord_timeline.append({
                "start_beat": float(bi),
                "end_beat": float(bi + 1),
                "duration": 1.0,
                "chord": cur["chord"],
                "root_pc": cur["root_pc"],
                "bass_pc": cur["bass_pc"],
                "chord_pcs": list(cur["chord_pcs"]),
            })

    beat_map_text, chord_summary = format_chord_timeline_for_prompt(chord_timeline, float(num_beats))
    detected_key = _estimate_key_from_chroma(global_chroma)
    bar_chords = [
        str(beat_decoded[min(num_beats - 1, bi * 4)]["chord"])  # type: ignore
        for bi in range(max(1, num_beats // 4))
    ]
    lead_range = [min(lead_pitches), max(lead_pitches)] if lead_pitches else None

    return {
        "chords": bar_chords,
        "chord_timeline": chord_timeline,
        "beat_map_text": beat_map_text,
        "chord_summary": chord_summary,
        "detected_key": detected_key,
        "notes_count": total_notes,
        "tracks": track_names_used,
        "triplet_feel": triplet_feel,
        "lead_range": lead_range,
    }


def _estimate_key_from_chroma(chroma_12: np.ndarray) -> str:
    if float(np.sum(chroma_12)) <= 1e-6:
        return ""
    maj_prof = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88], dtype=np.float32)
    min_prof = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17], dtype=np.float32)
    norm_c = chroma_12 / (np.linalg.norm(chroma_12) + 1e-8)

    best_key = "C Major"
    best_corr = -99.0
    for root in range(12):
        maj_rot = np.roll(maj_prof, root)
        maj_rot /= np.linalg.norm(maj_rot)
        c_maj = float(np.dot(norm_c, maj_rot))
        if c_maj > best_corr:
            best_corr = c_maj
            best_key = f"{PITCH_NAMES[root]} Major"

        min_rot = np.roll(min_prof, root)
        min_rot /= np.linalg.norm(min_rot)
        c_min = float(np.dot(norm_c, min_rot))
        if c_min > best_corr:
            best_corr = c_min
            best_key = f"{PITCH_NAMES[root]} Minor"
    return best_key


def _beat_to_sample_sec(
    clip_beat: float,
    warp_markers: Optional[Sequence[Dict[str, Any]]],
    fallback_sec_per_beat: float,
) -> float:
    """
    Maps Ableton clip-internal beat time -> exact audio file seconds using piecewise-linear
    Ableton warp_markers ([{beat_time, sample_time}, ...]) when warped!
    """
    pts: List[Tuple[float, float]] = []
    for wm in (warp_markers or []):
        if isinstance(wm, dict) and wm.get("beat_time") is not None and wm.get("sample_time") is not None:
            try:
                pts.append((float(wm["beat_time"]), float(wm["sample_time"])))
            except (TypeError, ValueError):
                continue
    pts.sort(key=lambda x: x[0])

    if len(pts) >= 2:
        if clip_beat <= pts[0][0]:
            db = pts[1][0] - pts[0][0]
            slope = ((pts[1][1] - pts[0][1]) / db) if db > 1e-6 else fallback_sec_per_beat
            return max(0.0, pts[0][1] + (clip_beat - pts[0][0]) * slope)
        if clip_beat >= pts[-1][0]:
            db = pts[-1][0] - pts[-2][0]
            slope = ((pts[-1][1] - pts[-2][1]) / db) if db > 1e-6 else fallback_sec_per_beat
            return max(0.0, pts[-1][1] + (clip_beat - pts[-1][0]) * slope)
        for i in range(len(pts) - 1):
            b0, s0 = pts[i]
            b1, s1 = pts[i + 1]
            if b0 <= clip_beat <= b1:
                if b1 - b0 <= 1e-6:
                    return max(0.0, s0)
                ratio = (clip_beat - b0) / (b1 - b0)
                return max(0.0, s0 + ratio * (s1 - s0))

    if len(pts) == 1:
        return max(0.0, pts[0][1] + (clip_beat - pts[0][0]) * fallback_sec_per_beat)

    return max(0.0, clip_beat * fallback_sec_per_beat)


def mix_section_audio_and_detect_chords(
    audio_clips: List[Dict[str, Any]],
    bpm: float,
    section_start_beat: float,
    section_duration_beats: float,
    exclude_track_names: Optional[Sequence[str]] = None,
) -> Tuple[Optional[bytes], Dict[str, Any]]:
    """
    Slices, warp-aligns, and mixes overlapping Ableton audio clips across up to 45 seconds
    (covering full 16+ bar Choruses!) for multimodal AI listening AND 1-beat CQT chord detection.
    """
    if not audio_clips or librosa is None or sf is None:
        return None, {}

    _, filtered_audio = filter_reference_tracks([], audio_clips, exclude_track_names=exclude_track_names)
    sr = 16000
    sec_per_beat = 60.0 / max(40.0, float(bpm or 120.0))
    covered_beats = min(float(section_duration_beats), 45.0 / sec_per_beat)
    total_sec = max(2.0, covered_beats * sec_per_beat)
    total_samples = int(round(total_sec * sr))
    mix_buf = np.zeros(total_samples, dtype=np.float32)
    mixed_tracks: List[str] = []

    sec_end_beat = section_start_beat + covered_beats

    for ac in filtered_audio[:8]:
        f_path = str(ac.get("file_path") or "")
        if not f_path:
            continue
        t_name = str(ac.get("track_name") or os.path.basename(f_path))
        try:
            if not os.path.exists(f_path):
                continue
        except OSError:
            continue

        clip_start_b = float(ac.get("start_time", section_start_beat))
        clip_end_b = float(ac.get("end_time", sec_end_beat))
        start_marker_b = float(ac.get("start_marker", 0.0))
        is_warped = bool(ac.get("warping"))
        w_markers = ac.get("warp_markers") if is_warped else None

        ov_start_b = max(section_start_beat, clip_start_b)
        ov_end_b = min(sec_end_beat, clip_end_b)
        if ov_end_b <= ov_start_b + 0.05:
            continue

        # Lower drum stem level slightly in harmonic mix so chords stay crisp
        track_gain = 0.45 if classify_track_role(t_name, ac.get("devices")) == "drums" else 1.0

        c_beat_start = (ov_start_b - clip_start_b) + start_marker_b
        c_beat_end = (ov_end_b - clip_start_b) + start_marker_b
        file_s0 = _beat_to_sample_sec(c_beat_start, w_markers, sec_per_beat)
        file_s1 = _beat_to_sample_sec(c_beat_end, w_markers, sec_per_beat)
        read_dur = max(0.1, file_s1 - file_s0 + 0.25)

        try:
            y, _ = librosa.load(f_path, sr=sr, mono=True, offset=file_s0, duration=min(60.0, read_dur))
            if y is None or len(y) < 16:
                continue

            if is_warped and w_markers and len(w_markers) >= 2:
                # Beat-accurate piecewise resampling via warp_markers so audio chords never drift across 16 bars!
                step_b = 1.0
                cur_b = ov_start_b
                while cur_b < ov_end_b - 0.02:
                    nxt_b = min(ov_end_b, cur_b + step_b)
                    cb0 = (cur_b - clip_start_b) + start_marker_b
                    cb1 = (nxt_b - clip_start_b) + start_marker_b
                    s0_rel = max(0.0, _beat_to_sample_sec(cb0, w_markers, sec_per_beat) - file_s0)
                    s1_rel = max(s0_rel + 0.01, _beat_to_sample_sec(cb1, w_markers, sec_per_beat) - file_s0)

                    src_i0 = int(round(s0_rel * sr))
                    src_i1 = min(len(y), int(round(s1_rel * sr)))
                    dst_i0 = int(round((cur_b - section_start_beat) * sec_per_beat * sr))
                    dst_i1 = min(total_samples, int(round((nxt_b - section_start_beat) * sec_per_beat * sr)))

                    if src_i1 - src_i0 >= 8 and dst_i1 - dst_i0 >= 8:
                        seg_y = y[src_i0:src_i1]
                        dst_len = dst_i1 - dst_i0
                        if abs(len(seg_y) - dst_len) <= 4:
                            take = min(len(seg_y), dst_len)
                            mix_buf[dst_i0 : dst_i0 + take] += seg_y[:take] * track_gain
                        else:
                            x_old = np.linspace(0.0, 1.0, num=len(seg_y), endpoint=False)
                            x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
                            mix_buf[dst_i0:dst_i1] += np.interp(x_new, x_old, seg_y).astype(np.float32) * track_gain
                    cur_b = nxt_b
            else:
                dest_offset = int(round((ov_start_b - section_start_beat) * sec_per_beat * sr))
                expected_len = int(round((ov_end_b - ov_start_b) * sec_per_beat * sr))
                avail_len = min(len(y), expected_len, total_samples - dest_offset)
                if dest_offset < total_samples and avail_len > 0:
                    mix_buf[dest_offset : dest_offset + avail_len] += y[:avail_len] * track_gain

            mixed_tracks.append(t_name)
        except Exception as load_err:
            print(f"⚠️ [SECTION AUDIO] Skipping {f_path}: {load_err}")
            continue

    peak = float(np.max(np.abs(mix_buf))) if len(mix_buf) > 0 else 0.0
    if peak <= 1e-4:
        return None, {}

    mix_buf = (mix_buf / peak) * 0.88

    wav_io = io.BytesIO()
    sf.write(wav_io, mix_buf, sr, format="WAV", subtype="PCM_16")
    wav_bytes = wav_io.getvalue()

    # 1-Beat CQT Chroma Chord Timeline for Audio-only / stem-heavy sections
    audio_harmony: Dict[str, Any] = {"tracks": list(dict.fromkeys(mixed_tracks))}
    try:
        chroma = librosa.feature.chroma_cqt(y=mix_buf, sr=sr, hop_length=512)
        frames_per_sec = sr / 512.0
        num_beats = max(4, int(round(covered_beats)))
        global_c = np.sum(chroma, axis=1)

        beat_decoded: List[Dict[str, Any]] = []
        prev_ch: Optional[Dict[str, Any]] = None

        for bi in range(num_beats):
            f_s = int(round(bi * sec_per_beat * frames_per_sec))
            f_e = min(chroma.shape[1], int(round((bi + 1) * sec_per_beat * frames_per_sec)))
            if f_e <= f_s:
                if prev_ch:
                    beat_decoded.append(dict(prev_ch))
                continue
            seg_c = np.mean(chroma[:, f_s:f_e], axis=1)
            cands = _score_all_chord_candidates(seg_c)
            if not cands or cands[0][0] < 0.25:
                if prev_ch:
                    beat_decoded.append(dict(prev_ch))
                continue
            persist = 0.03 if (bi % 4 == 0) else (0.06 if (bi % 2 == 0) else 0.11)
            best_t = cands[0]
            if prev_ch is not None:
                best_adj = -99.0
                for sc, cname, rpc, bpc, cpcs in cands[:8]:
                    adj = sc + (persist if cname == prev_ch["chord"] else 0.0)
                    if adj > best_adj:
                        best_adj = adj
                        best_t = (sc, cname, rpc, bpc, cpcs)
            cur = {
                "chord": best_t[1],
                "root_pc": best_t[2],
                "bass_pc": best_t[3],
                "chord_pcs": list(best_t[4]),
            }
            beat_decoded.append(cur)
            prev_ch = cur

        audio_timeline: List[Dict[str, Any]] = []
        for bi, cur in enumerate(beat_decoded):
            if audio_timeline and audio_timeline[-1]["chord"] == cur["chord"]:
                audio_timeline[-1]["end_beat"] = float(bi + 1)
                audio_timeline[-1]["duration"] = float(bi + 1) - audio_timeline[-1]["start_beat"]
            else:
                audio_timeline.append({
                    "start_beat": float(bi),
                    "end_beat": float(bi + 1),
                    "duration": 1.0,
                    "chord": cur["chord"],
                    "root_pc": cur["root_pc"],
                    "bass_pc": cur["bass_pc"],
                    "chord_pcs": list(cur["chord_pcs"]),
                })

        b_map, c_sum = format_chord_timeline_for_prompt(audio_timeline, float(num_beats))
        audio_harmony["chord_timeline"] = audio_timeline
        audio_harmony["beat_map_text"] = b_map
        audio_harmony["chord_summary"] = c_sum
        audio_harmony["detected_key"] = _estimate_key_from_chroma(global_c)
    except Exception as ch_err:
        print(f"⚠️ [AUDIO CHROMA] {ch_err}")

    return wav_bytes, audio_harmony


def summarize_section_arrangement(
    section_name: str,
    insp_data: Dict[str, Any],
    exclude_track_names: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Produces a structured summary of what tracks, instruments, MIDI parts, and audio stems
    ALREADY exist in the current project & target section so the AI Team always respects existing state!
    """
    session_tracks = insp_data.get("session_tracks") or []
    midi_tracks = insp_data.get("midi_tracks") or []
    audio_clips = insp_data.get("audio_clips") or []
    excl_norm = {re.sub(r"\s+", "", (n or "").lower()) for n in (exclude_track_names or []) if n}

    active_in_section: List[str] = []
    existing_roles: set = set()

    for mt in midi_tracks:
        tn = str(mt.get("track_name") or "MIDI")
        if re.sub(r"\s+", "", tn.lower()) in excl_norm:
            continue
        devs = mt.get("devices") or []
        dev_str = devs[0] if devs else "MIDI"
        n_cnt = len(mt.get("notes") or [])
        role = classify_track_role(tn, devs)
        existing_roles.add(role)
        active_in_section.append(f"{tn} (MIDI/{dev_str}, {n_cnt} notes, role={role})")

    seen_audio_tracks: set = set()
    for ac in audio_clips:
        tn = str(ac.get("track_name") or "Audio")
        if tn in seen_audio_tracks or re.sub(r"\s+", "", tn.lower()) in excl_norm:
            continue
        seen_audio_tracks.add(tn)
        role = classify_track_role(tn, ac.get("devices"))
        existing_roles.add(role)
        active_in_section.append(f"{tn} (Audio stem, role={role})")

    other_project_tracks: List[str] = []
    for st in session_tracks:
        if st.get("muted"):
            continue
        tn = str(st.get("track_name") or "")
        if not st.get("has_clip_in_section") and tn:
            devs = st.get("devices") or []
            d_label = devs[0] if devs else ("MIDI" if st.get("is_midi") else "Audio")
            other_project_tracks.append(f"{tn}({d_label})")

    lines: List[str] = []
    if active_in_section:
        lines.append(f"Existing Active Tracks in '{section_name}': " + "; ".join(active_in_section[:14]))
    else:
        lines.append(f"Existing Active Tracks in '{section_name}': (Currently empty in this section)")
    if other_project_tracks:
        lines.append("Other Tracks in Project: " + ", ".join(other_project_tracks[:12]))

    return {
        "active_tracks": active_in_section,
        "existing_roles": sorted(existing_roles),
        "prompt_summary": "\n".join(lines),
    }


def align_notes_to_chord_timeline(
    notes: List[Dict[str, Any]],
    chord_timeline: List[Dict[str, Any]],
    allowed_key_pcs: List[int],
    part_role: str = "chords",
    clip_beats: float = 32.0,
) -> List[Dict[str, Any]]:
    """
    Locks generated MIDI notes to the exact beat-by-beat chord_timeline:
    1) Preserves non-diatonic chord tones (e.g. A# on F#7 in B Minor, D# on B7, G# on E7)!
    2) Removes clashing diatonic neighbors (e.g. A natural during F#7) so Strings/Keys never clash!
    3) Snaps Bass chord-change downbeats to the exact chord bass_pc (including slash-bass like A/C#)!
    4) Trims sustained notes at chord-change beat boundaries if their pitch is dissonant with the incoming chord!
    """
    if not notes or part_role == "drums" or not chord_timeline:
        return notes

    # Scale timeline proportionally ONLY if target section length differs from reference timeline length
    # (e.g., 16-bar Chorus timeline adapted onto an 8-bar Intro uses first clip_beats of timeline!)
    def _find_seg(beat_t: float) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        t_mod = beat_t
        tl_end = float(chord_timeline[-1]["end_beat"])
        if tl_end > 0.1 and beat_t >= tl_end:
            t_mod = beat_t % tl_end
        for idx, seg in enumerate(chord_timeline):
            if float(seg["start_beat"]) - 0.01 <= t_mod < float(seg["end_beat"]) - 0.0001:
                nxt = chord_timeline[idx + 1] if (idx + 1 < len(chord_timeline)) else None
                return seg, nxt
        return chord_timeline[-1], None

    def _nearest_pitch_in_pcs(pitch: int, target_pcs: Sequence[int], low_lim: int = 12, high_lim: int = 108) -> int:
        if not target_pcs:
            return max(0, min(127, pitch))
        if (pitch % 12) in target_pcs and low_lim <= pitch <= high_lim:
            return pitch
        best_p = pitch
        best_dist = 999
        for cand in range(max(0, pitch - 7), min(128, pitch + 8)):
            if low_lim <= cand <= high_lim and (cand % 12) in target_pcs:
                d = abs(cand - pitch)
                if d < best_dist:
                    best_dist = d
                    best_p = cand
        return max(0, min(127, best_p))

    aligned: List[Dict[str, Any]] = []
    tl_span = float(chord_timeline[-1]["end_beat"])

    for n in notes:
        item = dict(n)
        p = int(item.get("pitch", 60))
        t = float(item.get("time", 0.0))
        dur = float(item.get("duration", 0.5))

        seg, next_seg = _find_seg(t)
        chord_pcs = list(seg.get("chord_pcs") or [])
        bass_pc = int(seg.get("bass_pc", seg.get("root_pc", 0)))
        root_pc = int(seg.get("root_pc", 0))

        # Compute cycle offset when timeline tiles onto a longer section
        cycle_offset = (int(t // tl_span) * tl_span) if (tl_span > 0.1 and t >= tl_span) else 0.0
        seg_abs_start = cycle_offset + float(seg["start_beat"])
        seg_abs_end = cycle_offset + float(seg["end_beat"])

        # Safe passing scale tones for THIS chord: exclude any scale note 1 semitone above a chord tone (b9 / avoid-4th)
        # AND exclude any scale note 1 semitone below a chromatic chord tone (e.g., block A natural against A# in F#7!)
        safe_scale_pcs = [
            spc for spc in (allowed_key_pcs or [])
            if spc in chord_pcs or (
                ((spc - 1) % 12) not in chord_pcs
                and not any(((cpc not in allowed_key_pcs) and abs(((spc - cpc + 6) % 12) - 6) == 1) for cpc in chord_pcs)
            )
        ]
        safe_passing_pcs = list(dict.fromkeys(chord_pcs + safe_scale_pcs))

        if part_role == "bass":
            # Keep bass in solid bass register (31=G1 .. 55=G3)
            while p > 57:
                p -= 12
            while p < 31:
                p += 12
            is_chord_onset = abs(t - seg_abs_start) < 0.36 or (t % 4.0) < 0.2
            if is_chord_onset or dur >= 1.25:
                p = _nearest_pitch_in_pcs(p, [bass_pc], low_lim=31, high_lim=55)
            elif dur >= 0.6:
                p = _nearest_pitch_in_pcs(p, chord_pcs, low_lim=31, high_lim=57)
            else:
                p = _nearest_pitch_in_pcs(p, safe_passing_pcs, low_lim=31, high_lim=57)
        else:
            # Strings / Chords / Keys / Melody:
            # Allow tasteful add9 colour on sustained chords if 9th doesn't clash by 1 semitone with any chord tone
            ninth_pc = (root_pc + 2) % 12
            extended_chord_pcs = list(chord_pcs)
            if ninth_pc in safe_scale_pcs and ((ninth_pc + 1) % 12) not in chord_pcs or ninth_pc in chord_pcs:
                if ((ninth_pc - 1) % 12) not in chord_pcs:
                    extended_chord_pcs = list(dict.fromkeys(chord_pcs + [ninth_pc]))

            sustain_thresh = 1.15 if part_role == "melody" else 0.72
            if (p % 12) in chord_pcs:
                pass  # Exact chord tone (including borrowed / secondary dominant tones!) -> keep untouched!
            elif dur >= sustain_thresh:
                p = _nearest_pitch_in_pcs(p, extended_chord_pcs, low_lim=36, high_lim=96)
            else:
                p = _nearest_pitch_in_pcs(p, safe_passing_pcs, low_lim=36, high_lim=96)

        # Boundary Trim: prevent sustained chord tones from bleeding across a chord change into a clashing chord!
        if next_seg is not None and dur >= 0.70 and (t + dur) > (seg_abs_end + 0.08):
            next_pcs = list(next_seg.get("chord_pcs") or [])
            if next_pcs and (p % 12) not in next_pcs and seg_abs_end > t + 0.22:
                dur = min(dur, max(0.25, seg_abs_end - t))

        item["pitch"] = int(p)
        item["duration"] = round(max(0.08, min(clip_beats - t, dur)), 4)
        aligned.append(item)

    return aligned


def _timeline_from_parsed_segments(
    raw_segments: Any,
    fallback_summary: str,
    total_beats: float,
) -> List[Dict[str, Any]]:
    """Builds a chord_timeline from LLM JSON chord_segments or chord_summary string when audio-only."""
    timeline: List[Dict[str, Any]] = []
    if isinstance(raw_segments, list):
        for seg in raw_segments:
            if not isinstance(seg, dict):
                continue
            ch_info = parse_chord_symbol(str(seg.get("chord") or ""))
            if not ch_info:
                continue
            sb = float(seg.get("start_beat", 0.0))
            eb = float(seg.get("end_beat", sb + 4.0))
            if eb > sb and sb < total_beats:
                timeline.append({
                    "start_beat": sb,
                    "end_beat": min(total_beats, eb),
                    "duration": min(total_beats, eb) - sb,
                    "chord": ch_info["chord"],
                    "root_pc": ch_info["root_pc"],
                    "bass_pc": ch_info["bass_pc"],
                    "chord_pcs": ch_info["chord_pcs"],
                })
    if timeline:
        timeline.sort(key=lambda x: x["start_beat"])
        return timeline

    # Fallback: parse 'Bm7 - Gmaj7 - D - A' evenly into 4-beat bars across total_beats
    tokens = [tok.strip() for tok in re.split(r"\s*(?:\||-|→|➔|,)\s*", fallback_summary or "") if tok.strip()]
    tokens = [re.sub(r"\(×\d+\)", "", t).strip() for t in tokens]
    parsed_list = [parse_chord_symbol(t) for t in tokens]
    valid = [p for p in parsed_list if p is not None]
    if not valid:
        return []
    cursor = 0.0
    idx = 0
    step = 4.0 if len(valid) * 4.0 <= total_beats else max(2.0, total_beats / len(valid))
    while cursor < total_beats - 0.05:
        p = valid[idx % len(valid)]
        eb = min(total_beats, cursor + step)
        timeline.append({
            "start_beat": cursor,
            "end_beat": eb,
            "duration": eb - cursor,
            "chord": p["chord"],
            "root_pc": p["root_pc"],
            "bass_pc": p["bass_pc"],
            "chord_pcs": p["chord_pcs"],
        })
        cursor = eb
        idx += 1
    return timeline


async def listen_and_analyze_section(
    section_name: str,
    bpm: float,
    current_key: str,
    section_start_beat: float,
    section_duration_beats: float,
    midi_tracks: List[Dict[str, Any]],
    audio_clips: List[Dict[str, Any]],
    active_team: Dict[str, Dict[str, Any]],
    keys: Dict[str, str],
    exclude_track_names: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Combines 1-beat MIDI chord timeline analysis + warp-aligned Audio stem CQT + multimodal
    AI listening (Gemini 4 or GPT-6.3 Astra) while keeping MIDI's beat-accurate chord_timeline authoritative!
    """
    midi_harm = infer_chords_from_midi_tracks(
        midi_tracks,
        duration_beats=section_duration_beats,
        exclude_track_names=exclude_track_names,
    )
    wav_bytes, audio_harm = await asyncio.to_thread(
        mix_section_audio_and_detect_chords,
        audio_clips,
        bpm,
        section_start_beat,
        section_duration_beats,
        exclude_track_names,
    )

    has_authoritative_midi = bool(midi_harm.get("notes_count")) and bool(midi_harm.get("chord_timeline"))
    authoritative_timeline: List[Dict[str, Any]] = (
        midi_harm["chord_timeline"]
        if has_authoritative_midi
        else (audio_harm.get("chord_timeline") or [])
    )
    beat_map_text = (
        midi_harm.get("beat_map_text")
        if has_authoritative_midi
        else (audio_harm.get("beat_map_text") or "")
    )
    baseline_chords = midi_harm.get("chord_summary") or audio_harm.get("chord_summary") or ""
    baseline_key = midi_harm.get("detected_key") or audio_harm.get("detected_key") or current_key
    triplet_feel = bool(midi_harm.get("triplet_feel"))
    lead_range = midi_harm.get("lead_range")

    listener_car_id = next(
        (cid for cid, cfg in active_team.items() if cfg["provider"] in ("cloud_openai", "cloud_gemini")),
        next(iter(active_team.keys())),
    )
    listener_cfg = active_team[listener_car_id]
    prov = listener_cfg["provider"]
    mdl = listener_cfg["model"]

    listen_prompt = (
        f"You are listening to the '{section_name}' section of an Ableton Live project "
        f"({int(round(bpm))} BPM, {int(round(section_duration_beats))} beats / {int(round(section_duration_beats / 4.0))} bars).\n"
        f"Detected MIDI Tracks in section: {midi_harm.get('tracks') or 'None'}.\n"
        f"Exact MIDI Beat-by-Beat Chord Map: {beat_map_text or 'N/A'}.\n"
        f"Detected Audio Stems in section: {audio_harm.get('tracks') or 'None'} (Audio CQT hint: {audio_harm.get('beat_map_text') or 'N/A'}).\n"
        f"Rhythmic Subdivision Hint: {'Triplet (3連符) feel detected' if triplet_feel else 'Straight/standard subdivision'}.\n"
        "Listen carefully to the audio (if attached) and harmonic timeline. Output ONLY valid JSON:\n"
        '{"chord_summary": "Bm7 - A/C# → D - Gmaj7 - F#7", "detected_key": "B Minor", '
        '"chord_segments": [{"start_beat": 0.0, "end_beat": 4.0, "chord": "Bm7"}], '
        '"studio_comment": "1サビ（全16小節）をしっかり聴いたよ！2小節目の2拍変化やF#7へ切り替わる拍タイミングもバッチリ把握したから、既存の演奏にピタッと寄り添うように打ち込むね！"}'
    )

    def _finalize_report(parsed_obj: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        nonlocal authoritative_timeline, beat_map_text, baseline_chords, baseline_key
        studio_comment = ""
        if isinstance(parsed_obj, dict):
            studio_comment = str(parsed_obj.get("studio_comment") or "").strip()
            if parsed_obj.get("detected_key") and not has_authoritative_midi:
                baseline_key = str(parsed_obj["detected_key"])
            # Only replace timeline with LLM segments when there were NO MIDI harmony notes (audio-only stem project)
            if not has_authoritative_midi:
                llm_tl = _timeline_from_parsed_segments(
                    parsed_obj.get("chord_segments"),
                    str(parsed_obj.get("chord_summary") or baseline_chords),
                    section_duration_beats,
                )
                if llm_tl:
                    authoritative_timeline = llm_tl
                    beat_map_text, baseline_chords = format_chord_timeline_for_prompt(
                        authoritative_timeline, section_duration_beats
                    )

        if not studio_comment:
            sources_jp = []
            if midi_harm.get("tracks"):
                sources_jp.append(f"MIDI（{', '.join(midi_harm['tracks'][:4])}）")
            if audio_harm.get("tracks"):
                sources_jp.append(f"オーディオ（{', '.join(audio_harm['tracks'][:3])}）")
            src_desc = "＆".join(sources_jp) if sources_jp else "セッション"
            bars_n = int(round(section_duration_beats / 4.0))
            rhythm_note = "・3連符のノリ" if triplet_feel else ""
            if baseline_chords:
                studio_comment = (
                    f"『{section_name}』（全{bars_n}小節）の{src_desc}を1拍単位で解析したよ！"
                    f"進行は『{baseline_chords}』（{baseline_key}{rhythm_note}）で、小節途中のコードチェンジ位置までバッチリロックしたよ！"
                )
            else:
                studio_comment = f"『{section_name}』（全{bars_n}小節 / {baseline_key}）の既存トラック構成を確認したよ！"

        return {
            "listener_car_id": listener_car_id,
            "listener_model": mdl,
            "chord_summary": baseline_chords,
            "chord_timeline": authoritative_timeline,
            "beat_map_text": beat_map_text,
            "detected_key": baseline_key,
            "triplet_feel": triplet_feel,
            "lead_range": lead_range,
            "studio_comment": studio_comment,
            "heard_audio": bool(wav_bytes),
            "heard_midi": has_authoritative_midi,
        }

    # 1. Multimodal Gemini 4 direct audio listening (when audio stems exist or no MIDI chords yet)
    if prov == "cloud_gemini" and (keys.get("gemini") or "").strip() and genai and genai_types and (wav_bytes or not has_authoritative_midi):
        try:
            g_client = genai.Client(api_key=keys["gemini"].strip(), http_options={"api_version": "v1beta"})

            def _call_gem_audio():
                parts_list: List[Any] = []
                if wav_bytes:
                    parts_list.append(genai_types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"))
                parts_list.append(genai_types.Part.from_text(text=listen_prompt))
                for try_m in dict.fromkeys([mdl, "gemini-4-neon", "gemini-helium", "gemini-3-flash-preview"]):
                    try:
                        r = g_client.models.generate_content(model=try_m, contents=parts_list)
                        if r and r.text:
                            return r.text.strip()
                    except Exception:
                        continue
                return ""

            raw_g = await asyncio.to_thread(_call_gem_audio)
            if raw_g:
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_g.strip())
                s_i, e_i = cleaned.find("{"), cleaned.rfind("}")
                if s_i >= 0 and e_i > s_i:
                    return _finalize_report(json.loads(cleaned[s_i : e_i + 1]))
        except Exception as ge:
            print(f"⚠️ [GEMINI LISTEN] {ge}")

    # 2. Multimodal OpenAI / GPT-6.3 Astra direct audio listening
    if prov == "cloud_openai" and (keys.get("openai") or "").strip() and wav_bytes:
        o_key = keys["openai"].strip()
        headers = {"Authorization": f"Bearer {o_key}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                b64_wav = base64.b64encode(wav_bytes).decode("ascii")
                for audio_mdl in dict.fromkeys([mdl, "gpt-6.3-astra", "gpt-4o-audio-preview"]):
                    r_aud = await client.post(
                        "https://api.openai.com/v1/chat/completions",
                        headers=headers,
                        json={
                            "model": audio_mdl,
                            "messages": [
                                {
                                    "role": "user",
                                    "content": [
                                        {"type": "text", "text": listen_prompt},
                                        {"type": "input_audio", "input_audio": {"data": b64_wav, "format": "wav"}},
                                    ],
                                }
                            ],
                        },
                    )
                    if r_aud.status_code == 200:
                        txt_o = (r_aud.json()["choices"][0]["message"].get("content") or "").strip()
                        s_i, e_i = txt_o.find("{"), txt_o.rfind("}")
                        if s_i >= 0 and e_i > s_i:
                            return _finalize_report(json.loads(txt_o[s_i : e_i + 1]))
        except Exception as oe:
            print(f"⚠️ [OPENAI ASTRA LISTEN] {oe}")

    # 3. Fast & 100% deterministic report when MIDI timeline is already crystal-clear or offline Ollama is active
    return _finalize_report(None)
