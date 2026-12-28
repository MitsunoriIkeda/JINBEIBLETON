import { create } from 'zustand';
import { persist } from 'zustand/middleware';

export type TeamProvider = 'cloud_openai' | 'cloud_gemini' | 'cloud_claude' | 'cloud_deepseek' | 'local_ollama';

export interface CarAgentConfig {
    provider: TeamProvider;
    model: string;
    role: string;
    enabled: boolean;
}

export type TeamCarsMap = Record<'red' | 'yellow' | 'blue' | 'tractor', CarAgentConfig>;

interface AppState {
    // Session State
    currentBpm: number;
    currentKey: string;
    currentTime: string;
    isMicActive: boolean;
    isBgmPlaying: boolean;
    isFullscreen: boolean;
    statusMessage: string;

    // AI Configuration & API Keys
    geminiApiKey: string;
    openaiApiKey: string;
    claudeApiKey: string;
    deepseekApiKey: string;
    hfToken: string;
    spliceToken: string;

    voiceEngine: 'local_ollama' | 'cloud_gemini' | 'cloud_openai' | 'cloud_claude';
    sampleEngine: 'local_mlx' | 'cloud_lyria';
    transcriptionEngine: 'mt3' | 'giantmidi-piano' | 'muscriptor';
    midiEngine: 'local_ollama' | 'cloud_gemini' | 'cloud_openai' | 'cloud_claude';
    ollamaModel: string;
    localAiProvider: 'ollama' | 'lm-studio' | 'custom';
    localAiBaseUrl: string;
    currentMode: 'team' | 'control' | 'sampler' | 'midi' | 'advisor' | 'learning';

    // Multi-AI Car Team Roster
    teamCars: TeamCarsMap;
    modelCatalogVersion: number;

    // Sample Search Config
    sampleSearchEngineType: 'freesound' | 'local' | 'splice_mcp';
    freesoundApiKey: string;
    localSamplePath: string;

    language: 'ja-JP' | 'en-US';
    micDeviceId: string;

    // MIDI Mapping State
    midiMappings: Record<string, number>;
    midiLearningModule: string | null;

    // Actions
    setLanguage: (lang: 'ja-JP' | 'en-US') => void;
    setBpm: (bpm: number) => void;
    setKey: (key: string) => void;
    setTime: (time: string) => void;
    setMicActive: (active: boolean) => void;
    setBgmPlaying: (playing: boolean) => void;
    setFullscreen: (fullscreen: boolean) => void;
    setStatusMessage: (msg: string) => void;
    setGeminiApiKey: (key: string) => void;
    setOpenaiApiKey: (key: string) => void;
    setClaudeApiKey: (key: string) => void;
    setDeepseekApiKey: (key: string) => void;
    setHfToken: (token: string) => void;
    setSpliceToken: (token: string) => void;
    setVoiceEngine: (engine: 'local_ollama' | 'cloud_gemini' | 'cloud_openai' | 'cloud_claude') => void;
    setSampleEngine: (engine: 'local_mlx' | 'cloud_lyria') => void;
    setTranscriptionEngine: (engine: 'mt3' | 'giantmidi-piano' | 'muscriptor') => void;
    setMidiEngine: (engine: 'local_ollama' | 'cloud_gemini' | 'cloud_openai' | 'cloud_claude') => void;
    setOllamaModel: (model: string) => void;
    setLocalAiProvider: (provider: 'ollama' | 'lm-studio' | 'custom') => void;
    setLocalAiBaseUrl: (url: string) => void;
    setCurrentMode: (mode: 'team' | 'control' | 'sampler' | 'midi' | 'advisor' | 'learning') => void;
    setCarConfig: (carId: 'red' | 'yellow' | 'blue' | 'tractor', patch: Partial<CarAgentConfig>) => void;

    setSampleSearchEngineType: (type: 'freesound' | 'local' | 'splice_mcp') => void;
    setFreesoundApiKey: (key: string) => void;
    setLocalSamplePath: (path: string) => void;
    setMicDeviceId: (id: string) => void;
    setMidiMapping: (moduleId: string, note: number) => void;
    setMidiLearningModule: (moduleId: string | null) => void;
}

const LATEST_MODEL_CATALOG_VERSION = 20261228;

const DEFAULT_TEAM_CARS: TeamCarsMap = {
    red: {
        provider: 'cloud_openai',
        model: 'gpt-6.3-astra',
        role: 'DRUMS & RIFF',
        enabled: true,
    },
    yellow: {
        provider: 'cloud_gemini',
        model: 'gemini-4-neon',
        role: 'CHORDS & ARRANGE',
        enabled: true,
    },
    blue: {
        provider: 'cloud_claude',
        model: 'claude-sonnet-5-6',
        role: 'SYNTH & STRINGS',
        enabled: true,
    },
    tractor: {
        provider: 'local_ollama',
        model: 'gemma4:latest',
        role: 'SAMPLES & LEARN',
        enabled: true,
    },
};

export const useAppState = create<AppState>()(
    persist(
        (set) => ({
            currentBpm: 120,
            currentKey: 'C Major',
            currentTime: '0:00',
            isMicActive: false,
            isBgmPlaying: false,
            isFullscreen: false,
            statusMessage: 'SYSTEM READY',
            geminiApiKey: '',
            openaiApiKey: '',
            claudeApiKey: '',
            deepseekApiKey: '',
            hfToken: '',
            spliceToken: '',
            voiceEngine: 'local_ollama',

            sampleEngine: 'cloud_lyria',
            transcriptionEngine: 'mt3',
            midiEngine: 'cloud_gemini',
            ollamaModel: 'gemma4:latest',
            localAiProvider: 'ollama',
            localAiBaseUrl: 'http://localhost:11434',
            currentMode: 'team',

            teamCars: DEFAULT_TEAM_CARS,
            modelCatalogVersion: LATEST_MODEL_CATALOG_VERSION,

            sampleSearchEngineType: 'freesound',
            freesoundApiKey: '',
            localSamplePath: '',

            midiMappings: {},
            midiLearningModule: null,
            language: 'ja-JP',
            micDeviceId: 'default',

            setLanguage: (lang) => set({ language: lang }),
            setBpm: (bpm) => set({ currentBpm: bpm }),
            setKey: (key) => set({ currentKey: key }),
            setTime: (time) => set({ currentTime: time }),
            setMicActive: (active) => set({ isMicActive: active }),
            setBgmPlaying: (playing) => set({ isBgmPlaying: playing }),
            setFullscreen: (fullscreen) => set({ isFullscreen: fullscreen }),
            setStatusMessage: (msg) => set({ statusMessage: msg }),
            setGeminiApiKey: (key) => set({ geminiApiKey: key }),
            setOpenaiApiKey: (key) => set({ openaiApiKey: key }),
            setClaudeApiKey: (key) => set({ claudeApiKey: key }),
            setDeepseekApiKey: (key) => set({ deepseekApiKey: key }),
            setHfToken: (token) => set({ hfToken: token }),
            setSpliceToken: (token) => set({ spliceToken: token }),
            setVoiceEngine: (engine) => set({ voiceEngine: engine }),

            setSampleEngine: (engine) => set({ sampleEngine: engine }),
            setTranscriptionEngine: (engine) => set({ transcriptionEngine: engine }),
            setMidiEngine: (engine) => set({ midiEngine: engine }),
            setOllamaModel: (model) => set({ ollamaModel: model }),
            setLocalAiProvider: (provider) => set({ localAiProvider: provider }),
            setLocalAiBaseUrl: (url) => set({ localAiBaseUrl: url }),
            setCurrentMode: (mode) => set({ currentMode: mode }),
            setCarConfig: (carId, patch) => set((state) => ({
                teamCars: {
                    ...state.teamCars,
                    [carId]: {
                        ...state.teamCars[carId],
                        ...patch,
                    },
                },
            })),
            setSampleSearchEngineType: (type) => set({ sampleSearchEngineType: type }),
            setFreesoundApiKey: (key) => set({ freesoundApiKey: key }),
            setLocalSamplePath: (path) => set({ localSamplePath: path }),
            setMicDeviceId: (id) => set({ micDeviceId: id }),

            setMidiMapping: (moduleId, note) => set((state) => {
                const newMappings = { ...state.midiMappings };
                Object.keys(newMappings).forEach(key => {
                    if (newMappings[key] === note) {
                        delete newMappings[key];
                    }
                });
                newMappings[moduleId] = note;
                return { midiMappings: newMappings };
            }),
            setMidiLearningModule: (moduleId) => set({ midiLearningModule: moduleId })
        }),
        {
            name: 'cockpit-storage',
            merge: (persistedState: any, currentState) => {
                const merged = { ...currentState, ...(persistedState || {}) };
                const savedVer = Number(persistedState?.modelCatalogVersion || 0);
                if (merged.teamCars) {
                    const fixedCars = { ...merged.teamCars };
                    const legacyModelUpgrades: Record<string, string> = {
                        'gpt-6-3-astra': 'gpt-6.3-astra',
                        'gpt-6-2-astra': 'gpt-6.2-astra',
                        'gpt-4o': 'gpt-6.3-astra',
                        'gpt-4.1': 'gpt-6.3-astra',
                        'gemini-3.5-flash': 'gemini-4-neon',
                        'gemini-3.5-pro': 'gemini-4-neon',
                        'gemini-3-flash-preview': 'gemini-4-neon',
                        'claude-3-5-sonnet-20241022': 'claude-sonnet-5-6',
                        'deepseek-chat': 'deepseek-flash',
                        'deepseek-reasoner': 'deepseek-v4-pro',
                    };
                    (['red', 'yellow', 'blue', 'tractor'] as const).forEach((cid) => {
                        const car = fixedCars[cid];
                        if (!car) return;
                        if (car.model === 'gpt-6-3-astra') {
                            fixedCars[cid] = { ...car, model: 'gpt-6.3-astra' };
                        } else if (savedVer < LATEST_MODEL_CATALOG_VERSION && legacyModelUpgrades[car.model]) {
                            fixedCars[cid] = { ...car, model: legacyModelUpgrades[car.model] };
                        }
                    });
                    merged.teamCars = fixedCars;
                }
                merged.modelCatalogVersion = LATEST_MODEL_CATALOG_VERSION;
                return merged;
            },
            partialize: (state) => ({
                language: state.language,
                geminiApiKey: state.geminiApiKey,
                openaiApiKey: state.openaiApiKey,
                claudeApiKey: state.claudeApiKey,
                deepseekApiKey: state.deepseekApiKey,
                hfToken: state.hfToken,
                spliceToken: state.spliceToken,
                voiceEngine: state.voiceEngine,
                localAiProvider: state.localAiProvider,
                localAiBaseUrl: state.localAiBaseUrl,
                teamCars: state.teamCars,
                modelCatalogVersion: state.modelCatalogVersion,

                sampleEngine: state.sampleEngine,
                transcriptionEngine: state.transcriptionEngine,
                midiEngine: state.midiEngine,
                ollamaModel: state.ollamaModel,
                sampleSearchEngineType: state.sampleSearchEngineType,
                freesoundApiKey: state.freesoundApiKey,
                localSamplePath: state.localSamplePath,
                midiMappings: state.midiMappings,
                micDeviceId: state.micDeviceId,
            }),
        }
    )
);
