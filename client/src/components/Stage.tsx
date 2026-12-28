declare const require: any;
import React, { useState, useRef } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { eventBus, EVENTS } from '../utils/EventBus';
import { useAppState } from '../hooks/useAppState';
import type { CarAgentConfig } from '../hooks/useAppState';

interface StageProps {
    voiceText: string | null;
    setVoiceText: (val: string | null) => void;
    setIsSuccess: (val: boolean) => void;
    activeModule: string | null;
    teamActiveCars: string[];
    isListening: boolean;
    isGenerating: boolean;
    isMixing: boolean;
    activeVoiceMode: string | null;
    latestSample: any;
    latestMidi: any;
    isPoofing: boolean;
    isPreviewPlaying: boolean;
    setIsPreviewPlaying: (val: boolean) => void;
    previewAudioRef: React.RefObject<HTMLAudioElement | null>;
    activateModule: (id: string) => void;
    triggerShortVibration: (id: string, durationMs?: number) => void;
    isBgmPlaying: boolean;
    toggleBgm: () => void;
    currentBpm: number;
    handleCancelAll: () => void;
    onOpenConfig: () => void;
    onOpenCarConfig: (carId: 'red' | 'yellow' | 'blue' | 'tractor') => void;
}

export const Stage: React.FC<StageProps> = ({
    activeModule, teamActiveCars, isListening, isGenerating: _isGenerating, isMixing,
    latestSample, latestMidi, isPoofing,
    isPreviewPlaying, setIsPreviewPlaying, previewAudioRef,
    activateModule, triggerShortVibration,
    isBgmPlaying, toggleBgm, currentBpm,
    handleCancelAll, onOpenConfig, onOpenCarConfig
}) => {
    const {
        setCurrentMode,
        midiLearningModule,
        setMidiLearningModule,
        setStatusMessage,
        teamCars,
        geminiApiKey,
        openaiApiKey,
        claudeApiKey,
        deepseekApiKey,
    } = useAppState();
    const [hoveredModule, setHoveredModule] = useState<string | null>(null);
    const [pressingModule, setPressingModule] = useState<string | null>(null);

    const isCarReady = (cfg: CarAgentConfig) => {
        if (!cfg || !cfg.enabled) return false;
        if (cfg.provider === 'cloud_gemini') return Boolean(geminiApiKey.trim());
        if (cfg.provider === 'cloud_openai') return Boolean(openaiApiKey.trim());
        if (cfg.provider === 'cloud_claude') return Boolean(claudeApiKey.trim());
        if (cfg.provider === 'cloud_deepseek') return Boolean(deepseekApiKey.trim());
        if (cfg.provider === 'local_ollama') return true;
        return false;
    };

    const formatCarLabel = (prefix: string, carId: 'red' | 'yellow' | 'blue' | 'tractor') => {
        const cfg = teamCars[carId];
        if (!cfg) return prefix;
        const ready = isCarReady(cfg);
        const working = teamActiveCars.includes(carId);
        const stateTag = working ? '🔥 WORKING!' : (ready ? '🟢 READY' : '⚪ NO KEY');
        return `${prefix}: ${cfg.model.toUpperCase()} [${stateTag}]`;
    };

    const MODULE_LABELS: Record<string, string> = {
        'title': isListening ? '🎙 LISTENING... (CLICK TO EXECUTE)' : '🎙 MAIN MIC (COMMAND JINBEI & AI TEAM)',
        'red': formatCarLabel('🚗 RED AI', 'red'),
        'yellow': formatCarLabel('🚕 YELLOW AI', 'yellow'),
        'blue': formatCarLabel('🚙 BLUE AI', 'blue'),
        'tractor': formatCarLabel('🚜 TRACTOR AI', 'tractor'),
        'green': '⚙️ TEAM & API CONFIG',
        'fast': '🎹 CHORD-TO-MELODY',
        'pink': '🛑 CANCEL ALL',
        'p-green': '🔄 ABLETON SYNC',
        'dog': '🐶 JINBEI COMMANDER & ADVISOR',
        'sign': '⛶ FULLSCREEN',
        'cassette': '▶️ PREVIEW / DRAG LOOP',
        'midi-key': '🎹 DOWNLOAD / DRAG MIDI',
    };

    const MODULE_POSITIONS: Record<string, { top: string, left: string }> = {
        'title': { top: '24%', left: '34%' },
        'yellow': { top: '56%', left: '16%' },
        'red': { top: '56%', left: '63%' },
        'blue': { top: '56%', left: '42%' },
        'green': { top: '44%', left: '31.2%' },
        'fast': { top: '50%', left: '75%' },
        'tractor': { top: '41%', left: '9%' },
        'pink': { top: '18%', left: '80%' },
        'p-green': { top: '17%', left: '14%' },
        'dog': { top: '54%', left: '68%' },
        'sign': { top: '42%', left: '72%' },
        'cassette': { top: '48%', left: '33%' },
        'midi-key': { top: '48%', left: '48%' }
    };

    const pressTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const longPressFired = useRef(false);

    const handlePointerDown = (moduleId: string) => {
        longPressFired.current = false;
        setPressingModule(moduleId);
        if (pressTimerRef.current) clearTimeout(pressTimerRef.current);
        pressTimerRef.current = setTimeout(() => {
            longPressFired.current = true;
            setMidiLearningModule(moduleId);
            setPressingModule(null);
            if (navigator.vibrate) navigator.vibrate([100, 50, 100]);
        }, 2000);
    };

    const handlePointerUp = (moduleId: string, onClick: () => void) => {
        if (pressTimerRef.current) {
            clearTimeout(pressTimerRef.current);
            pressTimerRef.current = null;
        }
        setPressingModule(null);
        if (!longPressFired.current && midiLearningModule !== moduleId) {
            onClick();
        }
    };

    const handlePointerLeave = () => {
        if (pressTimerRef.current) {
            clearTimeout(pressTimerRef.current);
            pressTimerRef.current = null;
        }
        setPressingModule(null);
        setHoveredModule(null);
    };

    const bgmBeatDuration = 60 / 160;
    const mixBeatDuration = 60 / currentBpm;
    const currentDuration = isMixing ? (mixBeatDuration * 2) : (bgmBeatDuration * 2);

    // Working AI cars vibrate & glow strictly when they are actively working!
    const getModuleClass = (id: string, baseClass: string = '') => {
        const isCarWorking = teamActiveCars.includes(id);
        let cls = `full-layer no-click hover-expand ${baseClass}`;
        if (activeModule === id || isCarWorking || (id === 'tractor' && isMixing)) {
            cls += ' vibrate-engine';
        }
        if (isCarWorking) {
            cls += ' generating-glow';
        }
        if (pressingModule === id) cls += ' midi-learning-press';
        if (midiLearningModule === id) cls += ' midi-learning-active';
        return cls;
    };

    const glitterProps = {
        opacity: [1, 0.4, 1, 0.2, 0.9, 1],
        scale: [1, 1.03, 0.98, 1.02, 1]
    };
    const blinkProps = { opacity: [1, 0.4, 1] };

    const getModuleStyle = (id: string, baseZ: number) => {
        const isHovered = hoveredModule === id;
        return {
            zIndex: isHovered ? 85 : baseZ,
            transform: isHovered ? 'scale(1.03)' : 'scale(1)',
            filter: isHovered ? 'brightness(1.5)' : 'brightness(1)',
            willChange: 'transform'
        };
    };

    const handleDragStart = (e: React.DragEvent, filePath: string) => {
        e.preventDefault();
        if ((window as any).require) {
            try {
                const { ipcRenderer } = (window as any).require('electron');
                ipcRenderer.send('ondragstart', filePath);
            } catch (err) {
                console.error("Native drag start failed:", err);
            }
        }
    };

    const isJinbeiCheering = teamActiveCars.length > 0;

    return (
        <>
            {/* --- FLOATING LABELS --- */}
            <AnimatePresence>
                {hoveredModule && MODULE_LABELS[hoveredModule] && MODULE_POSITIONS[hoveredModule] && (
                    <motion.div 
                        className="floating-label"
                        initial={{ opacity: 0, scale: 0.9 }}
                        animate={{ opacity: 1, scale: 1 }}
                        exit={{ opacity: 0, scale: 0.9 }}
                        style={{ 
                            top: MODULE_POSITIONS[hoveredModule].top, 
                            left: MODULE_POSITIONS[hoveredModule].left 
                        }}
                    >
                        {MODULE_LABELS[hoveredModule]}
                    </motion.div>
                )}
            </AnimatePresence>

            <img 
                src="./assets/bg-2.png" 
                className="full-layer" 
                style={{ zIndex: 1, pointerEvents: midiLearningModule ? 'auto' : 'none' }} 
                alt="Background" 
                onClick={() => {
                    if (midiLearningModule) {
                        setMidiLearningModule(null);
                        setCurrentMode('team');
                        setStatusMessage("LEARNING CANCELLED");
                    }
                }}
            />

            {/* --- CASSETTE PREVIEW / DRAG --- */}
            <AnimatePresence>
                {latestSample && (
                    <motion.div 
                        className={`sample-slot ${isPoofing ? 'poof-dismissing' : ''}`}
                        initial={{ scale: 0, opacity: 0 }}
                        animate={{ scale: 1, opacity: 1 }}
                        exit={{ scale: 0, opacity: 0 }}
                    >
                        <motion.img 
                            src="./assets/cassette.png" 
                            className={`cassette-hero ${isPreviewPlaying ? 'shiver-active' : ''} ${hoveredModule === 'cassette' ? 'cassette-hovered' : ''}`}
                            alt="Cassette Tape"
                        />
                        <div 
                            className="cassette-hitbox"
                            draggable="true"
                            onDragStart={(e) => handleDragStart(e, latestSample.file)}
                            onMouseEnter={(e) => {
                                e.stopPropagation();
                                setHoveredModule('cassette');
                            }}
                            onMouseLeave={() => setHoveredModule(null)}
                            onClick={(e) => {
                                e.stopPropagation();
                                if (previewAudioRef.current) {
                                    if (isPreviewPlaying) {
                                        previewAudioRef.current.pause();
                                        setIsPreviewPlaying(false);
                                    } else {
                                        previewAudioRef.current.currentTime = 0;
                                        previewAudioRef.current.play();
                                        setIsPreviewPlaying(true);
                                    }
                                }
                            }}
                        />
                        <audio ref={previewAudioRef} src={latestSample.file} onEnded={() => setIsPreviewPlaying(false)} />
                    </motion.div>
                )}
            </AnimatePresence>

            {/* --- MIDI RESULT ICON --- */}
            <AnimatePresence>
                {latestMidi && (
                    <motion.div 
                        className="midi-slot"
                        initial={{ scale: 0, opacity: 0 }}
                        animate={{ scale: 1, opacity: 1 }}
                        exit={{ scale: 0, opacity: 0 }}
                    >
                        <div className="midi-download-row">
                            <div 
                                className="midi-hitbox"
                                draggable="true"
                                onDragStart={(e) => handleDragStart(e, latestMidi.file)}
                                onClick={() => {
                                    const link = document.createElement('a');
                                    link.href = latestMidi.file;
                                    link.download = `jinbei_${Date.now()}.mid`;
                                    link.click();
                                }}
                                onMouseEnter={() => setHoveredModule('midi-key')}
                                onMouseLeave={() => setHoveredModule(null)}
                            />
                            <img 
                                src="./assets/midi-key.png" 
                                className={`midi-icon-hero ${hoveredModule === 'midi-key' ? 'midi-hero-hovered' : ''}`} 
                                alt="MIDI Key"
                            />
                        </div>
                    </motion.div>
                )}
            </AnimatePresence>

            {/* --- AI TEAM VEHICLES (Vibrate individually when working!) --- */}
            <motion.img src="./assets/car-yellow.png" className={getModuleClass('yellow')} style={getModuleStyle('yellow', 21)} />
            <motion.img src="./assets/car-red.png" className={getModuleClass('red')} style={getModuleStyle('red', 22)} />
            <motion.img src="./assets/car-blue.png" className={getModuleClass('blue')} style={getModuleStyle('blue', 23)} />
            <motion.img src="./assets/car-green.png" className={getModuleClass('green')} style={getModuleStyle('green', 24)} />
            <motion.img src="./assets/tractor.png" className={getModuleClass('tractor')} style={getModuleStyle('tractor', 25)} />

            <motion.img src="./assets/signboard-yellow.png" className={getModuleClass('sign')} style={getModuleStyle('sign', 26)} />

            {/* --- TOP 'エイブルトン' BUTTON = UNIFIED MAIN MIC --- */}
            <motion.img
                src="./assets/title.png"
                className={getModuleClass('title', isListening ? 'mic-active generating-glow' : '')}
                alt="Main Mic Title"
                style={getModuleStyle('title', 20)}
            />

            <motion.img src="./assets/plane-pink.png" className={getModuleClass('pink')} style={getModuleStyle('pink', 30)} animate={{ y: [0, -10, 0] }} transition={{ duration: 4.5, repeat: Infinity, ease: "easeInOut" }} />
            <motion.img src="./assets/plane-green.png" className={getModuleClass('p-green')} style={getModuleStyle('p-green', 31)} animate={{ y: [0, -5, 0] }} transition={{ duration: 4, repeat: Infinity, ease: "easeInOut" }} />
            
            {/* --- JINBEI (COMMANDER & CHEERLEADER) --- */}
            <motion.img 
                key={isJinbeiCheering ? 'dog-cheering' : (isMixing ? `dog-mix-${currentBpm}` : `dog-bgm`)}
                src="./assets/dog.png" 
                className={getModuleClass('dog')} 
                style={{ ...getModuleStyle('dog', 85), transformOrigin: 'calc(76.5% - 20px) 67.5%' }} 
                animate={(isBgmPlaying || isJinbeiCheering) ? { 
                    rotate: isJinbeiCheering ? [-11, 11, -11] : (isMixing ? [-12, 12, -12] : [-8, 8, -8]),
                    scaleY: [1, 1.07, 1],
                    y: isJinbeiCheering ? [0, -11, 0] : [0, -8, 0]
                } : { rotate: 0, scaleY: 1, y: 0 }}
                transition={(isBgmPlaying || isJinbeiCheering) ? { 
                    duration: isJinbeiCheering ? 0.45 : currentDuration, 
                    repeat: Infinity, 
                    ease: "easeInOut" 
                } : { duration: 0.5 }} 
            />

            <motion.img 
                key={isMixing ? `start-mix-${currentBpm}` : `start-bgm`}
                src="./assets/start.png" 
                className="full-layer no-click" 
                style={getModuleStyle('start', 60)} 
                animate={isBgmPlaying ? glitterProps : blinkProps} 
                transition={{ 
                    duration: isBgmPlaying ? (isMixing ? mixBeatDuration / 2 : bgmBeatDuration / 2) : 1.5, 
                    repeat: Infinity, 
                    ease: isBgmPlaying ? "linear" : "easeInOut" 
                }} 
            />
            <motion.img src="./assets/car-fast.png" className={getModuleClass('fast')} style={getModuleStyle('fast', 80)} />

            {/* --- PRECISION HITBOXES --- */}
            {/* Cars open AI Team Config focused on that vehicle so user can inspect/swap AI models */}
            <div className="hitbox hitbox-yellow" 
                onMouseEnter={() => setHoveredModule('yellow')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('yellow')}
                onPointerUp={() => handlePointerUp('yellow', () => {
                    triggerShortVibration('yellow', 220);
                    onOpenCarConfig('yellow');
                })}></div>
            
            <div className="hitbox hitbox-red" 
                onMouseEnter={() => setHoveredModule('red')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('red')}
                onPointerUp={() => handlePointerUp('red', () => {
                    triggerShortVibration('red', 220);
                    onOpenCarConfig('red');
                })}></div>
            
            <div className="hitbox hitbox-blue" 
                onMouseEnter={() => setHoveredModule('blue')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('blue')}
                onPointerUp={() => handlePointerUp('blue', () => {
                    triggerShortVibration('blue', 220);
                    onOpenCarConfig('blue');
                })}></div>

            <div className="hitbox hitbox-green" 
                onMouseEnter={() => setHoveredModule('green')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('green')}
                onPointerUp={() => handlePointerUp('green', () => { 
                    triggerShortVibration('green', 200);
                    onOpenConfig(); 
                })}></div>

            <div className="hitbox hitbox-fast" 
                onMouseEnter={() => setHoveredModule('fast')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('fast')}
                onPointerUp={() => handlePointerUp('fast', () => { activateModule('fast'); eventBus.emit(EVENTS.TRIGGER_CHORD_MELODY); })}></div>

            <div className="hitbox hitbox-tractor" 
                onMouseEnter={() => setHoveredModule('tractor')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('tractor')}
                onPointerUp={() => handlePointerUp('tractor', () => { 
                    triggerShortVibration('tractor', 220);
                    onOpenCarConfig('tractor');
                })}></div>
            
            <div className="hitbox hitbox-plane-pink" 
                onMouseEnter={() => setHoveredModule('pink')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('pink')}
                onPointerUp={() => handlePointerUp('pink', () => { 
                    triggerShortVibration('pink', 200);
                    handleCancelAll(); 
                })}></div>
            
            <div className="hitbox hitbox-plane-green" 
                onMouseEnter={() => setHoveredModule('p-green')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('p-green')}
                onPointerUp={() => handlePointerUp('p-green', () => { triggerShortVibration('p-green'); eventBus.emit(EVENTS.TRIGGER_SYNC); })}></div>
            
            <div className="hitbox hitbox-dog" 
                onMouseEnter={() => setHoveredModule('dog')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('dog')}
                onPointerUp={() => handlePointerUp('dog', () => { 
                    setCurrentMode('advisor');
                    activateModule('dog'); 
                    eventBus.emit(EVENTS.TRIGGER_VOICE, 'advisor'); 
                })}></div>
            
            {/* UNIFIED TOP 'エイブルトン' BUTTON -> GLOBAL MAIN MIC FOR JINBEI & AI TEAM */}
            <div className="hitbox hitbox-title" 
                onMouseEnter={() => setHoveredModule('title')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('title')}
                onPointerUp={() => handlePointerUp('title', () => {
                    setCurrentMode('team');
                    activateModule('title');
                    eventBus.emit(EVENTS.TRIGGER_VOICE, 'team');
                })}></div>
            
            <div className="hitbox hitbox-sign-yellow" 
                onMouseEnter={() => setHoveredModule('sign')} 
                onPointerLeave={handlePointerLeave} 
                onPointerDown={() => handlePointerDown('sign')}
                onPointerUp={() => handlePointerUp('sign', () => { 
                    triggerShortVibration('sign'); 
                    if ((window as any).require) {
                        try {
                            const { ipcRenderer } = (window as any).require('electron');
                            ipcRenderer.send('toggle-fullscreen');
                        } catch (err) {
                            console.error("Native fullscreen toggle failed:", err);
                        }
                    } else {
                        if (!document.fullscreenElement) {
                            document.documentElement.requestFullscreen().catch(() => {});
                        } else {
                            document.exitFullscreen().catch(() => {});
                        }
                    }
                })}></div>

            <div className="start-hitbox" onMouseEnter={() => setHoveredModule('start')} onMouseLeave={() => setHoveredModule(null)} onClick={toggleBgm}></div>
        </>
    );
};
