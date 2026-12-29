import React, { useState, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useAppState } from '../hooks/useAppState';
import type { TeamProvider } from '../hooks/useAppState';
import { APP_VERSION } from '../constants/version';

interface ConfigModalProps {
    isOpen: boolean;
    focusedCar?: 'red' | 'yellow' | 'blue' | 'tractor' | null;
    onClose: () => void;
}

const MODEL_SUGGESTIONS: Record<TeamProvider, string[]> = {
    cloud_openai: ['gpt-6.3-astra', 'gpt-6.2-astra', 'gpt-6.2', 'gpt-6.2-sol', 'gpt-6.1-sol', 'gpt-5.4'],
    cloud_gemini: ['gemini-4-neon', 'gemini-helium', 'gemini-4-carbon', 'gemini-4-hydrogen', 'gemini-3-flash-preview'],
    cloud_claude: ['claude-sonnet-5-6', 'claude-opus-5-6', 'claude-fable-5-2', 'claude-haiku-5-5'],
    cloud_deepseek: ['deepseek-flash', 'deepseek-v4-pro'],
    local_ollama: ['gemma4:latest', 'gemma4:e4b', 'gemma4:12b', 'qwen3-coder:30b', 'qwen3:latest'],
};

const CAR_META: Array<{ id: 'red' | 'yellow' | 'blue' | 'tractor'; title: string; color: string; desc: string }> = [
    { id: 'red', title: '🚗 RED CAR', color: '#ff5555', desc: 'Drums / Beat / Bass Riff' },
    { id: 'yellow', title: '🚕 YELLOW CAR', color: '#ffee33', desc: 'Chords / Melody / Arrangement' },
    { id: 'blue', title: '🚙 BLUE CAR', color: '#44ccff', desc: 'Soft Synth / Strings Articulation' },
    { id: 'tractor', title: '🚜 TRACTOR', color: '#ffaa33', desc: 'Splice & Local Samples / .als Utility' },
];

export const ConfigModal: React.FC<ConfigModalProps> = ({ isOpen, focusedCar, onClose }) => {
    const {
        voiceEngine, sampleEngine, transcriptionEngine,
        geminiApiKey, openaiApiKey, claudeApiKey, deepseekApiKey,
        hfToken, spliceToken, freesoundApiKey, localSamplePath,
        ollamaModel, localAiProvider, localAiBaseUrl, language, micDeviceId,
        teamCars, setCarConfig,
        setVoiceEngine, setSampleEngine, setTranscriptionEngine,
        setGeminiApiKey, setOpenaiApiKey, setClaudeApiKey, setDeepseekApiKey,
        setHfToken, setSpliceToken, setFreesoundApiKey, setLocalSamplePath,
        setOllamaModel, setLocalAiProvider, setLocalAiBaseUrl, setLanguage, setMicDeviceId
    } = useAppState();

    const [activeTab, setActiveTab] = useState<'team' | 'keys'>('team');
    const [availableModels, setAvailableModels] = useState<string[]>([]);
    const [openaiModels, setOpenaiModels] = useState<string[]>([]);
    const [geminiModels, setGeminiModels] = useState<string[]>([]);
    const [localOnline, setLocalOnline] = useState<boolean>(false);
    const [availableMics, setAvailableMics] = useState<MediaDeviceInfo[]>([]);
    const [learnedInfo, setLearnedInfo] = useState<{ count: number; bpmRange?: string; keys?: string[] }>({ count: 0 });
    const [availableTranscribers, setAvailableTranscribers] = useState<{ [key: string]: boolean }>({
        'mt3': true,
        'giantmidi-piano': true,
        'muscriptor': true
    });

    useEffect(() => {
        if (focusedCar) {
            setActiveTab('team');
        }
    }, [focusedCar]);

    useEffect(() => {
        if (isOpen) {
            fetch('http://localhost:8002/api/v1/models/local', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ baseUrl: localAiBaseUrl, provider: localAiProvider })
            })
                .then(res => res.json())
                .then(data => {
                    if (data.status === 'success' && data.models) {
                        setAvailableModels(data.models);
                        setLocalOnline(true);
                    } else {
                        setLocalOnline(false);
                    }
                })
                .catch(() => setLocalOnline(false));

            fetch('http://localhost:8002/api/v1/system/status')
                .then(res => res.json())
                .then(data => {
                    if (data.status === 'online' && data.engines) {
                        setAvailableTranscribers(data.engines);
                    }
                })
                .catch(() => {});

            fetch('http://localhost:8002/api/v1/style/digest')
                .then(res => res.json())
                .then(data => {
                    if (data.status === 'online') {
                        setLearnedInfo({
                            count: data.projects_count || 0,
                            bpmRange: data.digest?.favorite_bpm_range,
                            keys: data.digest?.favorite_keys || [],
                        });
                    }
                })
                .catch(() => {});

            navigator.mediaDevices.enumerateDevices()
                .then(devices => setAvailableMics(devices.filter(d => d.kind === 'audioinput')))
                .catch(() => {});

            if (openaiApiKey && openaiApiKey.trim()) {
                fetch('https://api.openai.com/v1/models', {
                    headers: { Authorization: `Bearer ${openaiApiKey.trim()}` }
                })
                    .then(res => res.json())
                    .then(data => {
                        if (Array.isArray(data.data)) {
                            const skip = ['embed', 'tts', 'whisper', 'moderation', 'dall-e', 'image', 'realtime', 'transcribe', 'audio'];
                            const ids = data.data
                                .map((m: any) => String(m.id || ''))
                                .filter((id: string) => id && !skip.some(s => id.toLowerCase().includes(s)))
                                .sort()
                                .reverse();
                            if (ids.length > 0) {
                                setOpenaiModels(Array.from(new Set([...MODEL_SUGGESTIONS.cloud_openai, ...ids])));
                            }
                        }
                    })
                    .catch(() => {});
            }

            if (geminiApiKey && geminiApiKey.trim()) {
                fetch(`https://generativelanguage.googleapis.com/v1beta/models?key=${encodeURIComponent(geminiApiKey.trim())}`)
                    .then(res => res.json())
                    .then(data => {
                        if (Array.isArray(data.models)) {
                            const skip = ['embed', 'imagen', 'aqa', 'veo', 'tts', 'attribution'];
                            const ids = data.models
                                .filter((m: any) => {
                                    const methods: string[] = m.supportedGenerationMethods || [];
                                    return methods.length === 0 || methods.includes('generateContent');
                                })
                                .map((m: any) => String(m.name || '').replace(/^models\//, ''))
                                .filter((id: string) => id && !skip.some(s => id.toLowerCase().includes(s)));
                            if (ids.length > 0) {
                                setGeminiModels(Array.from(new Set([...MODEL_SUGGESTIONS.cloud_gemini, ...ids])));
                            }
                        }
                    })
                    .catch(() => {});
            }
        }
    }, [isOpen, localAiBaseUrl, localAiProvider, openaiApiKey, geminiApiKey]);

    const handleProviderChange = (provider: 'ollama' | 'lm-studio' | 'custom') => {
        setLocalAiProvider(provider);
        if (provider === 'ollama') setLocalAiBaseUrl('http://localhost:11434');
        if (provider === 'lm-studio') setLocalAiBaseUrl('http://localhost:1234');
    };

    const isProviderReady = (prov: TeamProvider): boolean => {
        if (prov === 'cloud_gemini') return Boolean(geminiApiKey.trim());
        if (prov === 'cloud_openai') return Boolean(openaiApiKey.trim());
        if (prov === 'cloud_claude') return Boolean(claudeApiKey.trim());
        if (prov === 'cloud_deepseek') return Boolean(deepseekApiKey.trim());
        if (prov === 'local_ollama') return localOnline;
        return false;
    };

    return (
        <AnimatePresence>
            {isOpen && (
                <motion.div className="config-overlay" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
                    <motion.div
                        className="config-window"
                        style={{ width: '52%', maxHeight: '86vh', overflowY: 'auto' }}
                        initial={{ scale: 0.9, y: 20 }}
                        animate={{ scale: 1, y: 0 }}
                        onClick={(e) => e.stopPropagation()}
                    >
                        <div className="window-header retro-text" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                            <span>JINBEIBLETON v{APP_VERSION} — AI TEAM STUDIO</span>
                            <button
                                className={`lang-toggle-btn retro-text ${language === 'en-US' ? 'active-en' : 'active-jp'}`}
                                onClick={() => setLanguage(language === 'ja-JP' ? 'en-US' : 'ja-JP')}
                                style={{ position: 'relative', top: 0, right: 0, padding: '4px 12px', fontSize: '11px' }}
                            >
                                {language === 'ja-JP' ? 'JP' : 'EN'}
                            </button>
                        </div>

                        {/* --- CONFIG SUB-TABS --- */}
                        <div style={{ display: 'flex', gap: '8px', marginBottom: '12px' }}>
                            <button
                                className={`model-card retro-text ${activeTab === 'team' ? 'active' : ''}`}
                                style={{ flex: 1, padding: '8px', fontSize: '10px', background: activeTab === 'team' ? 'rgba(254,254,0,0.18)' : 'rgba(0,0,0,0.4)', color: activeTab === 'team' ? '#fefe00' : '#ccc' }}
                                onClick={() => setActiveTab('team')}
                            >
                                🚗 AI TEAM GARAGE (CARS)
                            </button>
                            <button
                                className={`model-card retro-text ${activeTab === 'keys' ? 'active' : ''}`}
                                style={{ flex: 1, padding: '8px', fontSize: '10px', background: activeTab === 'keys' ? 'rgba(254,254,0,0.18)' : 'rgba(0,0,0,0.4)', color: activeTab === 'keys' ? '#fefe00' : '#ccc' }}
                                onClick={() => setActiveTab('keys')}
                            >
                                🔑 API KEYS & ENGINES
                            </button>
                        </div>

                        {activeTab === 'team' ? (
                            <div className="window-body">
                                {/* Learned .als Habit Banner */}
                                <div style={{ background: 'rgba(0, 255, 180, 0.1)', border: '1px solid #00ffaa', padding: '8px 12px', marginBottom: '12px', borderRadius: '4px' }}>
                                    <div className="retro-text" style={{ fontSize: '10px', color: '#00ffcc' }}>
                                        📚 LEARNED PRODUCER .ALS SONGS: {learnedInfo.count}
                                        {learnedInfo.bpmRange ? ` | BPM: ${learnedInfo.bpmRange}` : ''}
                                        {learnedInfo.keys && learnedInfo.keys.length > 0 ? ` | KEYS: ${learnedInfo.keys.slice(0, 3).join(', ')}` : ''}
                                    </div>
                                    <div style={{ fontSize: '11px', color: '#ccc', marginTop: '4px', fontFamily: 'Outfit, sans-serif' }}>
                                        ※ 過去の `.als` セッションファイルを画面にドラッグ＆ドロップすると、あなたのクセを0トークンで学習します。APIキーが未入力のAIは自動的にスキップされます。
                                    </div>
                                </div>

                                {CAR_META.map((car) => {
                                    const cfg = teamCars[car.id];
                                    const ready = cfg.enabled && isProviderReady(cfg.provider);
                                    const isFocused = focusedCar === car.id;
                                    const suggestions = cfg.provider === 'local_ollama' && availableModels.length > 0
                                        ? availableModels
                                        : (cfg.provider === 'cloud_openai' && openaiModels.length > 0
                                            ? openaiModels
                                            : (cfg.provider === 'cloud_gemini' && geminiModels.length > 0
                                                ? geminiModels
                                                : MODEL_SUGGESTIONS[cfg.provider]));

                                    return (
                                        <div
                                            key={car.id}
                                            style={{
                                                border: isFocused ? `2px solid ${car.color}` : '1px solid rgba(255,255,255,0.25)',
                                                background: 'rgba(0, 0, 40, 0.65)',
                                                padding: '8px 10px',
                                                marginBottom: '8px',
                                                borderRadius: '4px'
                                            }}
                                        >
                                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                                                <div>
                                                    <span className="retro-text" style={{ fontSize: '10px', color: car.color }}>{car.title}</span>
                                                    <span style={{ fontSize: '11px', color: '#aaa', marginLeft: '10px', fontFamily: 'Outfit, sans-serif' }}>{car.desc}</span>
                                                </div>
                                                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                    <span className="retro-text" style={{ fontSize: '8px', color: ready ? '#00ff88' : '#888' }}>
                                                        {ready ? '🟢 ACTIVE' : '⚪ SKIPPED (NO KEY)'}
                                                    </span>
                                                    <input
                                                        type="checkbox"
                                                        checked={cfg.enabled}
                                                        onChange={(e) => setCarConfig(car.id, { enabled: e.target.checked })}
                                                        title="Enable / Disable this car"
                                                    />
                                                </div>
                                            </div>

                                            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                                                <select
                                                    className="config-input retro-text"
                                                    style={{ width: '38%', fontSize: '9px', padding: '5px' }}
                                                    value={cfg.provider}
                                                    onChange={(e) => {
                                                        const nextProv = e.target.value as TeamProvider;
                                                        const nextDefaultModel = nextProv === 'local_ollama'
                                                            ? (ollamaModel || 'gemma4:latest')
                                                            : MODEL_SUGGESTIONS[nextProv][0];
                                                        setCarConfig(car.id, { provider: nextProv, model: nextDefaultModel });
                                                    }}
                                                >
                                                    <option value="cloud_openai">OpenAI (Astra/GPT)</option>
                                                    <option value="cloud_gemini">Google Gemini</option>
                                                    <option value="cloud_claude">Anthropic Claude</option>
                                                    <option value="cloud_deepseek">DeepSeek</option>
                                                    <option value="local_ollama">Local AI (Ollama)</option>
                                                </select>

                                                <select
                                                    className="config-input retro-text"
                                                    style={{ width: '32%', fontSize: '9px', padding: '5px' }}
                                                    value={suggestions.includes(cfg.model) ? cfg.model : '__custom__'}
                                                    onChange={(e) => {
                                                        if (e.target.value !== '__custom__') {
                                                            setCarConfig(car.id, { model: e.target.value });
                                                        }
                                                    }}
                                                >
                                                    {suggestions.map((m) => (
                                                        <option key={m} value={m}>{m}</option>
                                                    ))}
                                                    <option value="__custom__">Custom Model...</option>
                                                </select>

                                                <input
                                                    type="text"
                                                    className="config-input retro-text"
                                                    style={{ width: '30%', fontSize: '9px', padding: '5px' }}
                                                    value={cfg.model}
                                                    onChange={(e) => setCarConfig(car.id, { model: e.target.value })}
                                                    placeholder="Model ID..."
                                                />
                                            </div>
                                        </div>
                                    );
                                })}

                                <button className="confirm-btn retro-text" onClick={onClose} style={{ marginTop: '10px' }}>
                                    CONFIRM TEAM & CLOSE
                                </button>
                            </div>
                        ) : (
                            <div className="window-body">
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '10px' }}>
                                    <label className="retro-text label-small" style={{ color: '#00ff88', marginBottom: 0, whiteSpace: 'nowrap', width: '145px' }}>MICROPHONE:</label>
                                    <select
                                        className="config-input retro-text"
                                        style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.5)', cursor: 'pointer' }}
                                        value={micDeviceId}
                                        onChange={(e) => setMicDeviceId(e.target.value)}
                                    >
                                        <option value="default">Default System Mic</option>
                                        {availableMics.map(mic => (
                                            <option key={mic.deviceId} value={mic.deviceId}>{mic.label || `Mic ${mic.deviceId.slice(0, 5)}`}</option>
                                        ))}
                                    </select>
                                </div>

                                {/* API KEYS (Only entered keys are used!) */}
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px', color: geminiApiKey ? '#00ff88' : '#aaa' }}>GEMINI KEY:</label>
                                    <input type="password" value={geminiApiKey} onChange={(e) => setGeminiApiKey(e.target.value)} className="config-input retro-text" placeholder="AIza... (Leave blank if unused)" />
                                </div>
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px', color: openaiApiKey ? '#00ff88' : '#aaa' }}>OPENAI (ASTRA):</label>
                                    <input type="password" value={openaiApiKey} onChange={(e) => setOpenaiApiKey(e.target.value)} className="config-input retro-text" placeholder="sk-... (For GPT-6.3 Astra / GPT)" />
                                </div>
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px', color: claudeApiKey ? '#00ff88' : '#aaa' }}>CLAUDE KEY:</label>
                                    <input type="password" value={claudeApiKey} onChange={(e) => setClaudeApiKey(e.target.value)} className="config-input retro-text" placeholder="sk-ant-... (Leave blank if unused)" />
                                </div>
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px', color: deepseekApiKey ? '#00ff88' : '#aaa' }}>DEEPSEEK KEY:</label>
                                    <input type="password" value={deepseekApiKey} onChange={(e) => setDeepseekApiKey(e.target.value)} className="config-input retro-text" placeholder="sk-... (Ultra low-token cost)" />
                                </div>
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px', color: spliceToken ? '#00ff88' : '#aaa' }}>SPLICE MCP:</label>
                                    <input type="password" value={spliceToken} onChange={(e) => setSpliceToken(e.target.value)} className="config-input retro-text" placeholder="Optional Splice OAuth Token (Auto-scans ~/Splice too!)" />
                                </div>
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px', color: localSamplePath ? '#00ff88' : '#aaa' }}>SPLICE / SAMPLE:</label>
                                    <input
                                        type="text"
                                        value={localSamplePath}
                                        onChange={(e) => setLocalSamplePath(e.target.value)}
                                        className="config-input retro-text"
                                        style={{ flex: 1 }}
                                        placeholder="未設定時は ~/Splice/sounds を自動スキャン"
                                    />
                                    <button
                                        type="button"
                                        className="model-card retro-text"
                                        style={{ padding: '6px 10px', fontSize: '9px', whiteSpace: 'nowrap', background: 'rgba(0, 255, 170, 0.18)', border: '1px solid #00ffaa', color: '#00ffcc' }}
                                        onClick={async () => {
                                            try {
                                                const electron = (window as any).require?.('electron');
                                                if (electron?.ipcRenderer) {
                                                    const picked = await electron.ipcRenderer.invoke('select-directory');
                                                    if (picked) setLocalSamplePath(picked);
                                                }
                                            } catch (err) {
                                                console.error('Folder picker error:', err);
                                            }
                                        }}
                                    >
                                        📁 フォルダ選択
                                    </button>
                                </div>
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px' }}>FREESOUND KEY:</label>
                                    <input type="password" value={freesoundApiKey} onChange={(e) => setFreesoundApiKey(e.target.value)} className="config-input retro-text" placeholder="Optional Freesound API Token" />
                                </div>
                                <div className="config-group" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                    <label className="retro-text label-small" style={{ marginBottom: 0, whiteSpace: 'nowrap', width: '145px' }}>HF TOKEN:</label>
                                    <input type="password" value={hfToken} onChange={(e) => setHfToken(e.target.value)} className="config-input retro-text" placeholder="hf_... (For MuScriptor Audio-to-MIDI)" />
                                </div>

                                <div className="config-group" style={{ marginTop: '10px' }}>
                                    <label className="retro-text label-small" style={{ color: '#ffaa00' }}>LOCAL AI BACKEND ({localOnline ? 'ONLINE' : 'OFFLINE'}):</label>
                                    <div className="model-grid">
                                        <div className={`model-card ${localAiProvider === 'ollama' ? 'active' : ''}`} onClick={() => handleProviderChange('ollama')}>OLLAMA</div>
                                        <div className={`model-card ${localAiProvider === 'lm-studio' ? 'active' : ''}`} onClick={() => handleProviderChange('lm-studio')}>LM STUDIO</div>
                                        <div className={`model-card ${localAiProvider === 'custom' ? 'active' : ''}`} onClick={() => handleProviderChange('custom')}>CUSTOM</div>
                                    </div>
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginTop: '6px' }}>
                                        <input
                                            type="text"
                                            value={localAiBaseUrl}
                                            onChange={(e) => setLocalAiBaseUrl(e.target.value)}
                                            className="config-input retro-text"
                                            style={{ width: '50%' }}
                                            placeholder="http://localhost:11434"
                                        />
                                        <select
                                            className="config-input retro-text"
                                            style={{ width: '50%' }}
                                            value={ollamaModel}
                                            onChange={(e) => setOllamaModel(e.target.value)}
                                        >
                                            <option value={ollamaModel}>{ollamaModel}</option>
                                            {availableModels.filter(m => m !== ollamaModel).map(model => (
                                                <option key={model} value={model}>{model}</option>
                                            ))}
                                        </select>
                                    </div>
                                </div>

                                <div className="config-group">
                                    <label className="retro-text label-small" style={{ color: '#00ff00' }}>AUDIO-TO-MIDI ENGINE (DROP AUDIO):</label>
                                    <div className="model-grid">
                                        <div
                                            className={`model-card ${transcriptionEngine === 'mt3' ? 'active' : ''} ${!availableTranscribers['mt3'] ? 'disabled' : ''}`}
                                            onClick={() => availableTranscribers['mt3'] && setTranscriptionEngine('mt3')}
                                        >
                                            MT3 {availableTranscribers['mt3'] ? '(MULTI)' : '(N/A)'}
                                        </div>
                                        <div
                                            className={`model-card ${transcriptionEngine === 'giantmidi-piano' ? 'active' : ''} ${!availableTranscribers['giantmidi-piano'] ? 'disabled' : ''}`}
                                            onClick={() => availableTranscribers['giantmidi-piano'] && setTranscriptionEngine('giantmidi-piano')}
                                        >
                                            GIANTMIDI {availableTranscribers['giantmidi-piano'] ? '(PIANO)' : '(N/A)'}
                                        </div>
                                        <div
                                            className={`model-card ${transcriptionEngine === 'muscriptor' ? 'active' : ''} ${!availableTranscribers['muscriptor'] ? 'disabled' : ''}`}
                                            onClick={() => availableTranscribers['muscriptor'] && setTranscriptionEngine('muscriptor')}
                                        >
                                            MUSCRIPTOR {availableTranscribers['muscriptor'] ? '(SOTA)' : '(N/A)'}
                                        </div>
                                    </div>
                                </div>

                                <div className="config-group">
                                    <label className="retro-text label-small" style={{ color: '#00ffff' }}>FALLBACK SINGLE ENGINES (VOICE / SAMPLE / MIDI):</label>
                                    <div className="model-grid" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
                                        <div className={`model-card ${voiceEngine === 'local_ollama' ? 'active' : ''}`} onClick={() => setVoiceEngine('local_ollama')}>VOICE: LOCAL</div>
                                        <div className={`model-card ${voiceEngine === 'cloud_gemini' ? 'active' : ''}`} onClick={() => setVoiceEngine('cloud_gemini')}>VOICE: GEMINI</div>
                                        <div className={`model-card ${sampleEngine === 'local_mlx' ? 'active' : ''}`} onClick={() => setSampleEngine('local_mlx')}>SMP: MLX</div>
                                        <div className={`model-card ${sampleEngine === 'cloud_lyria' ? 'active' : ''}`} onClick={() => setSampleEngine('cloud_lyria')}>SMP: LYRIA</div>
                                    </div>
                                </div>

                                <button className="confirm-btn retro-text" onClick={onClose} style={{ marginTop: '10px' }}>
                                    SAVE KEYS & APPLY
                                </button>
                            </div>
                        )}
                    </motion.div>
                </motion.div>
            )}
        </AnimatePresence>
    );
};
