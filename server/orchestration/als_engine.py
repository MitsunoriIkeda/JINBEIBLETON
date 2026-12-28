"""
Ableton Live Set (.als) Habit Learner & Non-Destructive Strip-Silence Engine.
Parses gzipped XML .als files locally with zero LLM token usage to extract the
producer's compositional, synth/plugin, and mixing habits, and can strip silent
regions from arrangement audio clips into a clean *_nosilence.als session.
"""

import copy
import gzip
import hashlib
import json
import math
import os
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

try:
    import soundfile as sf
except ImportError:
    sf = None

try:
    import librosa
except ImportError:
    librosa = None


PITCH_CLASS_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _get_profile_path() -> str:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    server_dir = os.path.abspath(os.path.join(script_dir, ".."))
    if os.path.exists(server_dir) and os.access(server_dir, os.W_OK):
        return os.path.join(server_dir, "user_style_profile.json")
    home_dir = os.path.join(str(Path.home()), ".jinbeibleton")
    os.makedirs(home_dir, exist_ok=True)
    return os.path.join(home_dir, "user_style_profile.json")


def _ableton_vol_to_db(val: float) -> float:
    if val >= 1.0:
        return 6.0
    if val <= 0.0:
        return -70.0
    if val >= 0.25:
        return round((val - 0.85) / 0.025, 2)
    return round(-24.0 + (val - 0.25) / (0.25 / 46.0), 2)


def _classify_track_role(name: str) -> str:
    low = (name or "").lower()
    if any(k in low for k in ["kick", "bd", "キック"]):
        return "kick"
    if any(k in low for k in ["snare", "sn", "clap", "スネア"]):
        return "snare"
    if any(k in low for k in ["drum", "hat", "hh", "perc", "toploop", "ドラム"]):
        return "drums"
    if any(k in low for k in ["sub", "bass", "808", "reese", "ベース"]):
        return "bass"
    if any(k in low for k in ["string", "violin", "cello", "viola", "orch", "ストリングス", "弦"]):
        return "strings"
    if any(k in low for k in ["chord", "key", "piano", "rhodes", "ep", "pad", "コード", "ピアノ"]):
        return "chords"
    if any(k in low for k in ["lead", "pluck", "arp", "synth", "melody", "リード", "シンセ"]):
        return "lead"
    if any(k in low for k in ["vo", "vocal", "ボーカル"]):
        return "vocal"
    return "other"


def _infer_key_from_pitch_histogram(hist: List[int]) -> str:
    total = sum(hist)
    if total == 0:
        return "Unknown"
    major_profile = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
    minor_profile = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]

    best_score = -1e9
    best_key = "C Major"
    for root in range(12):
        maj_score = sum(hist[(root + i) % 12] * major_profile[i] for i in range(12))
        min_score = sum(hist[(root + i) % 12] * minor_profile[i] for i in range(12))
        if maj_score > best_score:
            best_score = maj_score
            best_key = f"{PITCH_CLASS_NAMES[root]} Major"
        if min_score > best_score:
            best_score = min_score
            best_key = f"{PITCH_CLASS_NAMES[root]} Minor"
    return best_key


def _extract_devices_from_track(track_elem: ET.Element) -> List[str]:
    devices: List[str] = []
    native_tags = {
        "InstrumentVector": "Wavetable",
        "Drift": "Drift",
        "Operator": "Operator",
        "UltraAnalog": "Analog",
        "OriginalSimpler": "Simpler",
        "MultiSampler": "Sampler",
        "DrumGroupDevice": "Drum Rack",
        "InstrumentGroupDevice": "Instrument Rack",
        "StringStudio": "Tension",
        "Collision": "Collision",
        "LoungeLizard": "Electric",
        "Meld": "Meld",
        "Eq8": "EQ Eight",
        "Compressor2": "Compressor",
        "GlueCompressor": "Glue Compressor",
        "Saturator": "Saturator",
        "Reverb": "Reverb",
        "HybridReverb": "Hybrid Reverb",
        "DrumBuss": "Drum Buss",
        "AutoFilter": "Auto Filter",
        "Chorus2": "Chorus-Ensemble",
        "Delay": "Delay",
        "Echo": "Echo",
        "Roar": "Roar",
    }

    for elem in track_elem.iter():
        tag = elem.tag
        if tag in native_tags:
            dev_name = native_tags[tag]
            if dev_name not in devices:
                devices.append(dev_name)
        elif tag in ("Vst3PluginInfo", "VstPluginInfo", "AuPluginInfo"):
            for sub_tag in ("Name", "PlugName"):
                name_el = elem.find(sub_tag)
                if name_el is not None and name_el.attrib.get("Value"):
                    p_name = name_el.attrib["Value"].strip()
                    if p_name and p_name not in devices:
                        devices.append(p_name)
                    break
    return devices


def load_style_profile() -> Dict[str, Any]:
    path = _get_profile_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"⚠️ [ALS LEARNER] Could not read existing style profile: {e}")
    return {"sessions": {}, "als_projects": {}, "habit_digest": {}}


def save_style_profile(profile: Dict[str, Any]) -> None:
    path = _get_profile_path()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)


def _rebuild_habit_digest(profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    Aggregates all learned .als projects and mix sessions into a compact,
    token-efficient (<350 tokens) musical habit digest for the AI Team.
    """
    projects = list((profile.get("als_projects") or {}).values())
    sessions = list((profile.get("sessions") or {}).values())

    bpms: List[float] = [p["bpm"] for p in projects if p.get("bpm")]
    keys: List[str] = [p["key"] for p in projects if p.get("key") and p.get("key") != "Unknown"]
    role_synths: Dict[str, Dict[str, int]] = {}
    role_volumes: Dict[str, List[float]] = {}
    velocities: List[float] = []
    swings: List[float] = []
    polyphonies: List[float] = []
    sections: List[str] = []

    for p in projects:
        for role, dev_list in (p.get("role_devices") or {}).items():
            role_synths.setdefault(role, {})
            for d in dev_list:
                role_synths[role][d] = role_synths[role].get(d, 0) + 1
        for role, db_val in (p.get("role_avg_db") or {}).items():
            role_volumes.setdefault(role, []).append(db_val)
        midi_stats = p.get("midi_habits") or {}
        if midi_stats.get("avg_velocity"):
            velocities.append(midi_stats["avg_velocity"])
        if midi_stats.get("micro_timing_beats") is not None:
            swings.append(midi_stats["micro_timing_beats"])
        if midi_stats.get("avg_chord_notes"):
            polyphonies.append(midi_stats["avg_chord_notes"])
        if p.get("markers"):
            sections.append(" -> ".join(p["markers"][:8]))

    # Also pull mix balance averages from legacy learned sessions
    for s in sessions:
        for t_name, db_val in (s.get("track_balances") or {}).items():
            role = _classify_track_role(t_name)
            if isinstance(db_val, (int, float)) and -65 < db_val <= 6:
                role_volumes.setdefault(role, []).append(float(db_val))

    top_devices_by_role = {}
    for role, counts in role_synths.items():
        ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
        top_devices_by_role[role] = [name for name, _ in ranked[:4]]

    avg_db_by_role = {
        role: round(sum(vals) / len(vals), 1)
        for role, vals in role_volumes.items()
        if vals
    }

    digest = {
        "projects_learned": len(projects),
        "mix_sessions_learned": len(sessions),
        "favorite_bpm_range": (
            f"{round(min(bpms))}-{round(max(bpms))} (avg {round(sum(bpms)/len(bpms), 1)})"
            if bpms else "120"
        ),
        "favorite_keys": list(dict.fromkeys(keys))[:5],
        "preferred_devices_by_role": top_devices_by_role,
        "mix_balance_db_by_role": avg_db_by_role,
        "avg_midi_velocity": round(sum(velocities) / len(velocities), 1) if velocities else 90,
        "micro_timing_feel_beats": round(sum(swings) / len(swings), 4) if swings else 0.012,
        "avg_chord_voicing_size": round(sum(polyphonies) / len(polyphonies), 1) if polyphonies else 4.0,
        "typical_structures": sections[-3:],
    }
    profile["habit_digest"] = digest
    return digest


def get_compact_habit_prompt() -> str:
    """Returns a short (<250 token) string describing the producer's learned musical habits."""
    profile = load_style_profile()
    digest = profile.get("habit_digest")
    if not digest:
        digest = _rebuild_habit_digest(profile)
    if not digest.get("projects_learned") and not digest.get("mix_sessions_learned"):
        return ""
    lines = ["[PRODUCER LEARNED STYLE & HABITS]"]
    if digest.get("favorite_bpm_range"):
        lines.append(f"- Typical BPM: {digest['favorite_bpm_range']}")
    if digest.get("favorite_keys"):
        lines.append(f"- Frequent Keys: {', '.join(digest['favorite_keys'])}")
    if digest.get("preferred_devices_by_role"):
        dev_parts = [f"{r}: {'/'.join(ds)}" for r, ds in digest["preferred_devices_by_role"].items() if ds]
        if dev_parts:
            lines.append(f"- Preferred Synths/FX: {'; '.join(dev_parts[:6])}")
    if digest.get("mix_balance_db_by_role"):
        mix_parts = [f"{r} {db}dB" for r, db in digest["mix_balance_db_by_role"].items()]
        lines.append(f"- Mix Balance Habits: {', '.join(mix_parts[:7])}")
    lines.append(
        f"- Playing Feel: Avg Velocity {digest.get('avg_midi_velocity', 90)}, "
        f"Micro-timing offset {digest.get('micro_timing_feel_beats', 0.012)} beats, "
        f"Voicing ~{digest.get('avg_chord_voicing_size', 4.0)} notes"
    )
    if digest.get("typical_structures"):
        lines.append(f"- Arrangement Flow: {digest['typical_structures'][-1]}")
    return "\n".join(lines)


def learn_from_als_bytes(raw_bytes: bytes, filename: str = "project.als") -> Dict[str, Any]:
    """
    Parses an Ableton .als file (gzipped XML or plain XML) and updates user_style_profile.json.
    Zero LLM tokens consumed!
    """
    try:
        xml_bytes = gzip.decompress(raw_bytes)
    except Exception:
        xml_bytes = raw_bytes

    root = ET.fromstring(xml_bytes)

    # 1. Extract BPM
    bpm = 120.0
    for tempo_el in root.iter("Tempo"):
        man = tempo_el.find("Manual")
        if man is not None and man.attrib.get("Value"):
            try:
                val = float(man.attrib["Value"])
                if 30.0 <= val <= 300.0:
                    bpm = round(val, 2)
                    break
            except ValueError:
                pass

    # 2. Extract Markers / Locators
    markers: List[Tuple[float, str]] = []
    for loc in root.iter("Locator"):
        t_el = loc.find("Time")
        n_el = loc.find("Name")
        if t_el is not None and n_el is not None:
            try:
                t_val = float(t_el.attrib.get("Value", "0"))
                n_val = n_el.attrib.get("Value", "").strip()
                if n_val:
                    markers.append((t_val, n_val))
            except ValueError:
                pass
    markers.sort(key=lambda x: x[0])
    marker_names = [m[1] for m in markers]

    # 3. Extract Tracks, Devices, Volumes, and MIDI Notes
    role_devices: Dict[str, List[str]] = {}
    role_vols: Dict[str, List[float]] = {}
    track_summaries: List[str] = []

    pitch_hist = [0] * 12
    all_velocities: List[float] = []
    grid_deviations: List[float] = []
    chord_sizes: List[int] = []
    total_notes = 0
    midi_clip_count = 0

    for track_tag in ("MidiTrack", "AudioTrack", "GroupTrack"):
        for tr in root.iter(track_tag):
            t_name = ""
            name_node = tr.find("Name")
            if name_node is not None:
                eff = name_node.find("EffectiveName")
                usr = name_node.find("UserName")
                if usr is not None and usr.attrib.get("Value"):
                    t_name = usr.attrib["Value"]
                elif eff is not None and eff.attrib.get("Value"):
                    t_name = eff.attrib["Value"]
            role = _classify_track_role(t_name)
            devs = _extract_devices_from_track(tr)
            if devs:
                role_devices.setdefault(role, [])
                for d in devs:
                    if d not in role_devices[role]:
                        role_devices[role].append(d)

            # Volume
            for mixer in tr.iter("Mixer"):
                vol_el = mixer.find("Volume/Manual")
                if vol_el is not None and vol_el.attrib.get("Value"):
                    try:
                        v_float = float(vol_el.attrib["Value"])
                        role_vols.setdefault(role, []).append(_ableton_vol_to_db(v_float))
                    except ValueError:
                        pass
                break

            if t_name:
                track_summaries.append(t_name)

            # MIDI Clips inside MidiTrack
            if track_tag == "MidiTrack":
                for clip in tr.iter("MidiClip"):
                    midi_clip_count += 1
                    onset_buckets: Dict[int, int] = {}
                    for kt in clip.iter("KeyTrack"):
                        mk = kt.find("MidiKey")
                        if mk is None or "Value" not in mk.attrib:
                            continue
                        try:
                            pitch = int(mk.attrib["Value"])
                        except ValueError:
                            continue
                        for ev in kt.iter("MidiNoteEvent"):
                            try:
                                n_time = float(ev.attrib.get("Time", "0"))
                                n_vel = float(ev.attrib.get("Velocity", "90"))
                            except ValueError:
                                continue
                            total_notes += 1
                            if 0 <= pitch <= 127:
                                pitch_hist[pitch % 12] += 1
                            all_velocities.append(n_vel)
                            nearest_16th = round(n_time * 4.0) / 4.0
                            dev = abs(n_time - nearest_16th)
                            if dev < 0.12:
                                grid_deviations.append(dev)
                            bucket = int(round(n_time * 4.0))
                            onset_buckets[bucket] = onset_buckets.get(bucket, 0) + 1
                    for count in onset_buckets.values():
                        if count >= 3:
                            chord_sizes.append(count)

    inferred_key = _infer_key_from_pitch_histogram(pitch_hist)
    role_avg_db = {
        r: round(sum(vs) / len(vs), 1)
        for r, vs in role_vols.items()
        if vs
    }

    midi_habits = {
        "total_notes_analyzed": total_notes,
        "midi_clips_analyzed": midi_clip_count,
        "avg_velocity": round(sum(all_velocities) / len(all_velocities), 1) if all_velocities else 90.0,
        "micro_timing_beats": round(sum(grid_deviations) / len(grid_deviations), 4) if grid_deviations else 0.01,
        "avg_chord_notes": round(sum(chord_sizes) / len(chord_sizes), 2) if chord_sizes else 4.0,
    }

    project_id = hashlib.md5(f"{filename}:{len(raw_bytes)}".encode("utf-8")).hexdigest()[:12]
    profile = load_style_profile()
    profile.setdefault("als_projects", {})[project_id] = {
        "filename": filename,
        "learned_at": int(time.time()),
        "bpm": bpm,
        "key": inferred_key,
        "track_count": len(track_summaries),
        "tracks_sample": track_summaries[:20],
        "markers": marker_names,
        "role_devices": role_devices,
        "role_avg_db": role_avg_db,
        "midi_habits": midi_habits,
    }

    digest = _rebuild_habit_digest(profile)
    save_style_profile(profile)

    return {
        "status": "success",
        "filename": filename,
        "bpm": bpm,
        "key": inferred_key,
        "track_count": len(track_summaries),
        "notes_analyzed": total_notes,
        "role_devices": role_devices,
        "markers": marker_names,
        "digest": digest,
    }


def _resolve_clip_sample_path(clip_elem: ET.Element, project_dir: Path) -> Optional[Path]:
    for fileref in clip_elem.iter("FileRef"):
        rel_el = fileref.find("RelativePath")
        path_el = fileref.find("Path")
        if path_el is not None and path_el.attrib.get("Value"):
            cand = Path(path_el.attrib["Value"])
            if cand.exists():
                return cand
        if rel_el is not None and rel_el.attrib.get("Value"):
            cand = (project_dir / rel_el.attrib["Value"]).resolve()
            if cand.exists():
                return cand
    return None


def _find_non_silent_intervals(
    audio_file: Path,
    threshold_db: float = -48.0,
    min_silence_sec: float = 0.25,
    pad_sec: float = 0.03,
) -> Tuple[List[Tuple[float, float]], float]:
    """Returns list of (start_sec, end_sec) active audio regions and total duration in sec."""
    y = None
    sr = 44100
    if sf is not None:
        try:
            data, sr = sf.read(str(audio_file), always_2d=True)
            y = np.max(np.abs(data), axis=1)
        except Exception:
            y = None
    if y is None and librosa is not None:
        data, sr = librosa.load(str(audio_file), sr=22050, mono=True)
        y = np.abs(data)
    if y is None or len(y) == 0:
        return [], 0.0

    total_sec = len(y) / float(sr)
    hop = max(1, int(sr * 0.02))  # 20ms windows
    n_frames = max(1, len(y) // hop)
    trimmed = y[: n_frames * hop].reshape(n_frames, hop)
    frame_peaks = np.max(trimmed, axis=1)
    thresh_lin = 10.0 ** (threshold_db / 20.0)
    active = frame_peaks >= thresh_lin

    frame_dur = hop / float(sr)
    min_silence_frames = max(1, int(round(min_silence_sec / frame_dur)))

    # Bridge short silent gaps shorter than min_silence_sec
    i = 0
    while i < n_frames:
        if not active[i]:
            j = i
            while j < n_frames and not active[j]:
                j += 1
            if i > 0 and j < n_frames and (j - i) < min_silence_frames:
                active[i:j] = True
            i = j
        else:
            i += 1

    intervals: List[Tuple[float, float]] = []
    i = 0
    while i < n_frames:
        if active[i]:
            j = i
            while j < n_frames and active[j]:
                j += 1
            s_sec = max(0.0, i * frame_dur - pad_sec)
            e_sec = min(total_sec, j * frame_dur + pad_sec)
            if e_sec - s_sec >= 0.05:
                if intervals and s_sec <= intervals[-1][1] + 0.02:
                    intervals[-1] = (intervals[-1][0], e_sec)
                else:
                    intervals.append((s_sec, e_sec))
            i = j
        else:
            i += 1
    return intervals, total_sec


def strip_silence_from_als(
    als_path: str,
    threshold_db: float = -48.0,
    min_silence_sec: float = 0.25,
) -> Dict[str, Any]:
    """
    Creates a non-destructive <name>_nosilence.als where silent segments inside
    arrangement AudioClips are cut out cleanly.
    """
    src_path = Path(als_path).expanduser().resolve()
    if not src_path.exists():
        return {"status": "error", "msg": f".als file not found: {src_path}"}

    raw_bytes = src_path.read_bytes()
    try:
        xml_bytes = gzip.decompress(raw_bytes)
    except Exception:
        xml_bytes = raw_bytes

    root = ET.fromstring(xml_bytes)

    bpm = 120.0
    for tempo_el in root.iter("Tempo"):
        man = tempo_el.find("Manual")
        if man is not None and man.attrib.get("Value"):
            try:
                bpm = float(man.attrib["Value"])
                break
            except ValueError:
                pass

    beats_per_sec = bpm / 60.0
    project_dir = src_path.parent
    clips_processed = 0
    segments_created = 0
    next_id = 900000

    for events_container in root.iter("Events"):
        audio_clips = list(events_container.findall("AudioClip"))
        if not audio_clips:
            continue

        for clip in audio_clips:
            sample_path = _resolve_clip_sample_path(clip, project_dir)
            if not sample_path:
                continue

            cs_el = clip.find("CurrentStart")
            ce_el = clip.find("CurrentEnd")
            ls_el = clip.find("Loop/LoopStart")
            if cs_el is None or ce_el is None:
                continue

            try:
                cur_start = float(cs_el.attrib["Value"])
                cur_end = float(ce_el.attrib["Value"])
                loop_start = float(ls_el.attrib["Value"]) if ls_el is not None else 0.0
            except (KeyError, ValueError):
                continue

            intervals_sec, total_sec = _find_non_silent_intervals(
                sample_path, threshold_db=threshold_db, min_silence_sec=min_silence_sec
            )
            if not intervals_sec or total_sec <= 0:
                continue

            clip_dur_beats = cur_end - cur_start
            if clip_dur_beats <= 0.25:
                continue

            # Map audio seconds to arrangement beats (assuming standard 1x tempo or unwarped alignment)
            new_clips: List[ET.Element] = []
            for s_sec, e_sec in intervals_sec:
                seg_start_in_sample_beats = s_sec * beats_per_sec
                seg_end_in_sample_beats = e_sec * beats_per_sec

                rel_start = max(0.0, seg_start_in_sample_beats - loop_start)
                rel_end = min(clip_dur_beats, seg_end_in_sample_beats - loop_start)
                if rel_end - rel_start < 0.1:
                    continue

                arr_start = cur_start + rel_start
                arr_end = cur_start + rel_end

                cloned = copy.deepcopy(clip)
                next_id += 1
                cloned.attrib["Id"] = str(next_id)
                cloned.attrib["Time"] = f"{arr_start:.6f}"
                c_cs = cloned.find("CurrentStart")
                c_ce = cloned.find("CurrentEnd")
                if c_cs is not None:
                    c_cs.attrib["Value"] = f"{arr_start:.6f}"
                if c_ce is not None:
                    c_ce.attrib["Value"] = f"{arr_end:.6f}"
                c_ls = cloned.find("Loop/LoopStart")
                c_le = cloned.find("Loop/LoopEnd")
                if c_ls is not None:
                    c_ls.attrib["Value"] = f"{loop_start + rel_start:.6f}"
                if c_le is not None:
                    c_le.attrib["Value"] = f"{loop_start + rel_end:.6f}"
                new_clips.append(cloned)

            if len(new_clips) >= 1:
                idx = list(events_container).index(clip)
                events_container.remove(clip)
                for offset, nc in enumerate(new_clips):
                    events_container.insert(idx + offset, nc)
                clips_processed += 1
                segments_created += len(new_clips)

    out_path = src_path.with_name(f"{src_path.stem}_nosilence.als")
    xml_out = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with gzip.open(out_path, "wb") as gz:
        gz.write(xml_out)

    return {
        "status": "success",
        "output_als": str(out_path),
        "clips_processed": clips_processed,
        "segments_created": segments_created,
    }
