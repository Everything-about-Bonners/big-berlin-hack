document.addEventListener('DOMContentLoaded', () => {
    const inputBtn = document.getElementById('voice-input-btn');
    const readBtn = document.getElementById('voice-read-btn');
    const messageArea = document.getElementById('message');

    // Gradium accepts WAV/PCM/Ogg, not the WebM most browsers record, so we capture raw PCM and build a WAV.
    let rec = null;   // {ctx, stream, source, node, chunks}
    let recognition = null;
    let fallbackText = '';

    function encodeWav(chunks, sampleRate) {
        const len = chunks.reduce((n, c) => n + c.length, 0);
        const buf = new ArrayBuffer(44 + len * 2), v = new DataView(buf);
        const w = (o, str) => { for (let i = 0; i < str.length; i++) v.setUint8(o + i, str.charCodeAt(i)); };
        w(0, 'RIFF'); v.setUint32(4, 36 + len * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
        v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
        v.setUint32(24, sampleRate, true); v.setUint32(28, sampleRate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
        w(36, 'data'); v.setUint32(40, len * 2, true);
        let o = 44;
        for (const c of chunks) for (let i = 0; i < c.length; i++, o += 2) {
            const x = Math.max(-1, Math.min(1, c[i])); v.setInt16(o, x < 0 ? x * 0x8000 : x * 0x7fff, true);
        }
        return new Blob([buf], { type: 'audio/wav' });
    }

    async function stopAndSend() {
        const r = rec; rec = null;
        if (recognition) {
            try { recognition.stop(); } catch (_) {}
        }
        r.node.disconnect(); r.source.disconnect(); r.stream.getTracks().forEach(t => t.stop());
        const wav = encodeWav(r.chunks, r.ctx.sampleRate); r.ctx.close();
        inputBtn.classList.remove('recording'); inputBtn.classList.add('busy');
        inputBtn.setAttribute('aria-label', 'Speak your goal');
        try {
            const response = await fetch('/api/voice/stt', {
                method: 'POST',
                body: wav,
                headers: {
                    'Content-Type': 'audio/wav',
                    'Accept-Language': navigator.language || 'en-US'
                }
            });
            if (response.ok) {
                const data = await response.json();
                if (data.text) {
                    messageArea.value = data.text;
                    messageArea.dispatchEvent(new Event('input'));
                } else if (window.showError) {
                    window.showError("I didn't catch that. Please try again or type.", document.getElementById('step-ask'));
                }
            } else if (response.status === 503) {
                if (fallbackText) {
                    messageArea.value = fallbackText;
                    messageArea.dispatchEvent(new Event('input'));
                } else if (window.showError) {
                    window.showError('Voice input is not live yet (Gradium not connected) and browser fallback failed. Please type instead.', document.getElementById('step-ask'));
                }
            } else {
                if (fallbackText) {
                    messageArea.value = fallbackText;
                    messageArea.dispatchEvent(new Event('input'));
                } else if (window.showError) {
                    window.showError('Voice recognition failed. Please type instead.', document.getElementById('step-ask'));
                }
            }
        } catch (err) {
            console.error('Error during STT request', err);
            if (fallbackText) {
                messageArea.value = fallbackText;
                messageArea.dispatchEvent(new Event('input'));
            } else if (window.showError) {
                window.showError('Voice recognition failed. Please type instead.', document.getElementById('step-ask'));
            }
        } finally {
            inputBtn.classList.remove('busy');
        }
    }

    if (inputBtn) {
        inputBtn.addEventListener('click', async () => {
            if (window.clearError) window.clearError(document.getElementById('step-ask'));
            if (rec) { await stopAndSend(); return; }
            try {
                const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
                const Ctx = window.AudioContext || window.webkitAudioContext;
                let ctx;
                try { ctx = new Ctx({ sampleRate: 24000 }); } catch (_) { ctx = new Ctx(); }  // Gradium's native rate when allowed
                const source = ctx.createMediaStreamSource(stream);
                const node = ctx.createScriptProcessor(4096, 1, 1);
                const chunks = [];
                node.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
                source.connect(node); node.connect(ctx.destination);
                rec = { ctx, stream, source, node, chunks };

                fallbackText = '';
                const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
                if (SpeechRecognition) {
                    try {
                        recognition = new SpeechRecognition();
                        recognition.lang = navigator.language || 'en-US';
                        recognition.continuous = true;
                        recognition.interimResults = true;
                        recognition.onresult = (e) => {
                            fallbackText = Array.from(e.results).map(r => r[0].transcript).join('');
                        };
                        recognition.start();
                    } catch (e) {
                        console.warn('SpeechRecognition failed to start', e);
                        recognition = null;
                    }
                }

                inputBtn.classList.add('recording');
                inputBtn.setAttribute('aria-label', 'Stop recording');
                setTimeout(() => { if (rec && rec.chunks === chunks) stopAndSend(); }, 60000);  // max 1 minute
            } catch (err) {
                console.error('Could not start recording', err);
                if (window.showError) window.showError('Microphone access is required for voice input.', document.getElementById('step-ask'));
            }
        });
    }

    if (readBtn) {
        readBtn.addEventListener('click', async () => {
            if (window.clearError) window.clearError(document.getElementById('pane-body'));
            const textToRead = (readBtn.dataset.text || '').trim();
            if (!textToRead) return;

            const lang = readBtn.dataset.lang || navigator.language || 'en-US';
            readBtn.disabled = true;
            readBtn.textContent = 'Loading…';

            try {
                const response = await fetch('/api/voice/tts', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Accept-Language': lang },
                    body: JSON.stringify({ text: textToRead, language: lang })
                });

                if (response.ok) {
                    const audioBlob = await response.blob();
                    const audioUrl = URL.createObjectURL(audioBlob);
                    const audio = new Audio(audioUrl);
                    
                    audio.onended = () => {
                        readBtn.disabled = false;
                        readBtn.textContent = 'Read aloud';
                    };
                    
                    audio.onerror = () => {
                        readBtn.disabled = false;
                        readBtn.textContent = 'Read aloud';
                    };
                    
                    audio.play().catch(e => {
                        console.error("Audio playback error:", e);
                        readBtn.disabled = false;
                        readBtn.textContent = 'Read aloud';
                    });
                    readBtn.textContent = 'Playing…';
                } else {
                    console.warn('Gradium TTS unavailable or failed');
                    if ('speechSynthesis' in window) {
                        const utterance = new SpeechSynthesisUtterance(textToRead);
                        utterance.lang = lang;
                        utterance.onend = utterance.onerror = () => {
                            readBtn.disabled = false;
                            readBtn.textContent = 'Read aloud';
                        };
                        window.speechSynthesis.cancel();
                        window.speechSynthesis.speak(utterance);
                        readBtn.textContent = 'Playing…';
                    } else {
                        console.error('TTS failed', response.status);
                        if (window.showError) {
                            window.showError('Voice synthesis is not available on this device. Please read the text instead.', document.getElementById('pane-body'));
                        } else {
                            alert('Voice synthesis is not available on this device. Please read the text instead.');
                        }
                        readBtn.disabled = false;
                        readBtn.textContent = 'Read aloud';
                    }
                }
            } catch (err) {
                console.error('Error playing TTS', err);
                if (window.showError) window.showError('Error playing voice.', document.getElementById('pane-body'));
                readBtn.disabled = false;
                readBtn.textContent = 'Read aloud';
            }
        });
    }
});
