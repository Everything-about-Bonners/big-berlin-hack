document.addEventListener('DOMContentLoaded', () => {
    const inputBtn = document.getElementById('voice-input-btn');
    const readBtn = document.getElementById('voice-read-btn');
    const messageArea = document.getElementById('message');

    let mediaRecorder = null;
    let audioChunks = [];

    if (inputBtn) {
        inputBtn.addEventListener('click', async () => {
            if (window.clearError) window.clearError(document.getElementById('step-ask'));
            if (mediaRecorder && mediaRecorder.state === 'recording') {
                mediaRecorder.stop();
                inputBtn.classList.remove('recording');
                inputBtn.setAttribute('aria-label', 'Speak your goal');
                return;
            }

            try {
                const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                mediaRecorder = new MediaRecorder(stream);
                audioChunks = [];

                mediaRecorder.ondataavailable = (event) => {
                    audioChunks.push(event.data);
                };

                mediaRecorder.onstop = async () => {
                    inputBtn.classList.add('busy');
                    const audioBlob = new Blob(audioChunks, { type: 'audio/webm' });
                    
                    try {
                        const response = await fetch('/api/voice/stt', {
                            method: 'POST',
                            body: audioBlob,
                            headers: { 'Content-Type': 'audio/webm' }
                        });
                        
                        if (response.ok) {
                            const data = await response.json();
                            if (data.text) {
                                messageArea.value = data.text;
                                messageArea.dispatchEvent(new Event('input'));
                            }
                        } else if (response.status === 503) {
                            if (window.showError) window.showError('Voice input is not live yet (Gradium not connected). Please type instead.', document.getElementById('step-ask'));
                        } else {
                            console.error('STT failed', response.status);
                            if (window.showError) window.showError('Voice recognition failed. Please type instead.', document.getElementById('step-ask'));
                        }
                    } catch (err) {
                        console.error('Error during STT request', err);
                    }
                    
                    stream.getTracks().forEach(track => track.stop());
                    inputBtn.classList.remove('busy');
                };

                mediaRecorder.start();
                inputBtn.classList.add('recording');
                inputBtn.setAttribute('aria-label', 'Stop recording');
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

            readBtn.disabled = true;
            readBtn.textContent = 'Loading…';

            try {
                const response = await fetch('/api/voice/tts', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ text: textToRead })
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
                } else if (!response.ok) {
                    console.warn('Gradium TTS unavailable or failed');
                    if ('speechSynthesis' in window) {
                        const utterance = new SpeechSynthesisUtterance(textToRead);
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
