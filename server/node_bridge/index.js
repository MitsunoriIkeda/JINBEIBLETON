const { Ableton } = require("ableton-js");
const { Browser } = require("ableton-js/ns/browser");
const express = require("express");
const cors = require("cors");
const fs = require("fs");
const path = require("path");
const os = require("os");
const app = express();
const port = 8005;

const ableton = new Ableton({ host: "127.0.0.1", port: 11000 });
const browser = new Browser(ableton);
app.use(cors());
app.use(express.json({ limit: "25mb" }));

// Sequential queue so multi-agent cars never collide on selected_track / browser load
let _bridgeQueue = Promise.resolve();
function enqueueBridgeTask(fn) {
    const next = _bridgeQueue.then(fn, fn);
    _bridgeQueue = next.catch(() => {});
    return next;
}

function normalizeMidiNotesForClip(rawNotes) {
    if (!Array.isArray(rawNotes)) return [];
    return rawNotes.map((n) => {
        if (Array.isArray(n)) {
            return {
                pitch: Math.max(0, Math.min(127, parseInt(n[0] ?? 60, 10))),
                time: Math.max(0, parseFloat(n[1] ?? 0)),
                duration: Math.max(0.05, parseFloat(n[2] ?? 0.5)),
                velocity: Math.max(1, Math.min(127, Math.round(parseFloat(n[3] ?? 95)))),
                muted: Boolean(n[4] ?? false),
            };
        }
        const t = n.time !== undefined ? n.time : (n.start_time !== undefined ? n.start_time : 0);
        return {
            pitch: Math.max(0, Math.min(127, parseInt(n.pitch ?? 60, 10))),
            time: Math.max(0, parseFloat(t)),
            duration: Math.max(0.05, parseFloat(n.duration ?? 0.5)),
            velocity: Math.max(1, Math.min(127, Math.round(parseFloat(n.velocity ?? 95)))),
            muted: Boolean(n.muted ?? n.mute ?? false),
        };
    });
}

async function applyDeviceParameters(device, paramList) {
    if (!device || !Array.isArray(paramList) || paramList.length === 0) return 0;
    const devParams = await device.get("parameters");
    const paramSynonyms = {
        "cutoff": ["filter 1 freq", "filter freq", "frequency", "cutoff", "1 frequency a", "freq"],
        "resonance": ["filter 1 res", "filter res", "resonance", "res", "1 resonance a", "q"],
        "detune": ["unison amount", "detune", "spread", "voices"],
        "osc1pos": ["osc 1 pos", "osc a wt pos", "wave position", "osc 1 wave"],
        "osc2pos": ["osc 2 pos", "osc b wt pos", "osc 2 wave"],
        "subgain": ["sub gain", "sub level", "sub"],
        "attack": ["amp attack", "a attack", "env 1 attack", "attack"],
        "decay": ["amp decay", "a decay", "env 1 decay", "decay"],
        "sustain": ["amp sustain", "a sustain", "env 1 sustain", "sustain"],
        "release": ["amp release", "a release", "env 1 release", "release"],
        "drive": ["drive", "filter 1 drive", " saturator drive", "amount"],
        "mix": ["dry/wet", "drywet", "mix", "amount", "blend"],
        "lowcut": ["1 frequency a", "frequency", "low cut", "freq"],
    };

    let applied = 0;
    for (const item of paramList) {
        if (!item || !item.parameter_name) continue;
        const targetNorm = normalizeText(item.parameter_name);
        const candidates = (paramSynonyms[targetNorm] || [item.parameter_name]).map(normalizeText);

        let matched = devParams.find((p) => {
            const pNorm = normalizeText(p.raw.name || "");
            return pNorm.length >= 2 && candidates.some((c) => c.length >= 2 && pNorm === c);
        });
        if (!matched) {
            matched = devParams.find((p) => {
                const pNorm = normalizeText(p.raw.name || "");
                return (
                    pNorm.length >= 2 &&
                    pNorm !== "deviceon" &&
                    candidates.some((c) => c.length >= 2 && (pNorm.includes(c) || c.includes(pNorm)))
                );
            });
        }
        if (!matched) continue;

        try {
            const pMin = await matched.get("min");
            const pMax = await matched.get("max");
            let val = parseFloat(item.value);
            if (Number.isNaN(val)) continue;

            if (item.normalized === true && pMax > pMin) {
                val = pMin + Math.max(0, Math.min(1, val)) * (pMax - pMin);
            } else if (val > pMax && pMax <= 1.0 && pMin >= 0.0 && val <= 100) {
                val = val / 100.0;
            }
            val = Math.max(pMin, Math.min(pMax, val));
            await matched.set("value", val);
            applied++;
            console.log(`   🎛️ [SYNTH PARAM] ${device.raw.name} -> '${matched.raw.name}' = ${val.toFixed(3)}`);
        } catch (err) {
            console.log(`   ⚠️ [SYNTH PARAM] Failed setting '${item.parameter_name}': ${err.message}`);
        }
    }
    return applied;
}

function buildAutomationSteps(spec, clipLengthBeats) {
    const totalBeats = Math.max(4, parseFloat(clipLengthBeats || 32));
    const stepSize = 0.5;
    const steps = [];

    if (Array.isArray(spec.points) && spec.points.length >= 2) {
        const pts = spec.points
            .map((pt) => [Math.max(0, parseFloat(pt[0] ?? 0)), Math.max(0, Math.min(1, parseFloat(pt[1] ?? 0.5)))])
            .sort((a, b) => a[0] - b[0]);
        for (let t = 0; t < totalBeats; t += stepSize) {
            let v = pts[pts.length - 1][1];
            if (t <= pts[0][0]) {
                v = pts[0][1];
            } else {
                for (let i = 0; i < pts.length - 1; i++) {
                    if (t >= pts[i][0] && t <= pts[i + 1][0]) {
                        const span = Math.max(0.01, pts[i + 1][0] - pts[i][0]);
                        const ratio = (t - pts[i][0]) / span;
                        v = pts[i][1] + ratio * (pts[i + 1][1] - pts[i][1]);
                        break;
                    }
                }
            }
            steps.push([t, stepSize, Number(v.toFixed(4))]);
        }
        return steps;
    }

    const shape = String(spec.shape || "swell").toLowerCase();
    const minV = Math.max(0.05, Math.min(0.95, parseFloat(spec.min_val ?? 0.28)));
    const maxV = Math.max(minV + 0.05, Math.min(0.98, parseFloat(spec.max_val ?? 0.78)));

    for (let t = 0; t < totalBeats; t += stepSize) {
        const progress = t / totalBeats;
        let v = (minV + maxV) * 0.5;
        if (shape === "riser" || shape === "filter_open" || shape === "up") {
            v = minV + Math.pow(progress, 1.35) * (maxV - minV);
        } else if (shape === "fall" || shape === "filter_close" || shape === "down") {
            v = maxV - progress * (maxV - minV);
        } else if (shape === "lfo_wave" || shape === "movement" || shape === "wave") {
            const cycles = Math.max(1, Math.round(totalBeats / 8));
            v = minV + (0.5 - 0.5 * Math.cos(progress * Math.PI * 2 * cycles)) * (maxV - minV);
        } else {
            // swell: rises smoothly toward 75% of the section, then breathes slightly
            const peakPos = 0.75;
            const tri = progress <= peakPos ? (progress / peakPos) : (1.0 - (progress - peakPos) / (1.0 - peakPos) * 0.45);
            v = minV + Math.max(0, Math.min(1, tri)) * (maxV - minV);
        }
        steps.push([t, stepSize, Number(v.toFixed(4))]);
    }
    return steps;
}

async function applyClipAutomations(clip, devices, automationList, clipLengthBeats) {
    if (!clip || !Array.isArray(devices) || devices.length === 0 || !Array.isArray(automationList)) {
        return [];
    }
    const paramSynonyms = {
        "cutoff": ["filter 1 freq", "filter freq", "frequency", "cutoff", "1 frequency a", "freq", "macro 1"],
        "resonance": ["filter 1 res", "filter res", "resonance", "res", "1 resonance a", "q"],
        "drive": ["drive", "filter 1 drive", "saturator drive", "amount"],
        "mix": ["dry/wet", "drywet", "mix", "blend"],
        "release": ["amp release", "a release", "env 1 release", "release"],
        "detune": ["unison amount", "detune", "spread"],
    };

    const appliedNames = [];
    for (const spec of automationList) {
        if (!spec || !spec.parameter_name) continue;
        const targetNorm = normalizeText(spec.parameter_name);
        const candidates = (paramSynonyms[targetNorm] || [spec.parameter_name]).map(normalizeText);

        let matchedParam = null;
        for (const dev of devices) {
            const devParams = await dev.get("parameters").catch(() => []);
            matchedParam = devParams.find((p) => candidates.some((c) => normalizeText(p.raw.name || "") === c));
            if (!matchedParam) {
                matchedParam = devParams.find((p) => {
                    const pn = normalizeText(p.raw.name || "");
                    return pn && pn !== "deviceon" && candidates.some((c) => pn.includes(c) || c.includes(pn));
                });
            }
            if (matchedParam) break;
        }
        if (!matchedParam) continue;

        try {
            const steps = buildAutomationSteps(spec, clipLengthBeats);
            if (steps.length > 0) {
                await clip.sendCommand("write_automation", {
                    param_id: matchedParam.raw.id,
                    steps,
                });
                appliedNames.push(`${matchedParam.raw.name}(${spec.shape || "curve"})`);
                console.log(`   📈 [AUTOMATION] Wrote ${steps.length} envelope steps on '${matchedParam.raw.name}'`);
            }
        } catch (autoErr) {
            console.log(`   ⚠️ [AUTOMATION] Could not write envelope for '${spec.parameter_name}': ${autoErr.message}`);
        }
    }
    return appliedNames;
}

async function wireSidechainOnTrack(targetTrack, sourceTrackName) {
    await ableton.song.view.set("selected_track", targetTrack.raw.id);
    let devs = await targetTrack.get("devices", false);
    let comp = [...devs].reverse().find((d) => {
        const n = normalizeText(d.raw.name);
        return n === "compressor" || n === "gluecompressor";
    });
    if (!comp) {
        const loaded = await loadBrowserDeviceByCategories("Compressor", ["audio_effects"]);
        if (loaded) {
            await new Promise((r) => setTimeout(r, 550));
            devs = await targetTrack.get("devices", false);
            comp = [...devs].reverse().find((d) => normalizeText(d.raw.name).includes("compressor"));
        }
    }
    if (!comp) return { wired: false, source: "" };
    try {
        const scRes = await comp.sendCommand("configure_sidechain", {
            source_name: sourceTrackName || "Drums",
        });
        return {
            wired: true,
            device: comp.raw.name,
            source: (scRes && scRes.routed_to) || sourceTrackName || "Drums",
        };
    } catch (err) {
        console.log(`   ⚠️ [SIDECHAIN] configure_sidechain fallback: ${err.message}`);
        return { wired: false, source: "" };
    }
}

async function loadBrowserDeviceByCategories(searchName, categories, options = {}) {
    if (!searchName) return false;
    const norm = normalizeText(searchName);
    if (!norm) return false;
    const opts = {
        excludeAudioFiles: options.excludeAudioFiles !== false,
        requireKit: Boolean(options.requireKit),
    };
    for (const cat of categories) {
        try {
            const items = await browser.get(cat);
            if (items && (await searchAndLoad(items, norm, 0, opts))) {
                return true;
            }
        } catch (e) {
            console.log(`   ⚠️ [BROWSER] Category '${cat}' skipped: ${e.message}`);
        }
    }
    return false;
}

async function resolveArrangementPlacement(explicitStartBeat) {
    let hasExistingArrangement = false;
    try {
        const allTracks = await ableton.song.get("tracks", false);
        for (const t of allTracks) {
            const arrClips = await t.get("arrangement_clips", false).catch(() => []);
            if (Array.isArray(arrClips) && arrClips.length > 0) {
                hasExistingArrangement = true;
                break;
            }
        }
    } catch (_) {}

    let startBeat = 0;
    if (explicitStartBeat !== undefined && explicitStartBeat !== null && !Number.isNaN(parseFloat(explicitStartBeat))) {
        startBeat = Math.max(0, parseFloat(explicitStartBeat));
    } else {
        const loopOn = await ableton.song.get("loop").catch(() => false);
        if (loopOn) {
            startBeat = Math.max(0, parseFloat(await ableton.song.get("loop_start").catch(() => 0)));
        } else {
            const curBeat = parseFloat(await ableton.song.get("current_song_time").catch(() => 0));
            startBeat = Math.max(0, Math.floor(curBeat / 4) * 4);
        }
    }
    return { hasExistingArrangement, startBeat };
}

const normalizeText = (text) => (text || "").toLowerCase().replace(/[\s\-_]/g, "").trim();

const checkIfAllTracks = (trackName) => {
    const name = normalizeText(trackName);
    if (!name) return false;
    const allKeywords = ["all", "全", "全部", "すべて", "全トラック", "全部のトラック", "すべてのトラック"];
    if (allKeywords.includes(name)) return true;
    if (name.includes("全") || name.includes("すべて")) return true;
    if (name.includes("all") && !name.includes("hall") && !name.includes("ball") && !name.includes("wall")) return true;
    return false;
};

// --- HELPER: Accurate Ableton Volume Curve Mapping ---
// Ableton's LOM volume value is piecewise linear:
// 1.0 = +6dB, 0.85 = 0dB. Slope = 0.025 per dB for the main mixing range (down to -24dB).
function valueToDb(val) {
    if (val >= 1.0) return 6.0;
    if (val <= 0.0) return -70.0; // -inf
    if (val >= 0.25) {
        // Between +6dB and -24dB
        return (val - 0.85) / 0.025;
    } else {
        // Below -24dB (0.25), it scales down to -70dB (0.0)
        return -24.0 + (val - 0.25) / (0.25 / 46.0);
    }
}

function dbToValue(db) {
    if (db >= 6.0) return 1.0;
    if (db <= -70.0) return 0.0;
    if (db >= -24.0) {
        return 0.85 + db * 0.025;
    } else {
        return 0.25 + (db + 24.0) * (0.25 / 46.0);
    }
}


const RAW_AUDIO_FILE_RE = /\.(wav|aif|aiff|mp3|flac|ogg|m4a|mid|midi)$/i;

// --- HELPER: Recursively search Browser items and load the best match ---
async function searchAndLoad(items, searchName, depth = 0, options = {}) {
    if (depth > 6) return false;
    const excludeAudio = options.excludeAudioFiles !== false;
    const requireKit = Boolean(options.requireKit);
    const normalizedSearch = normalizeText(searchName);
    let bestMatch = null;

    const isEligibleItem = (rawName, isLoadable) => {
        if (!isLoadable) return false;
        if (excludeAudio && RAW_AUDIO_FILE_RE.test(rawName)) return false;
        if (requireKit) {
            const low = rawName.toLowerCase();
            if (!low.includes("kit") && !low.endsWith(".adg")) return false;
        }
        return true;
    };

    // 1st pass: Look for Exact Match in current level
    for (const item of items) {
        const rawName = item.raw ? item.raw.name : (item.name || "");
        const name = normalizeText(rawName.replace(/\.(adg|adv|vstpreset|aupreset)$/i, ""));
        const fullNorm = normalizeText(rawName);
        const isLoadable = item.raw ? item.raw.is_loadable : item.is_loadable;
        
        if (isEligibleItem(rawName, isLoadable) && (name === normalizedSearch || fullNorm === normalizedSearch)) {
            console.log(`   🎯 [BROWSER] Exact Match Found: "${rawName}"`);
            await browser.loadItem(item);
            return true;
        }
    }

    // 2nd pass: Look for partial match OR recurse
    for (const item of items) {
        const rawName = item.raw ? item.raw.name : (item.name || "");
        const name = normalizeText(rawName);
        const isLoadable = item.raw ? item.raw.is_loadable : item.is_loadable;
        const isFolder = item.raw ? item.raw.is_folder : item.is_folder;

        if (isEligibleItem(rawName, isLoadable) && name.length >= 2 && (name.includes(normalizedSearch) || normalizedSearch.includes(name))) {
            bestMatch = item;
        }

        if (isFolder || depth < 2) {
            try {
                const children = await item.get("children");
                if (children && children.length > 0) {
                    const found = await searchAndLoad(children, searchName, depth + 1, options);
                    if (found) return true;
                }
            } catch (e) {}
        }
    }

    if (bestMatch) {
        const rawName = bestMatch.raw ? bestMatch.raw.name : (bestMatch.name || "");
        console.log(`   ✅ [BROWSER] Partial Match Found & Loading: "${rawName}"`);
        await browser.loadItem(bestMatch);
        return true;
    }

    return false;
}

// --- HELPER: Force-override playback position (triple write) ---
async function jumpAndPlay(time) {
    console.log(`   🚀 [JUMP] Forcing playback at beat: ${time.toFixed(2)}`);
    await ableton.song.set("current_song_time", time);
    await ableton.song.set("is_playing", true);
    setTimeout(() => ableton.song.set("current_song_time", time), 50);
    setTimeout(() => ableton.song.set("current_song_time", time), 200);
}

async function getTargetTrack(trackName) {
    console.log(`   🔍 [TRACK SEARCH] Target: "${trackName}"`);
    const tracks = await ableton.song.get("tracks");
    const search = normalizeText(trackName);
    if (!search) return await ableton.song.view.get("selected_track");

    // Special Case: Master Track
    if (search === "master") {
        console.log(`   👑 [TRACK SEARCH] Targeted Master Track`);
        return await ableton.song.get("master_track");
    }

    // --- BILINGUAL MAPPING (Learned from User context) ---
    const mappings = {
        "piano": ["ピアノ", "ぴあの", "piano", "pf", "pn"],
        "drums": ["ドラム", "どらむ", "drums", "dr"],
        "kick": ["キック", "きっく", "kick", "bd", "bdr"],
        "snare": ["スネア", "すねあ", "snare", "sd"],
        "bass": ["ベース", "べーす", "bass", "bs", "ba"],
        "guitar": ["ギター", "ぎたー", "guitar", "gt"],
        "synth": ["シンセ", "しんせ", "synth", "syn"],
        "vocal": ["ボーカル", "ぼーかる", "vocal", "vox", "voc"]
    };

    const aliases = mappings[search] || [search];

    // 1. Priority: Exact match with name or any alias
    for (let t of tracks) {
        const name = await t.get("name");
        const normName = normalizeText(name);
        if (aliases.some(alias => normName === alias)) {
            console.log(`   ✅ [TRACK SEARCH] Exact Match: "${name}"`);
            return t;
        }
    }

    // 2. Secondary: Includes match (but ignore too short aliases like 'ba' for 'backspin')
    for (let t of tracks) {
        const name = await t.get("name");
        const normName = normalizeText(name);
        if (aliases.some(alias => {
            if (alias.length <= 2) return normName === alias; // Strict for short aliases
            return normName.includes(alias);
        })) {
            console.log(`   ✅ [TRACK SEARCH] Partial Match: "${name}"`);
            return t;
        }
    }

    console.log(`   ⚠️ [TRACK SEARCH] No match for "${trackName}", using selected track.`);
    return await ableton.song.view.get("selected_track");
}

app.get("/api/v1/ableton/sync", async (req, res) => {
    try {
        const tempo = await ableton.song.get("tempo");
        const root = await ableton.song.get("root_note");
        const scale = await ableton.song.get("scale_name");
        const keys = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
        return res.json({ status: "success", data: { bpm: Math.round(tempo), key: `${keys[root] || "C"} ${scale || "Major"}` } });
    } catch (e) {
        return res.json({ status: "error", msg: e.message });
    }
});

app.post("/api/v1/ableton/execute", async (req, res) => {
    return enqueueBridgeTask(async () => {
    const raw = req.body;
    const action = raw.action;
    // Flatten: main.py sends {"action": "x", "params": {...}}, so merge params into top-level
    const params = raw.params ? { ...raw, ...raw.params } : raw;
    console.log(`📡 [INCOMING ACTION] ${action}`, params.notes ? { ...params, notes: `[${params.notes.length} notes]` } : params);
    try {
        switch (action) {
            case "play":
                await ableton.song.set("is_playing", true);
                break;
            case "stop":
                await ableton.song.set("is_playing", false);
                break;
            case "get_selected_clip_path": {
                console.log("   📎 [CLIP] Fetching selected clip path...");
                const clip = await ableton.song.view.get("detail_clip");
                if (clip) {
                    try {
                        const path = await clip.get("file_path");
                        return res.json({ status: "success", data: { file_path: path } });
                    } catch (e) {
                        throw new Error("Selected clip does not have a file path (might be MIDI or not saved).");
                    }
                } else {
                    throw new Error("No clip is currently selected in Ableton.");
                }
            }
            case "get_browser_summary": {
                console.log("   🔭 [BROWSER] Starting deep plugin scan...");
                const summary = { audio_effects: [], plugins: [], instruments: [] };
                
                async function crawl(items, list, depth = 0) {
                    if (depth > 4) return; // Limit depth for speed
                    for (const item of items) {
                        const isLoadable = item.raw ? item.raw.is_loadable : item.is_loadable;
                        const isFolder = item.raw ? item.raw.is_folder : item.is_folder;
                        const name = item.raw ? item.raw.name : item.name;
                        
                        if (isLoadable) {
                            list.push(name);
                        } else if (isFolder) {
                            try {
                                const children = await item.get("children");
                                if (children) await crawl(children, list, depth + 1);
                            } catch (e) {}
                        }
                    }
                }

                try {
                    const aeItems = await browser.get("audio_effects");
                    await crawl(aeItems, summary.audio_effects);
                    
                    const pItems = await browser.get("plugins");
                    await crawl(pItems, summary.plugins);

                    const instItems = await browser.get("instruments");
                    await crawl(instItems, summary.instruments);

                    console.log(`   ✅ [BROWSER] Scan complete: ${summary.audio_effects.length} Effects, ${summary.plugins.length} Plugins`);
                    return res.json({ status: "success", data: summary });
                } catch (e) {
                    console.error("   ❌ [BROWSER] Scan failed:", e);
                    throw e;
                }
            }
            case "get_session_audit": {
                const tracks = await ableton.song.get("tracks");
                const audit = [];
                for (let t of tracks) {
                    const mixer = await t.get("mixer_device");
                    const vol = await mixer.get("volume");
                    const pan = await mixer.get("panning");
                    const devs = await t.get("devices");
                    
                    audit.push({
                        name: await t.get("name"),
                        volume: valueToDb(await vol.get("value")),
                        panning: await pan.get("value"),
                        mute: await t.get("mute"),
                        solo: await t.get("solo"),
                        is_grouped: await t.get("is_grouped"),
                        is_group_track: (await t.get("is_foldable")) || false, // In LOM, foldable tracks are Group Tracks
                        devices: devs.map(d => d.raw.name)
                    });
                }
                const master = await ableton.song.get("master_track");
                const mMixer = await master.get("mixer_device");
                const mVol = await mMixer.get("volume");
                return res.json({ 
                    status: "success", 
                    data: { 
                        tracks: audit,
                        master_volume: valueToDb(await mVol.get("value"))
                    } 
                });
            }
            case "get_tracks_info": {
                const tracks = await ableton.song.get("tracks");
                const info = [];
                for (let t of tracks) {
                    info.push({
                        id: t.raw.id,
                        name: await t.get("name"),
                        color: await t.get("color_index")
                    });
                }
                return res.json({ status: "success", data: info });
            }
            case "set_track_color": {
                const target = await getTargetTrack(params.track_name);
                const color = parseInt(params.color);
                await target.set("color_index", color);
                console.log(`   🎨 [COLOR] Set track "${params.track_name}" to color_index ${color}`);
                break;
            }
            case "record":
                const rec = await ableton.song.get("record_mode");
                await ableton.song.set("record_mode", !rec);
                break;
            case "get_cue_points": {
                const cues = await ableton.song.get("cue_points", false);
                const cueList = [];
                for (const cue of cues) {
                    const name = await cue.get("name").catch(() => "");
                    const time = parseFloat(await cue.get("time").catch(() => 0));
                    cueList.push({ name: String(name || ""), time });
                }
                cueList.sort((a, b) => a.time - b.time);
                for (let i = 0; i < cueList.length; i++) {
                    const next = cueList[i + 1];
                    cueList[i].duration_beats = next ? Math.max(4, next.time - cueList[i].time) : null;
                }
                return res.json({ status: "success", data: cueList });
            }
            case "inspect_section_context": {
                const allTracks = await ableton.song.get("tracks", false);
                const placement = await resolveArrangementPlacement(params.start_beat);
                let secStart = placement.startBeat;
                const secDur = Math.max(4, parseFloat(params.duration_beats || 32));

                // If start_beat wasn't explicitly fixed and no arrangement clip overlaps secStart, locate first active clip region
                if (params.start_beat === undefined || params.start_beat === null) {
                    let hasOverlapAtStart = false;
                    let earliestBeat = null;
                    for (const tr of allTracks) {
                        const isMuted = await tr.get("mute").catch(() => false);
                        if (isMuted) continue;
                        const aClips = await tr.get("arrangement_clips", false).catch(() => []);
                        for (const ac of aClips) {
                            const cs = parseFloat(ac.raw.start_time ?? 0);
                            const ce = parseFloat(ac.raw.end_time ?? 0);
                            if (earliestBeat === null || cs < earliestBeat) earliestBeat = cs;
                            if (ce > secStart && cs < secStart + secDur) hasOverlapAtStart = true;
                        }
                    }
                    if (!hasOverlapAtStart && earliestBeat !== null) {
                        secStart = Math.max(0, Math.floor(earliestBeat / 4) * 4);
                    }
                }

                const secEnd = secStart + secDur;
                const midiTracks = [];
                const audioClips = [];
                const sessionTracks = [];

                // 1. Scan ALL tracks for full session state + exact Arrangement View clips overlapping [secStart, secEnd]
                for (let tIdx = 0; tIdx < allTracks.length; tIdx++) {
                    const tr = allTracks[tIdx];
                    const isMuted = Boolean(await tr.get("mute").catch(() => false));
                    const tName = String(await tr.get("name").catch(() => `Track ${tIdx + 1}`));
                    const hasMidiIn = Boolean(await tr.get("has_midi_input").catch(() => false));
                    const hasAudioIn = Boolean(await tr.get("has_audio_input").catch(() => false));
                    const tDevs = await tr.get("devices", false).catch(() => []);
                    const devNames = tDevs.map((d) => String(d.raw.name || "")).filter(Boolean);
                    const aClips = await tr.get("arrangement_clips", false).catch(() => []);

                    let hasClipInSection = false;
                    for (const ac of aClips) {
                        const cs = parseFloat(ac.raw.start_time ?? 0);
                        const ce = parseFloat(ac.raw.end_time ?? 0);
                        if (!ac.raw.muted && ce > secStart + 0.05 && cs < secEnd - 0.05) {
                            hasClipInSection = true;
                            break;
                        }
                    }

                    sessionTracks.push({
                        index: tIdx,
                        track_name: tName,
                        muted: isMuted,
                        is_midi: hasMidiIn,
                        is_audio: hasAudioIn && !hasMidiIn,
                        devices: devNames,
                        has_clip_in_section: hasClipInSection,
                        arrangement_clip_count: aClips.length,
                    });

                    if (isMuted) continue;
                    const trackNotes = [];

                    for (const ac of aClips) {
                        if (ac.raw.muted) continue;
                        const cStart = parseFloat(ac.raw.start_time ?? 0);
                        const cEnd = parseFloat(ac.raw.end_time ?? 0);
                        if (cEnd <= secStart + 0.05 || cStart >= secEnd - 0.05) continue;

                        if (ac.raw.is_midi_clip) {
                            // Fetch extended notes (including pre-zero notes if start_marker < 0)
                            let rawNotes = await ac.sendCommand("get_notes_extended", {
                                from_time: -9999,
                                from_pitch: 0,
                                time_span: 999999,
                                pitch_span: 128,
                            }).catch(() => null);
                            if (!Array.isArray(rawNotes)) {
                                rawNotes = await ac.getNotes(-9999, 0, 999999, 128).catch(() => []);
                            }
                            const sMarker = parseFloat(await ac.get("start_marker").catch(() => 0));
                            const looping = Boolean(await ac.get("looping").catch(() => false));
                            const lStart = parseFloat(await ac.get("loop_start").catch(() => 0));
                            const lEnd = parseFloat(await ac.get("loop_end").catch(() => (sMarker + (cEnd - cStart))));
                            const winStart = Math.max(cStart, secStart);
                            const winEnd = Math.min(cEnd, secEnd);

                            const pushIfInWindow = (pitch, absStart, absEnd, vel) => {
                                if (absEnd <= winStart + 0.02 || absStart >= winEnd - 0.02) return;
                                const clStart = Math.max(winStart, absStart);
                                const clEnd = Math.min(winEnd, absEnd);
                                if (clEnd - clStart < 0.03) return;
                                trackNotes.push({
                                    pitch: parseInt(pitch, 10),
                                    time: Number((clStart - secStart).toFixed(4)),
                                    duration: Number((clEnd - clStart).toFixed(4)),
                                    velocity: parseInt(vel ?? 90, 10),
                                });
                            };

                            if (!looping || lEnd <= lStart + 0.05) {
                                // Unlooped Arrangement Clip: timeline beat = cStart + (note_in_clip - start_marker)
                                for (const n of rawNotes) {
                                    if (n.mute || n.muted) continue;
                                    const nStart = parseFloat(n.start_time ?? n.time ?? 0);
                                    const nDur = Math.max(0.05, parseFloat(n.duration ?? 0.5));
                                    const absS = cStart + (nStart - sMarker);
                                    const absE = absS + nDur;
                                    pushIfInWindow(n.pitch, absS, absE, n.velocity);
                                }
                            } else {
                                // Looped Arrangement Clip:
                                // Phase A: initial pass from start_marker -> loop_end (if start_marker < loop_end)
                                const loopSpan = lEnd - lStart;
                                let firstPassSpan = 0;
                                if (sMarker < lEnd) {
                                    firstPassSpan = lEnd - sMarker;
                                    for (const n of rawNotes) {
                                        if (n.mute || n.muted) continue;
                                        const nStart = parseFloat(n.start_time ?? n.time ?? 0);
                                        const nDur = Math.max(0.05, parseFloat(n.duration ?? 0.5));
                                        if (nStart + nDur <= sMarker + 0.01 || nStart >= lEnd - 0.01) continue;
                                        const effS = Math.max(sMarker, nStart);
                                        const effE = Math.min(lEnd, nStart + nDur);
                                        const absS = cStart + (effS - sMarker);
                                        const absE = cStart + (effE - sMarker);
                                        pushIfInWindow(n.pitch, absS, absE, n.velocity);
                                    }
                                }
                                // Phase B: subsequent [loop_start, loop_end) cycles until clip end
                                const maxCycles = Math.min(128, Math.ceil(Math.max(0, winEnd - (cStart + firstPassSpan)) / loopSpan) + 1);
                                const startCycle = sMarker >= lEnd ? -Math.floor((sMarker - lStart) / loopSpan) : 0;
                                for (let rep = startCycle; rep < maxCycles; rep++) {
                                    const cycleAnchor = cStart + firstPassSpan + rep * loopSpan;
                                    if (cycleAnchor >= winEnd) break;
                                    if (cycleAnchor + loopSpan <= winStart) continue;
                                    for (const n of rawNotes) {
                                        if (n.mute || n.muted) continue;
                                        const nStart = parseFloat(n.start_time ?? n.time ?? 0);
                                        const nDur = Math.max(0.05, parseFloat(n.duration ?? 0.5));
                                        if (nStart + nDur <= lStart + 0.01 || nStart >= lEnd - 0.01) continue;
                                        const effS = Math.max(lStart, nStart);
                                        const effE = Math.min(lEnd, nStart + nDur);
                                        const absS = cycleAnchor + (effS - lStart);
                                        const absE = cycleAnchor + (effE - lStart);
                                        pushIfInWindow(n.pitch, absS, absE, n.velocity);
                                    }
                                }
                            }
                        } else if (ac.raw.is_audio_clip) {
                            const fPath = await ac.get("file_path").catch(() => "");
                            const sMarker = parseFloat(await ac.get("start_marker").catch(() => 0));
                            const warping = Boolean(await ac.get("warping").catch(() => false));
                            const looping = Boolean(await ac.get("looping").catch(() => false));
                            const lStart = parseFloat(await ac.get("loop_start").catch(() => 0));
                            const lEnd = parseFloat(await ac.get("loop_end").catch(() => 0));
                            let warpMarkers = [];
                            if (warping) {
                                warpMarkers = await ac.sendCommand("get_warp_markers").catch(() => []);
                            }
                            if (fPath) {
                                audioClips.push({
                                    track_name: tName,
                                    devices: devNames,
                                    clip_name: ac.raw.name || "",
                                    file_path: fPath,
                                    start_time: cStart,
                                    end_time: cEnd,
                                    start_marker: sMarker,
                                    warping,
                                    warp_markers: Array.isArray(warpMarkers) ? warpMarkers : [],
                                    looping,
                                    loop_start: lStart,
                                    loop_end: lEnd,
                                });
                            }
                        }
                    }

                    if (trackNotes.length > 0) {
                        trackNotes.sort((a, b) => a.time - b.time || a.pitch - b.pitch);
                        midiTracks.push({
                            track_name: tName,
                            devices: devNames,
                            notes: trackNotes,
                        });
                    }
                }

                // 2. Fallback to Session View active/first clips if Arrangement had nothing in range
                if (midiTracks.length === 0 && audioClips.length === 0) {
                    for (const tr of allTracks) {
                        const isMuted = await tr.get("mute").catch(() => false);
                        if (isMuted) continue;
                        const tName = await tr.get("name").catch(() => "Track");
                        const tDevs = await tr.get("devices", false).catch(() => []);
                        const devNames = tDevs.map((d) => String(d.raw.name || "")).filter(Boolean);
                        const slots = await tr.get("clip_slots", false).catch(() => []);
                        const activeSlot = slots.find((s) => s.raw.is_playing && s.raw.has_clip) || slots.find((s) => s.raw.has_clip);
                        if (!activeSlot) continue;
                        const sClip = await activeSlot.get("clip", false).catch(() => null);
                        if (!sClip) continue;

                        if (sClip.raw.is_midi_clip) {
                            const rawNotes = await sClip.getNotes(0, 0, secDur, 128).catch(() => []);
                            if (rawNotes.length > 0) {
                                midiTracks.push({
                                    track_name: tName,
                                    devices: devNames,
                                    notes: rawNotes.map((n) => ({
                                        pitch: n.pitch,
                                        time: parseFloat(n.time ?? n.start_time ?? 0),
                                        duration: parseFloat(n.duration ?? 0.5),
                                        velocity: n.velocity ?? 90,
                                    })),
                                });
                            }
                        } else if (sClip.raw.is_audio_clip) {
                            const fPath = await sClip.get("file_path").catch(() => "");
                            const warping = Boolean(await sClip.get("warping").catch(() => false));
                            const warpMarkers = warping ? await sClip.sendCommand("get_warp_markers").catch(() => []) : [];
                            if (fPath) {
                                audioClips.push({
                                    track_name: tName,
                                    devices: devNames,
                                    clip_name: sClip.raw.name || "",
                                    file_path: fPath,
                                    start_time: secStart,
                                    end_time: secEnd,
                                    start_marker: 0,
                                    warping,
                                    warp_markers: Array.isArray(warpMarkers) ? warpMarkers : [],
                                });
                            }
                        }
                    }
                }

                // 3. Optional brief studio audition so the producer hears Ableton play the section while AI listens!
                if (params.audition === true) {
                    try {
                        const wasPlaying = await ableton.song.get("is_playing").catch(() => false);
                        if (!wasPlaying) {
                            await ableton.song.set("current_song_time", secStart).catch(() => {});
                            await ableton.song.set("is_playing", true).catch(() => {});
                            setTimeout(() => {
                                ableton.song.set("is_playing", false).catch(() => {});
                            }, 2800);
                        }
                    } catch (_) {}
                }

                console.log(`   🎧 [LISTEN SECTION] Beat ${secStart}..${secEnd}: ${midiTracks.length} MIDI tracks, ${audioClips.length} Audio stems (${sessionTracks.length} total tracks)`);
                return res.json({
                    status: "success",
                    data: {
                        start_beat: secStart,
                        duration_beats: secDur,
                        session_tracks: sessionTracks,
                        midi_tracks: midiTracks,
                        audio_clips: audioClips,
                    },
                });
            }
            case "set_marker": {
                const time = parseFloat(params.time || 0);
                const name = params.name || "Marker";
                console.log(`   📍 [MARKER] Placing marker '${name}' at time ${time}`);
                await ableton.song.set("current_song_time", time);
                await ableton.song.setOrDeleteCue();
                // Find the cue point we just made at 'time'
                const cues = await ableton.song.get("cue_points");
                for (let cue of cues) {
                    const cueTime = await cue.get("time");
                    if (Math.abs(cueTime - time) < 0.1) {
                        await cue.set("name", name);
                        break;
                    }
                }
                break;
            }
            case "play_from_marker": {
                let search = normalizeText(params.name || "");
                // Handle Ordinal Synonyms in Bridge as secondary safety
                const ordinals = {
                    "ファースト": "1st", "セカンド": "2nd", "サード": "3rd",
                    "first": "1st", "second": "2nd", "third": "3rd",
                    "aメロ": "verse", "bメロ": "pre", "サビ": "chorus", 
                    "さび": "chorus", "大サビ": "bridge", "cメロ": "bridge",
                    "間奏": "inter", "アウトロ": "outro", "エンディング": "outro",
                    "ブレイク": "break", "ドロップ": "drop", "イントロ": "intro",
                    "バース": "verse"
                };
                for (let [jp, en] of Object.entries(ordinals)) {
                    if (search.includes(jp)) search = search.replace(jp, en);
                }
                
                const cues = await ableton.song.get("cue_points");
                let target = null;
                const cueData = [];
                for (let cue of cues) {
                    cueData.push({ cue, name: normalizeText(await cue.get("name")) });
                }

                // 1st pass: Exact Match (including alias expansion)
                const aliases = {
                    "chorus": ["サビ", "さび", "chorus"],
                    "verse": ["aメロ", "a-melody", "verse"],
                    "pre": ["bメロ", "b-melody", "pre-chorus", "pre"],
                    "bridge": ["cメロ", "大サビ", "bridge"],
                    "outro": ["アウトロ", "エンディング", "outro"],
                    "intro": ["イントロ", "頭", "start", "intro"]
                };

                // Find if search matches any alias group
                let searchPool = [search];
                for (let group of Object.values(aliases)) {
                    if (group.some(alias => search.includes(alias) || alias.includes(search))) {
                        searchPool = [...new Set([...searchPool, ...group])];
                        break;
                    }
                }

                target = cueData.find(c => searchPool.includes(c.name))?.cue;

                // 2nd pass: Fuzzy Match within search pool
                if (!target) {
                    target = cueData.find(c => {
                        return searchPool.some(s => c.name.includes(s) || s.includes(c.name));
                    })?.cue;
                }
                if (target) {
                    const time = await target.get("time");
                    await jumpAndPlay(time);
                    return res.json({ status: "success", msg: "Jumped to " + search });
                }
                throw new Error(`Marker '${params.name}' not found`);
            }
            case "set_loop": {
                const start = parseFloat(params.start);
                const length = parseFloat(params.length);
                
                try {
                    // --- THE "HINT" APPROACH: Use Arrangement Selection ---
                    // Setting the selection in Arrangement View is often more robust 
                    // and doesn't always have the strict Songlength check that loop_start has.
                    await ableton.song.view.set("arrangement_selection_start", start);
                    await ableton.song.view.set("arrangement_selection_duration", length);
                    
                    // After selecting, we still want to set the actual loop properties
                    // In some LOM versions, setting selection doesn't auto-update loop points,
                    // but it might "unlock" them.
                    try {
                        await ableton.song.set("loop_start", start);
                        await ableton.song.set("loop_length", length);
                    } catch (e) {
                        console.log("   ⚠️ [LOOP] Direct set failed even after selection, relying on selection...");
                    }
                    
                    await ableton.song.set("loop", params.enabled !== undefined ? !!params.enabled : true);
                } catch (loopError) {
                    console.log(`   ❌ [LOOP] Selection-based set failed: ${loopError.message}`);
                    // Fallback to the previous ARM+RECORD hack if selection also fails
                    // ... (keeping the previous hack as fallback)
                }
                
                console.log(`   🔁 [LOOP] Selection set to ${start}-${start+length}`);
                break;
            }
            case "toggle_loop": {
                const current = await ableton.song.get("loop");
                await ableton.song.set("loop", !current);
                console.log(`   🔁 [LOOP] Toggled to ${!current}`);
                break;
            }
            case "toggle_metronome": {
                const current = await ableton.song.get("metronome");
                await ableton.song.set("metronome", !current);
                console.log(`   🔔 [METRONOME] Toggled to ${!current}`);
                break;
            }
            case "set_metronome": {
                const val = params.enabled !== undefined ? !!params.enabled : (params.value !== undefined ? !!params.value : true);
                await ableton.song.set("metronome", val);
                console.log(`   🔔 [METRONOME] Set to ${val}`);
                break;
            }
            case "set_punch": {
                if (params.punch_in !== undefined) await ableton.song.set("punch_in", !!params.punch_in);
                if (params.punch_out !== undefined) await ableton.song.set("punch_out", !!params.punch_out);
                console.log(`   🥊 [PUNCH] In: ${params.punch_in}, Out: ${params.punch_out}`);
                break;
            }
            case "record": {
                // Sequential safe start for recording
                const isPlaying = await ableton.song.get("is_playing");
                if (isPlaying) await ableton.song.set("is_playing", false);
                
                // Set record mode FIRST to "anchor" the transport
                await ableton.song.set("record_mode", true);
                await new Promise(r => setTimeout(r, 100));

                if (params.bar !== undefined) {
                    const time = (params.bar - 1) * 4;
                    console.log(`   🎯 [JUMP] Moving playhead to beat ${time} (Bar ${params.bar})`);
                    await ableton.song.set("current_song_time", time);
                    await new Promise(r => setTimeout(r, 200)); // Stabilization delay
                }
                
                await ableton.song.set("is_playing", true);
                console.log(`   🔴 [RECORD] Started at bar ${params.bar || 'current'}`);
                break;
            }
            case "play_from_bar": {
                const bar = parseInt(params.bar || 1);
                const time = (bar - 1) * 4;
                await jumpAndPlay(time);
                break;
            }
            case "play_from_time": {
                const m = parseInt(params.minutes || 0);
                const s = parseInt(params.seconds || 0);
                const totalSec = m * 60 + s;
                const tempo = await ableton.song.get("tempo");
                const time = (totalSec / 60) * tempo;
                await jumpAndPlay(time);
                break;
            }
            case "mute":
            case "solo":
            case "arm": {
                const isAll = checkIfAllTracks(params.track_name);
                const tracks = isAll ? await ableton.song.get("tracks") : [await getTargetTrack(params.track_name)];
                const prop = action; // 'mute', 'solo', and 'arm' are all correct LOM property names
                const val = params.value === undefined ? true : params.value;
                for (let track of tracks) {
                    await track.set(prop, val);
                }
                console.log(`   🎛️ [TRACK] ${action.toUpperCase()} set to ${val} for ${isAll ? 'all tracks' : 'track'}`);
                break;
            }
            case "set_volume":
            case "set_volume_db": {
                const isAll = checkIfAllTracks(params.track_name);
                const tracks = isAll ? await ableton.song.get("tracks") : [await getTargetTrack(params.track_name)];
                const db = parseFloat(params.target_db !== undefined ? params.target_db : (params.db !== undefined ? params.db : params.value));
                const val = dbToValue(db);
                for (let track of tracks) {
                    const mixer = await track.get("mixer_device");
                    const vol = await mixer.get("volume");
                    await vol.set("value", val);
                }
                console.log(`   🔊 [VOLUME] Set ${isAll ? 'ALL TRACKS' : 'track'} to ${db}dB (val: ${val.toFixed(3)})`);
                break;
            }
            case "adjust_volume":
            case "change_volume": {
                const isAll = checkIfAllTracks(params.track_name);
                const tracks = isAll ? await ableton.song.get("tracks") : [await getTargetTrack(params.track_name)];
                const changeDb = parseFloat(params.change_db !== undefined ? params.change_db : (params.db_change !== undefined ? params.db_change : params.value));
                for (let track of tracks) {
                    const mixer = await track.get("mixer_device");
                    const vol = await mixer.get("volume");
                    const currentVal = await vol.get("value");
                    const currentDb = valueToDb(currentVal);
                    const newDb = currentDb + changeDb;
                    const newVal = dbToValue(newDb);
                    await vol.set("value", newVal);
                }
                console.log(`   🔊 [VOLUME] Adjusted ${isAll ? 'all tracks' : 'track'} by ${changeDb}dB`);
                break;
            }
            case "load_device": {
                const deviceSearch = normalizeText(params.name || "");
                console.log(`   🔍 [BROWSER] Target: "${deviceSearch}" on track: "${params.track_name || 'selected'}"`);
                
                // 1. Select the target track first
                const targetTrack = await getTargetTrack(params.track_name);
                await ableton.song.view.set("selected_track", targetTrack.raw.id);
                
                // 2. Search and Load
                const categories = ["audio_effects", "instruments", "midi_effects", "plugins", "user_library", "collections"];
                let deviceFound = false;
                for (const cat of categories) {
                    try {
                        const items = await browser.get(cat);
                        const result = await searchAndLoad(items, deviceSearch);
                        if (result) { deviceFound = true; break; }
                    } catch (e) { console.log(`   ⚠️ [BROWSER] Category ${cat} error: ${e.message}`); }
                }
                if (!deviceFound) {
                    throw new Error(`Device '${params.name}' not found in browser`);
                }
                break;
            }
            case "create_audio_track": {
                const idx = parseInt(params.index || -1);
                const newTrack = await ableton.song.createAudioTrack(idx);
                if (params.name) await newTrack.set("name", params.name);
                console.log(`   ✅ [TRACK] Created audio track: ${params.name || '(unnamed)'}`);
                break;
            }
            case "create_midi_track": {
                const idx = parseInt(params.index || -1);
                const newTrack = await ableton.song.createMidiTrack(idx);
                if (params.name) await newTrack.set("name", params.name);
                console.log(`   ✅ [TRACK] Created MIDI track: ${params.name || '(unnamed)'}`);
                break;
            }
            case "rename_tracks_numbering": {
                const tracks = await ableton.song.get("tracks");
                const nameGroups = {};
                
                // Group tracks by their current name
                for (let t of tracks) {
                    const name = await t.get("name");
                    if (!nameGroups[name]) nameGroups[name] = [];
                    nameGroups[name].push(t);
                }

                // Apply numbering only to groups with more than 1 track
                let renameCount = 0;
                for (let name in nameGroups) {
                    const group = nameGroups[name];
                    if (group.length > 1) {
                        for (let i = 0; i < group.length; i++) {
                            const newName = `${name}_${(i + 1).toString().padStart(2, '0')}`;
                            await group[i].set("name", newName);
                            renameCount++;
                        }
                    }
                }
                return res.json({ status: "success", msg: `Renamed ${renameCount} tracks` });
            }
            case "lowcut": {
                // 1. Select the target track
                const lcTrack = await getTargetTrack(params.track_name);
                await ableton.song.view.set("selected_track", lcTrack.raw.id);
                console.log(`   🔍 [LOWCUT] Loading EQ Eight via Browser API...`);
                
                // 2. Load EQ Eight via Browser API
                const aeItems = await browser.get("audio_effects");
                const eqLoaded = await searchAndLoad(aeItems, "eqeight");
                if (!eqLoaded) throw new Error("EQ Eight not found in browser");
                
                // 3. Wait for device to load, then configure parameters
                await new Promise(r => setTimeout(r, 800));
                
                const lcDevices = await lcTrack.get("devices");
                const eqDevice = lcDevices.find(d => (d.raw.name || "").includes("EQ Eight"));
                if (eqDevice) {
                    const eqParams = await eqDevice.get("parameters");
                    // Band 1 On
                    const band1On = eqParams.find(x => (x.raw.name || "").includes("1 Filter On"));
                    if (band1On) await band1On.set("value", 1);
                    // Filter Type 1 = HighPass (value 1)
                    const filterType = eqParams.find(x => (x.raw.name || "") === "1 Filter Type A");
                    if (filterType) await filterType.set("value", 1);
                    // Frequency: Convert Hz to raw 0-1 (10Hz-22kHz log scale)
                    const freqHz = parseFloat(params.frequency || 60);
                    const minHz = 10, maxHz = 22000;
                    const freqRaw = (Math.log10(freqHz) - Math.log10(minHz)) / (Math.log10(maxHz) - Math.log10(minHz));
                    const freqParam = eqParams.find(x => (x.raw.name || "") === "1 Frequency A");
                    if (freqParam) await freqParam.set("value", Math.max(0, Math.min(1, freqRaw)));
                    console.log(`   ✅ [LOWCUT] EQ Eight set: HP @ ${freqHz}Hz (raw: ${freqRaw.toFixed(4)})`);
                } else {
                    console.log(`   ⚠️ [LOWCUT] EQ Eight loaded but not yet visible in device list`);
                }
                break;
            }
            case "get_notes": {
                const clip = await ableton.song.view.get("detail_clip");
                if (!clip || !(await clip.get("is_midi_clip"))) throw new Error("No MIDI clip selected");
                const fromTime = parseFloat(params.from_time || 0);
                const timeSpan = parseFloat(params.time_span || await clip.get("length"));
                const notes = await clip.getNotes(fromTime, 0, timeSpan, 127);
                return res.json({ status: "success", data: notes });
            }
            case "replace_notes": {
                const clip = await ableton.song.view.get("detail_clip");
                if (!clip || !(await clip.get("is_midi_clip"))) throw new Error("No MIDI clip selected");
                const notes = normalizeMidiNotesForClip(params.notes);
                await clip.setNotes(notes);
                break;
            }
            case "get_device_parameters": {
                const dTrack = await getTargetTrack(params.track_name);
                const dDevs = await dTrack.get("devices");
                const result = [];
                for (const dev of dDevs) {
                    if (params.device_name && !normalizeText(dev.raw.name).includes(normalizeText(params.device_name))) {
                        continue;
                    }
                    const dParams = await dev.get("parameters");
                    const pList = [];
                    for (const p of dParams.slice(0, 64)) {
                        try {
                            pList.push({
                                name: p.raw.name,
                                value: p.raw.value,
                                min: await p.get("min"),
                                max: await p.get("max"),
                            });
                        } catch (_) {}
                    }
                    result.push({ device: dev.raw.name, parameters: pList });
                }
                return res.json({ status: "success", data: result });
            }
            case "build_midi_part": {
                const trackName = params.track_name || "AI Part";
                const reuseTrack = params.reuse_track !== false;
                let targetTrack = null;

                // Inspect existing tracks BEFORE creating our new track so we know if the open song uses Arrangement View
                const placement = await resolveArrangementPlacement(params.arrange_start_beat);

                if (reuseTrack) {
                    const existingTracks = await ableton.song.get("tracks", false);
                    for (const t of existingTracks) {
                        const tName = await t.get("name");
                        if (normalizeText(tName) === normalizeText(trackName)) {
                            const hasMidi = await t.get("has_midi_input").catch(() => true);
                            if (hasMidi) {
                                targetTrack = t;
                                break;
                            }
                        }
                    }
                }

                if (!targetTrack) {
                    targetTrack = await ableton.song.createMidiTrack(-1);
                    await targetTrack.set("name", trackName);
                }

                if (params.color_index !== undefined) {
                    await targetTrack.set("color_index", parseInt(params.color_index, 10)).catch(() => {});
                }

                await ableton.song.view.set("selected_track", targetTrack.raw.id);

                // Load Instrument / Soft Synth / Preset if requested (skip on 2nd+ sections of same track for instant multi-section writing!)
                const existingDevs = await targetTrack.get("devices", false);
                let loadedInstrumentName = existingDevs.length > 0 ? existingDevs[0].raw.name : null;

                if (!params.skip_device_setup) {
                    if (params.instrument_name && (!loadedInstrumentName || params.force_reload_instrument)) {
                        let loaded = false;
                        // 1. Optional user/VST3 preset search first if preset_query is provided
                        if (params.preset_query) {
                            loaded = await loadBrowserDeviceByCategories(params.preset_query, ["user_library", "sounds", "packs", "plugins"]);
                            if (loaded) loadedInstrumentName = params.preset_query;
                        }
                        // 2. Avoid loading an empty 'Drum Rack' shell or single raw .aif/.wav sample when a real drum kit is needed!
                        if (!loaded && normalizeText(params.instrument_name) === "drumrack") {
                            const customKits = Array.isArray(params.drum_kit_candidates) ? params.drum_kit_candidates : [];
                            const kitCandidates = [...customKits, "808 Core Kit", "909 Core Kit", "606 Core Kit", "Session Kit", "Core Kit"];
                            for (const kit of kitCandidates) {
                                loaded = await loadBrowserDeviceByCategories(kit, ["drums", "packs", "user_library"], {
                                    excludeAudioFiles: true,
                                    requireKit: true,
                                });
                                if (loaded) {
                                    loadedInstrumentName = kit;
                                    break;
                                }
                            }
                        }
                        if (!loaded) {
                            // Search primary instrument/plugin categories FIRST before slower preset/user libraries
                            loaded = await loadBrowserDeviceByCategories(params.instrument_name, ["instruments", "plugins", "drums"]);
                        }
                        if (!loaded) {
                            loaded = await loadBrowserDeviceByCategories(params.instrument_name, ["sounds", "packs", "user_library", "collections"]);
                        }
                        if (!loaded && params.fallback_instrument) {
                            console.log(`   🔄 [BUILD PART] '${params.instrument_name}' not found, falling back to '${params.fallback_instrument}'`);
                            loaded = await loadBrowserDeviceByCategories(params.fallback_instrument, ["instruments", "drums", "sounds"]);
                            if (loaded) loadedInstrumentName = params.fallback_instrument;
                        } else if (loaded && !loadedInstrumentName) {
                            loadedInstrumentName = params.instrument_name;
                        }
                        if (loaded) {
                            await new Promise((r) => setTimeout(r, 850));
                        }

                        // Immediate Drum Rack shell guard: if an empty Drum Rack was loaded (0 filled pads), replace with populated kit!
                        try {
                            const checkDevs = await targetTrack.get("devices", false);
                            if (checkDevs.length > 0) {
                                const extInfo = await checkDevs[0].sendCommand("get_extended_info").catch(() => null);
                                if (extInfo && extInfo.can_have_drum_pads && Number(extInfo.filled_drum_pads || 0) === 0) {
                                    console.log(`   🥁 [DRUM GUARD] Empty Drum Rack detected on '${trackName}' -> replacing with populated Core Kit`);
                                    await targetTrack.deleteDevice(0).catch(() => {});
                                    for (const backupKit of ["808 Core Kit", "909 Core Kit", "606 Core Kit", "Impulse"]) {
                                        const ok = await loadBrowserDeviceByCategories(backupKit, ["drums", "instruments", "packs"]);
                                        if (ok) {
                                            loadedInstrumentName = backupKit;
                                            await new Promise((r) => setTimeout(r, 700));
                                            break;
                                        }
                                    }
                                }
                            }
                        } catch (_) {}
                    }

                    // Apply real-time synth parameters (zero-preset sound design!)
                    if (Array.isArray(params.device_parameters) && params.device_parameters.length > 0) {
                        const updatedDevs = await targetTrack.get("devices", false);
                        const primarySynth = updatedDevs[0];
                        if (primarySynth) {
                            await applyDeviceParameters(primarySynth, params.device_parameters);
                        }
                    }

                    // Load & configure optional Audio FX Chain (Saturator, EQ Eight, Chorus-Ensemble, Reverb, Drum Buss, etc.)
                    if (Array.isArray(params.fx_chain)) {
                        for (const fx of params.fx_chain) {
                            if (!fx || !fx.name) continue;
                            const currentDevs = await targetTrack.get("devices", false);
                            const alreadyHas = currentDevs.some((d) => normalizeText(d.raw.name).includes(normalizeText(fx.name)));
                            if (!alreadyHas) {
                                const fxLoaded = await loadBrowserDeviceByCategories(fx.name, ["audio_effects", "plugins", "user_library"]);
                                if (fxLoaded) await new Promise((r) => setTimeout(r, 550));
                            }
                            if (Array.isArray(fx.parameters) && fx.parameters.length > 0) {
                                const afterDevs = await targetTrack.get("devices", false);
                                const fxDev = [...afterDevs].reverse().find((d) => normalizeText(d.raw.name).includes(normalizeText(fx.name)));
                                if (fxDev) await applyDeviceParameters(fxDev, fx.parameters);
                            }
                        }
                    }

                    // Set volume dB if requested
                    if (params.volume_db !== undefined) {
                        try {
                            const mixer = await targetTrack.get("mixer_device");
                            const vol = await mixer.get("volume");
                            await vol.set("value", dbToValue(parseFloat(params.volume_db)));
                        } catch (_) {}
                    }
                }

                // Create or update MIDI clip in Session View slot (bypassing clip_slots & clip caches!)
                const clipLengthBeats = Math.max(4, parseFloat(params.clip_length_beats || 32));
                const normalizedNotes = normalizeMidiNotesForClip(params.notes || []);
                let clipSlots = await targetTrack.get("clip_slots", false);
                let targetSlotIndex = params.scene_index !== undefined ? parseInt(params.scene_index, 10) : -1;

                if (targetSlotIndex < 0) {
                    if (params.overwrite_slot) {
                        targetSlotIndex = 0;
                    } else {
                        targetSlotIndex = clipSlots.findIndex((s) => !s.raw.has_clip);
                        if (targetSlotIndex < 0) targetSlotIndex = 0;
                    }
                }

                // Ensure enough scenes exist
                while (targetSlotIndex >= clipSlots.length) {
                    await ableton.song.createScene(-1);
                    clipSlots = await targetTrack.get("clip_slots", false);
                }

                const targetSlot = clipSlots[targetSlotIndex];
                if (targetSlot.raw.has_clip && params.overwrite_slot !== false) {
                    try {
                        await targetSlot.deleteClip();
                        await new Promise((r) => setTimeout(r, 120));
                    } catch (_) {}
                }

                // Re-fetch slot uncached
                clipSlots = await targetTrack.get("clip_slots", false);
                const freshSlot = clipSlots[targetSlotIndex];
                if (!freshSlot.raw.has_clip) {
                    await freshSlot.createClip(clipLengthBeats);
                    await new Promise((r) => setTimeout(r, 150));
                }

                const refreshedSlots = await targetTrack.get("clip_slots", false);
                const clip = await refreshedSlots[targetSlotIndex].get("clip", false);
                if (!clip) throw new Error("Failed to create or retrieve MIDI clip");

                if (params.clip_name) {
                    await clip.set("name", params.clip_name).catch(() => {});
                }
                if (normalizedNotes.length > 0) {
                    await clip.setNotes(normalizedNotes);
                }

                // Write real parameter automation envelopes into the clip BEFORE duplicating to Arrangement View!
                let automationsWritten = [];
                if (Array.isArray(params.automations) && params.automations.length > 0) {
                    const allTrackDevs = await targetTrack.get("devices", false);
                    automationsWritten = await applyClipAutomations(clip, allTrackDevs, params.automations, clipLengthBeats);
                }

                // Optional inline sidechain setup (also verified/wired in verify_and_heal_tracks once all tracks exist)
                let sidechainInfo = null;
                if (params.sidechain_from) {
                    sidechainInfo = await wireSidechainOnTrack(targetTrack, params.sidechain_from);
                }

                // Smart Arrangement vs Session placement:
                // If the currently open song uses Arrangement View (or force_arrangement is requested), place directly onto Arrangement timeline!
                let placedInArrangement = false;
                if ((placement.hasExistingArrangement || params.force_arrangement === true) && params.place_in_arrangement !== false) {
                    try {
                        // Cleanly remove any overlapping clip in [startBeat, startBeat + clipLengthBeats] on this track so redos/updates never collide
                        const oldArrClips = await targetTrack.get("arrangement_clips", false).catch(() => []);
                        const rangeStart = placement.startBeat + 0.05;
                        const rangeEnd = placement.startBeat + clipLengthBeats - 0.05;
                        for (const oc of oldArrClips) {
                            const os = parseFloat(oc.raw.start_time ?? 0);
                            const oe = parseFloat(oc.raw.end_time ?? 0);
                            if (oe > rangeStart && os < rangeEnd) {
                                await targetTrack.deleteClip(oc.raw.id).catch(() => {});
                            }
                        }
                        const arrClip = await targetTrack.duplicateClipToArrangement(clip, placement.startBeat);
                        placedInArrangement = true;
                        await ableton.song.set("back_to_arranger", false).catch(() => {});
                        if (arrClip && arrClip.raw && arrClip.raw.id) {
                            await ableton.song.view.set("detail_clip", arrClip.raw.id).catch(() => {});
                        }
                        console.log(`   📐 [ARRANGEMENT] Placed '${trackName}' at beat ${placement.startBeat}`);
                    } catch (arrErr) {
                        console.log(`   ⚠️ [ARRANGEMENT] Fallback to Session slot: ${arrErr.message}`);
                    }
                }

                if (!placedInArrangement) {
                    await ableton.song.view.set("detail_clip", clip.raw.id).catch(() => {});
                    const shouldFire = params.fire_clip === true || (params.fire_if_playing !== false && (await ableton.song.get("is_playing")));
                    if (shouldFire) {
                        await refreshedSlots[targetSlotIndex].fire().catch(() => {});
                    }
                }

                console.log(`   ✅ [BUILD PART] '${trackName}' (${loadedInstrumentName || "MIDI"}) -> ${normalizedNotes.length} notes (${clipLengthBeats} beats, arrangement=${placedInArrangement}, auto=${automationsWritten.length})`);
                return res.json({
                    status: "success",
                    data: {
                        track_name: trackName,
                        instrument: loadedInstrumentName,
                        notes_written: normalizedNotes.length,
                        scene_index: targetSlotIndex,
                        placed_in_arrangement: placedInArrangement,
                        arrange_start_beat: placement.startBeat,
                        automations_written: automationsWritten,
                        sidechain: sidechainInfo,
                    },
                });
            }
            case "setup_sidechain": {
                const scTrack = await getTargetTrack(params.track_name);
                const scInfo = await wireSidechainOnTrack(scTrack, params.source_track || "Drums");
                return res.json({ status: "success", data: scInfo });
            }
            case "ensure_section_markers": {
                const sections = Array.isArray(params.sections) ? params.sections : [];
                const existingCues = await ableton.song.get("cue_points", false);
                const existingBeats = [];
                for (const c of existingCues) {
                    existingBeats.push(parseFloat(await c.get("time").catch(() => -999)));
                }
                let createdCount = 0;
                for (const sec of sections) {
                    const beat = Math.max(0, parseFloat(sec.beat ?? 0));
                    const sName = String(sec.name || "Section");
                    if (existingBeats.some((eb) => Math.abs(eb - beat) < 0.25)) continue;
                    await ableton.song.set("current_song_time", beat);
                    await ableton.song.setOrDeleteCue();
                    const updatedCues = await ableton.song.get("cue_points", false);
                    for (const uc of updatedCues) {
                        const ut = parseFloat(await uc.get("time").catch(() => -999));
                        if (Math.abs(ut - beat) < 0.2) {
                            await uc.set("name", sName).catch(() => {});
                            createdCount++;
                            break;
                        }
                    }
                }
                return res.json({ status: "success", data: { markers_created: createdCount } });
            }
            case "verify_and_heal_tracks": {
                // Assistant-Engineer style Self-Check & Self-Healing QA Gate!
                const specs = Array.isArray(params.expected_tracks) ? params.expected_tracks : [];
                const allTracks = await ableton.song.get("tracks", false);
                const placement = await resolveArrangementPlacement(params.arrange_start_beat);

                // Locate best drum/kick source track in session for sidechain routing
                let drumSourceName = "";
                for (const tr of allTracks) {
                    const tn = await tr.get("name").catch(() => "");
                    if (/(drum|kick|808|909|beat|ドラム|キック)/i.test(tn)) {
                        drumSourceName = tn;
                        break;
                    }
                }

                const checks = [];
                const fixesApplied = [];
                const sidechainsWired = [];

                for (const sp of specs) {
                    const wantName = sp.track_name || "";
                    let tr = null;
                    for (const cand of allTracks) {
                        const cn = await cand.get("name").catch(() => "");
                        if (normalizeText(cn) === normalizeText(wantName)) {
                            tr = cand;
                            break;
                        }
                    }
                    if (!tr) {
                        checks.push({ track: wantName, ok: false, issue: "トラック未検出" });
                        continue;
                    }

                    // 1. Check loaded devices & empty Drum Rack shells
                    let devs = await tr.get("devices", false);
                    const isAudioSample = sp.type === "sample_loop";
                    if (!isAudioSample && devs.length === 0) {
                        await ableton.song.view.set("selected_track", tr.raw.id);
                        const fb = sp.is_drum ? "808 Core Kit" : (sp.fallback_instrument || "Wavetable");
                        const ok = await loadBrowserDeviceByCategories(fb, ["drums", "instruments", "sounds"]);
                        if (ok) {
                            await new Promise((r) => setTimeout(r, 700));
                            devs = await tr.get("devices", false);
                            fixesApplied.push(`『${wantName}』に音源が無かったため ${fb} を自動ロード`);
                        }
                    } else if (devs.length > 0 && sp.is_drum) {
                        const ext = await devs[0].sendCommand("get_extended_info").catch(() => null);
                        if (ext && ext.can_have_drum_pads && Number(ext.filled_drum_pads || 0) === 0) {
                            await ableton.song.view.set("selected_track", tr.raw.id);
                            await tr.deleteDevice(0).catch(() => {});
                            const ok = await loadBrowserDeviceByCategories("808 Core Kit", ["drums", "packs"]);
                            if (ok) {
                                await new Promise((r) => setTimeout(r, 700));
                                fixesApplied.push(`『${wantName}』のDrum Rackが空だったため 808 Core Kit に自動差し替え`);
                            }
                        }
                    }

                    // 2. Check Arrangement timeline placement (supports single or multi-section expected_sections!)
                    const secTargets = Array.isArray(sp.expected_sections) && sp.expected_sections.length > 0
                        ? sp.expected_sections
                        : (sp.expected_start_beat !== undefined ? [{ beat: parseFloat(sp.expected_start_beat), scene_index: 0, name: "" }] : []);
                    const shouldCheckArr = !isAudioSample && (placement.hasExistingArrangement || secTargets.length > 1);
                    if (shouldCheckArr && secTargets.length > 0) {
                        const arrClips = await tr.get("arrangement_clips", false).catch(() => []);
                        const slots = await tr.get("clip_slots", false).catch(() => []);
                        for (const st of secTargets) {
                            const expBeat = parseFloat(st.beat);
                            if (Number.isNaN(expBeat)) continue;
                            const aligned = arrClips.some((ac) => Math.abs(parseFloat(ac.raw.start_time ?? -999) - expBeat) <= 1.0);
                            if (!aligned) {
                                const prefSlot = (st.scene_index !== undefined && slots[st.scene_index]?.raw?.has_clip)
                                    ? slots[st.scene_index]
                                    : slots.find((s) => s.raw.has_clip);
                                if (prefSlot) {
                                    const sClip = await prefSlot.get("clip", false).catch(() => null);
                                    if (sClip) {
                                        await tr.duplicateClipToArrangement(sClip, expBeat).catch(() => {});
                                        await ableton.song.set("back_to_arranger", false).catch(() => {});
                                        const barNum = Math.round(expBeat / 4) + 1;
                                        fixesApplied.push(`『${wantName}』(${st.name || `${barNum}小節`})の貼り付け位置を ${barNum}小節目へ自動修正`);
                                    }
                                }
                            }
                        }
                    }

                    // 3. Wire / Verify Kick-Drum Sidechain Compression if requested
                    if (sp.sidechain_from && drumSourceName && normalizeText(drumSourceName) !== normalizeText(wantName)) {
                        const sc = await wireSidechainOnTrack(tr, drumSourceName);
                        if (sc.wired) {
                            sidechainsWired.push(`${drumSourceName} ➔ ${wantName}`);
                        }
                    }

                    // 4. Headroom safety check (prevent digital clipping > -2.5 dB on newly stacked tracks)
                    try {
                        const mixer = await tr.get("mixer_device");
                        const vol = await mixer.get("volume");
                        const curVal = parseFloat(await vol.get("value"));
                        if (valueToDb(curVal) > -2.5) {
                            await vol.set("value", dbToValue(-5.5));
                            fixesApplied.push(`『${wantName}』の音量ピーク割れ防止（-5.5dBへヘッドルーム調整）`);
                        }
                    } catch (_) {}

                    checks.push({ track: wantName, ok: true });
                }

                if (placement.hasExistingArrangement) {
                    await ableton.song.set("back_to_arranger", false).catch(() => {});
                }

                return res.json({
                    status: "success",
                    data: {
                        verified_count: checks.filter((c) => c.ok).length,
                        checks,
                        fixes_applied: fixesApplied,
                        sidechains_wired: sidechainsWired,
                    },
                });
            }
            case "swap_drum_or_sound": {
                const sTrack = await getTargetTrack(params.track_name);
                await ableton.song.view.set("selected_track", sTrack.raw.id);
                let swapped = false;
                if (params.sound_query) {
                    swapped = await loadBrowserDeviceByCategories(params.sound_query, ["drums", "sounds", "packs", "user_library", "samples"], {
                        excludeAudioFiles: false,
                    });
                    if (swapped) await new Promise((r) => setTimeout(r, 700));
                }
                // Apply punch / weight / tone shaping FX if requested (e.g. "もっと重いスネアにして")
                if (params.enhance_weight) {
                    const devs = await sTrack.get("devices", false);
                    let drumBuss = devs.find((d) => normalizeText(d.raw.name).includes("drumbuss"));
                    if (!drumBuss) {
                        const loaded = await loadBrowserDeviceByCategories("Drum Buss", ["audio_effects"]);
                        if (loaded) {
                            await new Promise((r) => setTimeout(r, 550));
                            const afterDevs = await sTrack.get("devices", false);
                            drumBuss = afterDevs.find((d) => normalizeText(d.raw.name).includes("drumbuss"));
                        }
                    }
                    if (drumBuss) {
                        await applyDeviceParameters(drumBuss, [
                            { parameter_name: "Drive", value: 0.45, normalized: true },
                            { parameter_name: "Crunch", value: 0.35, normalized: true },
                            { parameter_name: "Boom Amt", value: 0.5, normalized: true },
                            { parameter_name: "Dry/Wet", value: 0.75, normalized: true },
                        ]);
                    }
                }
                return res.json({ status: "success", data: { swapped, enhanced: !!params.enhance_weight } });
            }
            case "import_audio_loop": {
                const srcFile = params.file_path;
                const trackName = params.track_name || "Sample Loop";
                if (!srcFile || !fs.existsSync(srcFile)) {
                    throw new Error(`Sample file not found: ${srcFile}`);
                }
                const placement = await resolveArrangementPlacement(params.arrange_start_beat);

                // Copy into ~/Music/Ableton/User Library/JINBEIBLETON_Samples so Ableton Browser can index it
                const userLibDir = path.join(os.homedir(), "Music", "Ableton", "User Library", "JINBEIBLETON_Samples");
                fs.mkdirSync(userLibDir, { recursive: true });
                const baseName = path.basename(srcFile);
                const destPath = path.join(userLibDir, baseName);
                if (path.resolve(srcFile) !== path.resolve(destPath)) {
                    fs.copyFileSync(srcFile, destPath);
                }

                const aTrack = await ableton.song.createAudioTrack(-1);
                await aTrack.set("name", trackName);
                if (params.color_index !== undefined) {
                    await aTrack.set("color_index", parseInt(params.color_index, 10)).catch(() => {});
                }
                await ableton.song.view.set("selected_track", aTrack.raw.id);

                let placedInArrangement = false;
                if (placement.hasExistingArrangement) {
                    try {
                        await aTrack.createAudioClip(destPath, placement.startBeat);
                        placedInArrangement = true;
                        await ableton.song.set("back_to_arranger", false).catch(() => {});
                    } catch (_) {}
                }

                let loadedInBrowser = false;
                if (!placedInArrangement) {
                    await new Promise((r) => setTimeout(r, 600));
                    const stemName = path.parse(baseName).name;
                    loadedInBrowser = await loadBrowserDeviceByCategories(stemName, ["user_library", "user_folders", "samples"], {
                        excludeAudioFiles: false,
                    });
                }
                return res.json({
                    status: "success",
                    data: {
                        track_name: trackName,
                        staged_path: destPath,
                        loaded_via_browser: loadedInBrowser,
                        placed_in_arrangement: placedInArrangement,
                        arrange_start_beat: placement.startBeat,
                    },
                });
            }
            case "remove_notes": {
                const clip = await ableton.song.view.get("detail_clip");
                if (!clip || !(await clip.get("is_midi_clip"))) throw new Error("No MIDI clip selected");
                
                const pitch = parseInt(params.pitch);
                const fromTime = parseFloat(params.from_time || 0);
                const timeSpan = parseFloat(params.time_span || await clip.get("length"));
                
                console.log(`   ✂️ [MIDI] Removing pitch ${pitch} from ${fromTime} (span: ${timeSpan})`);
                
                // Get all notes in range
                const allNotes = await clip.getNotes(fromTime, 0, timeSpan, 127);
                // Filter out the notes with the target pitch
                const notesToKeep = allNotes.filter(n => n.pitch !== pitch);
                
                // Replace notes
                await clip.setNotes(notesToKeep);
                break;
            }
            case "set_parameter": {
                const pTrack = await getTargetTrack(params.track_name);
                const pDevs = await pTrack.get("devices");
                const pDev = pDevs.find(d => normalizeText(d.raw.name).includes(normalizeText(params.device_name)));
                if (!pDev) throw new Error(`Device '${params.device_name}' not found on track`);
                
                const pParams = await pDev.get("parameters");
                const targetParam = normalizeText(params.parameter_name);
                
                // Parameter Name Synonyms
                const paramSynonyms = {
                    "lowcut": ["frequency", "band 1 frequency", "low cut", "freq"],
                    "highcut": ["frequency", "band 8 frequency", "high cut", "freq"],
                    "volume": ["gain", "volume", "output", "mix", "master", "level"],
                    "gain": ["gain", "drive", "volume", "level"],
                    "mix": ["mix", "dry/wet", "drywet", "blend"]
                };

                const pool = paramSynonyms[targetParam] || [targetParam];
                
                let pParam = pParams.find(p => {
                    const pName = normalizeText(p.raw.name);
                    return pool.some(syn => pName === syn || pName.includes(syn));
                });

                if (!pParam) throw new Error(`Parameter '${params.parameter_name}' not found on device '${params.device_name}'`);
                
                let val = parseFloat(params.value);
                
                // Auto-scaling: If value is > 1.0 but max is 1.0, assume percentage
                const pMin = await pParam.get("min");
                const pMax = await pParam.get("max");
                if (val > pMax && pMax <= 1.0 && pMin >= 0.0) {
                    console.log(`   ⚖️ [SCALING] Auto-scaled ${val} to ${val / 100} (Range: ${pMin}-${pMax})`);
                    val = val / 100;
                }
                
                // Final safety clip
                val = Math.max(pMin, Math.min(pMax, val));

                await pParam.set("value", val);
                console.log(`   🎛️ [PARAM] Set '${pParam.raw.name}' to ${val}`);
                break;
            }
            case "set_bpm": {
                const bpm = parseFloat(params.bpm);
                await ableton.song.set("tempo", bpm);
                console.log(`   ⏱️ [TEMPO] Set song tempo to ${bpm} BPM`);
                break;
            }
            default:
                throw new Error(`Action '${action}' unknown`);
        }
        return res.json({ status: "success", success: true });
    } catch (e) {
        console.error(`❌ [BRIDGE ERROR]`, e);
        return res.json({ status: "error", msg: e.message });
    }
    });
});

async function init() {
    try {
        await ableton.start();
        console.log("✅ Ableton LOM Connected (8005)");
    } catch (e) { console.error("❌ Ableton Link Failed:", e); }
}

init();
app.listen(port, () => console.log(`🚀 Bridge v13.0 Ready (Browser API + jumpAndPlay)`));
