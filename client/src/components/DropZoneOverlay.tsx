import React from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useAppState } from '../hooks/useAppState';

interface DropZoneOverlayProps {
    isDragging: boolean;
}

export const DropZoneOverlay: React.FC<DropZoneOverlayProps> = ({ isDragging }) => {
    const { transcriptionEngine } = useAppState();

    return (
        <AnimatePresence>
            {isDragging && (
                <motion.div 
                    className="drop-zone-overlay"
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    exit={{ opacity: 0 }}
                >
                    <img
                        src="./assets/dog.png"
                        style={{
                            width: '15vw',
                            filter: transcriptionEngine === 'mt3'
                                ? 'hue-rotate(280deg) brightness(1.5)'
                                : transcriptionEngine === 'muscriptor'
                                    ? 'hue-rotate(120deg) brightness(1.3)'
                                    : 'hue-rotate(180deg)'
                        }}
                        className="floating"
                        alt="Drag Dog"
                    />
                    <h2 className="retro-text" style={{ textAlign: 'center', lineHeight: 1.6 }}>
                        DROP .ALS TO LEARN YOUR STYLE<br />
                        OR AUDIO FOR {transcriptionEngine.toUpperCase()} MIDI
                    </h2>
                    <p className="retro-text label-small" style={{ color: '#ffdd44', marginTop: '10px' }}>
                        {">>>"} .ALS SESSION = 0-TOKEN PRODUCER HABIT LEARNING
                    </p>
                    {transcriptionEngine === 'mt3' && <p className="retro-text label-small" style={{ color: '#ff00ff', marginTop: '6px' }}>{">>>"} AUDIO-TO-MIDI: PRECISION MODE (MT3)</p>}
                    {transcriptionEngine === 'giantmidi-piano' && <p className="retro-text label-small" style={{ color: '#ffff00', marginTop: '6px' }}>{">>>"} AUDIO-TO-MIDI: PIANO MODE (GIANTMIDI)</p>}
                    {transcriptionEngine === 'muscriptor' && <p className="retro-text label-small" style={{ color: '#00ffcc', marginTop: '6px' }}>{">>>"} AUDIO-TO-MIDI: MULTI-INSTRUMENT SOTA (MUSCRIPTOR)</p>}
                </motion.div>
            )}
        </AnimatePresence>
    );
};
