"""
Sample Hunter Engine for JINBEIBLETON v2.0.
Finds and stages compatible audio loops & drum one-shots (e.g., Chill HipHop loops,
heavy kicks/snares) via:
1. Official Splice MCP Server (https://mcp.splice.com/mcp) when spliceToken is provided
2. Local Splice Synced Folder (~/Splice/sounds) & User Sample Folders (0 tokens, 0 credits!)
3. Freesound API when freesoundApiKey is provided
"""

import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx


def _get_samples_output_dir() -> Path:
    script_dir = Path(__file__).resolve().parent
    src_path = (script_dir / "../../client/public/samples").resolve()
    if src_path.parent.exists() and os.access(str(src_path.parent), os.W_OK):
        src_path.mkdir(parents=True, exist_ok=True)
        return src_path
    home_samples = Path.home() / ".jinbeibleton" / "samples"
    home_samples.mkdir(parents=True, exist_ok=True)
    return home_samples


def _candidate_local_sample_roots(custom_path: str = "") -> List[Path]:
    roots: List[Path] = []
    if custom_path:
        p = Path(custom_path).expanduser()
        try:
            if p.exists():
                roots.append(p)
        except OSError:
            pass
    home = Path.home()
    defaults = [
        home / "Splice" / "sounds",
        home / "Documents" / "Splice" / "Samples",
        home / "Music" / "Splice",
        home / "Music" / "Ableton" / "User Library" / "Samples",
    ]
    for d in defaults:
        try:
            if d.exists() and d not in roots:
                roots.append(d)
        except OSError:
            continue
    return roots


def search_local_or_splice_cache(query: str, target_bpm: float = 120.0, custom_path: str = "") -> Tuple[Optional[Path], float]:
    """
    Searches local Splice & Ableton sample directories by keywords and approximate BPM.
    Returns (best_file, best_score).
    """
    roots = _candidate_local_sample_roots(custom_path)
    if not roots:
        return None, 0.0

    tokens = [t.lower() for t in re.split(r"[\s_\-,]+", query) if len(t) >= 2]
    if not tokens:
        tokens = ["loop"]

    audio_exts = {".wav", ".aif", ".aiff", ".mp3", ".flac"}
    best_file: Optional[Path] = None
    best_score = -1.0
    scanned = 0

    for root in roots:
        for dirpath, _, filenames in os.walk(root):
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in audio_exts:
                    continue
                scanned += 1
                if scanned > 12000:
                    break
                full_str = f"{os.path.basename(dirpath)} {fn}".lower()
                score = sum(2.0 for tok in tokens if tok in full_str)
                if score <= 0:
                    continue
                # Bonus if BPM number in filename is close to target_bpm
                bpm_matches = re.findall(r"(?<!\d)(6\d|7\d|8\d|9\d|1\d\d)(?!\d)", fn)
                for bm in bpm_matches:
                    b_val = float(bm)
                    diff = min(abs(b_val - target_bpm), abs(b_val * 2 - target_bpm), abs(b_val / 2 - target_bpm))
                    if diff <= 8:
                        score += 2.5 - (diff * 0.2)
                if score > best_score:
                    best_score = score
                    best_file = Path(dirpath) / fn
            if scanned > 12000:
                break

    return best_file, max(0.0, best_score)


async def search_and_fetch_splice_mcp(
    query: str,
    splice_token: str,
    bpm: float = 120.0,
    key: str = "C Minor",
) -> Optional[Path]:
    """
    Connects to Splice's official Streamable-HTTP MCP server (https://mcp.splice.com/mcp)
    using the user's OAuth Bearer token to search (`describe_a_sound`) and download (`download_asset`).
    """
    if not splice_token:
        return None

    headers = {
        "Authorization": f"Bearer {splice_token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    search_desc = f"{query}, around {int(round(bpm))} BPM, {key}"

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            search_payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "describe_a_sound",
                    "arguments": {"description": search_desc},
                },
            }
            resp = await client.post("https://mcp.splice.com/mcp", headers=headers, json=search_payload)
            if resp.status_code != 200:
                print(f"⚠️ [SPLICE MCP] Search status {resp.status_code}: {resp.text[:160]}")
                return None

            body_text = resp.text
            # Extract asset UUID / id from JSON or SSE response
            uuid_match = re.search(
                r'([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})',
                body_text,
            )
            if not uuid_match:
                return None
            asset_id = uuid_match.group(1)

            dl_payload = {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "download_asset",
                    "arguments": {"asset_id": asset_id},
                },
            }
            dl_resp = await client.post("https://mcp.splice.com/mcp", headers=headers, json=dl_payload)
            if dl_resp.status_code != 200:
                return None

            url_match = re.search(r'(https://[^\s"\\]+)', dl_resp.text)
            if not url_match:
                return None

            download_url = url_match.group(1)
            audio_resp = await client.get(download_url)
            if audio_resp.status_code == 200 and len(audio_resp.content) > 1024:
                out_dir = _get_samples_output_dir()
                safe_slug = re.sub(r"[^a-zA-Z0-9]+", "_", query)[:24].strip("_") or "sample"
                dest = out_dir / f"splice_{safe_slug}_{int(time.time())}.wav"
                dest.write_bytes(audio_resp.content)
                print(f"✅ [SPLICE MCP] Downloaded sample -> {dest}")
                return dest
    except Exception as e:
        print(f"⚠️ [SPLICE MCP] Error: {e}")
    return None


async def search_and_fetch_freesound(query: str, freesound_key: str) -> Optional[Path]:
    if not freesound_key:
        return None
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(
                "https://freesound.org/apiv2/search/text/",
                params={
                    "query": query,
                    "fields": "id,name,previews,duration",
                    "filter": "duration:[0.2 TO 16.0]",
                    "page_size": 3,
                    "token": freesound_key,
                },
            )
            if r.status_code != 200:
                return None
            results = r.json().get("results") or []
            if not results:
                return None
            previews = results[0].get("previews") or {}
            preview_url = previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3")
            if not preview_url:
                return None
            ar = await client.get(preview_url)
            if ar.status_code == 200:
                out_dir = _get_samples_output_dir()
                safe_slug = re.sub(r"[^a-zA-Z0-9]+", "_", query)[:24].strip("_") or "fs"
                dest = out_dir / f"freesound_{safe_slug}_{int(time.time())}.mp3"
                dest.write_bytes(ar.content)
                return dest
    except Exception as e:
        print(f"⚠️ [FREESOUND] Error: {e}")
    return None


async def hunt_sample(
    query: str,
    bpm: float = 120.0,
    key: str = "C Minor",
    splice_token: str = "",
    freesound_key: str = "",
    local_sample_path: str = "",
) -> Dict[str, Any]:
    """
    Unified Sample Hunter:
    1. Splice MCP (if token provided)
    2. Local Splice / Ableton synced folders (instant & free!)
    3. Freesound API (if key provided)
    Copies the matched file into JINBEIBLETON's samples dir for preview & Ableton import.
    """
    out_dir = _get_samples_output_dir()

    # 1. Check downloaded local Splice / User Library cache first for strong matches (0 credits, instant)
    loc_file, loc_score = search_local_or_splice_cache(query, target_bpm=bpm, custom_path=local_sample_path)
    if loc_file and loc_file.exists() and (loc_score >= 4.0 or not splice_token):
        dest = out_dir / f"local_{int(time.time())}_{loc_file.name}"
        shutil.copy2(loc_file, dest)
        return {
            "status": "success",
            "source": "local_splice_library",
            "local_path": str(dest),
            "public_url": f"/samples/{dest.name}",
        }

    # 2. If no strong local match (or user wants fresh undownloaded sounds), query Official Splice MCP
    if splice_token:
        sp_file = await search_and_fetch_splice_mcp(query, splice_token, bpm=bpm, key=key)
        if sp_file and sp_file.exists():
            return {
                "status": "success",
                "source": "splice_mcp",
                "local_path": str(sp_file),
                "public_url": f"/samples/{sp_file.name}",
            }

    # 3. Fallback to any partial local match if Splice MCP didn't return anything
    if loc_file and loc_file.exists():
        dest = out_dir / f"local_{int(time.time())}_{loc_file.name}"
        shutil.copy2(loc_file, dest)
        return {
            "status": "success",
            "source": "local_splice_library",
            "local_path": str(dest),
            "public_url": f"/samples/{dest.name}",
        }

    # 3. Try Freesound
    if freesound_key:
        fs_file = await search_and_fetch_freesound(query, freesound_key)
        if fs_file and fs_file.exists():
            return {
                "status": "success",
                "source": "freesound",
                "local_path": str(fs_file),
                "public_url": f"/samples/{fs_file.name}",
            }

    return {"status": "not_found", "msg": f"No sample found for '{query}'"}
