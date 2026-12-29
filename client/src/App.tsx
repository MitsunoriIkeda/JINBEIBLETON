import React, { useState, useRef, useEffect } from 'react';
import { useAppState } from './hooks/useAppState';
import { useAudioTranscription } from './hooks/useAudioTranscription';
import { useEventSubscriptions } from './hooks/useEventSubscriptions';
import { useMidi } from './hooks/useMidi';
import { motion, AnimatePresence } from 'framer-motion';
import { eventBus, EVENTS } from './utils/EventBus';

// Initialize all modules to start listening to the EventBus
import './modules/ControlModules';
import './modules/VoiceControlModule';
import './modules/HummingModule';
import './modules/SoundPaletteModule';
import './modules/UtilityModules';

import { ConfigModal } from './components/ConfigModal';
import { UpdateNotifier } from './components/UpdateNotifier';

import { Console } from './components/Console';
import { DropZoneOverlay } from './components/DropZoneOverlay';
import { Stage } from './components/Stage';
import { TeamChatPanel } from './components/TeamChatPanel';
import type { TeamChatMessage } from './components/TeamChatPanel';

import './App.css';

const App: React.FC = () => {
    const { 
        currentBpm, currentKey,
        isBgmPlaying,
        sampleEngine,
        setBgmPlaying,
        setStatusMessage
    } = useAppState();

    useMidi(); // Initialize Global MIDI Listener

    const [isListening, setIsListening] = useState(false);
    const [activeVoiceMode, setActiveVoiceMode] = useState<string | null>(null);
    const [isGenerating, setIsGenerating] = useState(false);
    const [progress, setProgress] = useState(0);
    const [latestSample, setLatestSample] = useState<{file: string, prompt: string, key: string, bpm: number} | null>(null);
    const [activeModule, setActiveModuleState] = useState<string | null>(null);
    const [teamActiveCars, setTeamActiveCars] = useState<string[]>([]);
    const [teamChatMessages, setTeamChatMessages] = useState<TeamChatMessage[]>([]);
    const [voiceText, setVoiceText] = useState<string | null>(null);
    const [isConfigOpen, setConfigOpen] = useState(false);
    const [focusedConfigCar, setFocusedConfigCar] = useState<'red' | 'yellow' | 'blue' | 'tractor' | null>(null);
    const [isSuccess, setIsSuccess] = useState(false);
    const [isPoofing, setIsPoofing] = useState(false); 
    const [isMixing, setIsMixing] = useState(false);
    const [isServerConnected, setIsServerConnected] = useState(true);
    
    const audioRef = useRef<HTMLAudioElement | null>(null);
    const previewAudioRef = useRef<HTMLAudioElement | null>(null);
    const [isPreviewPlaying, setIsPreviewPlaying] = useState(false);

    // Dismiss the latest sample with a 'poof'
    const handleDismissSample = React.useCallback(() => {
        if (!latestSample) return;
        setIsPoofing(true);
        setTimeout(() => {
            setLatestSample(null);
            setIsPoofing(false);
            if (previewAudioRef.current) previewAudioRef.current.pause();
            setIsPreviewPlaying(false);
        }, 500); 
    }, [latestSample]);

    const [latestMidi, setLatestMidi] = useState<{file: string, notes: number} | null>(null);

    const handleDismissMidi = React.useCallback(() => {
        setLatestMidi(null);
    }, []);

    const activateModule = React.useCallback((id: string) => {
        setActiveModuleState(prev => prev === id ? null : id); 
    }, []);

    const triggerShortVibration = React.useCallback((id: string, durationMs: number = 300) => {
        setActiveModuleState(id);
        setTimeout(() => setActiveModuleState(prev => prev === id ? null : prev), durationMs);
    }, []);

    const { isDragging, handleDragOver, handleDragLeave, handleDrop } = useAudioTranscription(setIsGenerating);

    useEffect(() => {
        const handleStart = () => {
            if (audioRef.current && isBgmPlaying) {
                audioRef.current.play().catch(e => console.log("Autoplay prevented:", e));
            }
        };
        const handleSetActiveModule = (id: string) => activateModule(id);
        
        eventBus.on(EVENTS.APP_STARTED, handleStart);
        eventBus.on(EVENTS.SET_ACTIVE_MODULE, handleSetActiveModule);

        return () => {
            eventBus.off(EVENTS.APP_STARTED, handleStart);
            eventBus.off(EVENTS.SET_ACTIVE_MODULE, handleSetActiveModule);
        };
    }, [isBgmPlaying, activateModule]);

    const toggleBgm = React.useCallback(() => {
        const nextState = !isBgmPlaying;
        setBgmPlaying(nextState);
        if (audioRef.current) {
            if (nextState) {
                audioRef.current.currentTime = 0;
                audioRef.current.play().catch(e => console.error("❌ [BGM] Playback failed:", e));
            } else {
                audioRef.current.pause();
            }
        }
        let statusText = nextState ? "BGM ON" : "BGM OFF";
        if (isGenerating) {
            statusText = sampleEngine === 'cloud_lyria' 
              ? '>>> GEMINI LYRIA IS COMPOSING...' 
              : '>>> AI TEAM IS WORKING...';
        } else if (isListening) {
            statusText = '🐶 JINBEI LISTENING...';
        }
        setStatusMessage(statusText);
    }, [isBgmPlaying, setBgmPlaying, isGenerating, sampleEngine, isListening, setStatusMessage]);

    const handleCancelAll = React.useCallback(() => {
        setIsGenerating(false);
        setIsListening(false);
        setStatusMessage("SYSTEM READY");
        setProgress(0);
        setActiveModuleState(null);
        setTeamActiveCars([]);
        setVoiceText(null);
        setIsSuccess(false);
        handleDismissSample();
        handleDismissMidi();
        if (navigator.vibrate) navigator.vibrate([50, 30, 50]);
        console.log("🛑 [SYSTEM] EMERGENCY CANCEL TRIGGERED");
    }, [setStatusMessage, handleDismissSample, handleDismissMidi]);

    useEventSubscriptions({
        isGenerating, setIsGenerating,
        setProgress, setIsSuccess, setVoiceText,
        setActiveVoiceMode, setActiveModuleState,
        teamActiveCars, setTeamActiveCars,
        setTeamChatMessages,
        setIsListening, isListening,
        setLatestSample, setLatestMidi,
        handleDismissSample, handleDismissMidi,
        toggleBgm, latestSample, latestMidi,
        isMixing, setIsMixing,
        setIsServerConnected,
        handleCancelAll
    });

    return (
        <div 
            className="app-viewport"
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
        >
            {/* --- SERVER DISCONNECTED OVERLAY --- */}
            <AnimatePresence>
                {!isServerConnected && (
                    <motion.div 
                        className="server-disconnected-overlay"
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0 }}
                    >
                        <div className="reconnect-content retro-text">
                            <div className="reconnect-spinner"></div>
                            <span>OFFLINE: RECONNECTING TO CORE...</span>
                            <p className="reconnect-subtext">Ensure Python Server (8002) is running</p>
                        </div>
                    </motion.div>
                )}
            </AnimatePresence>

            <div className="stage-container">
                <div className="window-drag-bar" />
                <img src="./assets/bg-2.png" className="full-layer no-click" alt="Background" />

                <Stage 
                    voiceText={voiceText} setVoiceText={setVoiceText} setIsSuccess={setIsSuccess}
                    activeModule={activeModule} teamActiveCars={teamActiveCars}
                    isListening={isListening} activeVoiceMode={activeVoiceMode}
                    isGenerating={isGenerating} isMixing={isMixing}
                    latestSample={latestSample} latestMidi={latestMidi} isPoofing={isPoofing}
                    isPreviewPlaying={isPreviewPlaying} setIsPreviewPlaying={setIsPreviewPlaying} previewAudioRef={previewAudioRef}
                    activateModule={activateModule} triggerShortVibration={triggerShortVibration}
                    isBgmPlaying={isBgmPlaying} toggleBgm={toggleBgm} currentBpm={currentBpm}
                    handleCancelAll={handleCancelAll}
                    onOpenConfig={() => { setFocusedConfigCar(null); setConfigOpen(true); }}
                    onOpenCarConfig={(carId) => { setFocusedConfigCar(carId); setConfigOpen(true); }}
                />

                <DropZoneOverlay isDragging={isDragging} />

                <ConfigModal
                    isOpen={isConfigOpen}
                    focusedCar={focusedConfigCar}
                    onClose={() => { setConfigOpen(false); setFocusedConfigCar(null); }}
                />

                <UpdateNotifier />

                <audio ref={audioRef} src="./assets/bgm.mp3" loop />

                <div className="header-left">
                    <div className="status-item"><div className="label-small retro-text">BPM</div><div className="value-pnm retro-text">{currentBpm}</div></div>
                    <div className="status-item"><div className="label-small retro-text">KEY</div><div className="value-pnm retro-text">{currentKey}</div></div>
                </div>

                {/* --- LIVE AI-TO-AI STUDIO CONVERSATION FEED --- */}
                <TeamChatPanel
                    messages={teamChatMessages}
                    teamActiveCars={teamActiveCars}
                    onClear={() => setTeamChatMessages([])}
                />

                {/* --- STATUS CONSOLE --- */}
                <Console 
                    isListening={isListening}
                    isGenerating={isGenerating} setIsGenerating={setIsGenerating}
                    activeModule={activeModule} setActiveModuleState={setActiveModuleState}
                    isSuccess={isSuccess} setIsSuccess={setIsSuccess}
                    progress={progress} setProgress={setProgress}
                    setVoiceText={setVoiceText}
                    setActiveVoiceMode={setActiveVoiceMode}
                />

                {/* --- GLOBAL SPEECH BUBBLE (JINBEI COMMANDER & CHEERLEADER) --- */}
                <AnimatePresence>
                    {voiceText && (
                        <motion.div 
                            className="forced-speech-bubble-container"
                            style={{
                                position: 'fixed',
                                left: '30%',
                                top: '35%', 
                                transform: 'translate(-50%, -50%)',
                                zIndex: 9999999,
                                pointerEvents: 'none'
                            }}
                            initial={{ opacity: 0, scale: 0.85 }}
                            animate={{ opacity: 1, scale: 1 }}
                            exit={{ opacity: 0, scale: 0.85 }}
                        >
                            <div
                                className="speech-bubble"
                                style={{
                                    background: 'white',
                                    color: '#222',
                                    pointerEvents: 'auto',
                                    border: '4px solid #fff',
                                    maxWidth: '38vw',
                                    whiteSpace: 'pre-wrap',
                                    cursor: 'pointer'
                                }}
                                onClick={() => setVoiceText(null)}
                                title="Click to dismiss"
                            >
                                {voiceText}
                            </div>
                        </motion.div>
                    )}
                </AnimatePresence>
            </div>
        </div>
    );
};

export default App;
