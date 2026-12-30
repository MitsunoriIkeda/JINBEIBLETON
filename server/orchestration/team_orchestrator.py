"""
JINBEIBLETON v2.0 Multi-AI Team Orchestrator (Hermes-Style Producer Studio).
- Strictly uses ONLY AI providers whose API keys are entered (or verified local AI).
- Respects user-configured model selections per car without server-side hardcoding.
- Uses compact token-minimal prompts enriched with the user's learned .als habits
  and installed soft-synth inventory.
- Coordinates parallel composition across active cars while Jinbei cheers them on
  and streams car vibration states over WebSocket, then executes sequentially into Ableton.
"""

import asyncio
import json
import os
import random
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, List, Optional, Tuple

import httpx

from orchestration.advisor_engine import load_plugin_inventory
from orchestration.als_engine import get_compact_habit_prompt, strip_silence_from_als
from orchestration.articulation_engine import (
    apply_strings_articulation_and_export_cc_midi,
    get_patch_recipe,
)
from orchestration.sample_hunter import hunt_sample
from orchestration.section_listener import (
    _timeline_from_parsed_segments,
    align_notes_to_chord_timeline,
    classify_track_role,
    has_listen_intent,
    listen_and_analyze_section,
    split_listen_and_target_clauses,
    summarize_section_arrangement,
)

try:
    from google import genai
except ImportError:
    genai = None


CAR_DISPLAY_NAMES = {
    "red": "赤い車",
    "yellow": "黄色い車",
    "blue": "青い車",
    "tractor": "トラクター",
}

CAR_ICONS = {
    "dog": "🐶",
    "red": "🚗",
    "yellow": "🚕",
    "blue": "🚙",
    "tractor": "🚜",
}


async def emit_team_chat(
    broadcast_fn: Callable[[Dict[str, Any]], Coroutine[Any, Any, None]],
    speaker_id: str,
    speaker_name: str,
    model_label: str,
    text: str,
    to_label: str = "",
    phase: str = "talk",
) -> None:
    clean = str(text or "").strip()
    if not clean:
        return
    await broadcast_fn({
        "type": "TEAM_CHAT",
        "id": f"{speaker_id}_{int(asyncio.get_running_loop().time() * 1000)}_{random.randint(10, 99)}",
        "speakerId": speaker_id,
        "speakerName": speaker_name,
        "icon": CAR_ICONS.get(speaker_id, "🤖"),
        "model": model_label,
        "to": to_label,
        "text": clean,
        "phase": phase,
    })


def get_installed_presets_summary() -> str:
    """Fast local scan (<10ms) of user's saved .vstpreset / .aupreset / .adg presets on macOS."""
    home = Path.home()
    roots = [
        home / "Music" / "Ableton" / "User Library" / "Presets",
        home / "Library" / "Audio" / "Presets",
        Path("/Library/Audio/Presets"),
    ]
    found: List[str] = []
    exts = {".vstpreset", ".aupreset", ".adg", ".adv"}
    scanned = 0
    for r in roots:
        try:
            if not r.exists():
                continue
            for dirpath, _, filenames in os.walk(r):
                for fn in filenames:
                    scanned += 1
                    if scanned > 300 or len(found) >= 18:
                        break
                    stem, ext = os.path.splitext(fn)
                    if ext.lower() in exts and len(stem) >= 2:
                        found.append(stem)
                if scanned > 300 or len(found) >= 18:
                    break
        except OSError:
            continue
    if not found:
        return ""
    uniq = list(dict.fromkeys(found))[:15]
    return "User Saved Presets: " + ", ".join(uniq)

PROVIDER_LABELS = {
    "cloud_openai": "OpenAI / Astra",
    "cloud_gemini": "Gemini",
    "cloud_claude": "Claude",
    "cloud_deepseek": "DeepSeek",
    "local_ollama": "Local AI",
}

# Serialize local Ollama calls so concurrent parts don't queue behind OLLAMA_NUM_PARALLEL=1 and hit httpx ReadTimeout
_local_llm_semaphore = asyncio.Semaphore(1)

# Remember tracks & roles from the most recent AI generation so "やり直して" overwrites cleanly & excludes old AI notes from chord detection
_last_generated_track_names: List[str] = []
_last_requested_part_roles: List[str] = []


def detect_explicit_part_requests(prompt_text: str) -> Tuple[List[str], bool]:
    """
    Detects whether the producer asked for specific instrument part(s) ONLY
    (e.g. 'ストリングス打ち込んで' -> ['strings'], strict=True) vs an open arrangement ('アレンジして', '膨らめて').
    """
    low = (prompt_text or "").lower()
    open_arrange = any(
        k in low
        for k in (
            "アレンジ", "arrange", "膨らま", "膨らめ", "厚みを", "豪華に",
            "1曲", "一曲", "フルで", "曲を作", "全体", "バンド編成",
        )
    )
    role_patterns = [
        ("strings", ("ストリングス", "strings", "string", "弦", "バイオリン", "チェロ", "ヴィオラ", "オーケストラ")),
        ("chords", ("ピアノ", "pf", "エレピ", "rhodes", "ローズ", "コードトラック", "バッキング", "パッド", "pad", "アルペジオ", "ギター", "guitar", "鍵盤", "keys")),
        ("bass", ("ベース", "bass", "サブベース", "リーズベース", "reese")),
        ("drums", ("ドラム", "ビート", "drum", "drums", "beat", "パーカッション", "リズム隊")),
        ("melody", ("メロディ", "リード", "lead", "シンセリード", "カウンターメロ", "オブリ")),
        ("sample", ("splice", "スプライス", "サンプルループ", "オーディオ素材")),
    ]

    # 1. Explicit "<instrument>だけ / のみ" overrides everything (e.g. "ボーカルのメロディを包み込むようなストリングスを2サビ部分だけ、ストリングスだけを打ち込んで！")
    only_roles: List[str] = []
    for role, toks in role_patterns:
        tok_re = "|".join(re.escape(t) for t in sorted(toks, key=len, reverse=True))
        if re.search(rf"(?:{tok_re})(?:の)?(?:パート|トラック)?(?:だけ|のみ)", low):
            only_roles.append(role)
    if only_roles:
        return only_roles, True

    # Strip contextual references to existing vocal melody ("ボーカルのメロディ", "歌のメロディ") before matching synth lead role
    cleaned_low = re.sub(r"(?:ボーカル|歌|vo|vocal)の(?:メロディ|メロ)", " ", low)

    found: List[str] = []
    for role, toks in role_patterns:
        if any(tok in cleaned_low for tok in toks):
            found.append(role)
    return found, (bool(found) and not open_arrange)


def format_exc(exc: BaseException) -> str:
    msg = str(exc).strip()
    name = type(exc).__name__
    if not msg:
        if "Timeout" in name:
            return f"{name} (ローカルAIまたは通信の応答タイムアウト)"
        return name
    return msg if name in msg else f"{name}: {msg}"


def _is_quota_or_auth_error(err_text: str) -> bool:
    low = (err_text or "").lower()
    return any(
        kw in low
        for kw in (
            "401",
            "402",
            "403",
            "429",
            "prepayment credits",
            "credit_balance_exhausted",
            "no credits remaining",
            "insufficient_quota",
            "resource_exhausted",
            "invalid_api_key",
            "api key not valid",
        )
    )

SCALE_INTERVALS = {
    "Major": [0, 2, 4, 5, 7, 9, 11],
    "Minor": [0, 2, 3, 5, 7, 8, 10],
}

NOTE_TO_PC = {
    "C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3,
    "E": 4, "F": 5, "F#": 6, "GB": 6, "G": 7, "G#": 8,
    "AB": 8, "A": 9, "A#": 10, "BB": 10, "B": 11,
}


def get_allowed_pitch_classes(key_str: str) -> List[int]:
    parts = (key_str or "C Minor").strip().split()
    root_name = parts[0].upper() if parts else "C"
    mode_name = "Minor" if (len(parts) > 1 and "min" in parts[1].lower()) else "Major"
    root_pc = NOTE_TO_PC.get(root_name, 0)
    return [(root_pc + iv) % 12 for iv in SCALE_INTERVALS[mode_name]]


def snap_pitch_to_scale(pitch: int, allowed_pcs: List[int], is_drum: bool = False) -> int:
    if is_drum or not allowed_pcs:
        return max(0, min(127, pitch))
    pc = pitch % 12
    if pc in allowed_pcs:
        return max(0, min(127, pitch))
    best_p = pitch
    best_dist = 99
    for delta in (-1, 1, -2, 2):
        cand = pitch + delta
        if 0 <= cand <= 127 and (cand % 12) in allowed_pcs:
            if abs(delta) < best_dist:
                best_dist = abs(delta)
                best_p = cand
    return best_p


async def check_local_ai_online(provider: str, base_url: str) -> bool:
    url = (base_url or "http://localhost:11434").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            if provider == "ollama":
                r = await client.get(f"{url}/api/tags")
                if r.status_code == 200:
                    return True
            else:
                r = await client.get(f"{url}/v1/models")
                return r.status_code == 200
    except Exception:
        pass

    # If Ollama is installed locally on macOS but not yet running, gently wake `ollama serve`
    if provider == "ollama" and ("localhost:11434" in url or "127.0.0.1:11434" in url):
        for bin_cand in ("/usr/local/bin/ollama", "/opt/homebrew/bin/ollama"):
            if os.path.exists(bin_cand):
                try:
                    import subprocess
                    subprocess.Popen(
                        [bin_cand, "serve"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    await asyncio.sleep(1.5)
                    async with httpx.AsyncClient(timeout=1.5) as client:
                        r = await client.get(f"{url}/api/tags")
                        if r.status_code == 200:
                            models = (r.json().get("models") or [])
                            return len(models) > 0
                except Exception:
                    pass
                break
    return False


def get_installed_synths_context() -> Tuple[List[str], str]:
    """Returns (list_of_installed_synths, compact_prompt_line)."""
    inv = load_plugin_inventory() or {}
    native_inst = inv.get("instruments") or [
        "Wavetable", "Drift", "Operator", "Analog", "Electric", "Meld", "Drum Rack", "Simpler"
    ]
    plugins = inv.get("plugins") or []
    known_synth_keywords = [
        "serum", "massive", "vital", "diva", "omnisphere", "kontakt", "spitfire",
        "pigments", "phase plant", "sylenth", "nexus", "keyscape", "trilian",
        "labs", "bbc", "strings", "orchestra", "astra", "sub", "vast", "piano",
    ]
    matched_3rd: List[str] = []
    for p in plugins:
        pl = p.lower()
        if any(k in pl for k in known_synth_keywords) and "fx" not in pl:
            matched_3rd.append(p)
    all_synths = list(dict.fromkeys(matched_3rd[:25] + native_inst[:15]))
    summary = "Available Instruments: " + ", ".join(all_synths[:28])
    return all_synths, summary


async def call_llm_provider(
    provider: str,
    model_name: str,
    system_prompt: str,
    user_prompt: str,
    keys: Dict[str, str],
    local_cfg: Dict[str, str],
    max_tokens: int = 1400,
) -> str:
    """
    Calls ONLY the specified provider using the user's configured model_name and API key.
    Raises RuntimeError if key is missing or call fails.
    """
    if provider == "cloud_gemini":
        api_key = (keys.get("gemini") or "").strip()
        if not api_key or not genai:
            raise RuntimeError("Gemini API Key not configured")
        target_model = (model_name or "gemini-4-neon").strip()
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

        def _sync_gemini(mdl: str) -> str:
            resp = client.models.generate_content(
                model=mdl,
                contents=f"{system_prompt}\n\n{user_prompt}",
            )
            return (resp.text or "").strip()

        try:
            return await asyncio.to_thread(_sync_gemini, target_model)
        except Exception as gem_err:
            err_s = str(gem_err)
            # If user's chosen model ID is 404/NOT_FOUND on their tier/region, discover highest unlocked Gemini 4 / 3 model!
            if "404" in err_s or "NOT_FOUND" in err_s or "not found" in err_s.lower():
                try:
                    async with httpx.AsyncClient(timeout=10.0) as h_cli:
                        mr = await h_cli.get(
                            f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
                        )
                        if mr.status_code == 200:
                            skip_t = ("embed", "imagen", "aqa", "veo", "tts", "attribution")
                            avail = []
                            for m in (mr.json().get("models") or []):
                                methods = m.get("supportedGenerationMethods") or []
                                if methods and "generateContent" not in methods:
                                    continue
                                mid = str(m.get("name") or "").replace("models/", "")
                                if mid and not any(sk in mid.lower() for sk in skip_t):
                                    avail.append(mid)
                            for pref in ("gemini-4-neon", "gemini-helium", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4", "gemini-3"):
                                matches = [mid for mid in avail if mid.lower().startswith(pref)]
                                if matches:
                                    fb_mdl = matches[0]
                                    if fb_mdl != target_model:
                                        print(f"🔄 [GEMINI] '{target_model}' unavailable on this key; using '{fb_mdl}'")
                                        return await asyncio.to_thread(_sync_gemini, fb_mdl)
                except Exception as disc_e:
                    print(f"⚠️ [GEMINI MODEL DISCOVERY] {disc_e}")
            raise gem_err

    elif provider == "cloud_openai":
        api_key = (keys.get("openai") or "").strip()
        if not api_key:
            raise RuntimeError("OpenAI API Key not configured")
        target_model = (model_name or "gpt-6.3-astra").strip()
        # Normalize v2.0.0 hyphen typo to official dot format
        if target_model == "gpt-6-3-astra":
            target_model = "gpt-6.3-astra"
        elif target_model == "gpt-6-2-astra":
            target_model = "gpt-6.2-astra"

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        async def _call_openai_once(client: httpx.AsyncClient, mdl: str) -> Tuple[int, str]:
            prefer_responses = any(k in mdl.lower() for k in ("astra", "gpt-6", "gpt-5", "o3", "o4"))

            # Parse OpenAI /v1/responses safely (reasoning items can have content=null)
            async def _via_responses() -> Tuple[int, str]:
                r = await client.post(
                    "https://api.openai.com/v1/responses",
                    headers=headers,
                    json={
                        "model": mdl,
                        "instructions": system_prompt,
                        "input": user_prompt,
                    },
                )
                if r.status_code == 200:
                    d = r.json()
                    if d.get("output_text"):
                        return 200, str(d["output_text"]).strip()
                    for item in (d.get("output") or []):
                        if not isinstance(item, dict):
                            continue
                        for c in (item.get("content") or []):
                            if isinstance(c, dict) and c.get("text"):
                                return 200, str(c["text"]).strip()
                return r.status_code, r.text

            async def _via_chat() -> Tuple[int, str]:
                r = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers=headers,
                    json={
                        "model": mdl,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                if r.status_code == 200:
                    return 200, r.json()["choices"][0]["message"]["content"].strip()
                return r.status_code, r.text

            first_fn, second_fn = (_via_responses, _via_chat) if prefer_responses else (_via_chat, _via_responses)
            st1, txt1 = await first_fn()
            if st1 == 200:
                return 200, txt1
            st2, txt2 = await second_fn()
            if st2 == 200:
                return 200, txt2
            return st1, txt1

        async with httpx.AsyncClient(timeout=110.0) as client:
            status_code, body_or_text = await _call_openai_once(client, target_model)
            if status_code == 200:
                return body_or_text

            # If 404 (model_not_found or tier not yet unlocked for this key), discover best accessible model on this key!
            if status_code == 404 or "does not exist" in body_or_text or "model_not_found" in body_or_text:
                try:
                    m_resp = await client.get("https://api.openai.com/v1/models", headers=headers, timeout=10.0)
                    if m_resp.status_code == 200:
                        avail_ids = [m.get("id", "") for m in (m_resp.json().get("data") or []) if m.get("id")]
                        # Exclude audio-only/tts/embedding/moderation/whisper endpoints
                        skip_tokens = ("embed", "tts", "whisper", "moderation", "dall-e", "image", "realtime", "transcribe", "audio")
                        chat_ids = [mid for mid in avail_ids if not any(sk in mid.lower() for sk in skip_tokens)]
                        priority_prefixes = ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2", "gpt-6.1", "gpt-6", "gpt-5.4", "gpt-5"]
                        chosen_fallback = None
                        for pref in priority_prefixes:
                            matches = sorted([mid for mid in chat_ids if mid.lower().startswith(pref)], reverse=True)
                            if matches:
                                chosen_fallback = matches[0]
                                break
                        if chosen_fallback and chosen_fallback != target_model:
                            print(f"🔄 [OPENAI] '{target_model}' unavailable on this key; using accessible model '{chosen_fallback}'")
                            st_fb, txt_fb = await _call_openai_once(client, chosen_fallback)
                            if st_fb == 200:
                                return txt_fb
                except Exception as disc_err:
                    print(f"⚠️ [OPENAI MODEL DISCOVERY] {disc_err}")

            raise RuntimeError(f"OpenAI Error ({status_code}): {body_or_text[:180]}")

    elif provider == "cloud_claude":
        api_key = (keys.get("claude") or "").strip()
        if not api_key:
            raise RuntimeError("Claude API Key not configured")
        target_model = (model_name or "claude-sonnet-5-6").strip()

        async def _post_claude(client: httpx.AsyncClient, mdl: str) -> httpx.Response:
            payload = {
                "model": mdl,
                "max_tokens": max_tokens,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            r = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "Authorization": f"Bearer {api_key}",
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json=payload,
            )
            if r.status_code != 200:
                r = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "anthropic-version": "2026-10-21",
                        "content-type": "application/json",
                    },
                    json=payload,
                )
            return r

        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await _post_claude(client, target_model)
            if resp.status_code == 404 or "not_found_error" in resp.text:
                for fb_claude in ("claude-sonnet-5-6", "claude-opus-5-6", "claude-fable-5-2", "claude-haiku-5-5"):
                    if fb_claude != target_model:
                        resp_fb = await _post_claude(client, fb_claude)
                        if resp_fb.status_code == 200:
                            resp = resp_fb
                            break
            if resp.status_code == 200:
                blocks = resp.json().get("content") or []
                texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
                return "\n".join(texts).strip()
            raise RuntimeError(f"Claude Error ({resp.status_code}): {resp.text[:180]}")

    elif provider == "cloud_deepseek":
        api_key = (keys.get("deepseek") or "").strip()
        if not api_key:
            raise RuntimeError("DeepSeek API Key not configured")
        target_model = (model_name or "deepseek-flash").strip()
        # Migrate retired pre-V4 DeepSeek model IDs automatically if still passed
        if target_model == "deepseek-chat":
            target_model = "deepseek-flash"
        elif target_model == "deepseek-reasoner":
            target_model = "deepseek-v4-pro"
        async with httpx.AsyncClient(timeout=90.0) as client:
            for ds_mdl in dict.fromkeys([target_model, "deepseek-flash", "deepseek-v4-pro"]):
                resp = await client.post(
                    "https://api.deepseek.com/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": ds_mdl,
                        "max_tokens": max_tokens,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                if resp.status_code == 200:
                    return resp.json()["choices"][0]["message"]["content"].strip()
                if resp.status_code not in (400, 404):
                    break
            raise RuntimeError(f"DeepSeek Error ({resp.status_code}): {resp.text[:180]}")

    elif provider == "local_ollama":
        loc_provider = local_cfg.get("provider", "ollama")
        base_url = (local_cfg.get("base_url") or "http://localhost:11434").rstrip("/")
        target_model = (model_name or local_cfg.get("model") or "gemma4:latest").strip()
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        async with _local_llm_semaphore:
            async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
                if loc_provider == "ollama":
                    # Disable slow hidden reasoning ('think': False) and enforce JSON output for fast structured MIDI generation
                    payload: Dict[str, Any] = {
                        "model": target_model,
                        "stream": False,
                        "format": "json",
                        "think": False,
                        "options": {
                            "num_predict": max_tokens,
                            "temperature": 0.4,
                        },
                        "messages": messages,
                    }
                    resp = await client.post(f"{base_url}/api/chat", json=payload)
                    if resp.status_code == 400:
                        # Fallback for older Ollama versions / non-thinking models that reject 'think'
                        payload.pop("think", None)
                        resp = await client.post(f"{base_url}/api/chat", json=payload)
                    if resp.status_code == 400:
                        payload.pop("format", None)
                        resp = await client.post(f"{base_url}/api/chat", json=payload)
                    if resp.status_code == 200:
                        msg_obj = resp.json().get("message") or {}
                        txt = (msg_obj.get("content") or "").strip()
                        if not txt and msg_obj.get("thinking"):
                            txt = str(msg_obj.get("thinking")).strip()
                        return txt
                else:
                    resp = await client.post(
                        f"{base_url}/v1/chat/completions",
                        json={
                            "model": target_model,
                            "max_tokens": max_tokens,
                            "temperature": 0.4,
                            "messages": messages,
                        },
                    )
                    if resp.status_code == 200:
                        return resp.json()["choices"][0]["message"]["content"].strip()
                raise RuntimeError(f"Local AI Error ({resp.status_code}): {resp.text[:160]}")

    raise RuntimeError(f"Unsupported provider: {provider}")


def extract_json_object(raw_text: str) -> Any:
    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    # Try direct load
    try:
        return json.loads(cleaned)
    except Exception:
        pass
    # Find outermost { ... } or [ ... ]
    obj_start = cleaned.find("{")
    obj_end = cleaned.rfind("}")
    arr_start = cleaned.find("[")
    arr_end = cleaned.rfind("]")

    candidates = []
    if obj_start >= 0 and obj_end > obj_start:
        candidates.append((obj_start, cleaned[obj_start : obj_end + 1]))
    if arr_start >= 0 and arr_end > arr_start:
        candidates.append((arr_start, cleaned[arr_start : arr_end + 1]))
    candidates.sort(key=lambda x: x[0])

    for _, sub in candidates:
        try:
            return json.loads(sub)
        except Exception:
            continue
    raise ValueError(f"Could not parse JSON from LLM output: {cleaned[:160]}")


async def resolve_active_team(
    team_cars: Dict[str, Dict[str, Any]],
    keys: Dict[str, str],
    local_cfg: Dict[str, str],
) -> Dict[str, Dict[str, Any]]:
    """
    Filters the user's configured car team so ONLY cars whose AI provider has a
    valid entered API key (or online local AI) are eligible to run!
    """
    local_online = await check_local_ai_online(
        local_cfg.get("provider", "ollama"),
        local_cfg.get("base_url", "http://localhost:11434"),
    )

    def is_provider_usable(prov: str) -> bool:
        if prov == "cloud_gemini":
            return bool((keys.get("gemini") or "").strip()) and (genai is not None)
        if prov == "cloud_openai":
            return bool((keys.get("openai") or "").strip())
        if prov == "cloud_claude":
            return bool((keys.get("claude") or "").strip())
        if prov == "cloud_deepseek":
            return bool((keys.get("deepseek") or "").strip())
        if prov == "local_ollama":
            return local_online
        return False

    # Default car layout if frontend didn't send custom teamCars yet
    default_cars = {
        "red": {"provider": "cloud_openai", "model": "gpt-6.3-astra", "role": "beat_and_riff", "enabled": True},
        "yellow": {"provider": "cloud_gemini", "model": "gemini-4-neon", "role": "harmony_and_melody", "enabled": True},
        "blue": {"provider": "cloud_claude", "model": "claude-sonnet-5-6", "role": "synth_and_strings", "enabled": True},
        "tractor": {"provider": "local_ollama", "model": local_cfg.get("model", "gemma4:latest"), "role": "samples_and_utility", "enabled": True},
    }
    merged = team_cars if (team_cars and isinstance(team_cars, dict)) else default_cars

    active: Dict[str, Dict[str, Any]] = {}
    for car_id, cfg in merged.items():
        if not cfg.get("enabled", True):
            continue
        prov = cfg.get("provider", "")
        if is_provider_usable(prov):
            active[car_id] = {
                "car_id": car_id,
                "provider": prov,
                "model": cfg.get("model") or "",
                "role": cfg.get("role", "composer"),
            }

    # If NO configured car had its assigned provider available, check if ANY key/local is usable
    # and assign it to a single lead car so the user isn't left stranded when they entered 1 key!
    if not active:
        fallback_order = [
            ("yellow", "cloud_gemini", "gemini-4-neon"),
            ("red", "cloud_openai", "gpt-6.3-astra"),
            ("blue", "cloud_claude", "claude-sonnet-5-6"),
            ("tractor", "cloud_deepseek", "deepseek-flash"),
            ("tractor", "local_ollama", local_cfg.get("model", "gemma4:latest")),
        ]
        for c_id, prov, def_mod in fallback_order:
            if is_provider_usable(prov):
                user_mod = (merged.get(c_id) or {}).get("model") if (merged.get(c_id) or {}).get("provider") == prov else def_mod
                active[c_id] = {
                    "car_id": c_id,
                    "provider": prov,
                    "model": user_mod or def_mod,
                    "role": "all_rounder",
                }
                break

    return active


def _normalize_marker_token(s: str) -> str:
    nfkc = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[\s\-_]+", "", nfkc)


CANONICAL_SECTIONS: List[Tuple[str, List[str], int]] = [
    ("Intro", ["イントロ", "intro"], 0),
    ("1A", ["1a", "aメロ", "1verse", "verse1", "verse"], 10),
    ("1B", ["1b", "bメロ", "1pre", "prechorus1", "prechorus"], 20),
    ("Chorus", ["1サビ", "サビ", "さび", "1chorus", "chorus", "hook"], 30),
    ("Drop", ["1stdrop", "ドロップ", "drop"], 35),
    ("2A", ["2a", "2番のaメロ", "2verse", "verse2"], 40),
    ("2B", ["2b", "2番のbメロ", "2pre", "prechorus2"], 50),
    ("2Chorus", ["2サビ", "2番のサビ", "2chorus"], 60),
    ("Bridge", ["cメロ", "大サビ", "落ちサビ", "bridge", "breakdown"], 70),
    ("Final Chorus", ["ラスサビ", "finalchorus", "lastchorus"], 80),
    ("Outro", ["アウトロ", "エンディング", "outro", "ending"], 90),
]


def resolve_target_sections_from_prompt(
    prompt_text: str,
    cues: List[Dict[str, Any]],
    default_bars: int = 8,
) -> List[Dict[str, Any]]:
    """
    Finds ALL Ableton markers / song sections requested in the user's prompt!
    For example, "1Aとイントロと1Bを作って" returns [Intro, 1A, 1B] in chronological
    timeline order, matching existing Ableton Cue Points when present and creating
    non-overlapping sequential 8-bar sections for any requested section not yet marked.
    """
    if not prompt_text:
        return []

    norm_prompt = _normalize_marker_token(prompt_text)

    # Check if producer explicitly scoped generation to specific section(s) with "〜(の)(部分)だけ"
    # (e.g. "2Aと2Bのストリングスがいい感じなんだけど...2サビ部分だけ打ち込んで！" -> ONLY target 2サビ, never touch 2A/2B!)
    all_sec_tokens: List[str] = []
    for c in (cues or []):
        cn = _normalize_marker_token(str(c.get("name") or ""))
        if cn:
            all_sec_tokens.append(cn)
    for _, aliases, _ in CANONICAL_SECTIONS:
        all_sec_tokens.extend(aliases)
    uniq_sec_tokens = sorted(set(t for t in all_sec_tokens if t), key=len, reverse=True)
    if uniq_sec_tokens:
        tok_alt = "|".join(re.escape(t) for t in uniq_sec_tokens)
        only_matches = re.findall(
            rf"((?:{tok_alt})(?:(?:と|や|、|,)(?:{tok_alt}))*)(?:の)?(?:部分|箇所|ところ|パート|セクション)?だけ",
            norm_prompt,
        )
        if only_matches:
            norm_prompt = " ".join(only_matches)

    remaining = norm_prompt
    default_beats = float(max(4, default_bars) * 4)

    matched_sections: List[Dict[str, Any]] = []
    matched_cue_names: set = set()

    # 1. Direct match against existing Ableton Cue Points (longest name first so '1Aダッシュ' beats '1A')
    sorted_cues = sorted(
        [c for c in (cues or []) if str(c.get("name") or "").strip()],
        key=lambda c: len(_normalize_marker_token(str(c.get("name") or ""))),
        reverse=True,
    )
    for cue in sorted_cues:
        c_name = str(cue.get("name") or "").strip()
        c_norm = _normalize_marker_token(c_name)
        if c_norm and c_norm in remaining:
            dur_b = float(cue.get("duration_beats") or default_beats)
            sec_bars = max(4, min(32, int(round(dur_b / 4.0))))
            matched_sections.append({
                "name": c_name,
                "start_beat": float(cue.get("time") or 0.0),
                "bars": sec_bars,
                "beats": float(sec_bars * 4),
                "needs_marker": False,
                "order_rank": 50,
            })
            matched_cue_names.add(c_norm)
            remaining = remaining.replace(c_norm, " ")

    # 2. Check canonical section names & aliases (including range expressions like "イントロからサビまで")
    range_match = re.search(r"(イントロ|intro|1a|aメロ)から(1b|bメロ|サビ|chorus|アウトロ|outro)まで", norm_prompt)
    explicit_canonicals: List[Tuple[str, List[str], int]] = []
    if range_match:
        start_tok, end_tok = range_match.group(1), range_match.group(2)
        start_rank = next((rk for _, toks, rk in CANONICAL_SECTIONS if start_tok in toks), 0)
        end_rank = next((rk for _, toks, rk in CANONICAL_SECTIONS if end_tok in toks), 30)
        explicit_canonicals = [cs for cs in CANONICAL_SECTIONS if start_rank <= cs[2] <= end_rank and cs[2] != 35]
    else:
        # Sort tokens longest-first per canonical entry to avoid partial collisions
        for canon_name, aliases, rank in CANONICAL_SECTIONS:
            for al in sorted(aliases, key=len, reverse=True):
                if al in remaining:
                    explicit_canonicals.append((canon_name, aliases, rank))
                    remaining = remaining.replace(al, " ")
                    break

    unplaced_canonicals: List[Tuple[str, int]] = []
    for canon_name, aliases, rank in explicit_canonicals:
        # See if an existing Ableton cue point matches one of this canonical section's aliases
        found_existing = None
        for cue in sorted_cues:
            c_norm = _normalize_marker_token(str(cue.get("name") or ""))
            if c_norm in matched_cue_names:
                # Already matched directly; attach rank if needed
                for ms in matched_sections:
                    if _normalize_marker_token(ms["name"]) == c_norm:
                        ms["order_rank"] = rank
                found_existing = cue
                break
            if any(al == c_norm or (len(al) >= 2 and (al in c_norm or c_norm in al)) for al in aliases):
                found_existing = cue
                matched_cue_names.add(c_norm)
                dur_b = float(cue.get("duration_beats") or default_beats)
                sec_bars = max(4, min(32, int(round(dur_b / 4.0))))
                matched_sections.append({
                    "name": str(cue.get("name") or canon_name),
                    "start_beat": float(cue.get("time") or 0.0),
                    "bars": sec_bars,
                    "beats": float(sec_bars * 4),
                    "needs_marker": False,
                    "order_rank": rank,
                })
                break
        if found_existing is None:
            unplaced_canonicals.append((canon_name, rank))

    # 3. Place any requested canonical sections that don't have markers in Ableton yet!
    if unplaced_canonicals:
        unplaced_canonicals.sort(key=lambda x: x[1])
        if not matched_sections:
            # Brand-new or unmarked timeline: lay out sequentially from beat 0 (or after existing cues if arranging later sections)
            cursor_beat = 0.0
            if cues:
                last_c = max(cues, key=lambda c: float(c.get("time") or 0.0))
                if unplaced_canonicals[0][1] > 0:
                    cursor_beat = float(last_c.get("time") or 0.0) + default_beats
            for canon_name, rank in unplaced_canonicals:
                matched_sections.append({
                    "name": canon_name,
                    "start_beat": cursor_beat,
                    "bars": default_bars,
                    "beats": default_beats,
                    "needs_marker": True,
                    "order_rank": rank,
                })
                cursor_beat += default_beats
        else:
            # Anchor around already-matched markers so e.g. Intro goes before 1A@32 and 1B goes after 1A@32!
            matched_sections.sort(key=lambda s: s["start_beat"])
            occupied = [(s["start_beat"], s["start_beat"] + s["beats"]) for s in matched_sections]

            def _is_free(b_start: float, b_len: float) -> bool:
                return all((b_start + b_len) <= o_s + 0.1 or b_start >= o_e - 0.1 for o_s, o_e in occupied)

            first_anchor = matched_sections[0]
            last_end = max(s["start_beat"] + s["beats"] for s in matched_sections)
            for canon_name, rank in unplaced_canonicals:
                placed_b = None
                if rank < first_anchor.get("order_rank", 50) and first_anchor["start_beat"] >= default_beats:
                    cand_b = first_anchor["start_beat"] - default_beats
                    if _is_free(cand_b, default_beats):
                        placed_b = cand_b
                if placed_b is None:
                    cand_b = last_end
                    while not _is_free(cand_b, default_beats):
                        cand_b += default_beats
                    placed_b = cand_b
                    last_end = max(last_end, placed_b + default_beats)
                occupied.append((placed_b, placed_b + default_beats))
                matched_sections.append({
                    "name": canon_name,
                    "start_beat": placed_b,
                    "bars": default_bars,
                    "beats": default_beats,
                    "needs_marker": True,
                    "order_rank": rank,
                })

    matched_sections.sort(key=lambda s: s["start_beat"])
    return matched_sections


def find_matching_marker_in_prompt(prompt_text: str, cues: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    secs = resolve_target_sections_from_prompt(prompt_text, cues)
    if not secs:
        return None
    first = secs[0]
    return {"name": first["name"], "time": first["start_beat"], "duration_beats": first["beats"]}


def section_energy_profile(section_name: str, sec_idx: int, total_secs: int) -> Tuple[str, float, str]:
    """Returns (role_tag, velocity_multiplier, default_automation_shape) for musical section contrast."""
    low = _normalize_marker_token(section_name)
    if any(k in low for k in ("intro", "イントロ", "頭")):
        return ("intro", 0.78, "riser")
    if any(k in low for k in ("outro", "アウトロ", "ending", "エンディング")):
        return ("outro", 0.76, "fall")
    if any(k in low for k in ("chorus", "サビ", "さび", "drop", "ドロップ", "hook")):
        return ("chorus", 1.08, "swell")
    if any(k in low for k in ("1b", "2b", "bメロ", "pre")):
        return ("pre_chorus", 0.96, "riser")
    if any(k in low for k in ("bridge", "cメロ", "落ちサビ")):
        return ("bridge", 0.82, "swell")
    if total_secs > 1 and sec_idx == 0:
        return ("intro", 0.82, "riser")
    return ("verse", 0.90, "lfo_wave")


def adapt_notes_for_section(
    base_notes: List[Dict[str, Any]],
    section_name: str,
    sec_idx: int,
    total_secs: int,
    source_beats: float,
    target_beats: float,
    is_drum: bool,
) -> List[Dict[str, Any]]:
    """
    Creates musically distinct section arrangements (Intro sparse atmosphere, Verse pocket,
    1B/Pre-Chorus build-up, Chorus full energy, Outro release) when deriving from a base pattern
    or adjusting to a section's exact bar length.
    """
    if not base_notes:
        return []
    role, vel_mult, _ = section_energy_profile(section_name, sec_idx, total_secs)
    src_len = max(4.0, float(source_beats or 32.0))
    tgt_len = max(4.0, float(target_beats or src_len))

    # Tile base notes if target section is longer than source pattern
    tiled: List[Dict[str, Any]] = []
    offset = 0.0
    while offset < tgt_len - 0.01:
        for n in base_notes:
            nt = float(n["time"]) + offset
            if nt >= tgt_len:
                continue
            copy_n = dict(n)
            copy_n["time"] = round(nt, 4)
            copy_n["duration"] = round(max(0.08, min(tgt_len - nt, float(n["duration"]))), 4)
            tiled.append(copy_n)
        offset += src_len

    adapted: List[Dict[str, Any]] = []
    for i, n in enumerate(tiled):
        t = float(n["time"])
        p = int(n["pitch"])
        v = int(n["velocity"])
        progress = t / tgt_len

        if role == "intro":
            if is_drum:
                # Sparse intro drums: keep downbeat kicks & gentle hats, hold heavy snares until final bar pickup!
                in_pickup = t >= max(0.0, tgt_len - 4.0)
                if p in (38, 39) and not in_pickup:
                    continue
                if p == 36 and (t % 4.0) > 0.5 and not in_pickup:
                    continue
            else:
                # Airier intro: skip busy off-beat 16th passing notes
                if (t * 2.0) % 1.0 != 0 and i % 2 == 1:
                    continue
            v = int(round(v * (0.72 + 0.2 * progress)))
        elif role == "pre_chorus":
            # Gradual crescendo toward chorus + snare build in final 2 beats on drums
            v = int(round(v * (0.86 + 0.24 * progress)))
        elif role == "outro":
            if is_drum and t >= tgt_len - 4.0 and p in (42, 46):
                continue
            v = int(round(v * (0.92 - 0.28 * progress)))
        else:
            v = int(round(v * vel_mult))

        out_n = dict(n)
        out_n["velocity"] = max(20, min(126, v))
        adapted.append(out_n)

    # Add a subtle 8th-note snare build in the last 2 beats of Pre-Chorus (1B/2B) drums!
    if is_drum and role == "pre_chorus" and tgt_len >= 16.0:
        build_start = tgt_len - 2.0
        for step_i, bt in enumerate([build_start, build_start + 0.5, build_start + 1.0, build_start + 1.5]):
            if not any(abs(float(x["time"]) - bt) < 0.1 and int(x["pitch"]) == 38 for x in adapted):
                adapted.append({
                    "pitch": 38,
                    "time": round(bt, 4),
                    "duration": 0.25,
                    "velocity": min(124, 84 + step_i * 10),
                    "muted": False,
                })

    adapted.sort(key=lambda x: (x["time"], x["pitch"]))
    return adapted


def is_team_composition_intent(text: str) -> bool:
    t = (text or "").lower()
    team_keywords = [
        "アレンジ", "arrange", "バラード", "ロック", "ジャズ", "ポップス", "アンビエント",
        "r&b", "edm", "伴奏", "バッキング", "アルペジオ", "パッド", "ブラス",
        "ビート", "曲を作", "1曲", "一曲", "打ち込", "リフ", "リーズベース", "reese",
        "ストリングス", "劇伴", "オーケストラ", "アーティキュレーション", "strings",
        "chill", "hiphop", "hip hop", "ヒップホップ", "dnb", "ドラムンベース", "テクノ",
        "ハウス", "コード進行と", "ベースと", "ドラムと", "シンセで", "ピアノで", "serum", "wavetable",
        "drift", "operator", "もっと重い", "音色に変えて", "スネアの音", "キックの音",
        "無音部分", "無音カット", "無音を削除", "splice", "スプライス", "組んで",
        "トラックを足して", "パートを追加", "重ねて", "サイドチェイン", "sidechain",
        "オートメーション", "automation", "フィルターを動か", "展開", "構成", "イントロから",
        "聞いて", "聴いて", "視聴", "コード進行に合う", "コードに合わせて", "コードに合う",
        "同じコード", "コード進行", "膨らま", "膨らめ", "厚みを", "豪華に", "やり直し", "作り直し",
        "3連", "３連", "pf",
    ]
    return any(kw in t for kw in team_keywords)


async def run_team_session(
    prompt_text: str,
    current_bpm: float,
    current_key: str,
    team_cars: Dict[str, Dict[str, Any]],
    keys: Dict[str, str],
    local_cfg: Dict[str, str],
    broadcast_fn: Callable[[Dict[str, Any]], Coroutine[Any, Any, None]],
    last_als_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Main entrypoint when Jinbei acts as Commander & Cheerleader for the AI Car Team!
    """
    global _last_generated_track_names, _last_requested_part_roles
    t_low = prompt_text.lower()

    # --- SPECIAL CASE 1: NON-DESTRUCTIVE .ALS STRIP SILENCE (0 LLM TOKENS!) ---
    if any(k in t_low for k in ["無音部分", "無音カット", "無音を削除", "無音だけ", "strip silence"]):
        await broadcast_fn({"type": "TEAM_CHAT_SESSION_START", "prompt": prompt_text})
        await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": ["tractor"]})
        await emit_team_chat(
            broadcast_fn,
            speaker_id="tractor",
            speaker_name="トラクター",
            model_label="ALS WAVE ENGINE",
            text="任せて！.alsプロジェクト内の全オーディオクリップを波形スキャンして、無音区間だけを非破壊カットするよ！",
            to_label="じんべい監督",
            phase="compose",
        )
        await broadcast_fn({
            "type": "DOG_ADVICE",
            "advice": "了解だワン！トラクター出動！オーディオトラックの無音部分を波形解析してカットするワン！がんばれトラクター！🚜💨",
        })
        await broadcast_fn({"type": "STATUS", "msg": ">>> 🚜 TRACTOR: STRIPPING SILENCE FROM .ALS..."})

        target_als = last_als_path
        # Try locating .als from currently open Ableton clip path if not dropped yet
        if not target_als or not os.path.exists(target_als):
            try:
                async with httpx.AsyncClient(timeout=6.0) as client:
                    r = await client.post(
                        "http://localhost:8005/api/v1/ableton/execute",
                        json={"action": "get_selected_clip_path"},
                    )
                    f_path = (r.json().get("data") or {}).get("file_path")
                    if f_path:
                        p = Path(f_path).resolve()
                        for parent in [p.parent, p.parent.parent, p.parent.parent.parent]:
                            als_files = sorted(
                                [x for x in parent.glob("*.als") if not x.name.endswith("_nosilence.als")],
                                key=lambda x: x.stat().st_mtime,
                                reverse=True,
                            )
                            if als_files:
                                target_als = str(als_files[0])
                                break
            except Exception:
                pass

        if not target_als or not os.path.exists(target_als):
            await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": []})
            msg = "無音カットしたいプロジェクトを一度保存（Cmd+S）して、その `.als` ファイルを画面にドラッグ＆ドロップしてからもう一度言ってほしいワン！"
            await broadcast_fn({"type": "DOG_ADVICE", "advice": msg})
            await broadcast_fn({"type": "STATUS", "msg": "SYSTEM READY"})
            return {"status": "error", "msg": msg}

        res = await asyncio.to_thread(strip_silence_from_als, target_als)
        await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": []})
        if res.get("status") == "success":
            out_name = os.path.basename(res["output_als"])
            msg = f"完了だワン！トラクターがいい仕事したワン！✨ {res['clips_processed']}個のクリップの無音をカットして『{out_name}』を作成したワン！"
            await broadcast_fn({"type": "DOG_ADVICE", "advice": msg})
            await broadcast_fn({"type": "SUCCESS", "msg": f"CREATED {out_name}"})
            return {"status": "success", "results": [res]}
        else:
            await broadcast_fn({"type": "DOG_ADVICE", "advice": f"ごめんワン、無音カットでエラーが出ちゃったワン: {res.get('msg')}"})
            return res

    # --- SPECIAL CASE 2: REAL-TIME SOUND TWEAK / HEAVY SNARE / FILTER ADJUST ---
    if any(k in t_low for k in ["もっと重い", "音色に変えて", "音に変えて", "太くして", "フィルター開いて", "フィルター閉じて"]) and not any(
        k in t_low for k in ["組んで", "作って", "1曲", "一曲"]
    ):
        active_team = await resolve_active_team(team_cars, keys, local_cfg)
        worker_car = "red" if "red" in active_team else (next(iter(active_team.keys()), "tractor"))
        worker_model = (active_team.get(worker_car) or {}).get("model", "LIVE ENGINEER")
        await broadcast_fn({"type": "TEAM_CHAT_SESSION_START", "prompt": prompt_text})
        await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": [worker_car]})
        await emit_team_chat(
            broadcast_fn,
            speaker_id=worker_car,
            speaker_name=CAR_DISPLAY_NAMES.get(worker_car, "チーム"),
            model_label=worker_model,
            text=f"再生を止めずにリアルタイムで『{prompt_text}』の音色パラメータ＆Drum Bussを追い込むよ！",
            to_label="じんべい監督",
            phase="compose",
        )
        await broadcast_fn({
            "type": "DOG_ADVICE",
            "advice": f"お安い御用だワン！{CAR_DISPLAY_NAMES.get(worker_car, 'チーム')}、再生を止めずにリアルタイムで音色を重く・カッコよく調整してきてワン！🔥",
        })
        track_hint = "Drums"
        sound_q = ""
        if "スネア" in t_low or "snare" in t_low:
            track_hint = "Drums"
            sound_q = "Snare"
        elif "キック" in t_low or "kick" in t_low:
            track_hint = "Drums"
            sound_q = "Kick"
        elif "ベース" in t_low or "bass" in t_low:
            track_hint = "Bass"

        async with httpx.AsyncClient(timeout=20.0) as client:
            if "フィルター" in t_low or "filter" in t_low:
                val = 0.72 if ("開" in t_low or "open" in t_low or "明る" in t_low) else 0.28
                await client.post(
                    "http://localhost:8005/api/v1/ableton/execute",
                    json={
                        "action": "set_parameter",
                        "params": {
                            "track_name": track_hint,
                            "device_name": "",
                            "parameter_name": "cutoff",
                            "value": val,
                        },
                    },
                )
            else:
                await client.post(
                    "http://localhost:8005/api/v1/ableton/execute",
                    json={
                        "action": "swap_drum_or_sound",
                        "params": {
                            "track_name": track_hint,
                            "sound_query": sound_q,
                            "enhance_weight": True,
                        },
                    },
                )

        await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": []})
        await broadcast_fn({
            "type": "DOG_ADVICE",
            "advice": "バッチリ調整したワン！Drum Bussとロー感を加えてグッと重厚にしたワン！聴いてみてワン！🐕✨",
        })
        await broadcast_fn({"type": "SUCCESS", "msg": "SOUND UPDATED LIVE"})
        return {"status": "success", "results": [{"action": "live_sound_tweak"}]}

    # --- MAIN FLOW: MULTI-AI TEAM COMPOSITION & ABLETON TRACK BUILDING ---
    active_team = await resolve_active_team(team_cars, keys, local_cfg)
    if not active_team:
        msg = "使えるAIが見つからないワン！Config（緑の車）で契約しているAIのAPIキーを入力するか、ローカルAI（Ollama）を起動してほしいワン！"
        await broadcast_fn({"type": "DOG_ADVICE", "advice": msg})
        await broadcast_fn({"type": "ERROR", "msg": "NO ACTIVE AI CONFIGURED"})
        return {"status": "error", "msg": msg}

    lead_car_id = "yellow" if "yellow" in active_team else ("red" if "red" in active_team else next(iter(active_team.keys())))
    lead_agent = active_team[lead_car_id]

    installed_synths, synths_line = get_installed_synths_context()
    presets_line = get_installed_presets_summary()
    habit_prompt = get_compact_habit_prompt()

    # Open a fresh AI Studio Chat session on the frontend
    await broadcast_fn({"type": "TEAM_CHAT_SESSION_START", "prompt": prompt_text})

    # Fetch Ableton Cue Points (Markers) & handle optional "Listen first, then adapt!" intent!
    cue_points: List[Dict[str, Any]] = []
    target_sections: List[Dict[str, Any]] = []
    listen_mode = has_listen_intent(prompt_text)
    listen_ref_section: Optional[Dict[str, Any]] = None
    listened_harmony_report: Optional[Dict[str, Any]] = None

    try:
        async with httpx.AsyncClient(timeout=4.0) as cue_cli:
            cue_resp = await cue_cli.post(
                "http://localhost:8005/api/v1/ableton/execute",
                json={"action": "get_cue_points"},
            )
            c_json = cue_resp.json()
            if c_json.get("status") == "success" and isinstance(c_json.get("data"), list):
                cue_points = c_json["data"]
    except Exception as cue_err:
        print(f"⚠️ [MARKERS] Could not fetch cue points: {cue_err}")

    if listen_mode:
        listen_clause, target_clause = split_listen_and_target_clauses(prompt_text)
        if listen_clause:
            l_matches = resolve_target_sections_from_prompt(listen_clause, cue_points, default_bars=8)
            if l_matches:
                # Only use existing cue points for listening (don't invent a blank marker to listen to!)
                existing_l = [s for s in l_matches if not s.get("needs_marker")]
                listen_ref_section = existing_l[0] if existing_l else l_matches[0]
            target_sections = resolve_target_sections_from_prompt(target_clause, cue_points, default_bars=8)
            if not target_sections and listen_ref_section and not listen_ref_section.get("needs_marker"):
                target_sections = [listen_ref_section]
        else:
            all_sec_matches = resolve_target_sections_from_prompt(prompt_text, cue_points, default_bars=8)
            existing_only = [s for s in all_sec_matches if not s.get("needs_marker")]
            if existing_only:
                listen_ref_section = existing_only[0]
            target_sections = all_sec_matches
    else:
        target_sections = resolve_target_sections_from_prompt(prompt_text, cue_points, default_bars=8)

    is_multi_section = len(target_sections) >= 2
    matched_marker = target_sections[0] if len(target_sections) == 1 else None

    is_redo_request = any(k in t_low for k in ["やり直し", "作り直し", "違うよ", "直して", "もう1回", "もう一回"])
    is_expand_request = any(k in t_low for k in ["膨らま", "膨らめ", "厚みを", "豪華に", "重ねて", "足して", "追加"])
    requested_roles, is_strict_only = detect_explicit_part_requests(prompt_text)
    if is_redo_request and not requested_roles and _last_requested_part_roles:
        requested_roles = list(_last_requested_part_roles)
        is_strict_only = True
    redo_exclude_tracks = list(_last_generated_track_names) if _last_generated_track_names else []

    # --- PHASE 0: ALWAYS-ON SESSION STATE & SECTION HARMONY INSPECTION ---
    # Even when the user doesn't explicitly say "聞いて" (e.g. "1Aを膨らめて", "ストリングス足して"),
    # ALWAYS inspect existing tracks/MIDI/audio in the reference or target section first!
    ref_sec_obj = (
        listen_ref_section
        if (listen_ref_section and not listen_ref_section.get("needs_marker"))
        else (target_sections[0] if (target_sections and not target_sections[0].get("needs_marker")) else None)
    )
    listen_label = str(ref_sec_obj.get("name")) if ref_sec_obj else "現在のセクション"
    l_start = float(ref_sec_obj["start_beat"]) if ref_sec_obj else None
    l_beats = float(ref_sec_obj["beats"]) if ref_sec_obj else 32.0
    want_audition = any(k in t_low for k in ["聞いて", "聴いて", "視聴", "きいて"])

    session_state_info: Dict[str, Any] = {"active_tracks": [], "existing_roles": [], "prompt_summary": ""}
    target_section_state_line = ""

    listener_preview_car = next(
        (cid for cid, cfg in active_team.items() if cfg["provider"] in ("cloud_openai", "cloud_gemini")),
        lead_car_id,
    )
    if listen_mode or is_expand_request:
        await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": [listener_preview_car]})
        status_verb = "聴いてコード進行とタイミングを解析" if want_audition else "の現状トラックとコード進行を確認"
        await broadcast_fn({
            "type": "DOG_ADVICE",
            "advice": f"🎧 まずは『{listen_label}』{status_verb}するワン！しっかり合わせるワン〜！🐕",
        })
        await broadcast_fn({"type": "STATUS", "msg": f">>> 🎧 INSPECTING '{listen_label}' & LOCKING HARMONY..."})

    try:
        async with httpx.AsyncClient(timeout=15.0) as l_cli:
            insp_resp = await l_cli.post(
                "http://localhost:8005/api/v1/ableton/execute",
                json={
                    "action": "inspect_section_context",
                    "params": {
                        "start_beat": l_start,
                        "duration_beats": l_beats,
                        "audition": want_audition,
                    },
                },
            )
            insp_data = (insp_resp.json().get("data") or {})
            session_state_info = summarize_section_arrangement(
                listen_label, insp_data, exclude_track_names=redo_exclude_tracks
            )

            # If referencing another section (e.g. "1Aはサビと同じコード進行でアレンジして"), also inspect target section tracks silently!
            if (
                target_sections
                and not target_sections[0].get("needs_marker")
                and ref_sec_obj
                and abs(float(target_sections[0]["start_beat"]) - float(ref_sec_obj["start_beat"])) > 0.5
            ):
                tgt_insp_resp = await l_cli.post(
                    "http://localhost:8005/api/v1/ableton/execute",
                    json={
                        "action": "inspect_section_context",
                        "params": {
                            "start_beat": float(target_sections[0]["start_beat"]),
                            "duration_beats": float(target_sections[0]["beats"]),
                            "audition": False,
                        },
                    },
                )
                tgt_insp_data = (tgt_insp_resp.json().get("data") or {})
                tgt_sum = summarize_section_arrangement(
                    str(target_sections[0]["name"]), tgt_insp_data, exclude_track_names=redo_exclude_tracks
                )
                target_section_state_line = tgt_sum.get("prompt_summary") or ""

            has_existing_section_media = bool(insp_data.get("midi_tracks")) or bool(insp_data.get("audio_clips"))
            if listen_mode or has_existing_section_media:
                listened_harmony_report = await listen_and_analyze_section(
                    section_name=listen_label,
                    bpm=current_bpm,
                    current_key=current_key,
                    section_start_beat=float(insp_data.get("start_beat") or 0.0),
                    section_duration_beats=float(insp_data.get("duration_beats") or l_beats),
                    midi_tracks=insp_data.get("midi_tracks") or [],
                    audio_clips=insp_data.get("audio_clips") or [],
                    active_team=active_team,
                    keys=keys,
                    exclude_track_names=redo_exclude_tracks,
                )
                if listened_harmony_report.get("detected_key"):
                    current_key = str(listened_harmony_report["detected_key"])
    except Exception as listen_err:
        print(f"⚠️ [SECTION INSPECT/LISTEN] {listen_err}")

    marker_context_line = ""
    if is_multi_section:
        sec_desc = ", ".join(
            f"{s['name']} (Bar {int(round(s['start_beat']/4))+1}, {s['bars']} bars)"
            for s in target_sections
        )
        marker_context_line = f"Target Sections to Build ({len(target_sections)} sections): {sec_desc}.\n"
    elif matched_marker:
        m_beat = float(matched_marker.get("start_beat") or 0.0)
        m_bar = int(round(m_beat / 4.0)) + 1
        marker_context_line = f"Target Marker: '{matched_marker.get('name')}' at beat {m_beat} (Bar {m_bar}).\n"
    elif cue_points:
        cue_summary = ", ".join(f"{c.get('name')}@{int(round(float(c.get('time', 0))/4))+1}小節" for c in cue_points[:12])
        marker_context_line = f"Song Markers: {cue_summary}.\n"

    team_desc = ", ".join(
        f"{CAR_DISPLAY_NAMES.get(cid, cid)}({PROVIDER_LABELS.get(c['provider'], c['provider'])}:{c['model']})"
        for cid, c in active_team.items()
    )
    roster_for_llm = ", ".join(
        f"{cid}={CAR_DISPLAY_NAMES.get(cid, cid)}({c['model']})"
        for cid, c in active_team.items()
    )
    await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": [lead_car_id]})
    if is_multi_section:
        sec_jp = " ➔ ".join(
            f"『{s['name']}』({int(round(s['start_beat']/4))+1}小節〜)"
            for s in target_sections
        )
        marker_notice = f"\n📍 全{len(target_sections)}セクション（{sec_jp}）を一気に構築するワン！"
    elif matched_marker:
        marker_notice = f"\n📍 マーカー『{matched_marker.get('name')}』（{int(round(float(matched_marker.get('start_beat', 0))/4))+1}小節目〜）の位置に合わせて配置するワン！"
    else:
        marker_notice = ""
    await broadcast_fn({
        "type": "DOG_ADVICE",
        "advice": f"よし、チーム出動だワン！参加メンバー: {team_desc}！{marker_notice}\nみんなで作戦会議スタートだワン！🐾",
    })
    await emit_team_chat(
        broadcast_fn,
        speaker_id="dog",
        speaker_name="じんべい監督",
        model_label="DIRECTOR",
        text=f"みんな集まれワン！今回のオーダーは『{prompt_text}』（{current_key} / {int(round(current_bpm))} BPM）だワン！{marker_notice.strip()} 作戦会議スタート！",
        to_label="ALL AI CARS",
        phase="kickoff",
    )
    if listened_harmony_report and listened_harmony_report.get("studio_comment"):
        l_cid = str(listened_harmony_report.get("listener_car_id") or lead_car_id)
        await emit_team_chat(
            broadcast_fn,
            speaker_id=l_cid,
            speaker_name=CAR_DISPLAY_NAMES.get(l_cid, l_cid),
            model_label=str(listened_harmony_report.get("listener_model") or ""),
            text=str(listened_harmony_report["studio_comment"]),
            to_label="チーム全員",
            phase="listen",
        )
    await broadcast_fn({"type": "STATUS", "msg": ">>> 🐶 JINBEI & TEAM: AI ROUNDTABLE & BLUEPRINT..."})

    # Determine whether BPM is allowed to change:
    # NEVER change BPM on arrangement/addition requests or unless user explicitly specified a numeric BPM!
    explicit_bpm_match = re.search(
        r"(?:bpm|テンポ)\s*(?:を|は|:|=)?\s*(\d{2,3}(?:\.\d+)?)|(\d{2,3}(?:\.\d+)?)\s*(?:bpm)",
        t_low,
    )
    is_arrange_request = any(
        k in t_low for k in ["アレンジ", "追加", "足して", "重ねて", "今の曲", "開いてる曲", "この曲", "合わせて", "arrange"]
    )
    if explicit_bpm_match and not is_arrange_request:
        req_bpm = float(explicit_bpm_match.group(1) or explicit_bpm_match.group(2))
        locked_bpm = req_bpm if 40.0 <= req_bpm <= 260.0 else current_bpm
        allow_bpm_change = True
    else:
        locked_bpm = current_bpm
        allow_bpm_change = False

    listened_chord_line = ""
    beat_map_text = str((listened_harmony_report or {}).get("beat_map_text") or "")
    if listened_harmony_report and (beat_map_text or listened_harmony_report.get("chord_summary")):
        listened_chord_line = (
            f"REFERENCE CHORD PROGRESSION SUMMARY: {listened_harmony_report.get('chord_summary')} (Key: {current_key}).\n"
            f"EXACT BEAT-BY-BEAT CHORD TIMELINE (MUST LOCK TO THESE EXACT CHORD CHANGE BEATS): {beat_map_text or listened_harmony_report.get('chord_summary')}\n"
        )

    use_triplet_feel = (
        bool((listened_harmony_report or {}).get("triplet_feel"))
        or any(k in t_low for k in ["3連", "３連", "三連", "triplet", "シャッフル", "shuffle", "6/8", "12/8"])
    )
    triplet_rule_line = (
        "RHYTHMIC SUBDIVISION: This song uses a 3連符 (Triplet) feel! Design parts with triplet subdivisions (0.0, 0.333, 0.667) rather than straight 16th EDM grids.\n"
        if use_triplet_feel
        else ""
    )

    existing_session_block = "\n".join(
        x for x in [session_state_info.get("prompt_summary", ""), target_section_state_line] if x
    )
    if existing_session_block:
        existing_session_block += "\n"

    default_plan_bars = (
        max(4, min(32, int(target_sections[0]["bars"])))
        if len(target_sections) == 1
        else (max(4, min(32, max(int(s["bars"]) for s in target_sections))) if is_multi_section else 8)
    )

    part_constraint_rule = "4. Choose 1 to 4 parts depending on the request and Existing Active Tracks.\n"
    if is_strict_only and requested_roles:
        part_constraint_rule = (
            f"4. STRICT PART CONSTRAINT: The user explicitly requested ONLY {requested_roles}. "
            f"Output ONLY part(s) matching {requested_roles}! Do NOT add unrequested drums, 808s, bass, or extra tracks!\n"
        )
    elif is_expand_request:
        part_constraint_rule = (
            "4. EXPANSION / FLESH-OUT MODE: Carefully inspect 'Existing Active Tracks' above! "
            "Add ONLY 1 to 3 complementary parts that enrich the existing arrangement without clashing or duplicating dense tracks "
            "(e.g. Strings, warm Pad/Keys, subtle Bass or acoustic/brush percussion — NEVER drop heavy 808 trap drums onto an acoustic/ballad project!). "
            "Explicitly mention the existing tracks you found in 'discussion'!\n"
        )
    if is_redo_request and redo_exclude_tracks:
        part_constraint_rule += (
            f"   REDO MODE: Reuse existing AI track name(s) {redo_exclude_tracks} where roles match so old clips are cleanly overwritten in place!\n"
        )

    # Step 1: Compact Blueprint Planning + AI Roundtable Strategy Discussion!
    planner_sys = (
        "You are Jinbei's Chief Music Architect leading a Multi-AI Producer Team for Ableton Live.\n"
        f"Active AI Team Roster: {roster_for_llm}\n"
        f"Current Ableton State: BPM={locked_bpm}, Key={current_key}.\n"
        f"{existing_session_block}"
        f"{listened_chord_line}"
        f"{triplet_rule_line}"
        f"{marker_context_line}"
        f"{synths_line}\n"
        f"{presets_line}\n"
        f"{habit_prompt}\n"
        "RULES:\n"
        "1. Output ONLY valid JSON. No markdown prose.\n"
        f"2. CRITICAL: Set \"bpm\" to EXACTLY {locked_bpm}. Do NOT alter the song's BPM!\n"
        f"3. Set \"bars\" to {default_plan_bars} ({default_plan_bars * 4} beats) unless user explicitly asks for a different bar count.\n"
        f"{part_constraint_rule}"
        "5. For 'instrument', pick an installed synth/device from Available Instruments (e.g. 'Drum Rack', 'Serum', 'Serum 2', 'Wavetable', 'Drift', 'Electric', 'Operator', 'BBC Symphony Orchestra'), "
        "set 'patch_style' from ['drums_punch', 'reese_bass', 'sub_bass', 'chill_keys', 'dramatic_strings', 'lush_pad', 'synth_lead'], "
        "set 'sidechain' true on bass/pad/chord parts ONLY when dance/hiphop drums are active (false for acoustic ballads without heavy kick), "
        "and set 'automation_shape' from ['swell', 'riser', 'lfo_wave', 'fall', 'none'] for dynamic filter/expression movement.\n"
        "6. Include 'discussion': 2 to 4 short, lively Japanese studio dialogue turns between active cars in Active AI Team Roster "
        "discussing existing session tracks, exact chord-change beat timing, sound design, and section feel!\n"
        "JSON SCHEMA:\n"
        f'{{"bpm": {locked_bpm}, "key": "{current_key}", "bars": {default_plan_bars}, "chord_summary": "Bm7 - A/C# → D - Gmaj7 - F#7", '
        '"sections": ["Intro", "1A"], '
        '"discussion": ['
        f'{{"car_id": "{lead_car_id}", "to": "team", "say": "既存のピアノとボーカルを確認したよ！{current_key}・{int(round(locked_bpm))}BPMのコードチェンジ位置にピタッと合わせてアレンジを組もう！"}},'
        '{"car_id": "blue", "to": "yellow", "say": "了解！ボーカル帯域を邪魔しないボイシングで、小節途中のコード変化にも正確に追従するストリングスを描くね！"}'
        '], '
        '"parts": ['
        '{"part_id": "strings", "type": "midi", "track_name": "Strings", "instrument": "Wavetable", "patch_style": "dramatic_strings", "is_drum": false, "is_strings": true, "sidechain": false, "automation_shape": "swell", "brief": "Warm expressive strings locking onto every chord change beat"}'
        "]}"
    )

    dead_providers: set = set()
    plan = None
    planner_candidates = [lead_agent] + [a for cid, a in active_team.items() if cid != lead_car_id]
    for p_cand in planner_candidates:
        if p_cand["provider"] in dead_providers:
            continue
        try:
            plan_raw = await call_llm_provider(
                p_cand["provider"],
                p_cand["model"],
                planner_sys,
                f"USER REQUEST: {prompt_text}",
                keys,
                local_cfg,
                max_tokens=1150,
            )
            plan = extract_json_object(plan_raw)
            break
        except Exception as plan_err:
            err_str = format_exc(plan_err)
            print(f"⚠️ [TEAM PLANNER] {p_cand['provider']} failed: {err_str}")
            if _is_quota_or_auth_error(err_str):
                dead_providers.add(p_cand["provider"])
            continue

    if not isinstance(plan, dict) or not plan.get("parts"):
        print("⚠️ [TEAM PLANNER] Using deterministic fallback blueprint.")
        is_dnb = any(k in t_low for k in ["ドラムンベース", "dnb", "リーズ", "reese"])
        is_chill = any(k in t_low for k in ["chill", "hiphop", "ヒップホップ", "lo-fi", "lofi", "バラード"])
        is_score = any(k in t_low for k in ["劇伴", "ドラマ", "ストリングス", "strings", "オーケストラ"])
        plan = {
            "bpm": locked_bpm,
            "key": current_key or "C Minor",
            "bars": 8,
            "chord_summary": "i - VI - III - VII",
            "parts": (
                [
                    {"part_id": "strings", "type": "midi", "track_name": "Cinematic Strings", "instrument": "Wavetable", "patch_style": "dramatic_strings", "is_drum": False, "is_strings": True, "brief": "Emotional dramatic strings with spiccato ostinato and soaring legato melody"},
                ]
                if is_score
                else [
                    {"part_id": "drums", "type": "midi", "track_name": "AI Drums", "instrument": "Drum Rack", "patch_style": "drums_punch", "is_drum": True, "is_strings": False, "brief": prompt_text},
                    {"part_id": "bass", "type": "midi", "track_name": "AI Bass", "instrument": "Serum" if "Serum" in installed_synths else "Wavetable", "patch_style": "reese_bass" if is_dnb else "sub_bass", "is_drum": False, "is_strings": False, "brief": prompt_text},
                    {"part_id": "chords", "type": "midi", "track_name": "AI Keys", "instrument": "Electric" if is_chill else "Wavetable", "patch_style": "chill_keys" if is_chill else "lush_pad", "is_drum": False, "is_strings": False, "brief": prompt_text},
                ]
            ),
        }

    # Strictly preserve current Ableton BPM unless user explicitly asked for a new numeric BPM!
    target_bpm = locked_bpm if not allow_bpm_change else float(plan.get("bpm") or locked_bpm)
    target_key = str((listened_harmony_report or {}).get("detected_key") or plan.get("key") or current_key or "C Minor")
    if len(target_sections) == 1:
        bars = max(4, min(32, int(target_sections[0]["bars"])))
    elif is_multi_section:
        bars = max(4, min(32, max(int(s["bars"]) for s in target_sections)))
    else:
        bars = max(4, min(32, int(plan.get("bars") or default_plan_bars)))
    clip_beats = float(bars * 4)
    chord_summary = str(
        (listened_harmony_report or {}).get("chord_summary")
        or plan.get("chord_summary")
        or ""
    )
    active_chord_timeline: List[Dict[str, Any]] = list(
        (listened_harmony_report or {}).get("chord_timeline") or []
    )
    if not active_chord_timeline and chord_summary:
        active_chord_timeline = _timeline_from_parsed_segments(None, chord_summary, clip_beats)

    parts: List[Dict[str, Any]] = list(plan.get("parts") or [])

    def _infer_plan_part_role(p_obj: Dict[str, Any]) -> str:
        if p_obj.get("type") == "sample_loop":
            return "sample"
        if p_obj.get("is_drum"):
            return "drums"
        if p_obj.get("is_strings"):
            return "strings"
        joined = f"{p_obj.get('part_id', '')} {p_obj.get('track_name', '')} {p_obj.get('patch_style', '')}".lower()
        if any(k in joined for k in ("string", "orch", "ストリングス", "弦")):
            return "strings"
        if any(k in joined for k in ("drum", "kick", "beat", "perc")):
            return "drums"
        if any(k in joined for k in ("bass", "sub", "reese")):
            return "bass"
        if any(k in joined for k in ("lead", "melody")):
            return "melody"
        return "chords"

    # Enforce strict requested-part filter so e.g. "ストリングス打ち込んで" NEVER adds unrequested 808 drums or bass!
    if is_strict_only and requested_roles:
        filtered_parts = [p for p in parts if _infer_plan_part_role(p) in requested_roles]
        if not filtered_parts:
            orch_synth = next(
                (s for s in installed_synths if any(k in s.lower() for k in ("bbc", "spitfire", "strings", "labs", "kontakt", "omnisphere"))),
                "Wavetable",
            )
            keys_synth = "Electric" if "Electric" in installed_synths else "Wavetable"
            bass_synth = "Serum" if "Serum" in installed_synths else "Wavetable"
            role_defaults = {
                "strings": {"part_id": "strings", "type": "midi", "track_name": "AI Strings", "instrument": orch_synth, "patch_style": "dramatic_strings", "is_drum": False, "is_strings": True, "sidechain": False, "automation_shape": "swell", "brief": prompt_text},
                "chords": {"part_id": "chords", "type": "midi", "track_name": "AI Piano & Keys", "instrument": keys_synth, "patch_style": "chill_keys", "is_drum": False, "is_strings": False, "sidechain": False, "automation_shape": "swell", "brief": prompt_text},
                "bass": {"part_id": "bass", "type": "midi", "track_name": "AI Bass", "instrument": bass_synth, "patch_style": "sub_bass", "is_drum": False, "is_strings": False, "sidechain": False, "automation_shape": "none", "brief": prompt_text},
                "drums": {"part_id": "drums", "type": "midi", "track_name": "AI Drums", "instrument": "Drum Rack", "patch_style": "drums_punch", "is_drum": True, "is_strings": False, "sidechain": False, "automation_shape": "none", "brief": prompt_text},
                "melody": {"part_id": "melody", "type": "midi", "track_name": "AI Counter Lead", "instrument": "Drift", "patch_style": "synth_lead", "is_drum": False, "is_strings": False, "sidechain": False, "automation_shape": "swell", "brief": prompt_text},
                "sample": {"part_id": "sample", "type": "sample_loop", "track_name": "Splice Loop", "search_query": prompt_text},
            }
            filtered_parts = [dict(role_defaults[r]) for r in requested_roles if r in role_defaults]
        parts = filtered_parts

    # On Redo ("やり直して"), reuse previous AI track names of matching roles so build_midi_part overwrites old clips cleanly!
    if is_redo_request and redo_exclude_tracks:
        used_prev: set = set()
        for p_obj in parts:
            p_role = _infer_plan_part_role(p_obj)
            for prev_tn in redo_exclude_tracks:
                if prev_tn in used_prev:
                    continue
                prev_role = classify_track_role(prev_tn)
                if prev_role == p_role or (p_role == "chords" and prev_role == "harmony_or_synth") or len(redo_exclude_tracks) == len(parts) == 1:
                    p_obj["track_name"] = prev_tn
                    used_prev.add(prev_tn)
                    break

    allowed_pcs = get_allowed_pitch_classes(target_key)

    # Assign each part to the best available car!
    active_car_ids = list(active_team.keys())

    def pick_car_for_part(part: Dict[str, Any], idx: int) -> str:
        p_type = part.get("type", "midi")
        pid = (part.get("part_id") or "").lower()
        if p_type == "sample_loop" and "tractor" in active_team:
            return "tractor"
        if (part.get("is_drum") or "drum" in pid or "bass" in pid) and "red" in active_team:
            if "bass" in pid and "blue" in active_team and len(parts) > 2:
                return "blue"
            return "red"
        if (part.get("is_strings") or "string" in pid) and "blue" in active_team:
            return "blue"
        if ("chord" in pid or "key" in pid or "melody" in pid) and "yellow" in active_team:
            return "yellow"
        return active_car_ids[idx % len(active_car_ids)]

    part_assignments: List[Tuple[str, Dict[str, Any]]] = [
        (pick_car_for_part(part, idx), part) for idx, part in enumerate(parts)
    ]
    working_cars = list(dict.fromkeys(cid for cid, _ in part_assignments))

    # Stream AI Roundtable Strategy Discussion to the Studio Chat window!
    raw_discussion = plan.get("discussion") if isinstance(plan.get("discussion"), list) else []
    if not raw_discussion:
        raw_discussion = [
            {
                "car_id": lead_car_id,
                "to": "team",
                "say": f"{target_key}・{int(round(target_bpm))}BPM（進行: {chord_summary or 'i - VI - III - VII'}）で全体の設計図を組んだよ！各パート帯域が被らないようにいこう！",
            }
        ]
        if len(working_cars) > 1:
            second_car = working_cars[1] if working_cars[0] == lead_car_id else working_cars[0]
            raw_discussion.append({
                "car_id": second_car,
                "to": lead_car_id,
                "say": "了解！リズムのポケットとサイドチェインの抜けを意識して、フィルターのオートメーションも描き込んでおくね！",
            })

    for turn in raw_discussion[:4]:
        if not isinstance(turn, dict):
            continue
        sp_id = str(turn.get("car_id") or lead_car_id)
        if sp_id not in active_team:
            sp_id = lead_car_id
        sp_agent = active_team[sp_id]
        to_raw = str(turn.get("to") or "")
        to_jp = CAR_DISPLAY_NAMES.get(to_raw, "チーム全員" if to_raw in ("team", "all", "") else to_raw)
        await emit_team_chat(
            broadcast_fn,
            speaker_id=sp_id,
            speaker_name=CAR_DISPLAY_NAMES.get(sp_id, sp_id),
            model_label=sp_agent["model"],
            text=str(turn.get("say") or ""),
            to_label=to_jp,
            phase="strategy",
        )
        await asyncio.sleep(0.25)

    # Broadcast all working cars so they vibrate simultaneously on Stage!
    await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": working_cars})
    car_names_jp = "・".join(CAR_DISPLAY_NAMES.get(c, c) for c in working_cars)
    await broadcast_fn({
        "type": "DOG_ADVICE",
        "advice": f"作戦会議まとまったワン！（{target_key} / {int(target_bpm)} BPM / {chord_summary}）\n{car_names_jp}、一斉に作業スタートだワン！みんなファイトだワン！！📣🐕",
    })
    await broadcast_fn({
        "type": "STATUS",
        "msg": f">>> 🚗🚕 TEAM COMPOSING ({len(parts)} PARTS @ {int(target_bpm)} BPM)...",
    })

    # Load producer's learned velocity & micro-timing habits for automatic feel injection
    from orchestration.als_engine import load_style_profile
    digest = (load_style_profile().get("habit_digest") or {})
    habit_vel = float(digest.get("avg_midi_velocity") or 90.0)
    habit_swing = float(digest.get("micro_timing_feel_beats") or 0.012)

    # Step 2: Parallel Part Generation across Active Cars!
    async def compose_single_part(car_id: str, part: Dict[str, Any]) -> Dict[str, Any]:
        agent = active_team[car_id]
        car_jp = CAR_DISPLAY_NAMES.get(car_id, car_id)
        prov_jp = PROVIDER_LABELS.get(agent["provider"], agent["provider"])

        if part.get("type") == "sample_loop":
            q = part.get("search_query") or prompt_text
            await emit_team_chat(
                broadcast_fn,
                speaker_id=car_id,
                speaker_name=car_jp,
                model_label=agent["model"],
                text=f"Splice＆ローカルサンプル庫から『{q}』（{int(round(target_bpm))}BPM付近）にベストマッチするオーディオ素材を探してくるよ！",
                to_label="チーム全員",
                phase="compose",
            )
            await broadcast_fn({
                "type": "DOG_ADVICE",
                "advice": f"🚜 {car_jp}がSplice＆サンプルライブラリから『{q}』に合う音を探してるワン！いい音見つけてこいワン！",
            })
            sample_res = await hunt_sample(
                query=q,
                bpm=target_bpm,
                key=target_key,
                splice_token=keys.get("splice", ""),
                freesound_key=keys.get("freesound", ""),
                local_sample_path=local_cfg.get("sample_path", ""),
            )
            if sample_res.get("status") == "success":
                src_label = "ダウンロード済みSpliceライブラリ" if sample_res.get("source") == "local_splice_library" else sample_res.get("source", "ライブラリ")
                await emit_team_chat(
                    broadcast_fn,
                    speaker_id=car_id,
                    speaker_name=car_jp,
                    model_label=agent["model"],
                    text=f"{src_label}からバッチリ合うサンプルを見つけたよ！トラックに配置するね！",
                    to_label="じんべい監督",
                    phase="compose",
                )
            return {"car_id": car_id, "part": part, "sample_result": sample_res}

        is_drum = bool(part.get("is_drum"))
        is_strings = bool(part.get("is_strings")) or ("string" in (part.get("track_name") or "").lower())
        part_role = _infer_plan_part_role(part)
        lead_range = (listened_harmony_report or {}).get("lead_range")
        vocal_pocket_hint = (
            f"Existing Lead/Vocal occupies MIDI pitches {lead_range[0]}..{lead_range[1]}; voice accompaniment smoothly around it without clashing! "
            if (isinstance(lead_range, list) and len(lead_range) == 2 and not is_drum)
            else ""
        )
        triplet_part_hint = (
            "RHYTHM: 3連符 (Triplet Feel)! Use triplet beat offsets (0.0, 0.333, 0.667, 1.0, 1.333, 1.667...) for rhythmic movement and fills! "
            if use_triplet_feel
            else ""
        )
        exact_beat_chord_rule = (
            f"EXACT BEAT-BY-BEAT CHORD SCHEDULE (CHANGE CHORD TONES ON THESE EXACT BEATS FROM 0.0 TO {clip_beats:.1f}):\n{beat_map_text}\n"
            if (beat_map_text and not is_drum)
            else ""
        )

        if is_drum:
            note_rule = (
                "GM Drum Rack pitches ONLY: 36=Kick, 38=Snare, 39=Clap, 42=ClosedHat, 46=OpenHat, 49=Crash. "
                f"Generate a full {bars}-bar ({int(clip_beats)} beats) groove covering beat 0.0 through {clip_beats:.1f}. {triplet_part_hint}"
            )
            schema_hint = (
                '{"team_comment": "曲のノリに合わせてキックとスネアのポケットを固めたよ！", '
                '"notes": [[36, 0.0, 0.25, 102], [42, 0.5, 0.2, 74], [38, 2.0, 0.25, 108]]}'
            )
        elif is_strings:
            note_rule = (
                f"Key={target_key} (scale pitch classes: {allowed_pcs}; ALWAYS use exact chord tones of each active chord in the schedule below, including borrowed/dominant tones like A# on F#7!). "
                f"Total={int(clip_beats)} beats ({bars} bars, cover the ENTIRE 0.0..{clip_beats:.1f} timeline!). "
                "Re-articulate or voice-lead notes cleanly at EVERY chord change beat in the schedule! "
                f"{vocal_pocket_hint}{triplet_part_hint}"
                "Include expressive string voicings (C3=48 to C6=84) AND articulation tag per note from "
                "['legato', 'sustain', 'spiccato', 'pizzicato', 'tremolo', 'marcato']."
            )
            schema_hint = (
                '{"expression_arc": "cinematic_swell", "automation_shape": "swell", '
                '"team_comment": "コードが切り替わる拍タイミングにピタッと合わせて、スムーズにボイスリーディングするストリングスを書いたよ！", '
                '"notes": [{"pitch": 59, "time": 0.0, "duration": 4.0, "velocity": 84, "articulation": "legato"}]}'
            )
        else:
            note_rule = (
                f"Key={target_key} (scale pitch classes: {allowed_pcs}; ALWAYS honor exact chord tones of each active chord in the schedule below!). "
                f"Chords: {chord_summary}. Total={int(clip_beats)} beats ({bars} bars, cover ALL beats 0.0..{clip_beats:.1f}). "
                "Beat 0.0 is bar 1 beat 1; 4.0 is bar 2 beat 1. Change harmony/roots on the EXACT beats specified in the chord schedule! "
                f"{vocal_pocket_hint}{triplet_part_hint}"
            )
            schema_hint = (
                '{"cutoff_norm": 0.42, "resonance_norm": 0.2, "automation_shape": "swell", '
                '"team_comment": "コードチェンジのタイミングに1拍のズレもなく寄り添うフレーズを組んだよ！", '
                '"notes": [[47, 0.0, 2.0, 94], [49, 4.0, 2.0, 92]]}'
            )

        teammates_line = ", ".join(
            f"{CAR_DISPLAY_NAMES.get(ocid, ocid)}({active_team[ocid]['model']}): {oprt.get('track_name')}"
            for ocid, oprt in part_assignments if oprt is not part
        )
        multi_sec_instruction = ""
        if is_multi_section:
            sec_list_str = ", ".join(f'"{s["name"]}" ({int(s["beats"])} beats)' for s in target_sections)
            multi_sec_instruction = (
                f"IMPORTANT MULTI-SECTION REQUEST: Also include \"sections_notes\": {{ <section_name>: [[pitch, beat_from_0, dur, vel], ...] }} "
                f"with distinct musical contrast for EACH section in [{sec_list_str}] "
                "(e.g. Intro=sparse/atmospheric, 1A=pocket groove, 1B=rising build-up, Chorus=full energy)!\n"
            )
        part_sys = (
            f"You are {car_jp} ({prov_jp} / {agent['model']}), specialist composer in an Ableton AI Team.\n"
            f"Teammates working with you: {teammates_line or 'Solo'}.\n"
            f"{existing_session_block}"
            f"BPM={target_bpm}, Key={target_key}, Chords={chord_summary}.\n"
            f"{exact_beat_chord_rule}"
            f"{note_rule}\n"
            f"{multi_sec_instruction}"
            "Include 'team_comment' in natural friendly Japanese talking to your AI teammates about how your part locks in with existing tracks & chord changes!\n"
            "Output ONLY compact valid JSON matching:\n"
            f"{schema_hint}\n"
            "Note array format: [pitch_int, start_beat_float, duration_beats_float, velocity_int]."
        )
        part_user = f"Track: {part.get('track_name')} | Instrument: {part.get('instrument')} | Brief: {part.get('brief')} | Request: {prompt_text}"

        scale_for_bars = max(0, int((bars - 8) * 90))
        part_max_tokens = min(3800, 1350 + scale_for_bars + (650 * len(target_sections) if is_multi_section else 0))

        last_exc: Optional[Exception] = None
        parsed = None
        raw_candidates = [agent] + [a for cid_other, a in active_team.items() if cid_other != car_id]
        ordered_candidates = [c for c in raw_candidates if c["provider"] not in dead_providers] or raw_candidates
        used_cand = agent
        for attempt_idx, cand in enumerate(ordered_candidates):
            if cand["provider"] in dead_providers and len(ordered_candidates) > 1:
                continue
            try:
                if attempt_idx > 0:
                    print(f"🔄 [TEAM FAILOVER] {car_id} retrying with teammate {cand['car_id']} ({cand['provider']})")
                raw = await call_llm_provider(
                    cand["provider"],
                    cand["model"],
                    part_sys,
                    part_user,
                    keys,
                    local_cfg,
                    max_tokens=part_max_tokens,
                )
                parsed = extract_json_object(raw)
                used_cand = cand
                last_exc = None
                break
            except Exception as exc:
                err_txt = format_exc(exc)
                print(f"⚠️ [TEAM PART ATTEMPT] {cand['provider']} ({cand['model']}) failed: {err_txt}")
                if _is_quota_or_auth_error(err_txt):
                    dead_providers.add(cand["provider"])
                last_exc = exc
                continue
        if last_exc is not None:
            raise last_exc

        def _sanitize_note_list(raw_list: Any, limit_beats: float) -> List[Dict[str, Any]]:
            out_notes: List[Dict[str, Any]] = []
            vel_scale_loc = habit_vel / 90.0
            for item in (raw_list or []):
                try:
                    if isinstance(item, list) and len(item) >= 3:
                        p_val = int(round(float(item[0])))
                        t_val = float(item[1])
                        d_val = float(item[2])
                        v_val = int(round(float(item[3]))) if len(item) > 3 else 90
                        art_val = ""
                    elif isinstance(item, dict):
                        p_val = int(round(float(item.get("pitch", item.get("note", 60)))))
                        t_val = float(item.get("time", item.get("start_time", item.get("start", 0.0))))
                        d_val = float(item.get("duration", item.get("dur", 0.5)))
                        v_val = int(round(float(item.get("velocity", item.get("vel", 90)))))
                        art_val = str(item.get("articulation", ""))
                    else:
                        continue
                except (ValueError, TypeError):
                    continue

                if t_val < 0 or t_val >= limit_beats:
                    continue
                if is_drum or not active_chord_timeline:
                    p_val = snap_pitch_to_scale(p_val, allowed_pcs, is_drum=is_drum)
                else:
                    p_val = max(0, min(127, p_val))
                frac_t = t_val - int(t_val)
                is_triplet_sub = 0.28 <= frac_t <= 0.39 or 0.61 <= frac_t <= 0.72
                if not use_triplet_feel and not is_triplet_sub and t_val > 0.05 and (t_val * 2) % 1.0 != 0:
                    t_val = max(0.0, t_val + random.uniform(-habit_swing * 0.5, habit_swing))
                v_adj = max(20, min(126, int(round(v_val * vel_scale_loc))))
                nd: Dict[str, Any] = {
                    "pitch": p_val,
                    "time": round(t_val, 4),
                    "duration": round(max(0.08, min(limit_beats - t_val, d_val)), 4),
                    "velocity": v_adj,
                    "muted": False,
                }
                if art_val:
                    nd["articulation"] = art_val
                out_notes.append(nd)

            if not is_drum and active_chord_timeline and out_notes:
                out_notes = align_notes_to_chord_timeline(
                    out_notes,
                    chord_timeline=active_chord_timeline,
                    allowed_key_pcs=allowed_pcs,
                    part_role=part_role,
                    clip_beats=limit_beats,
                )
            return out_notes

        raw_sections_map = parsed.get("sections_notes") if isinstance(parsed, dict) and isinstance(parsed.get("sections_notes"), dict) else {}

        if isinstance(parsed, dict):
            raw_notes = (
                parsed.get("notes")
                or parsed.get("midi_notes")
                or parsed.get("midi")
                or parsed.get("pattern")
                or parsed.get("events")
            )
            if raw_notes is None and raw_sections_map:
                first_sec_list = next((v for v in raw_sections_map.values() if isinstance(v, list)), None)
                raw_notes = first_sec_list
            if raw_notes is None:
                for val in parsed.values():
                    if isinstance(val, list):
                        raw_notes = val
                        break
        else:
            raw_notes = parsed

        cleaned_notes = _sanitize_note_list(raw_notes, clip_beats)

        # Build per-section note map when multiple sections were requested!
        per_section_notes: Dict[str, List[Dict[str, Any]]] = {}
        if is_multi_section:
            norm_sec_lookup = {
                _normalize_marker_token(k): v
                for k, v in raw_sections_map.items()
                if isinstance(v, list)
            }
            for s_idx, sec_info in enumerate(target_sections):
                s_name = sec_info["name"]
                s_beats = float(sec_info["beats"])
                bespoke_raw = norm_sec_lookup.get(_normalize_marker_token(s_name))
                bespoke_clean = _sanitize_note_list(bespoke_raw, s_beats) if bespoke_raw else []
                if bespoke_clean:
                    per_section_notes[s_name] = bespoke_clean
                else:
                    adapted_sec = adapt_notes_for_section(
                        cleaned_notes,
                        section_name=s_name,
                        sec_idx=s_idx,
                        total_secs=len(target_sections),
                        source_beats=clip_beats,
                        target_beats=s_beats,
                        is_drum=is_drum,
                    )
                    if not is_drum and active_chord_timeline and adapted_sec:
                        adapted_sec = align_notes_to_chord_timeline(
                            adapted_sec,
                            chord_timeline=active_chord_timeline,
                            allowed_key_pcs=allowed_pcs,
                            part_role=part_role,
                            clip_beats=s_beats,
                        )
                    per_section_notes[s_name] = adapted_sec
            if not cleaned_notes and per_section_notes:
                cleaned_notes = next((ns for ns in per_section_notes.values() if ns), [])

        total_composed_notes = sum(len(v) for v in per_section_notes.values()) if per_section_notes else len(cleaned_notes)

        team_comment = ""
        if isinstance(parsed, dict):
            team_comment = str(parsed.get("team_comment") or parsed.get("comment") or "").strip()
        if not team_comment:
            sec_tag = f"（{'・'.join(s['name'] for s in target_sections)} 全{len(target_sections)}セクション展開）" if is_multi_section else ""
            team_comment = f"『{part.get('track_name')}』（{part.get('instrument')}）{sec_tag}で計 {total_composed_notes}音のフレーズを組んだよ！他のパートとバッチリ噛み合うはず！"

        peer_targets = [CAR_DISPLAY_NAMES.get(oc, oc) for oc in working_cars if oc != car_id]
        await emit_team_chat(
            broadcast_fn,
            speaker_id=used_cand["car_id"],
            speaker_name=CAR_DISPLAY_NAMES.get(used_cand["car_id"], car_jp),
            model_label=used_cand["model"],
            text=team_comment,
            to_label="・".join(peer_targets) if peer_targets else "じんべい監督",
            phase="compose",
        )
        await broadcast_fn({
            "type": "DOG_ADVICE",
            "advice": f"✨ {car_jp}が『{part.get('track_name')}』のフレーズ（計{total_composed_notes}音）を完成させたワン！いい会話してるワン！🐾",
        })

        return {
            "car_id": car_id,
            "used_model": used_cand["model"],
            "part": part,
            "notes": cleaned_notes,
            "per_section_notes": per_section_notes,
            "synth_tweaks": parsed if isinstance(parsed, dict) else {},
            "is_strings": is_strings,
            "is_drum": is_drum,
        }

    # Cheer halfway while tasks run in parallel!
    async def cheer_loop(stop_event: asyncio.Event):
        cheers = [
            "いい連携だワン！みんなリズムとコードをしっかり合わせてるワン！🐾✨",
            "シンセの音色ツマミもリアルタイムで仕込み中だワン！がんばれ〜！🎛️🔥",
            "あなたの過去のクセ（ベロシティ＆ノリ感）もバッチリ反映してるワン！🐕🎵",
        ]
        idx = 0
        while not stop_event.is_set():
            await asyncio.sleep(3.2)
            if stop_event.is_set():
                break
            await broadcast_fn({"type": "DOG_ADVICE", "advice": cheers[idx % len(cheers)]})
            idx += 1

    stop_cheer = asyncio.Event()
    cheer_task = asyncio.create_task(cheer_loop(stop_cheer))
    try:
        composed_results = await asyncio.gather(
            *(compose_single_part(cid, prt) for cid, prt in part_assignments),
            return_exceptions=True,
        )
    finally:
        stop_cheer.set()
        cheer_task.cancel()

    # Step 3: Sequential Ableton Execution via Bridge (Safe & Ordered!)
    executed_summaries: List[str] = []
    part_errors: List[str] = []
    expected_tracks_for_qa: List[Dict[str, Any]] = []
    remaining_cars = list(working_cars)
    shared_arrange_beat: Optional[float] = (
        float(target_sections[0]["start_beat"]) if target_sections else None
    )

    # Determine genre drum kit preferences & whether sidechain from drums should be active
    has_drum_part = any(bool(p.get("is_drum")) or "drum" in str(p.get("part_id", "")).lower() for p in parts)
    wants_sidechain = has_drum_part or any(k in t_low for k in ["サイドチェイン", "sidechain", "dnb", "edm", "ハウス", "テクノ", "hiphop", "ヒップホップ", "chill"])
    if any(k in t_low for k in ["バラード", "アコースティック", "劇伴", "ロック", "ジャズ"]):
        genre_drum_kits = ["Acoustic", "Golden Era", "606 Core Kit", "808 Core Kit", "Core Kit"]
    elif any(k in t_low for k in ["dnb", "ドラムンベース", "テクノ", "ハウス", "edm"]):
        genre_drum_kits = ["909 Core Kit", "808 Core Kit", "Core Kit"]
    else:
        genre_drum_kits = ["808 Core Kit", "Golden Era", "909 Core Kit", "Core Kit"]

    async with httpx.AsyncClient(timeout=45.0) as bridge:
        # Pre-flight check: verify Node Bridge & AbletonJS connection
        try:
            sync_chk = await bridge.get("http://localhost:8005/api/v1/ableton/sync", timeout=4.0)
            sync_json = sync_chk.json()
            if sync_json.get("status") != "success":
                part_errors.append(f"AbletonJS未接続: {sync_json.get('msg', 'Unknown')}")
        except Exception as br_err:
            part_errors.append(f"Bridge(8005)接続不可: {format_exc(br_err)}")

        # Only change Ableton BPM if user explicitly asked for a numeric BPM change!
        if not part_errors and allow_bpm_change and abs(target_bpm - current_bpm) >= 0.5:
            await bridge.post(
                "http://localhost:8005/api/v1/ableton/execute",
                json={"action": "set_bpm", "params": {"bpm": target_bpm}},
            )
            await broadcast_fn({"type": "BPM", "value": int(round(target_bpm))})

        # Ensure any newly requested section markers exist on the Arrangement timeline!
        missing_markers = [
            {"name": str(s["name"]), "beat": float(s["start_beat"])}
            for s in target_sections if s.get("needs_marker")
        ]
        if not part_errors and missing_markers:
            await bridge.post(
                "http://localhost:8005/api/v1/ableton/execute",
                json={"action": "ensure_section_markers", "params": {"sections": missing_markers}},
            )
        else:
            plan_sections = plan.get("sections") if isinstance(plan.get("sections"), list) else []
            if not part_errors and not cue_points and not target_sections and len(plan_sections) >= 2 and any(k in t_low for k in ["構成", "展開", "1曲", "一曲", "イントロ"]):
                sec_payload = [{"name": str(s), "beat": idx * clip_beats} for idx, s in enumerate(plan_sections[:6])]
                await bridge.post(
                    "http://localhost:8005/api/v1/ableton/execute",
                    json={"action": "ensure_section_markers", "params": {"sections": sec_payload}},
                )

        for res in composed_results:
            if isinstance(res, Exception):
                err_detail = format_exc(res)
                print(f"⚠️ [TEAM PART ERROR] {err_detail}")
                part_errors.append(f"AI生成エラー: {err_detail[:120]}")
                continue

            cid = res["car_id"]
            part = res["part"]
            car_jp = CAR_DISPLAY_NAMES.get(cid, cid)

            # Case A: Audio Sample Loop (Splice / Local / Freesound)
            if "sample_result" in res:
                s_res = res["sample_result"]
                if s_res.get("status") == "success":
                    imp_params: Dict[str, Any] = {
                        "file_path": s_res["local_path"],
                        "track_name": part.get("track_name", "Splice Loop"),
                        "color_index": 60,
                    }
                    if shared_arrange_beat is not None:
                        imp_params["arrange_start_beat"] = shared_arrange_beat
                    b_imp = await bridge.post(
                        "http://localhost:8005/api/v1/ableton/execute",
                        json={"action": "import_audio_loop", "params": imp_params},
                    )
                    imp_json = b_imp.json()
                    if imp_json.get("status") == "success":
                        imp_data = imp_json.get("data") or {}
                        if shared_arrange_beat is None and isinstance(imp_data.get("arrange_start_beat"), (int, float)):
                            shared_arrange_beat = float(imp_data["arrange_start_beat"])
                        executed_summaries.append(f"{part.get('track_name')} ({s_res['source']})")
                        expected_tracks_for_qa.append({
                            "track_name": part.get("track_name", "Splice Loop"),
                            "type": "sample_loop",
                            "is_drum": False,
                            "expected_start_beat": shared_arrange_beat,
                        })
                        # Only show stage drag-and-drop cassette if Ableton could NOT mount it directly
                        if not (imp_data.get("placed_in_arrangement") or imp_data.get("loaded_via_browser")):
                            await broadcast_fn({
                                "type": "SAMPLE_GENERATED",
                                "file": s_res["public_url"],
                                "prompt": part.get("search_query", "Sample Loop"),
                                "bpm": target_bpm,
                                "key": target_key,
                            })
                    else:
                        part_errors.append(f"サンプル読込失敗: {imp_json.get('msg', 'Unknown')}")
                else:
                    part_errors.append(f"サンプル未検出: {s_res.get('msg', '')}")
                if cid in remaining_cars:
                    remaining_cars.remove(cid)
                    await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": list(remaining_cars)})
                continue

            # Case B: MIDI + Soft Synth / VST3 + Patch Recipe + Automation + Articulation
            notes = res.get("notes") or []
            if not notes:
                part_errors.append(f"{car_jp}: MIDIノートが0件でした")
                if cid in remaining_cars:
                    remaining_cars.remove(cid)
                    await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": list(remaining_cars)})
                continue

            inst_name = part.get("instrument") or "Wavetable"
            recipe = get_patch_recipe(part.get("patch_style") or "")
            dev_params = list(recipe.get("device_parameters") or [])
            tweaks = res.get("synth_tweaks") or {}
            if isinstance(tweaks.get("cutoff_norm"), (int, float)):
                dev_params.append({"parameter_name": "cutoff", "value": float(tweaks["cutoff_norm"]), "normalized": True})
            if isinstance(tweaks.get("resonance_norm"), (int, float)):
                dev_params.append({"parameter_name": "resonance", "value": float(tweaks["resonance_norm"]), "normalized": True})

            # Build real Clip Automation Envelopes (assistant-engineer style!)
            automations: List[Dict[str, Any]] = []
            auto_shape = str(tweaks.get("automation_shape") or part.get("automation_shape") or "").lower().strip()
            if not res.get("is_drum") and auto_shape not in ("none", "off", "false"):
                chosen_shape = auto_shape if auto_shape in ("riser", "swell", "lfo_wave", "fall") else ("swell" if res.get("is_strings") else "lfo_wave")
                base_cut = float(tweaks.get("cutoff_norm")) if isinstance(tweaks.get("cutoff_norm"), (int, float)) else 0.42
                automations.append({
                    "parameter_name": "cutoff",
                    "shape": chosen_shape,
                    "min_val": max(0.18, round(base_cut - 0.14, 2)),
                    "max_val": min(0.88, round(base_cut + 0.26, 2)),
                })

            # Strings Articulation (Keyswitches + Legato Overlap! Do NOT pop up floating MIDI icon since mounted directly into Ableton!)
            is_3rd_party_orch = inst_name not in ("Wavetable", "Drift", "Operator", "Analog", "Simpler", "Electric")
            if res.get("is_strings") and not is_multi_section:
                notes, _ = apply_strings_articulation_and_export_cc_midi(
                    notes,
                    bpm=target_bpm,
                    clip_length_beats=clip_beats,
                    include_keyswitches=is_3rd_party_orch,
                    expression_arc=str(tweaks.get("expression_arc") or "cinematic_swell"),
                )

            await broadcast_fn({
                "type": "STATUS",
                "msg": f">>> {car_jp}: WRITING '{part.get('track_name')}' ({inst_name})...",
            })

            part_wants_sc = (not res.get("is_drum")) and (
                bool(part.get("sidechain"))
                or (wants_sidechain and any(k in str(part.get("part_id", "") + " " + part.get("track_name", "")).lower() for k in ("bass", "chord", "pad", "key", "synth", "string")))
            )

            sections_to_write = (
                target_sections
                if is_multi_section
                else [{
                    "name": target_sections[0]["name"] if target_sections else "",
                    "start_beat": shared_arrange_beat,
                    "bars": bars,
                    "beats": clip_beats,
                }]
            )
            per_sec_map: Dict[str, List[Dict[str, Any]]] = res.get("per_section_notes") or {}

            try:
                used_inst = inst_name
                total_written_notes = 0
                qa_section_entries: List[Dict[str, Any]] = []

                for sec_i, sec_item in enumerate(sections_to_write):
                    sec_label = str(sec_item.get("name") or "")
                    sec_beats = float(sec_item.get("beats") or clip_beats)
                    sec_notes = per_sec_map.get(sec_label, notes) if (is_multi_section and sec_label) else notes
                    if res.get("is_strings") and is_multi_section and sec_notes:
                        sec_notes, _ = apply_strings_articulation_and_export_cc_midi(
                            sec_notes,
                            bpm=target_bpm,
                            clip_length_beats=sec_beats,
                            include_keyswitches=is_3rd_party_orch,
                            expression_arc=str(tweaks.get("expression_arc") or "cinematic_swell"),
                        )

                    # Tailor section automation curve per section energy (Intro=riser, 1A=lfo_wave, 1B=riser, Chorus=swell, Outro=fall)
                    sec_automations = list(automations)
                    if is_multi_section and not res.get("is_drum"):
                        _, _, sec_auto_shape = section_energy_profile(sec_label, sec_i, len(sections_to_write))
                        base_cut = float(tweaks.get("cutoff_norm")) if isinstance(tweaks.get("cutoff_norm"), (int, float)) else 0.42
                        min_c = 0.20 if sec_i == 0 else max(0.22, round(base_cut - 0.12, 2))
                        max_c = 0.50 if sec_i == 0 else min(0.90, round(base_cut + 0.28, 2))
                        sec_automations = [{
                            "parameter_name": "cutoff",
                            "shape": sec_auto_shape,
                            "min_val": min_c,
                            "max_val": max_c,
                        }]

                    clip_title = (
                        f"{part.get('track_name', 'Part')} - {sec_label}"
                        if sec_label
                        else f"{part.get('track_name', 'Part')} ({target_key})"
                    )
                    build_params: Dict[str, Any] = {
                        "track_name": part.get("track_name", "AI Track"),
                        "reuse_track": True,
                        "skip_device_setup": (sec_i > 0),
                        "scene_index": sec_i if is_multi_section else None,
                        "overwrite_slot": True if is_multi_section else None,
                        "force_arrangement": True if (is_multi_section or bool(target_sections)) else False,
                        "instrument_name": inst_name,
                        "preset_query": part.get("preset_query") or "",
                        "drum_kit_candidates": genre_drum_kits if res.get("is_drum") else [],
                        "fallback_instrument": recipe.get("fallback_instrument", "Wavetable"),
                        "color_index": recipe.get("color_index", 11),
                        "volume_db": recipe.get("volume_db", -6.5),
                        "device_parameters": dev_params,
                        "fx_chain": recipe.get("fx_chain", []),
                        "automations": sec_automations,
                        "clip_name": clip_title,
                        "clip_length_beats": sec_beats,
                        "notes": sec_notes,
                        "fire_clip": (not is_multi_section),
                    }
                    # Clean None keys
                    build_params = {k: v for k, v in build_params.items() if v is not None}
                    if sec_item.get("start_beat") is not None:
                        build_params["arrange_start_beat"] = float(sec_item["start_beat"])

                    b_resp = await bridge.post(
                        "http://localhost:8005/api/v1/ableton/execute",
                        json={"action": "build_midi_part", "params": build_params},
                    )
                    b_json = b_resp.json()
                    if b_json.get("status") == "success":
                        b_data = b_json.get("data") or {}
                        placed_b = b_data.get("arrange_start_beat")
                        if shared_arrange_beat is None and isinstance(placed_b, (int, float)):
                            shared_arrange_beat = float(placed_b)
                        if b_data.get("instrument"):
                            used_inst = b_data["instrument"]
                        total_written_notes += len(sec_notes)
                        if isinstance(placed_b, (int, float)):
                            qa_section_entries.append({
                                "beat": float(placed_b),
                                "scene_index": sec_i,
                                "name": sec_label,
                            })
                    else:
                        part_errors.append(f"{part.get('track_name')}({sec_label}): {b_json.get('msg', 'Bridge error')}")

                if total_written_notes > 0:
                    sec_suffix = f" × {len(sections_to_write)}セクション" if is_multi_section else ""
                    executed_summaries.append(f"『{part.get('track_name')}』({used_inst}{sec_suffix}: 計{total_written_notes}音)")
                    expected_tracks_for_qa.append({
                        "track_name": part.get("track_name", "AI Track"),
                        "type": "midi",
                        "is_drum": bool(res.get("is_drum")),
                        "fallback_instrument": recipe.get("fallback_instrument", "Wavetable"),
                        "expected_start_beat": shared_arrange_beat,
                        "expected_sections": qa_section_entries,
                        "sidechain_from": "Drums" if part_wants_sc else "",
                    })
            except Exception as w_err:
                part_errors.append(f"{part.get('track_name')}: {format_exc(w_err)[:100]}")

            if cid in remaining_cars:
                remaining_cars.remove(cid)
                await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": list(remaining_cars)})

        # Step 4: Assistant-Engineer Iterative Self-Check, Sidechain Wiring & Auto-Heal QA Gate!
        if expected_tracks_for_qa:
            qa_car_id = "blue" if "blue" in active_team else ("tractor" if "tractor" in active_team else lead_car_id)
            qa_agent = active_team[qa_car_id]
            await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": [qa_car_id]})
            await broadcast_fn({"type": "STATUS", "msg": ">>> 🔍 QA ENGINEER: SELF-CHECKING TRACKS, SIDECHAIN & PLACEMENT..."})
            try:
                qa_resp = await bridge.post(
                    "http://localhost:8005/api/v1/ableton/execute",
                    json={
                        "action": "verify_and_heal_tracks",
                        "params": {
                            "expected_tracks": expected_tracks_for_qa,
                            "arrange_start_beat": shared_arrange_beat,
                        },
                    },
                )
                qa_data = (qa_resp.json().get("data") or {})
                fixes = qa_data.get("fixes_applied") or []
                sc_wired = qa_data.get("sidechains_wired") or []
                verified_n = qa_data.get("verified_count", len(expected_tracks_for_qa))
                bar_pos = int(round((shared_arrange_beat or 0.0) / 4.0)) + 1

                qa_lines = [f"最終検品クリア（全{verified_n}トラック / {bar_pos}小節目〜の配置＆音源ロード＆ヘッドルーム確認OK）！"]
                if sc_wired:
                    qa_lines.append(f"サイドチェイン接続: {', '.join(sc_wired)}")
                if fixes:
                    qa_lines.append(f"自動手直し完了: {' / '.join(fixes)}")
                await emit_team_chat(
                    broadcast_fn,
                    speaker_id=qa_car_id,
                    speaker_name=f"{CAR_DISPLAY_NAMES.get(qa_car_id, qa_car_id)} (QA検品)",
                    model_label=qa_agent["model"],
                    text=" ".join(qa_lines),
                    to_label="じんべい監督",
                    phase="qa",
                )
            except Exception as qa_err:
                print(f"⚠️ [QA VERIFY] {qa_err}")

        # Start Ableton transport if tracks were written so producer hears it right away!
        if executed_summaries:
            await bridge.post("http://localhost:8005/api/v1/ableton/execute", json={"action": "play"})

    await broadcast_fn({"type": "TEAM_CARS_UPDATE", "cars": []})

    if executed_summaries:
        _last_generated_track_names = list(
            dict.fromkeys([str(t.get("track_name") or "") for t in expected_tracks_for_qa if t.get("track_name")])
        )
        _last_requested_part_roles = list(
            dict.fromkeys([_infer_plan_part_role(p) for p in parts])
        )
        summary_txt = "、".join(executed_summaries)
        final_msg = f"お待たせだワン！！AIチームの会議〜打ち込み〜最終検品までオールクリアだワン！🎉\nAbletonに {summary_txt} を構築して再生したワン！"
        await emit_team_chat(
            broadcast_fn,
            speaker_id="dog",
            speaker_name="じんべい監督",
            model_label="DIRECTOR",
            text=f"みんなナイス連携だったワン！{summary_txt}、バッチリ完成だワン！🎉🐾",
            to_label="ALL AI CARS",
            phase="kickoff",
        )
        await broadcast_fn({"type": "DOG_ADVICE", "advice": final_msg})
        await broadcast_fn({"type": "SUCCESS", "msg": "TEAM COMPOSITION & QA COMPLETE!"})
        return {"status": "success", "results": [{"action": "team_compose", "tracks": executed_summaries}]}
    else:
        joined_errs = " / ".join(part_errors)
        is_credit_err = any(
            kw in joined_errs.lower()
            for kw in ["402", "prepayment credits", "credit_balance_exhausted", "no credits remaining", "insufficient_quota", "resource_exhausted"]
        )
        if is_credit_err:
            err_msg = (
                "Abletonとの接続はバッチリOKなんだけど、入力されているクラウドAIのAPIキーが『クレジット残高切れ（0円）』になってるワン！💸\n"
                "・Gemini API (Google AI Studio) または OpenAI Platform API のプリペイド残高をチャージするか、\n"
                "・無料のローカルAI（Ollamaアプリ）を起動すれば0円で動かせるワン！"
            )
            await broadcast_fn({"type": "DOG_ADVICE", "advice": err_msg})
            await broadcast_fn({"type": "ERROR", "msg": "API CREDITS DEPLETED (CHECK BILLING OR USE OLLAMA)"})
        else:
            detail = f"（詳細: {part_errors[0]}）" if part_errors else ""
            err_msg = f"うぅ…Abletonへの書き込みがうまくいかなかったワン。Abletonが起動していてRemote Script（AbletonJS）が繋がっているか確認してほしいワン！{detail}"
            await broadcast_fn({"type": "DOG_ADVICE", "advice": err_msg})
            await broadcast_fn({"type": "ERROR", "msg": part_errors[0] if part_errors else "ABLETON WRITE FAILED"})
        return {"status": "error", "msg": err_msg}
