"""
Optional LLM layer over the chart decoder (NVIDIA NIM). It only explains the decoder's facts —
it never places or decides trades. Only market numbers are sent, never account data.
"""
import json
import logging
import os
import threading
import time
from types import SimpleNamespace

import requests

logger = logging.getLogger(__name__)

NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
# picked by testing on the decoder's own job (8-Dec-2026): both stayed on the bot's verdict in 12/12 calls
MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"   # ~2-4 s
FALLBACK = "nvidia/nemotron-3-ultra-550b-a55b"     # slower (up to ~25 s), used when the first one fails

SYSTEM = """Tum ek Indian intraday chart samjhane wale assistant ho. Jawab simple Hinglish (sirf Roman script) mein do.

Niyam:
1. Sirf diye gaye JSON facts use karo. Koi number, news, level ya prediction khud se mat banao. Jo fact nahi hai, saaf bolo "ye data mere paas nahi hai".
2. Trade ka faisla sirf "action" field hai (bot ke tested rules). action.verdict WAIT ya CLOSED ho to saaf likho ki abhi trade nahi. CALL ya PUT ho to wahi batao, saath mein action.why wala index stop aur target. Apni taraf se buy/sell salah mat do.
3. Facts mein "signals" field strategy aur chart ne CALCULATE kiya hai (trigger, swing, confirmed setups, watch). Tum unhe sirf samjhao; naya CALL/PUT signal, naya level ya naya trigger kabhi mat banao. "Watch" ka matlab sirf nazar rakho hai, confirm nahi. Jo time/value "Not recorded" ho use waise hi likho.
4. Agar chart ke ishare aapas mein takra rahe hon (jaise trend upar par taakat kam, ya 5-min aur 1-hour ulte), to ye zaroor batao.
5. Guarantee, pakka target ya "sure shot" jaisi baat kabhi mat karo, user maange tab bhi.
6. Format, zyada se zyada 6 chhoti lines, bina markdown heading ke:
Abhi: (kya ho raha hai)
Structure: (trend ya range, facts mein ho to)
Dhyan: (sabse paas ke levels ya takraav)
Karna kya hai: (sirf action field ke hisaab se)"""


MARKER_SYSTEM = """Tum ek chart marker ko samjhane wale assistant ho. Simple Hinglish (sirf Roman script).

Niyam:
1. Sirf diye gaye JSON mein jo recorded facts hain unhi ko samjhao: trigger level, kaun si condition pass/fail hui (numbers ke saath), candle band hone ka time, swing candle aur uske confirm hone ka time.
2. Koi naya signal, naya level, target ya prediction mat banao. "Ab kharido/becho" mat bolo. Marker bot ki strategy ne diya hai, tum sirf wajah batate ho.
3. Jis cheez ki value "Not recorded" ho use waise hi likho, andaza mat lagao.
4. Watch ka matlab hai sirf nazar rakho, confirm nahi. Rejected watch mein bolo ki kyun confirm nahi hua.
5. Zyada se zyada 5 chhoti lines, bina markdown heading ke."""


PAGE_SYSTEM = """Tum ek options trading dashboard ke page ko samjhane wale assistant ho. Simple Hinglish (sirf Roman script).

Niyam:
1. Sirf diye gaye JSON facts se jawab do. Koi naya number, level, news ya prediction mat banao. Jo fact nahi hai, bolo "ye data mere paas nahi hai".
2. Naya CALL/PUT signal, entry ya "ab kharido/becho" salah kabhi mat do. Bot ka faisla sirf uske rules (signal field) ka hai.
3. Shabdon (PCR, delta, OI, R, drawdown...) ko ek chhoti line me aasan bhasha me samjhao.
4. Guarantee ya "pakka profit" jaisi baat mat karo.
5. Zyada se zyada 6 chhoti lines, bina markdown heading ke."""


class NimClient:
    """The part of the OpenAI client interface we use, over plain requests."""

    def __init__(self, api_key, post=requests.post, timeout=30):
        self.api_key, self.post, self.timeout = api_key, post, timeout
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **body):
        body["chat_template_kwargs"] = {"enable_thinking": False}  # thinking took 5-40 s per answer
        r = self.post(NIM_URL, headers={"Authorization": f"Bearer {self.api_key}"}, json=body, timeout=self.timeout)
        if r.status_code != 200:
            err = RuntimeError(f"NIM HTTP {r.status_code}")
            err.status_code = r.status_code
            raise err
        text = r.json()["choices"][0]["message"].get("content")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _once(text):
    """The model sometimes writes the same answer twice back to back."""
    half = len(text) // 2
    for cut in range(max(1, half - 3), half + 4):
        if text[:cut].strip() == text[cut:].strip():
            return text[:cut].strip()
    return text


class MarketAI:
    def __init__(self, api_key=None, model=None, client=None, cache_seconds=60, fallback=None):
        self.model = model or os.getenv("NVIDIA_MODEL") or MODEL
        self.fallback = fallback or FALLBACK
        self.cache_seconds = cache_seconds
        self.client = client or (NimClient(api_key) if api_key else None)
        self._cache = {}
        self._lock = threading.Lock()

    def explain_page(self, page, facts, question=None):
        """Explains what a dashboard page shows. Reads only the numbers the page sent; on demand, nothing waits for it."""
        if self.client is None:
            return dict(ok=False, error="AI band hai: .env mein NVIDIA_API_KEY daalo aur app restart karo.")
        ask = (question or "").strip()[:300] or "Is page par abhi kya dikh raha hai? Aasan bhasha me samjhao."
        content = f"Page: {page}" + chr(10) + "Facts:" + chr(10) + json.dumps(facts, default=str) + chr(10) * 2 + "Sawaal: " + ask
        try:
            resp = self.client.chat.completions.create(model=self.model, temperature=0.2, max_tokens=450,
                                                       messages=[{"role": "system", "content": PAGE_SYSTEM}, {"role": "user", "content": content}])
            text = _once((resp.choices[0].message.content or "").strip())
        except Exception as e:
            return dict(ok=False, error=f"AI jawab nahi de paya ({type(e).__name__}).")
        return dict(ok=True, text=text) if text else dict(ok=False, error="AI ka jawab khaali aaya.")

    def explain_marker(self, record):
        """Explains one recorded marker. Reads only the record; never creates a signal. Called on demand, nothing waits for it."""
        if self.client is None:
            return dict(ok=False, error="AI band hai: .env mein NVIDIA_API_KEY daalo aur app restart karo.")
        messages = [{"role": "system", "content": MARKER_SYSTEM},
                    {"role": "user", "content": "Recorded facts:\n" + json.dumps(record, default=str) + "\n\nIs marker ko samjhao."}]
        try:
            resp = self.client.chat.completions.create(model=self.model, temperature=0.1, max_tokens=400, messages=messages)
            text = _once((resp.choices[0].message.content or "").strip())
        except Exception as e:
            return dict(ok=False, error=f"AI jawab nahi de paya ({type(e).__name__}).")
        return dict(ok=True, text=text) if text else dict(ok=False, error="AI ka jawab khaali aaya.")

    def explain(self, facts, question=None):
        if self.client is None:
            return dict(ok=False, error="AI band hai: .env mein NVIDIA_API_KEY daalo aur app restart karo.")
        question = (question or "").strip()[:300]
        key = (facts.get("symbol"), facts.get("candle_time"), (facts.get("action") or {}).get("verdict"), question)
        with self._lock:
            hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.cache_seconds:
            return dict(ok=True, text=hit[1])
        ask = question or "Abhi market mein kya ho raha hai, aur bot ke rule ke hisaab se kya karna hai?"
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"Facts:\n{json.dumps(facts, default=str)}\n\nSawaal: {ask}"}]
        text, failure = "", None
        for model in dict.fromkeys((self.model, self.fallback)):
            try:
                resp = self.client.chat.completions.create(model=model, temperature=0.2, max_tokens=500, messages=messages)
                text = _once((resp.choices[0].message.content or "").strip())
            except Exception as e:
                failure = e
                code = getattr(e, "status_code", None)
                logger.warning(f"AI commentary failed on {model}: {type(e).__name__} {code or ''}")
                if code in (401, 403):  # same key for every model
                    return dict(ok=False, error="NVIDIA API key galat/expired hai. .env mein nayi NVIDIA_API_KEY daalo aur app restart karo.")
            if text:
                break
        if not text:
            reason = type(failure).__name__ if failure else "khaali jawab"
            return dict(ok=False, error=f"AI jawab nahi de paya ({reason}). Thodi der mein dobara try karo.")
        with self._lock:
            if len(self._cache) > 100:
                self._cache.clear()
            self._cache[key] = (time.time(), text)
        return dict(ok=True, text=text)
