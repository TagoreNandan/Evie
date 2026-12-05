/**
 * Browser Voice Interface Adapter for Evie Assistant.
 * 
 * Implements UI-02 & Robust Voice Session State Machine:
 * States: IDLE, LISTENING, PROCESSING, SPEAKING, ERROR/RECOVERING
 * Encapsulates browser Web Speech API (STT & TTS) under a clean VoiceAdapter interface.
 */

class VoiceAdapter {
  constructor(options = {}) {
    this.lang = options.lang || 'en-US';
    this.continuous = options.continuous || false;
    this.interimResults = options.interimResults || false;
    
    this.SpeechRecognitionClass = window.SpeechRecognition || window.webkitSpeechRecognition || null;
    this.synthesis = window.speechSynthesis || null;

    this.recognition = null;
    this.isListening = false;
    this.state = 'IDLE'; // IDLE, LISTENING, PROCESSING, SPEAKING, ERROR/RECOVERING
    
    this._recognitionActive = false;
    this._restartTimer = null;
    this._consecutiveErrorCount = 0;
    this._sessionToken = 0;

    this._onTranscriptCallback = null;
    this._onErrorCallback = null;
    
    // Diagnostic log buffer for real-world troubleshooting
    this.logs = [];
  }

  _log(event, details = {}) {
    const entry = {
      timestamp: new Date().toISOString(),
      event,
      sessionToken: this._sessionToken,
      state: this.state,
      isListening: this.isListening,
      recognitionActive: this._recognitionActive,
      ...details
    };
    this.logs.push(entry);
    if (this.logs.length > 200) this.logs.shift(); // keep last 200 log entries
    console.log(`[EvieVoiceAdapter] [${entry.state}] ${event}`, details);
  }

  isSTTSupported() {
    return !!this.SpeechRecognitionClass;
  }

  isTTSSupported() {
    return !!this.synthesis;
  }

  _createRecognitionInstance(currentToken) {
    if (!this.SpeechRecognitionClass) return null;

    const rec = new this.SpeechRecognitionClass();
    rec.lang = this.lang;
    rec.continuous = this.continuous;
    rec.interimResults = this.interimResults;

    rec.onstart = () => {
      if (currentToken !== this._sessionToken) return;
      this._recognitionActive = true;
      this._log('recognition.onstart success', { currentToken });
    };

    rec.onresult = (event) => {
      if (currentToken !== this._sessionToken) {
        this._log('onresult skipped', { reason: 'stale_token', currentToken });
        return;
      }
      this._consecutiveErrorCount = 0; // Successful result resets error retry counter

      const lastIndex = event.resultIndex !== undefined ? event.resultIndex : event.results.length - 1;
      const result = event.results[lastIndex];
      const isFinal = result ? (result.isFinal !== undefined ? result.isFinal : true) : true;
      const transcript = (result && result[0] ? result[0].transcript : '').trim();

      this._log('onresult', { transcript, isFinal, lastIndex });

      if (transcript && this._onTranscriptCallback) {
        this._onTranscriptCallback(transcript, isFinal, lastIndex);
      }
    };

    rec.onerror = (event) => {
      if (currentToken !== this._sessionToken) {
        this._log('onerror skipped', { reason: 'stale_token', error: event.error });
        return;
      }
      this._log('onerror', { error: event.error, consecutiveErrorCount: this._consecutiveErrorCount });

      if (event.error === 'no-speech') return; // ignore silence timeouts in continuous mode
      if (event.error === 'aborted') {
        // Aborted during TTS, when not listening, or during instance teardown is expected; ignore and do not report as error
        return;
      }

      if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
        this.isListening = false;
        this.state = 'ERROR/RECOVERING';
        this._recognitionActive = false;
        if (this._onErrorCallback) this._onErrorCallback(event.error);
        return;
      }

      this._consecutiveErrorCount++;
      if (this._consecutiveErrorCount > 10) {
        this.isListening = false;
        this.state = 'ERROR/RECOVERING';
        this._recognitionActive = false;
        if (this._onErrorCallback) this._onErrorCallback(`SpeechRecognition error limit reached: ${event.error}`);
        return;
      }

      if (this._onErrorCallback) this._onErrorCallback(event.error);
    };

    rec.onend = () => {
      this._recognitionActive = false;
      if (currentToken !== this._sessionToken) {
        this._log('onend skipped', { reason: 'stale_token', currentToken });
        return;
      }
      this._log('onend', { isListening: this.isListening, state: this.state });

      if (!this.isListening) {
        if (this.state !== 'SPEAKING') this.state = 'IDLE';
        return;
      }

      if (this.state === 'SPEAKING') {
        this._log('onend during SPEAKING, awaiting TTS finish');
        return;
      }

      // Safe auto-restart for continuous recognition using fresh instance
      this._scheduleRestart('onend');
    };

    return rec;
  }

  _scheduleRestart(reason) {
    if (this._restartTimer) clearTimeout(this._restartTimer);

    const currentToken = this._sessionToken;
    const delay = Math.min(150 * Math.pow(1.5, Math.min(this._consecutiveErrorCount, 4)), 2000);
    this._log('restart scheduled', { reason, delay, currentToken });

    this._restartTimer = setTimeout(() => {
      this._restartTimer = null;
      if (currentToken !== this._sessionToken) {
        this._log('restart skipped', { reason: 'stale_token', currentToken });
        return;
      }
      if (!this.isListening) {
        this._log('restart skipped', { reason: 'not_listening' });
        return;
      }
      if (this.state === 'SPEAKING') {
        this._log('restart skipped', { reason: 'speaking' });
        return;
      }

      this._startRecognitionInternal(currentToken);
    }, delay);
  }

  _startRecognitionInternal(currentToken) {
    if (currentToken !== this._sessionToken || !this.isListening) return;

    // Clean up old instance if any
    if (this.recognition) {
      const oldRec = this.recognition;
      this.recognition = null;
      try {
        oldRec.onstart = null;
        oldRec.onresult = null;
        oldRec.onerror = null;
        oldRec.onend = null;
        oldRec.abort();
      } catch (e) {
        // ignore
      }
    }

    this._log('recognition.start requested', { currentToken });
    this.recognition = this._createRecognitionInstance(currentToken);

    if (!this.recognition) return;

    try {
      this.recognition.start();
      if (this.state !== 'PROCESSING' && this.state !== 'SPEAKING') {
        this.state = 'LISTENING';
      }
      this._log('recognition.start executed', { currentToken });
    } catch (e) {
      this._log('recognition.start error', { message: e.message, name: e.name });
      if (e.name === 'InvalidStateError') {
        // Retry with a fresh instance after 100ms
        setTimeout(() => {
          if (currentToken === this._sessionToken && this.isListening) {
            this._startRecognitionInternal(currentToken);
          }
        }, 100);
        return;
      }
      this._consecutiveErrorCount++;
      if (this._consecutiveErrorCount > 10) {
        this.isListening = false;
        this.state = 'ERROR/RECOVERING';
        if (this._onErrorCallback) this._onErrorCallback(e.message || 'SpeechRecognition restart failed');
      }
    }
  }

  startListening(onTranscript, onError) {
    if (!this.isSTTSupported()) {
      this.state = 'IDLE';
      if (onError) onError('SpeechRecognition is not supported in this browser.');
      return;
    }

    if (this._restartTimer) {
      clearTimeout(this._restartTimer);
      this._restartTimer = null;
    }

    this._sessionToken++;
    const currentToken = this._sessionToken;

    this._onTranscriptCallback = onTranscript;
    this._onErrorCallback = onError;

    this.isListening = true;
    this.state = 'LISTENING';
    this._consecutiveErrorCount = 0;

    this._log('startListening requested', { currentToken });
    this._startRecognitionInternal(currentToken);
  }

  stopListening() {
    this._log('stopListening requested');
    this.isListening = false;
    this.state = 'IDLE';
    this._sessionToken++;

    if (this._restartTimer) {
      clearTimeout(this._restartTimer);
      this._restartTimer = null;
    }

    if (this.recognition) {
      try {
        this._log('recognition.stop requested');
        this.recognition.stop();
      } catch (e) {
        // ignore
      }
      this.recognition = null;
    }
    this._recognitionActive = false;
  }

  ensureListening() {
    // Helper called when PROCESSING/SPEAKING completes to guarantee recognition is active if listening
    if (!this.isListening || this.state === 'SPEAKING') return;

    if (!this._recognitionActive) {
      this._log('ensureListening: recognition inactive, starting fresh instance');
      this._startRecognitionInternal(this._sessionToken);
    } else {
      this.state = 'LISTENING';
    }
  }

  speak(text, onEnd) {
    if (!this.synthesis || !text) {
      if (onEnd) onEnd();
      return;
    }

    const currentToken = this._sessionToken;
    this.state = 'SPEAKING';
    this._log('TTS start', { textSnippet: text.slice(0, 30) });

    // Temporarily pause/stop STT while speaking to prevent microphone loopback
    if (this.recognition && this._recognitionActive) {
      try {
        this._log('recognition.abort requested for TTS');
        this.recognition.abort();
      } catch (e) {
        // ignore
      }
      this._recognitionActive = false;
    }

    // Cancel any ongoing speech
    this.synthesis.cancel();

    // Clean Markdown tags before speaking
    const cleanText = text.replace(/[*_#`~[\]()]/g, '').trim();
    const utterance = new SpeechSynthesisUtterance(cleanText);
    utterance.lang = this.lang;

    const handleFinish = () => {
      this._log('TTS end', { currentToken });
      if (this.state === 'SPEAKING') {
        this.state = this.isListening ? 'LISTENING' : 'IDLE';
      }
      if (onEnd) onEnd();

      // Resume fresh recognition instance if listening was active
      if (this.isListening && currentToken === this._sessionToken) {
        setTimeout(() => {
          if (this.isListening && currentToken === this._sessionToken && (this.state === 'LISTENING' || this.state === 'PROCESSING') && !this._recognitionActive) {
            this.ensureListening();
          }
        }, 250);
      }
    };

    utterance.onend = handleFinish;
    utterance.onerror = handleFinish;

    this.synthesis.speak(utterance);
  }
}

// Global instance export
window.voiceAdapter = new VoiceAdapter();
