import React, { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';

export interface TeamChatMessage {
    id: string;
    speakerId: string;
    speakerName: string;
    icon?: string;
    model: string;
    to?: string;
    text: string;
    phase?: 'kickoff' | 'strategy' | 'compose' | 'qa' | string;
    promptHeader?: string;
}

interface TeamChatPanelProps {
    messages: TeamChatMessage[];
    teamActiveCars: string[];
    onClear: () => void;
}

const SPEAKER_COLORS: Record<string, string> = {
    dog: '#ffd84d',
    red: '#ff5c6c',
    yellow: '#ffee33',
    blue: '#44d4ff',
    tractor: '#ffaa33',
};

const PHASE_BADGES: Record<string, { label: string; bg: string }> = {
    kickoff: { label: '監督', bg: 'rgba(255, 216, 77, 0.22)' },
    listen: { label: '🎧 視聴解析', bg: 'rgba(255, 95, 195, 0.28)' },
    strategy: { label: '作戦会議', bg: 'rgba(255, 238, 51, 0.2)' },
    compose: { label: '制作連携', bg: 'rgba(68, 212, 255, 0.2)' },
    qa: { label: '自己検品', bg: 'rgba(0, 255, 150, 0.24)' },
};

const CAR_SHORT_NAMES: Record<string, string> = {
    red: '🚗 赤い車',
    yellow: '🚕 黄色い車',
    blue: '🚙 青い車',
    tractor: '🚜 トラクター',
};

export const TeamChatPanel: React.FC<TeamChatPanelProps> = ({
    messages,
    teamActiveCars,
    onClear,
}) => {
    const [isCollapsed, setIsCollapsed] = useState(false);
    const scrollRef = useRef<HTMLDivElement | null>(null);

    // Auto-expand whenever a new message arrives while cars are active
    useEffect(() => {
        if (messages.length > 0 && teamActiveCars.length > 0) {
            setIsCollapsed(false);
        }
    }, [messages.length, teamActiveCars.length]);

    // Auto-scroll to newest message
    useEffect(() => {
        if (!isCollapsed && scrollRef.current) {
            scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
        }
    }, [messages, isCollapsed]);

    if (messages.length === 0 && teamActiveCars.length === 0) {
        return null;
    }

    if (isCollapsed) {
        return (
            <motion.button
                initial={{ opacity: 0, y: -8 }}
                animate={{ opacity: 1, y: 0 }}
                onClick={() => setIsCollapsed(false)}
                className="retro-text"
                style={{
                    position: 'absolute',
                    top: '10.8%',
                    left: '3%',
                    zIndex: 1100,
                    background: 'rgba(10, 14, 44, 0.9)',
                    border: '2px solid #44d4ff',
                    borderRadius: '20px',
                    color: '#fff',
                    padding: '7px 14px',
                    fontSize: '10px',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '8px',
                    boxShadow: '0 0 14px rgba(68, 212, 255, 0.45)',
                    pointerEvents: 'auto',
                }}
            >
                <span>💬 AI TEAM TALK ({messages.length})</span>
                {teamActiveCars.length > 0 && (
                    <span style={{ color: '#00ff99' }}>● LIVE</span>
                )}
            </motion.button>
        );
    }

    return (
        <motion.div
            initial={{ opacity: 0, x: -24 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -24 }}
            style={{
                position: 'absolute',
                top: '10.8%',
                left: '3%',
                width: '27.5%',
                maxHeight: '46%',
                zIndex: 1100,
                background: 'rgba(10, 14, 42, 0.88)',
                backdropFilter: 'blur(10px)',
                WebkitBackdropFilter: 'blur(10px)',
                border: '2px solid rgba(68, 212, 255, 0.8)',
                borderRadius: '10px',
                boxShadow: '0 8px 28px rgba(0, 0, 0, 0.65), 0 0 16px rgba(68, 212, 255, 0.25)',
                display: 'flex',
                flexDirection: 'column',
                overflow: 'hidden',
                pointerEvents: 'auto',
            }}
        >
            {/* Header */}
            <div
                style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    padding: '7px 10px',
                    background: 'rgba(0, 0, 0, 0.45)',
                    borderBottom: '1px solid rgba(68, 212, 255, 0.35)',
                }}
            >
                <div style={{ display: 'flex', alignItems: 'center', gap: '7px' }}>
                    <span style={{ fontSize: '13px' }}>💬</span>
                    <span className="retro-text" style={{ fontSize: '9px', color: '#44d4ff', letterSpacing: '0.5px' }}>
                        AI STUDIO TALK
                    </span>
                    {teamActiveCars.length > 0 && (
                        <span
                            className="retro-text"
                            style={{
                                fontSize: '8px',
                                color: '#00ff99',
                                background: 'rgba(0, 255, 153, 0.16)',
                                padding: '2px 6px',
                                borderRadius: '8px',
                            }}
                        >
                            ● LIVE
                        </span>
                    )}
                </div>
                <div style={{ display: 'flex', gap: '6px' }}>
                    <button
                        type="button"
                        onClick={onClear}
                        title="会話ログをクリア"
                        style={{
                            background: 'rgba(255,255,255,0.08)',
                            border: '1px solid rgba(255,255,255,0.2)',
                            borderRadius: '4px',
                            color: '#bbb',
                            fontSize: '10px',
                            padding: '2px 6px',
                            cursor: 'pointer',
                        }}
                    >
                        クリア
                    </button>
                    <button
                        type="button"
                        onClick={() => setIsCollapsed(true)}
                        title="最小化"
                        style={{
                            background: 'rgba(255,255,255,0.08)',
                            border: '1px solid rgba(255,255,255,0.2)',
                            borderRadius: '4px',
                            color: '#fff',
                            fontSize: '10px',
                            padding: '2px 7px',
                            cursor: 'pointer',
                        }}
                    >
                        ー
                    </button>
                </div>
            </div>

            {/* Messages Feed */}
            <div
                ref={scrollRef}
                style={{
                    flex: 1,
                    overflowY: 'auto',
                    padding: '8px 10px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '7px',
                }}
            >
                <AnimatePresence initial={false}>
                    {messages.map((m) => {
                        if (m.promptHeader) {
                            return (
                                <div
                                    key={m.id}
                                    style={{
                                        fontSize: '10.5px',
                                        color: '#99ddff',
                                        textAlign: 'center',
                                        padding: '3px 8px',
                                        background: 'rgba(68, 212, 255, 0.1)',
                                        borderRadius: '6px',
                                        fontFamily: "'Outfit', 'Hiragino Sans', sans-serif",
                                    }}
                                >
                                    🎵 オーダー: 「{m.promptHeader}」
                                </div>
                            );
                        }

                        const accent = SPEAKER_COLORS[m.speakerId] || '#44d4ff';
                        const badge = PHASE_BADGES[m.phase || ''] || null;

                        return (
                            <motion.div
                                key={m.id}
                                initial={{ opacity: 0, y: 8 }}
                                animate={{ opacity: 1, y: 0 }}
                                transition={{ duration: 0.2 }}
                                style={{
                                    background: 'rgba(255, 255, 255, 0.06)',
                                    borderLeft: `3px solid ${accent}`,
                                    borderRadius: '6px',
                                    padding: '6px 8px',
                                }}
                            >
                                <div
                                    style={{
                                        display: 'flex',
                                        flexWrap: 'wrap',
                                        alignItems: 'center',
                                        gap: '5px',
                                        marginBottom: '3px',
                                        fontFamily: "'Outfit', 'Hiragino Sans', sans-serif",
                                    }}
                                >
                                    <span style={{ fontSize: '12px', fontWeight: 700, color: accent }}>
                                        {m.icon || '🤖'} {m.speakerName}
                                    </span>
                                    <span
                                        style={{
                                            fontSize: '9.5px',
                                            color: '#ddd',
                                            background: 'rgba(0, 0, 0, 0.45)',
                                            padding: '1px 5px',
                                            borderRadius: '4px',
                                            fontFamily: 'monospace',
                                        }}
                                    >
                                        {m.model}
                                    </span>
                                    {m.to && (
                                        <span style={{ fontSize: '10px', color: '#9ab' }}>
                                            ➔ {m.to}
                                        </span>
                                    )}
                                    {badge && (
                                        <span
                                            style={{
                                                marginLeft: 'auto',
                                                fontSize: '9.5px',
                                                color: '#fff',
                                                background: badge.bg,
                                                padding: '1px 5px',
                                                borderRadius: '4px',
                                            }}
                                        >
                                            {badge.label}
                                        </span>
                                    )}
                                </div>
                                <div
                                    style={{
                                        fontSize: '12px',
                                        lineHeight: 1.45,
                                        color: '#f3f6ff',
                                        fontFamily: "'Outfit', 'Hiragino Sans', 'Yu Gothic', sans-serif",
                                        whiteSpace: 'pre-wrap',
                                    }}
                                >
                                    {m.text}
                                </div>
                            </motion.div>
                        );
                    })}
                </AnimatePresence>
            </div>

            {/* Active Thinking Footer */}
            {teamActiveCars.length > 0 && (
                <div
                    style={{
                        padding: '5px 10px',
                        background: 'rgba(0, 255, 153, 0.1)',
                        borderTop: '1px solid rgba(0, 255, 153, 0.25)',
                        fontSize: '11px',
                        color: '#88ffcc',
                        fontFamily: "'Outfit', 'Hiragino Sans', sans-serif",
                        display: 'flex',
                        alignItems: 'center',
                        gap: '6px',
                    }}
                >
                    <span>⚡ 稼働中:</span>
                    <span>
                        {teamActiveCars.map((c) => CAR_SHORT_NAMES[c] || c).join(' ・ ')}
                    </span>
                </div>
            )}
        </motion.div>
    );
};
