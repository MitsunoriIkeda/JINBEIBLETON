"""
JINBEIBLETON v2.2 Section Listener & Multimodal Audio/MIDI Harmonic Analyzer.
Allows the AI Car Team (GPT-6.3 Astra, Gemini 4, Claude 5.6, Local Ollama) to:
1. "Listen" to any existing Ableton section (e.g. Chorus / サビ, 1A, or active bars)
2. Extract exact chord progressions from MIDI tracks AND/OR Audio stems (via librosa CQT chroma)
3. Feed a mixed audio snippet directly into multimodal models (Gemini 4 / GPT-6.3 Astra)
   so the AI genuinely hears the tone, groove, and chord progression before composing matching sections!
"""

import asyncio
import base64
import io
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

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

# Chord templates: (suffix, intervals_from_root)
CHORD_TEMPLATES: List[Tuple[str, List[int]]] = [
    ("", [0, 4, 7]),
    ("m", [0, 3, 7]),
    ("m7", [0, 3, 7, 10]),
    ("maj7", [0, 4, 7, 11]),
    ("7", [0, 4, 7, 10]),
    ("sus4", [0, 5, 7]),
    ("dim", [0, 3, 6]),
]

LISTEN_KEYWORDS = [
    "聞いて", "聴いて", "視聴", "きいて", "耳コピ", "音を聞", "音を聴",
    "コード進行に合う", "コード進行に合わ", "コードに合う", "コードに合わ",
    "既存のコード", "今のコード", "listen",
]

LISTEN_SPLIT_REGEX = re.compile(
    r"(?:を|の音を|の部分を)?\s*(?:1回|一回|一度|ちょっと|まず)?\s*(?:聞いてみて|聴いてみて|視聴してみて|聞いてから|聴いてから|視聴してから|聞いて|聴いて|視聴して)[、,\s]*"
)


def has_listen_intent(prompt_text: str) -> bool:
    low = (prompt_text or "").lower()
    return any(kw in low for kw in LISTEN_KEYWORDS)


def split_listen_and_target_clauses(prompt_text: str) -> Tuple[str, str]:
    """
    Splits prompts like:
      'サビを1回聞いてみて、そのコード進行に合うように1Aを作って'
    into:
      listen_clause = 'サビ'
      target_clause = 'そのコード進行に合うように1Aを作って'
    """
    txt = (prompt_text or "").strip()
    m = LISTEN_SPLIT_REGEX.search(txt)
    if m:
        before = txt[: m.start()].strip()
        after = txt[m.end() :].strip()
        return before, after
    return "", txt


def _match_chord_from_chroma(chroma_12: np.ndarray, bass_pc: Optional[int] = None) -> Tuple[str, float]:
    total = float(np.sum(chroma_12))
    if total <= 1e-6:
        return "", 0.0
    norm_c = chroma_12 / (np.linalg.norm(chroma_12) + 1e-8)

    best_name = "C"
    best_score = -1.0
    for root in range(12):
        for suffix, intervals in CHORD_TEMPLATES:
            tmpl = np.zeros(12, dtype=np.float32)
            for idx, iv in enumerate(intervals):
                weight = 1.15 if idx == 0 else (0.95 if idx in (1, 2) else 0.72)
                tmpl[(root + iv) % 12] = weight
            tmpl /= np.linalg.norm(tmpl) + 1e-8
            score = float(np.dot(norm_c, tmpl))
            # Slight penalty for 4-note 7th chords unless 7th tone is genuinely present
            if len(intervals) == 4 and norm_c[(root + intervals[3]) % 12] < 0.18:
                score -= 0.08
            if bass_pc is not None and bass_pc == root:
                score += 0.14
            if score > best_score:
                best_score = score
                best_name = f"{PITCH_NAMES[root]}{suffix}"
    return best_name, best_score


def infer_chords_from_midi_tracks(
    midi_tracks: List[Dict[str, Any]],
    duration_beats: float = 32.0,
) -> Dict[str, Any]:
    """
    Analyzes bar-by-bar chord progression and key center from Ableton MIDI clips in the section.
    """
    num_bars = max(1, min(16, int(round(max(4.0, duration_beats) / 4.0))))
    bar_chromas = [np.zeros(12, dtype=np.float32) for _ in range(num_bars)]
    bar_lowest_pitch: List[Optional[int]] = [None] * num_bars
    global_chroma = np.zeros(12, dtype=np.float32)
    total_notes = 0
    track_names_used: List[str] = []

    for tr in (midi_tracks or []):
        t_name = str(tr.get("track_name") or "")
        # Skip pure drum tracks when detecting harmony
        if any(k in t_name.lower() for k in ("drum", "kick", "snare", "hat", "perc", "808 kit", "909 kit", "ドラム")):
            continue
        notes = tr.get("notes") or []
        if not notes:
            continue
        track_names_used.append(t_name)
        for n in notes:
            pitch = int(n.get("pitch", 60))
            start_b = float(n.get("time", 0.0))
            dur_b = max(0.1, float(n.get("duration", 0.5)))
            vel = max(1, int(n.get("velocity", 90)))
            if start_b < 0 or start_b >= num_bars * 4.0:
                continue
            total_notes += 1
            pc = pitch % 12
            end_b = min(num_bars * 4.0, start_b + dur_b)
            # Distribute energy across all bars the note sustains through
            b_idx_start = int(start_b // 4.0)
            b_idx_end = min(num_bars - 1, int(max(start_b, end_b - 0.01) // 4.0))
            for bi in range(b_idx_start, b_idx_end + 1):
                seg_s = max(start_b, bi * 4.0)
                seg_e = min(end_b, (bi + 1) * 4.0)
                overlap = max(0.05, seg_e - seg_s)
                w = overlap * (0.5 + 0.5 * (vel / 127.0))
                if pitch < 52:
                    w *= 1.25  # Bass register anchor
                bar_chromas[bi][pc] += w
                global_chroma[pc] += w
                if bar_lowest_pitch[bi] is None or pitch < bar_lowest_pitch[bi]:  # type: ignore
                    bar_lowest_pitch[bi] = pitch

    if total_notes == 0:
        return {"chords": [], "chord_summary": "", "detected_key": "", "notes_count": 0, "tracks": []}

    bar_chords: List[str] = []
    for bi in range(num_bars):
        b_low = (bar_lowest_pitch[bi] % 12) if bar_lowest_pitch[bi] is not None else None
        ch_name, conf = _match_chord_from_chroma(bar_chromas[bi], bass_pc=b_low)
        if ch_name and conf > 0.25:
            bar_chords.append(ch_name)
        elif bar_chords:
            bar_chords.append(bar_chords[-1])

    # Compress consecutive identical 8-bar repeats if pattern is 4-bar repeated twice (e.g. A-B-C-D-A-B-C-D -> A - B - C - D)
    display_chords = bar_chords
    if len(bar_chords) == 8 and bar_chords[:4] == bar_chords[4:]:
        display_chords = bar_chords[:4]
    elif len(bar_chords) > 8:
        display_chords = bar_chords[:8]

    detected_key = _estimate_key_from_chroma(global_chroma)
    return {
        "chords": bar_chords,
        "chord_summary": " - ".join(display_chords),
        "detected_key": detected_key,
        "notes_count": total_notes,
        "tracks": track_names_used,
    }


def _estimate_key_from_chroma(chroma_12: np.ndarray) -> str:
    if float(np.sum(chroma_12)) <= 1e-6:
        return ""
    # Krumhansl-Schmuckler major / minor key profiles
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


def mix_section_audio_and_detect_chords(
    audio_clips: List[Dict[str, Any]],
    bpm: float,
    section_start_beat: float,
    section_duration_beats: float,
) -> Tuple[Optional[bytes], Dict[str, Any]]:
    """
    Slices & mixes overlapping Ableton audio clips from the section into a compact 16kHz WAV
    snippet (up to 16 seconds) for multimodal AI listening, AND extracts CQT chroma chords!
    """
    if not audio_clips or librosa is None or sf is None:
        return None, {}

    sr = 16000
    sec_per_beat = 60.0 / max(40.0, float(bpm or 120.0))
    total_sec = min(18.0, max(2.0, section_duration_beats * sec_per_beat))
    total_samples = int(round(total_sec * sr))
    mix_buf = np.zeros(total_samples, dtype=np.float32)
    mixed_tracks: List[str] = []

    for ac in audio_clips[:6]:
        f_path = str(ac.get("file_path") or "")
        if not f_path:
            continue
        try:
            if not os.path.exists(f_path):
                continue
        except OSError:
            continue

        clip_start_b = float(ac.get("start_time", section_start_beat))
        clip_end_b = float(ac.get("end_time", section_start_beat + section_duration_beats))
        start_marker_b = max(0.0, float(ac.get("start_marker", 0.0)))

        ov_start_b = max(section_start_beat, clip_start_b)
        ov_end_b = min(section_start_beat + section_duration_beats, clip_end_b)
        if ov_end_b <= ov_start_b:
            continue

        # Offset inside the audio file & destination offset inside our section buffer
        in_clip_beats = (ov_start_b - clip_start_b) + start_marker_b
        file_offset_sec = max(0.0, in_clip_beats * sec_per_beat)
        read_dur_sec = min(total_sec, (ov_end_b - ov_start_b) * sec_per_beat)
        dest_offset_samples = int(round((ov_start_b - section_start_beat) * sec_per_beat * sr))

        if dest_offset_samples >= total_samples or read_dur_sec <= 0.1:
            continue

        try:
            y, _ = librosa.load(f_path, sr=sr, mono=True, offset=file_offset_sec, duration=read_dur_sec)
            if y is None or len(y) == 0:
                continue
            avail_len = min(len(y), total_samples - dest_offset_samples)
            if avail_len > 0:
                mix_buf[dest_offset_samples : dest_offset_samples + avail_len] += y[:avail_len]
                mixed_tracks.append(str(ac.get("track_name") or os.path.basename(f_path)))
        except Exception as load_err:
            print(f"⚠️ [SECTION AUDIO] Skipping {f_path}: {load_err}")
            continue

    peak = float(np.max(np.abs(mix_buf))) if len(mix_buf) > 0 else 0.0
    if peak <= 1e-4:
        return None, {}

    mix_buf = (mix_buf / peak) * 0.88

    # Encode compact 16-bit PCM WAV in memory for Astra / Gemini 4 listening
    wav_io = io.BytesIO()
    sf.write(wav_io, mix_buf, sr, format="WAV", subtype="PCM_16")
    wav_bytes = wav_io.getvalue()

    # Run bar-synchronized CQT chroma chord detection as instant baseline / Local AI support
    audio_harmony: Dict[str, Any] = {"tracks": list(dict.fromkeys(mixed_tracks))}
    try:
        chroma = librosa.feature.chroma_cqt(y=mix_buf, sr=sr, hop_length=512)
        frames_per_sec = sr / 512.0
        sec_per_bar = 4.0 * sec_per_beat
        num_bars = max(1, min(8, int(round(total_sec / sec_per_bar))))
        bar_chords: List[str] = []
        global_c = np.sum(chroma, axis=1)
        for bi in range(num_bars):
            f_s = int(round(bi * sec_per_bar * frames_per_sec))
            f_e = min(chroma.shape[1], int(round((bi + 1) * sec_per_bar * frames_per_sec)))
            if f_e > f_s:
                seg_c = np.mean(chroma[:, f_s:f_e], axis=1)
                cname, conf = _match_chord_from_chroma(seg_c)
                if cname and conf > 0.25:
                    bar_chords.append(cname)
        if len(bar_chords) == 8 and bar_chords[:4] == bar_chords[4:]:
            bar_chords = bar_chords[:4]
        audio_harmony["chord_summary"] = " - ".join(bar_chords)
        audio_harmony["detected_key"] = _estimate_key_from_chroma(global_c)
    except Exception as ch_err:
        print(f"⚠️ [AUDIO CHROMA] {ch_err}")

    return wav_bytes, audio_harmony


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
) -> Dict[str, Any]:
    """
    Combines exact MIDI note chord analysis + mixed Audio stem CQT + native multimodal
    AI listening (Gemini 4 or GPT-6.3 Astra) to produce the section's harmonic & vibe report.
    """
    midi_harm = infer_chords_from_midi_tracks(midi_tracks, duration_beats=section_duration_beats)
    wav_bytes, audio_harm = await asyncio.to_thread(
        mix_section_audio_and_detect_chords,
        audio_clips,
        bpm,
        section_start_beat,
        section_duration_beats,
    )

    baseline_chords = midi_harm.get("chord_summary") or audio_harm.get("chord_summary") or ""
    baseline_key = midi_harm.get("detected_key") or audio_harm.get("detected_key") or current_key

    # Pick best multimodal listener car (Astra Red Car or Gemini 4 Yellow Car if active!)
    listener_car_id = next(
        (cid for cid, cfg in active_team.items() if cfg["provider"] in ("cloud_openai", "cloud_gemini")),
        next(iter(active_team.keys())),
    )
    listener_cfg = active_team[listener_car_id]
    prov = listener_cfg["provider"]
    mdl = listener_cfg["model"]

    listen_prompt = (
        f"You are listening to the '{section_name}' section of an Ableton Live project ({int(round(bpm))} BPM).\n"
        f"Detected MIDI Tracks in section: {midi_harm.get('tracks') or 'None'} (MIDI chord hint: {midi_harm.get('chord_summary') or 'N/A'}).\n"
        f"Detected Audio Stems in section: {audio_harm.get('tracks') or 'None'} (Audio chroma hint: {audio_harm.get('chord_summary') or 'N/A'}).\n"
        "Listen carefully to the audio (if attached) and harmonic data. Output ONLY valid JSON:\n"
        '{"chord_summary": "Bm7 - Gmaj7 - D - A", "detected_key": "B Minor", '
        '"studio_comment": "サビを聴いたよ！コード進行は『Bm7 - Gmaj7 - D - A』でエモーショナルな広がりがあるね！この進行にピッタリ合うようにアレンジを組もう！"}'
    )

    # 1. Multimodal Gemini 4 direct audio listening!
    if prov == "cloud_gemini" and (keys.get("gemini") or "").strip() and genai and genai_types:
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
                    parsed = json.loads(cleaned[s_i : e_i + 1])
                    return {
                        "listener_car_id": listener_car_id,
                        "listener_model": mdl,
                        "chord_summary": str(parsed.get("chord_summary") or baseline_chords),
                        "detected_key": str(parsed.get("detected_key") or baseline_key),
                        "studio_comment": str(parsed.get("studio_comment") or ""),
                        "heard_audio": bool(wav_bytes),
                        "heard_midi": bool(midi_harm.get("notes_count")),
                    }
        except Exception as ge:
            print(f"⚠️ [GEMINI LISTEN] {ge}")

    # 2. Multimodal OpenAI / GPT-6.3 Astra direct audio listening!
    if prov == "cloud_openai" and (keys.get("openai") or "").strip():
        o_key = keys["openai"].strip()
        headers = {"Authorization": f"Bearer {o_key}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=35.0) as client:
                parsed_o = None
                if wav_bytes:
                    b64_wav = base64.b64encode(wav_bytes).decode("ascii")
                    # Try native audio input with user's Astra model (and audio-capable fallback)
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
                                parsed_o = json.loads(txt_o[s_i : e_i + 1])
                                break
                if parsed_o:
                    return {
                        "listener_car_id": listener_car_id,
                        "listener_model": mdl,
                        "chord_summary": str(parsed_o.get("chord_summary") or baseline_chords),
                        "detected_key": str(parsed_o.get("detected_key") or baseline_key),
                        "studio_comment": str(parsed_o.get("studio_comment") or ""),
                        "heard_audio": bool(wav_bytes),
                        "heard_midi": bool(midi_harm.get("notes_count")),
                    }
        except Exception as oe:
            print(f"⚠️ [OPENAI ASTRA LISTEN] {oe}")

    # 3. Reliable Harmonic Summary Fallback (works with any provider including 100% offline Local Ollama!)
    sources_jp = []
    if midi_harm.get("tracks"):
        sources_jp.append(f"MIDI（{', '.join(midi_harm['tracks'][:3])}）")
    if audio_harm.get("tracks"):
        sources_jp.append(f"オーディオ波形（{', '.join(audio_harm['tracks'][:3])}）")
    src_desc = "＆".join(sources_jp) if sources_jp else "トラック"

    if baseline_chords:
        comment = f"『{section_name}』の{src_desc}を聴いて解析したよ！コード進行は『{baseline_chords}』（推定キー: {baseline_key}）だね！この進行にピッタリ沿って組んでいこう！"
    else:
        comment = f"『{section_name}』を確認したよ！キー『{baseline_key}』（{int(round(bpm))}BPM）の雰囲気にバッチリ合うコード進行で作っていくね！"

    return {
        "listener_car_id": listener_car_id,
        "listener_model": mdl,
        "chord_summary": baseline_chords,
        "detected_key": baseline_key,
        "studio_comment": comment,
        "heard_audio": bool(wav_bytes),
        "heard_midi": bool(midi_harm.get("notes_count")),
    }
