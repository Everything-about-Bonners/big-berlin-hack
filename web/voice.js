document.addEventListener('DOMContentLoaded', () => {
    const inputBtn = document.getElementById('voice-input-btn');
    const readBtn = document.getElementById('voice-read-btn');
    const messageArea = document.getElementById('message');

    let mediaRecorder = null;
    let audioChunks = [];

    if (inputBtn) {
        inputBtn.addEventListener('click', async () => {
            if (mediaRecorder && mediaRecorder.state === 'recording') {
                mediaRecorder.stop();
                inputBtn.classList.remove('recording');
                inputBtn.textContent = '🎤';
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
                    inputBtn.textContent = '⏳';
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
                            }
                        } else {
                            console.error('STT failed');
                            alert('Voice recognition failed.');
                        }
                    } catch (err) {
                        console.error('Error during STT request', err);
                    }
                    
                    stream.getTracks().forEach(track => track.stop());
                    inputBtn.textContent = '🎤';
                };

                mediaRecorder.start();
                inputBtn.classList.add('recording');
                inputBtn.textContent = '🛑';
            } catch (err) {
                console.error('Could not start recording', err);
                alert('Microphone access is required for voice input.');
            }
        });
    }

    if (readBtn) {
        readBtn.addEventListener('click', async () => {
            let textToRead = document.getElementById('step-checklist').innerText;
            textToRead = textToRead.replace('🔊 Read Aloud', '').trim();
            textToRead = textToRead.replace('2. Your checklist', '').trim();

            readBtn.disabled = true;
            readBtn.textContent = '⏳';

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
                        readBtn.textContent = '🔊 Read Aloud';
                    };
                    
                    audio.onerror = () => {
                        readBtn.disabled = false;
                        readBtn.textContent = '🔊 Read Aloud';
                    };
                    
                    audio.play().catch(e => {
                        console.error("Audio playback error:", e);
                        readBtn.disabled = false;
                        readBtn.textContent = '🔊 Read Aloud';
                    });
                    readBtn.textContent = '🔊 Playing...';
                } else {
                    console.error('TTS failed');
                    readBtn.disabled = false;
                    readBtn.textContent = '🔊 Read Aloud';
                }
            } catch (err) {
                console.error('Error playing TTS', err);
                readBtn.disabled = false;
                readBtn.textContent = '🔊 Read Aloud';
            }
        });
    }
});
