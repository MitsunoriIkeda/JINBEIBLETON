import { useState } from 'react';
import { useAppState } from './useAppState';

export const useAudioTranscription = (setIsGenerating: (val: boolean) => void) => {
    const [isDragging, setIsDragging] = useState(false);
    const { transcriptionEngine, midiEngine, geminiApiKey, hfToken, currentBpm, setStatusMessage } = useAppState();

    const uploadAlsForLearning = async (file: File) => {
        setIsGenerating(true);
        setStatusMessage(`>>> 🚜 LEARNING HABITS FROM ${file.name}...`);

        const formData = new FormData();
        formData.append('file', file);
        const nativePath = (file as any).path || '';
        if (nativePath) {
            formData.append('file_path', nativePath);
        }

        try {
            const resp = await fetch('http://localhost:8002/api/v1/learn/als', {
                method: 'POST',
                body: formData
            });
            const data = await resp.json();
            if (data.status !== 'success') {
                setIsGenerating(false);
                setStatusMessage(`❌ ALS LEARN FAILED: ${data.msg || 'Unknown error'}`);
            }
        } catch (err) {
            setIsGenerating(false);
            setStatusMessage("❌ NETWORK ERROR");
        }
    };

    const uploadAudioForTranscription = async (file: File) => {
        setIsGenerating(true);
        let statusText = ">>> ANALYZING AUDIO CONTENT...";
        if (transcriptionEngine === 'mt3') statusText = ">>> MT3 PRECISION ANALYZING...";
        if (transcriptionEngine === 'giantmidi-piano') statusText = ">>> GIANTMIDI-PIANO CONVERTING...";
        if (transcriptionEngine === 'muscriptor') statusText = ">>> MUSCRIPTOR MULTI-INSTRUMENT ANALYZING...";
        setStatusMessage(statusText);

        const formData = new FormData();
        formData.append('file', file);
        localStorage.setItem('transcriptionEngine', transcriptionEngine);
        localStorage.setItem('midiEngine', midiEngine);
        localStorage.setItem('geminiApiKey', geminiApiKey);
        formData.append('engine', transcriptionEngine);
        formData.append('bpm', currentBpm.toString());
        formData.append('is_humming', 'false');
        formData.append('hf_token', hfToken);

        try {
            const resp = await fetch('http://localhost:8002/api/v1/transcribe', {
                method: 'POST',
                body: formData
            });
            const data = await resp.json();
            if (data.status === 'success') {
                // Handled via WebSocket in EventSubscriptions
            } else {
                setIsGenerating(false);
                setStatusMessage(`❌ FAILED: ${data.msg}`);
            }
        } catch (err) {
            setIsGenerating(false);
            setStatusMessage("❌ NETWORK ERROR");
        }
    };

    const handleDragOver = (e: React.DragEvent) => {
        e.preventDefault();
        setIsDragging(true);
    };

    const handleDragLeave = (e: React.DragEvent) => {
        e.preventDefault();
        setIsDragging(false);
    };

    const handleDrop = (e: React.DragEvent) => {
        e.preventDefault();
        setIsDragging(false);
        const file = e.dataTransfer.files[0];
        if (!file) return;

        const lowerName = file.name.toLowerCase();
        if (lowerName.endsWith(".als")) {
            uploadAlsForLearning(file);
            return;
        }

        const isAudio =
            file.type.includes("audio") ||
            lowerName.endsWith(".wav") ||
            lowerName.endsWith(".mp3") ||
            lowerName.endsWith(".m4a") ||
            lowerName.endsWith(".flac") ||
            lowerName.endsWith(".aif") ||
            lowerName.endsWith(".aiff") ||
            lowerName.endsWith(".ogg");

        if (isAudio) {
            uploadAudioForTranscription(file);
        } else {
            setStatusMessage("⚠️ DROP .ALS (LEARN STYLE) OR AUDIO (TO MIDI)");
        }
    };

    return {
        isDragging,
        handleDragOver,
        handleDragLeave,
        handleDrop
    };
};
