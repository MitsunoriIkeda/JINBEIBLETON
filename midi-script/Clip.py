from __future__ import absolute_import
from .Interface import Interface


class Clip(Interface):
    @staticmethod
    def serialize_clip(clip):
        if clip is None:
            return None

        clip_id = Interface.save_obj(clip)
        return {
            "id": clip_id,
            "name": clip.name,
            "color": clip.color,
            "color_index": clip.color_index,
            "is_audio_clip": clip.is_audio_clip,
            "is_midi_clip": clip.is_midi_clip,
            "start_time": clip.start_time,
            "end_time": clip.end_time,
            "muted": clip.muted
        }

    def __init__(self, c_instance, socket):
        super(Clip, self).__init__(c_instance, socket)

    def get_notes(self, ns, from_time=0, from_pitch=0, time_span=99999999999999, pitch_span=128):
        return ns.get_notes(from_time, from_pitch, time_span, pitch_span)

    def get_notes_extended(self, ns, from_time=0, from_pitch=0, time_span=99999999999999, pitch_span=128):
        midi_note_vector = ns.get_notes_extended(from_pitch, pitch_span, from_time, time_span)
        return [
            {
                "duration": note.duration,
                "mute": note.mute,
                "note_id": note.note_id,
                "pitch": note.pitch,
                "probability": note.probability,
                "release_velocity": note.release_velocity,
                "start_time": note.start_time,
                "velocity": note.velocity,
                "velocity_deviation": note.velocity_deviation
            }
            for note in midi_note_vector
        ]
        
    def apply_note_modifications(self, ns, notes):
        existing_notes = ns.get_notes_extended(0, 128, 0, 99999999999999)
        existing_notes_map = {note.note_id: note for note in existing_notes}
        
        for modified_note_data in notes:
            note_id = modified_note_data.get("note_id")
            if note_id is None:
                raise ValueError("The note_id parameter is required to modify the note.")
            if note_id in existing_notes_map:
                note_to_update = existing_notes_map[note_id]
                for key, value in modified_note_data.items():
                    if key != "note_id" and hasattr(note_to_update, key):
                        setattr(note_to_update, key, value)
        
        return ns.apply_note_modifications(existing_notes)

    def get_warp_markers(self, ns):
        dict_markers = []
        for warp_marker in ns.warp_markers:
            dict_markers.append({
                "beat_time": warp_marker.beat_time,
                "sample_time": warp_marker.sample_time,
            })
        return dict_markers

    def set_notes(self, ns, notes):
        cleaned = []
        for n in notes:
            pitch = max(0, min(127, int(n[0])))
            start = max(0.0, float(n[1]))
            dur = max(0.02, float(n[2]))
            vel = max(1, min(127, int(round(float(n[3])))))
            muted = bool(n[4]) if len(n) > 4 else False
            cleaned.append((pitch, start, dur, vel, muted))

        try:
            import Live
            if hasattr(ns, "add_new_notes") and hasattr(Live.Clip, "MidiNoteSpecification"):
                if hasattr(ns, "remove_notes_extended"):
                    ns.remove_notes_extended(0, 128, 0.0, 999999.0)
                elif hasattr(ns, "remove_notes"):
                    ns.remove_notes(0.0, 0, 999999.0, 128)
                specs = tuple(
                    Live.Clip.MidiNoteSpecification(
                        pitch=p,
                        start_time=s,
                        duration=d,
                        velocity=v,
                        mute=m
                    )
                    for (p, s, d, v, m) in cleaned
                )
                if specs:
                    return ns.add_new_notes(specs)
                return None
        except Exception:
            pass

        return ns.set_notes(tuple(cleaned))

    def replace_selected_notes(self, ns, notes):
        return ns.replace_selected_notes(tuple(notes))

    def write_automation(self, ns, param_id, steps):
        """
        Writes a list of [beat_time, duration_beats, normalized_0_to_1] steps into
        the clip's AutomationEnvelope for the specified DeviceParameter.
        """
        param = Interface.get_obj(param_id)
        if param is None:
            raise ValueError("DeviceParameter not found for automation")

        if hasattr(ns, "clear_envelope"):
            try:
                ns.clear_envelope(param)
            except Exception:
                pass

        env = ns.automation_envelope(param)
        if env is None and hasattr(ns, "create_automation_envelope"):
            created = ns.create_automation_envelope(param)
            env = created if created is not None else ns.automation_envelope(param)

        if env is None:
            raise RuntimeError("Could not create automation envelope for parameter: " + str(param.name))

        p_min = float(param.min)
        p_max = float(param.max)
        written = 0
        for item in (steps or []):
            t_beat = max(0.0, float(item[0]))
            dur_beat = max(0.05, float(item[1]))
            norm_v = max(0.0, min(1.0, float(item[2])))
            actual_v = p_min + norm_v * (p_max - p_min)
            if getattr(param, "is_quantized", False):
                actual_v = round(actual_v)
            env.insert_step(t_beat, dur_beat, actual_v)
            written += 1

        return {"parameter": param.name, "steps_written": written}

        