import { useEffect, useRef } from 'react';
import { useAppState } from './useAppState';
import { eventBus, EVENTS } from '../utils/EventBus';
import { initSyncModule } from '../modules/SyncModule';
import type { TeamChatMessage } from '../components/TeamChatPanel';

interface EventSubscriptionsProps {
    isGenerating: boolean;
    setIsGenerating: (val: boolean) => void;
    setProgress: (val: number | ((prev: number) => number)) => void;
    setIsSuccess: (val: boolean) => void;
    setVoiceText: (val: string | null | ((prev: string | null) => string | null)) => void;
    setActiveVoiceMode: (val: string | null) => void;
    setActiveModuleState: (val: string | null) => void;
    teamActiveCars: string[];
    setTeamActiveCars: (cars: string[]) => void;
    setTeamChatMessages: (updater: TeamChatMessage[] | ((prev: TeamChatMessage[]) => TeamChatMessage[])) => void;
    setIsListening: (val: boolean) => void;
    isListening: boolean;
    setLatestSample: (val: any) => void;
    setLatestMidi: (val: any) => void;
    handleDismissSample: () => void;
    handleDismissMidi: () => void;
    toggleBgm: () => void;
    latestSample: any;
    latestMidi: any;
    isMixing: boolean;
    setIsMixing: (val: boolean) => void;
    setIsServerConnected: (val: boolean) => void;
    handleCancelAll: () => void;
}

export const useEventSubscriptions = (props: EventSubscriptionsProps) => {
    const { statusMessage, setBpm, setKey, setStatusMessage, setBgmPlaying, setMidiLearningModule } = useAppState();

    const propsRef = useRef(props);
    propsRef.current = props;

    useEffect(() => {
        let interval: ReturnType<typeof setInterval>;
        if (props.isGenerating) {
            props.setProgress(0);
            interval = setInterval(() => {
                props.setProgress(prev => {
                    if (prev >= 98) return 98;
                    const increment = prev < 50 ? 5 : prev < 80 ? 2 : 0.5;
                    return prev + increment;
                });
            }, 800);
        } else {
            props.setProgress(0);
        }
        return () => clearInterval(interval);
    }, [props.isGenerating]);

    useEffect(() => {
        console.log('[App] Mounting/Initializing listeners...');
        let ws: WebSocket;
        let reconnectTimer: ReturnType<typeof setTimeout>;

        const connectWebSocket = () => {
            ws = new WebSocket('ws://localhost:8002/ws');

            ws.onopen = () => {
                console.log('[App] WebSocket Connected');
                propsRef.current.setIsServerConnected(true);
                if (reconnectTimer) clearTimeout(reconnectTimer);
            };

            ws.onmessage = (event) => {
                const data = JSON.parse(event.data);
                const p = propsRef.current;

                if (data.type === 'BPM') setBpm(data.value);
                if (data.type === 'KEY') setKey(data.value);
                if (data.type === 'TIME') eventBus.emit('SYNC_DATA', { time: data.value });

                if (data.type === 'TEAM_CARS_UPDATE') {
                    const activeCars = Array.isArray(data.cars) ? data.cars : [];
                    p.setTeamActiveCars(activeCars);
                    if (activeCars.length > 0) {
                        p.setIsGenerating(true);
                    } else {
                        p.setActiveModuleState(null);
                    }
                }

                if (data.type === 'TEAM_CHAT_SESSION_START') {
                    p.setTeamChatMessages((prev) => [
                        ...prev.slice(-24),
                        {
                            id: `session_${Date.now()}`,
                            speakerId: 'dog',
                            speakerName: 'SESSION',
                            model: '',
                            text: '',
                            promptHeader: String(data.prompt || ''),
                        },
                    ]);
                }

                if (data.type === 'TEAM_CHAT') {
                    p.setTeamChatMessages((prev) => [
                        ...prev.slice(-30),
                        {
                            id: String(data.id || `msg_${Date.now()}_${Math.random()}`),
                            speakerId: String(data.speakerId || 'dog'),
                            speakerName: String(data.speakerName || 'AI'),
                            icon: data.icon ? String(data.icon) : undefined,
                            model: String(data.model || ''),
                            to: data.to ? String(data.to) : undefined,
                            text: String(data.text || ''),
                            phase: data.phase ? String(data.phase) : undefined,
                        },
                    ]);
                }

                if (data.type === 'AUTO_STOP_TRIGGER') {
                    if (p.isListening) {
                        eventBus.emit(EVENTS.TRIGGER_VOICE);
                    }
                }

                if (data.type === 'VOLUME_UPDATE') {
                    const percentage = Math.min(100, Math.max(0, Math.round(data.volume * 100)));
                    const boosted = Math.min(100, percentage * 2.5);

                    const upperStatus = statusMessage.toUpperCase();
                    const isSystemReady = upperStatus.includes("READY") || upperStatus.includes("COMPLETE") || upperStatus.includes("ERROR") || upperStatus.includes("HUH");
                    const isVoiceListeningState = upperStatus.includes("LISTENING") && !upperStatus.includes("VIBE") && !upperStatus.includes("MIX");
                    if (!p.isListening && !isSystemReady && isVoiceListeningState) {
                        p.setIsListening(true);
                    }
                    eventBus.emit('MIC_VOLUME', boosted);
                }

                if (data.type === 'VOICE_RESULT') {
                    handleVoiceResult(data.text);
                }

                if (data.type === 'STATUS') {
                    setStatusMessage(data.msg);
                    const upperMsg = data.msg.toUpperCase();
                    const isError = upperMsg.includes("ERROR") || upperMsg.includes("FAILED");
                    const isActive = !isError && (
                        upperMsg.includes("LISTENING") || upperMsg.includes("ANALYZING") ||
                        upperMsg.includes("GENERATING") || upperMsg.includes("COMPOSING") ||
                        upperMsg.includes("MLX") || upperMsg.includes("LYRIA") ||
                        upperMsg.includes("TRANSCRIBING") || upperMsg.includes("SCANNING") ||
                        upperMsg.includes("AUDIT") || upperMsg.includes("WORKING") ||
                        upperMsg.includes("PROCESSING") || upperMsg.includes("HEARD") ||
                        upperMsg.includes("EXECUTING") || upperMsg.includes("BUSY") ||
                        upperMsg.includes("CREATING") || upperMsg.includes("LEARNING") ||
                        upperMsg.includes("STRIPPING") || upperMsg.includes("DESIGNING") ||
                        upperMsg.includes("WRITING")
                    );
                    if (isActive) {
                        p.setIsGenerating(true);
                    } else if (upperMsg.includes("READY") || upperMsg.includes("COMPLETE") || upperMsg.includes("ERROR") || upperMsg.includes("HUH")) {
                        if (p.teamActiveCars.length === 0) {
                            p.setIsGenerating(false);
                        }
                        p.setIsListening(false);
                    }
                }

                if (data.type === 'GENERATING_START') {
                    p.setIsListening(false);
                    p.setIsGenerating(true);
                    p.setProgress(0);
                    if (data.module === 'midi') {
                        setStatusMessage(">>> AI MIDI GENERATING...");
                        p.setActiveModuleState('red');
                        p.setActiveVoiceMode('midi');
                    }
                }

                if (data.type === 'PROGRESS_UPDATE') {
                    p.setProgress(data.progress);
                }

                if (data.type === 'SUCCESS') {
                    p.setTeamActiveCars([]);
                    p.setIsGenerating(false);
                    p.setIsListening(false);
                    p.setActiveModuleState(null);
                    p.setActiveVoiceMode(null);
                    p.setIsSuccess(true);
                    setStatusMessage(`>>> ${data.msg || 'SUCCESS'}`);
                    setTimeout(() => {
                        p.setIsSuccess(false);
                        setStatusMessage("SYSTEM READY");
                    }, 3500);
                    setTimeout(() => {
                        p.setVoiceText(prev => prev?.startsWith("🐶") ? null : prev);
                    }, 7500);
                }

                if (data.type === 'SAMPLE_GENERATED') {
                    if (p.latestSample) p.handleDismissSample();
                    if (p.latestMidi) p.handleDismissMidi();

                    setTimeout(() => {
                        const resultObj = {
                            file: `http://localhost:8002${data.file}`,
                            prompt: data.prompt,
                            key: data.key,
                            bpm: data.bpm
                        };

                        if (data.isMidi) {
                            p.setLatestMidi(resultObj);
                        } else {
                            p.setLatestSample(resultObj);
                        }

                        if (p.teamActiveCars.length === 0) {
                            p.setProgress(100);
                            p.setIsGenerating(false);
                            p.setActiveModuleState(null);
                            p.setIsSuccess(true);
                            setStatusMessage(data.isMidi ? "✨ AI MIDI READY" : "✨ AI LOOP READY");
                            setTimeout(() => {
                                p.setIsSuccess(false);
                                setStatusMessage("SYSTEM READY");
                            }, 2500);
                        }
                    }, 300);
                }

                if (data.type === 'TRANSCRIPTION_FINISHED') {
                    p.setIsGenerating(false);
                    p.setIsSuccess(true);
                    p.setActiveModuleState(null);
                    p.setLatestMidi({
                        file: `http://localhost:8002${data.file}`,
                        notes: data.notes
                    });
                    p.setVoiceText(`✨ TRANSCRIBED ${data.notes} NOTES!`);
                    setTimeout(() => {
                        p.setIsSuccess(false);
                        p.setVoiceText(null);
                        setStatusMessage("SYSTEM READY");
                    }, 3500);
                }

                if (data.type === 'DOG_ADVICE') {
                    const teamWorking = p.teamActiveCars.length > 0;
                    const isCheeringOrWorking =
                        teamWorking ||
                        data.advice.includes("お待ち") ||
                        data.advice.includes("生成") ||
                        data.advice.includes("出動") ||
                        data.advice.includes("ファイト") ||
                        data.advice.includes("がんばれ") ||
                        data.advice.includes("学習中");
                    if (!isCheeringOrWorking) {
                        p.setIsGenerating(false);
                        p.setActiveVoiceMode(null);
                        p.setActiveModuleState(null);
                        setStatusMessage('DOG ADVISOR: ANSWERED!');
                    }
                    p.setVoiceText(`🐶 ${data.advice}`);
                    if (!isCheeringOrWorking) {
                        p.setIsSuccess(true);
                    }
                }

                if (data.type === 'MIX_START') {
                    p.setIsMixing(true);
                    p.setIsListening(false);
                    p.setIsGenerating(true);
                    p.setProgress(0);
                    setStatusMessage(">>> AI PRO ENGINEER: ANALYZING SESSION...");
                }

                if (data.type === 'MIX_FINISH') {
                    p.setIsMixing(false);
                    p.setIsGenerating(false);
                    p.setProgress(100);
                    setStatusMessage("ROUGH MIX COMPLETE!");
                    setTimeout(() => {
                        p.setIsSuccess(false);
                        setStatusMessage("SYSTEM READY");
                    }, 3000);
                }

                if (data.type === 'TRANSPORT_PLAY') setBgmPlaying(true);
                if (data.type === 'TRANSPORT_STOP') setBgmPlaying(false);

                if (data.type === 'MIDI_LEARNED') {
                    setMidiLearningModule(null);
                    setStatusMessage(`✨ MIDI ASSIGNED: ${data.note}`);
                    setTimeout(() => setStatusMessage("SYSTEM READY"), 2000);
                }

                if (data.type === 'ERROR') {
                    p.setTeamActiveCars([]);
                    p.setIsGenerating(false);
                    p.setIsListening(false);
                    p.setActiveModuleState(null);
                    p.setActiveVoiceMode(null);
                    setMidiLearningModule(null);
                    setStatusMessage(`❌ ${data.msg}`);
                }
            };

            ws.onclose = () => {
                console.log('[App] WebSocket Disconnected. Retrying in 2s...');
                propsRef.current.setIsServerConnected(false);
                reconnectTimer = setTimeout(connectWebSocket, 2000);
            };
        };

        connectWebSocket();
        const cleanupSync = initSyncModule();

        const handleStatusUpdate = (msg: string) => {
            const p = propsRef.current;
            setStatusMessage(msg);
            const upperMsg = msg.toUpperCase();
            const isActive =
                upperMsg.includes("ANALYZING") ||
                upperMsg.includes("GENERATING") || upperMsg.includes("COMPOSING") ||
                upperMsg.includes("MLX") || upperMsg.includes("LYRIA") ||
                upperMsg.includes("TRANSCRIBING") || upperMsg.includes("SCANNING") ||
                upperMsg.includes("AUDIT") || upperMsg.includes("WORKING") ||
                upperMsg.includes("PROCESSING") || upperMsg.includes("HEARD") ||
                upperMsg.includes("EXECUTING") || upperMsg.includes("BUSY") ||
                upperMsg.includes("CREATING") || upperMsg.includes("LEARNING");
            if (isActive) {
                p.setIsGenerating(true);
            } else if (upperMsg.includes("READY") || upperMsg.includes("COMPLETE") || upperMsg.includes("ERROR") || upperMsg.includes("HUH")) {
                if (p.teamActiveCars.length === 0) {
                    p.setIsGenerating(false);
                }
                p.setIsListening(false);
            }
        };

        const handleVoiceResult = (text: string) => {
            const p = propsRef.current;
            if (!text) return;
            p.setVoiceText(text);
            setTimeout(() => {
                p.setVoiceText(prev => (prev && !prev.includes("🐶")) ? null : prev);
            }, 3000);
        };

        const handleToggleBgm = () => propsRef.current.toggleBgm();

        const handleTriggerVoice = (mode: string) => {
            const p = propsRef.current;
            p.setIsListening(true);
            p.setActiveVoiceMode(mode || 'team');
        };

        const handleVoiceEnd = () => {
            const p = propsRef.current;
            p.setIsListening(false);
            p.setActiveModuleState(null);
        };

        const handleHummingStarted = () => {
            const p = propsRef.current;
            p.setIsListening(true);
            p.setActiveVoiceMode('humming');
        };

        const handleHummingStopped = () => {
            const p = propsRef.current;
            p.setIsListening(false);
            p.setActiveVoiceMode(null);
        };

        const handleCommandComplete = () => {
            const p = propsRef.current;
            if (p.teamActiveCars.length > 0) return;
            const currentStatus = useAppState.getState().statusMessage;
            const upperMsg = currentStatus.toUpperCase();
            const isActive =
                upperMsg.includes("LISTENING") || upperMsg.includes("ANALYZING") ||
                upperMsg.includes("GENERATING") || upperMsg.includes("COMPOSING") ||
                upperMsg.includes("MLX") || upperMsg.includes("LYRIA") ||
                upperMsg.includes("TRANSCRIBING") || upperMsg.includes("SCANNING") ||
                upperMsg.includes("AUDIT") || upperMsg.includes("WORKING") ||
                upperMsg.includes("PROCESSING") || upperMsg.includes("HEARD") ||
                upperMsg.includes("EXECUTING") || upperMsg.includes("BUSY") ||
                upperMsg.includes("CREATING");

            if (!isActive) {
                p.setIsGenerating(false);
                p.setActiveVoiceMode(null);
                p.setActiveModuleState(null);
                setStatusMessage("SYSTEM READY");
            } else {
                p.setActiveVoiceMode(null);
            }
        };

        const handleTriggerCancel = () => {
            propsRef.current.handleCancelAll();
        };

        eventBus.on(EVENTS.STATUS_UPDATE, handleStatusUpdate);
        eventBus.on(EVENTS.VOICE_RESULT, handleVoiceResult);
        eventBus.on(EVENTS.TOGGLE_BGM, handleToggleBgm);
        eventBus.on(EVENTS.TRIGGER_VOICE, handleTriggerVoice);
        eventBus.on(EVENTS.VOICE_END, handleVoiceEnd);
        eventBus.on(EVENTS.HUMMING_STARTED, handleHummingStarted);
        eventBus.on(EVENTS.HUMMING_STOPPED, handleHummingStopped);
        eventBus.on(EVENTS.COMMAND_COMPLETE, handleCommandComplete);
        eventBus.on(EVENTS.TRIGGER_CANCEL, handleTriggerCancel);
        eventBus.on(EVENTS.DOG_ADVICE, (advice: string) => {
            const p = propsRef.current;
            p.setVoiceText(`🐶 ${advice}`);
            p.setIsSuccess(true);
        });

        eventBus.on(EVENTS.TRIGGER_SAMPLE_GEN, () => {
            const p = propsRef.current;
            p.setIsListening(false);
            p.setIsGenerating(true);
            p.setProgress(0);
        });

        return () => {
            if (ws) ws.close();
            if (reconnectTimer) clearTimeout(reconnectTimer);
            cleanupSync();
            eventBus.off(EVENTS.STATUS_UPDATE, handleStatusUpdate);
            eventBus.off(EVENTS.VOICE_RESULT, handleVoiceResult);
            eventBus.off(EVENTS.TOGGLE_BGM, handleToggleBgm);
            eventBus.off(EVENTS.TRIGGER_VOICE, handleTriggerVoice);
            eventBus.off(EVENTS.VOICE_END, handleVoiceEnd);
            eventBus.off(EVENTS.HUMMING_STARTED, handleHummingStarted);
            eventBus.off(EVENTS.HUMMING_STOPPED, handleHummingStopped);
            eventBus.off(EVENTS.COMMAND_COMPLETE, handleCommandComplete);
            eventBus.off(EVENTS.TRIGGER_CANCEL, handleTriggerCancel);
        };
    }, []);
};
