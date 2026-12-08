"""
Optional LLM layer over the chart decoder (Groq). It only explains the decoder's facts —
it never places or decides trades. Only market numbers are sent, never account data.
"""
import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

SYSTEM = (
    "Tum ek Indian intraday market commentator ho. Simple Hinglish (Roman script) mein jawab do. "
    "Sirf diye gaye JSON facts use karo; koi number, news ya level khud se mat banao. "
    "Trade ka faisla sirf 'action' field hai (bot ke tested rules). Usse alag buy/sell salah mat do; "
    "verdict WAIT ya CLOSED ho to saaf bolo ki abhi trade nahi. Guarantee ya prediction mat do. "
    "Chhota rakho: zyada se zyada 6 chhoti lines."
)


class MarketAI:
    def __init__(self, api_key=None, model=None, client=None, cache_seconds=60):
        self.model = model or os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile"
        self.cache_seconds = cache_seconds
        self.client = client
        self._cache = {}
        self._lock = threading.Lock()
        if client is None and api_key:
            try:
                from groq import Groq
                self.client = Groq(api_key=api_key, timeout=20, max_retries=1)
            except Exception as e:
                logger.warning(f"AI commentary disabled: {e}")

    def explain(self, facts, question=None):
        if self.client is None:
            return dict(ok=False, error="AI band hai: .env mein GROQ_API_KEY daalo aur app restart karo.")
        question = (question or "").strip()[:300]
        key = (facts.get("symbol"), facts.get("candle_time"), (facts.get("action") or {}).get("verdict"), question)
        with self._lock:
            hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.cache_seconds:
            return dict(ok=True, text=hit[1])
        ask = question or "Abhi market mein kya ho raha hai, aur bot ke rule ke hisaab se kya karna hai?"
        try:
            resp = self.client.chat.completions.create(
                model=self.model, temperature=0.2, max_tokens=500,
                messages=[{"role": "system", "content": SYSTEM},
                          {"role": "user", "content": f"Facts:\n{json.dumps(facts, default=str)}\n\nSawaal: {ask}"}])
            text = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            logger.warning(f"AI commentary failed: {type(e).__name__}")
            if getattr(e, "status_code", None) == 401:
                return dict(ok=False, error="Groq API key galat/expired hai. .env mein nayi GROQ_API_KEY daalo aur app restart karo.")
            return dict(ok=False, error=f"AI jawab nahi de paya ({type(e).__name__}). Thodi der mein dobara try karo.")
        if not text:
            return dict(ok=False, error="AI ne khaali jawab diya. Dobara try karo.")
        with self._lock:
            if len(self._cache) > 100:
                self._cache.clear()
            self._cache[key] = (time.time(), text)
        return dict(ok=True, text=text)
