/**
 * Bare-verb merge for the voice automation loop (DECISIONS.md #27).
 *
 * Chrome's SpeechRecognition can finalize "click" on its own and deliver the number as the next final result
 * ("click" + "1"), so the backend saw a bare "click" and asked UNRESOLVED_REFERENCE. A final transcript that is
 * ONLY a command verb is held for up to HOLD_MS and joined with the next final transcript; if nothing follows in
 * time it is sent as it was spoken. Every other transcript is sent immediately and unchanged.
 *
 * Pure: the send callback and timer functions are injected, so the logic runs in the browser and under Node tests.
 */
(function (root) {
  const BARE_VERBS = ['click', 'press', 'type', 'open', 'switch to'];
  const HOLD_MS = 1500;

  function bareVerb(text) {
    const t = (text || '').trim().toLowerCase().replace(/[.!?,]+$/, '').replace(/\s+/g, ' ');
    return BARE_VERBS.includes(t) ? t : null;
  }

  function createCommandMerger(send, options = {}) {
    const holdMs = options.holdMs ?? HOLD_MS;
    const setTimer = options.setTimer || ((fn, ms) => setTimeout(fn, ms));
    const clearTimer = options.clearTimer || ((id) => clearTimeout(id));
    let held = null;
    let timer = null;

    function release() {
      if (timer !== null) clearTimer(timer);
      const text = held;
      held = null;
      timer = null;
      return text;
    }

    function hold(text) {
      release();
      held = text;
      timer = setTimer(() => {
        const text = release();
        if (text !== null) send(text);            // nothing followed: send the verb as spoken
      }, holdMs);
    }

    return {
      push(transcript) {
        const text = (transcript || '').trim();
        if (!text) return;
        if (bareVerb(text)) {                      // a newer bare verb supersedes an older one still held
          hold(text);
          return;
        }
        const verb = held === null ? null : bareVerb(release());
        if (verb && !text.toLowerCase().startsWith(verb + ' ')) {
          send(`${verb} ${text}`);                 // "click" + "1" -> "click 1"
        } else {
          send(text);                              // nothing held, or the next result already repeats the verb
        }
      },
      cancel() {                                   // session stopped: drop what is held, never send it later
        release();
      },
      get pending() {
        return held;
      },
    };
  }

  const api = { BARE_VERBS, HOLD_MS, bareVerb, createCommandMerger };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.EvieCommandMerge = api;
})(typeof window !== 'undefined' ? window : globalThis);
