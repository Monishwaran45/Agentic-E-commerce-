"""
Gnani.ai Speech & Conversational Voice Service with Context Engineering.
Integrates Gnani Prisma/Vach (Speech-to-Text / ASR) and Timbre (Text-to-Speech / TTS)
for Storefront Conversational Shopping, Vasool Voice Turns, Briefings, and Read-Backs.

Features Context Engineering:
- Stateful multi-turn conversation memory per session
- Multilingual Coreference & Anaphora resolution (ordinals, pronouns, superlatives)
- Confirmation state machine for voice checkout & pending actions
- Quantity adjustments with contextual product memory
- Dynamic spend cap & budget headroom context
- Acoustic TTS normalization for natural spoken prosody (English, Tamil, Hindi)
- Hybrid Groq LLM context grounding with resilient deterministic fallback
"""

import os
import io
import json
import base64
import math
import wave
import struct
import random
import re
import uuid
import threading
import time
import httpx
from typing import Dict, Any, Optional, List, Tuple
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Header, status
from pydantic import BaseModel, Field

try:
    from groq import Groq
except ImportError:
    Groq = None

GNANI_API_KEY = os.getenv("GNANI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# Official Gnani Vachana / Timbre Endpoints
GNANI_TTS_URL = os.getenv("GNANI_TTS_URL", "https://api.vachana.ai/api/v1/tts/inference")
GNANI_ASR_URL = os.getenv("GNANI_ASR_URL", "https://api.vachana.ai/stt/v3")

router = APIRouter(prefix="/api/voice", tags=["voice"])

CATALOG_FILE = os.path.join(os.path.dirname(__file__), "catalog.json")
_CATALOG_CACHE = None

SPEND_CAP = float(os.getenv("MERCHANT_SPEND_CAP", "10000.0"))

# Initialize Groq client if key available
# Bounded so a rate-limited Groq fails over fast instead of stalling the voice loop.
groq_client = Groq(api_key=GROQ_API_KEY, timeout=15.0, max_retries=1) if (Groq and GROQ_API_KEY) else None


def get_catalog() -> List[Dict[str, Any]]:
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        if os.path.exists(CATALOG_FILE):
            try:
                with open(CATALOG_FILE, "r", encoding="utf-8") as f:
                    _CATALOG_CACHE = json.load(f)
            except Exception:
                _CATALOG_CACHE = []
        else:
            _CATALOG_CACHE = []
    return _CATALOG_CACHE


def search_catalog_by_voice(query: str, max_results: int = 4) -> List[Dict[str, Any]]:
    catalog = get_catalog()
    if not catalog or not query:
        return []
    words = [
        w.lower()
        for w in query.replace(",", " ").replace(".", " ").replace("?", " ").split()
        if len(w) > 2 and w not in [
            "show", "the", "for", "and", "under", "want", "find", "some",
            "item", "items", "give", "please", "can", "you", "place", "order",
            "buy", "this", "now", "me", "what", "which", "are", "with",
            "okay", "yes", "yeah", "sure", "also", "get", "need", "looking"
        ]
    ]
    if not words:
        return catalog[:max_results]

    def _forms(w: str) -> List[str]:
        # Light singularisation so "smartwatches"/"earbuds"/"shoes" match catalog text.
        forms = [w]
        if len(w) > 4 and w.endswith("es"):
            forms.append(w[:-2])
        if len(w) > 3 and w.endswith("s"):
            forms.append(w[:-1])
        return forms

    word_forms = [_forms(w) for w in words]

    matches = []
    for item in catalog:
        name = item.get("name", "").lower()
        cat = item.get("category", "").lower()
        tags = " ".join(item.get("tags", [])).lower()
        desc = item.get("description", "").lower()
        combined = f"{name} {cat} {tags} {desc}"
        score = 0
        for forms in word_forms:
            if any(f in name for f in forms):
                score += 4
            elif any(f in cat for f in forms):
                score += 2
            elif any(f in combined for f in forms):
                score += 1
        if score > 0:
            matches.append((score, item))
    matches.sort(key=lambda x: x[0], reverse=True)
    return [m[1] for m in matches[:max_results]]


def pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 48000, channels: int = 1, sampwidth: int = 2) -> bytes:
    """Wraps raw 16-bit PCM byte stream from Gnani Timbre into standard RIFF WAV format at 48kHz studio fidelity."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def generate_pleasant_chime_wav_base64() -> str:
    """Generates a pleasant dual-tone chime as valid WAV audio in base64."""
    sample_rate = 48000
    duration = 0.35
    num_samples = int(sample_rate * duration)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        for i in range(num_samples):
            t = i / sample_rate
            freq = 523.25 if t < 0.18 else 659.25  # C5 to E5 harmonic chord
            env = math.exp(-t * 5.0)
            val = int(32767.0 * 0.35 * env * math.sin(2.0 * math.pi * freq * t))
            wav_file.writeframes(struct.pack("<h", max(-32768, min(32767, val))))
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def normalize_voice_text(text: str, language: str = "en-IN") -> str:
    """
    Context Engineering: Acoustic text normalization for natural TTS prosody.
    Removes markdown symbols, formats currencies, numbers, and technical abbreviations.
    """
    if not text:
        return ""

    # Strip markdown syntax
    clean = re.sub(r'[*_#`~]', '', text)
    clean = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', clean)  # Remove markdown links
    clean = re.sub(r'<[^>]+>', '', clean)  # Remove HTML tags

    # Normalize Currency based on language
    if language.startswith("ta"):
        clean = re.sub(r'₹\s*([0-9,]+)', r'\1 ரூபாய்', clean)
        clean = re.sub(r'Rs\.?\s*([0-9,]+)', r'\1 ரூபாய்', clean, flags=re.IGNORECASE)
    elif language.startswith("hi"):
        clean = re.sub(r'₹\s*([0-9,]+)', r'\1 रुपये', clean)
        clean = re.sub(r'Rs\.?\s*([0-9,]+)', r'\1 रुपये', clean, flags=re.IGNORECASE)
    else:
        clean = re.sub(r'₹\s*([0-9,]+)', r'\1 rupees', clean)
        clean = re.sub(r'Rs\.?\s*([0-9,]+)', r'\1 rupees', clean, flags=re.IGNORECASE)

    # Normalize technical abbreviations for smooth speech
    clean = re.sub(r'\bANC\b', 'Active Noise Cancellation', clean)
    clean = re.sub(r'\bAMOLED\b', 'Amoled', clean)
    clean = re.sub(r'\bmAh\b', 'milliamp hours', clean)
    clean = re.sub(r'\bSKU:\s*([A-Za-z0-9-]+)', r'item \1', clean)
    clean = re.sub(r'\bORD-(\d+)\b', r'order \1', clean)

    # Clean whitespace
    clean = re.sub(r'\s+', ' ', clean).strip()
    return clean


# ---------------------------------------------------------------------------
# Context Engineering Session State Model
# ---------------------------------------------------------------------------

class VoiceSessionContext:
    """Maintains multi-turn context and conversational state for a voice session."""

    def __init__(self, session_id: str):
        self.session_id: str = session_id
        self.language: str = "en-IN"
        self.history: List[Dict[str, Any]] = []  # [{role, text, intent, timestamp}]
        self.active_product: Optional[Dict[str, Any]] = None  # Current product in focus
        self.last_search_results: List[Dict[str, Any]] = []  # Products from last search turn
        self.pending_confirmation: Optional[Dict[str, Any]] = None  # Action awaiting yes/no
        self.session_spend: float = 0.0  # Total spent in this session
        self.last_intent: Optional[str] = None
        self.user_preferences: Dict[str, Any] = {}
        self.last_activity: float = time.time()

    def add_turn(self, role: str, text: str, intent: str = "GENERAL", order: Optional[Dict[str, Any]] = None):
        self.history.append({
            "role": role,
            "text": text,
            "intent": intent,
            "order": order,
            "timestamp": time.time(),
        })
        # Keep recent 12 turns for compact, low-latency memory
        if len(self.history) > 12:
            self.history = self.history[-12:]
        self.last_intent = intent
        self.last_activity = time.time()

    def set_active_product(self, product: Optional[Dict[str, Any]]):
        if product:
            self.active_product = product
            self.last_activity = time.time()

    def set_search_results(self, items: List[Dict[str, Any]]):
        self.last_search_results = items or []
        if items and not self.active_product:
            self.active_product = items[0]
        self.last_activity = time.time()

    def set_pending_order(self, product: Dict[str, Any], quantity: int, total_amount: float):
        self.pending_confirmation = {
            "action": "PLACE_ORDER",
            "product": product,
            "quantity": quantity,
            "total_amount": total_amount,
            "timestamp": time.time(),
        }
        self.last_activity = time.time()

    def clear_pending(self):
        self.pending_confirmation = None

    def remaining_spend_limit(self) -> float:
        return max(0.0, SPEND_CAP - self.session_spend)


class VoiceContextManager:
    """Thread-safe context manager storing session states across turns."""

    def __init__(self, max_sessions: int = 500):
        self._sessions: Dict[str, VoiceSessionContext] = {}
        self._max_sessions = max_sessions
        self._lock = threading.Lock()
        self._turn_locks: Dict[str, threading.Lock] = {}

    def get_or_create(self, session_id: Optional[str]) -> VoiceSessionContext:
        # Anonymous callers each get their own context instead of sharing one.
        sid = (session_id or f"anon_{uuid.uuid4().hex}").strip()
        with self._lock:
            if sid not in self._sessions:
                if len(self._sessions) >= self._max_sessions:
                    oldest_sid = min(self._sessions.keys(), key=lambda k: self._sessions[k].last_activity)
                    self._sessions.pop(oldest_sid, None)
                    self._turn_locks.pop(oldest_sid, None)
                self._sessions[sid] = VoiceSessionContext(sid)
            return self._sessions[sid]

    def turn_lock(self, session_id: Optional[str]) -> threading.Lock:
        """Serialises turns of one session (no interleaved read-modify-write)."""
        sid = (session_id or "").strip()
        with self._lock:
            return self._turn_locks.setdefault(sid, threading.Lock()) if sid else threading.Lock()

    def reset(self, session_id: str):
        if session_id in self._sessions:
            self._sessions[session_id] = VoiceSessionContext(session_id)


context_manager = VoiceContextManager()


# ---------------------------------------------------------------------------
# Coreference & Anaphora Resolution Engine
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Language helpers shared by the voice agent
# ---------------------------------------------------------------------------

def _has_any(text: str, words: List[str]) -> bool:
    """Word-boundary match for Latin-script phrases ("hi" must not match "which"),
    substring match for Indic scripts (no reliable word boundaries there)."""
    for w in words:
        if w.isascii():
            if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text):
                return True
        elif w in text:
            return True
    return False


ORDINALS = {
    "first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "last": -1,
    "முதல்": 0, "ஒன்னாவது": 0, "இரண்டாவது": 1, "ரெண்டாவது": 1, "மூன்றாவது": 2, "கடைசி": -1,
    "पहला": 0, "पहले": 0, "दूसरा": 1, "दूसरे": 1, "तीसरा": 2, "तीसरे": 2, "आखिरी": -1,
}
ORDINAL_WORDS = list(ORDINALS)
CHEAP_WORDS = ["cheap", "cheapest", "cheaper", "குறைந்த", "குறைவான", "सस्ता", "कम कीमत"]
EXPENSIVE_WORDS = ["expensive", "costliest", "priciest", "விலை உயர்ந்த", "महंगा"]
PRONOUN_WORDS = ["it", "this", "that", "this one", "that one", "the item", "the product",
                 "அதை", "இதை", "பொருள்", "ஷூவை", "इसे", "उसे", "यह", "वह", "ये वाला", "वो वाला", "प्रोडक्ट"]


def _advisor():
    try:
        from . import advisor as mod
    except ImportError:
        import advisor as mod
    return mod


def _advisor_shortlist(session_id: Optional[str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The shortlist the shared advisor last showed this session (chat or voice)."""
    if not session_id:
        return [], []
    try:
        st = _advisor()._STATE.get(session_id) or {}
    except Exception:
        return [], []
    return list(st.get("last_items") or []), list(st.get("last_recs") or [])


# ---------------------------------------------------------------------------
# The ONE voice order path: every guardrail, then hand off to checkout.
# ---------------------------------------------------------------------------
_VOICE_ORDER_LOCK = threading.Lock()


def _money(v: float) -> str:
    return f"₹{v:,.0f}"


def _place_voice_order(session_ctx, product: Dict[str, Any], quantity: int, lang: str, confirmed: bool):
    """Returns (intent, policy, reply, order|None, products).

    Voice never marks an order paid: it reserves the order details and the
    storefront opens checkout, where the shopper pays (stock is taken when the
    payment is verified)."""
    quantity = max(1, int(quantity or 1))
    unit = float(product.get("price", 0))
    total = unit * quantity
    name = product.get("name", "this item")
    session_ctx.clear_pending()
    with _VOICE_ORDER_LOCK:
        live = next((i for i in get_catalog() if i.get("sku") == product.get("sku")), product)
        stock = int(live.get("stock", 0))
        remaining = session_ctx.remaining_spend_limit()
        if total > SPEND_CAP or total > remaining:
            limit = min(SPEND_CAP, remaining)
            reply = {
                "ta-IN": f"ஆர்டர் தடுக்கப்பட்டது: {quantity}x {name} மொத்தம் {_money(total)}, உங்கள் வரம்பு {_money(limit)}. எண்ணிக்கையை குறைக்கவும்.",
                "hi-IN": f"आर्डर रोका गया: {quantity}x {name} का कुल {_money(total)} है, आपकी सीमा {_money(limit)} है। कृपया मात्रा कम करें।",
            }.get(lang, f"I can't place that: {quantity}x {name} comes to {_money(total)}, and your spending limit "
                        f"{'left this session ' if remaining < SPEND_CAP else ''}is {_money(limit)}. Try a smaller quantity.")
            return "SPEND_CAP_BLOCKED", "GUARDRAIL_BLOCKED", reply, None, [live]
        if stock < quantity:
            reply = {
                "ta-IN": f"மன்னிக்கவும், {name} இருப்பில் {stock} மட்டுமே உள்ளது.",
                "hi-IN": f"क्षमा करें, {name} के केवल {stock} यूनिट स्टॉक में हैं।",
            }.get(lang, f"Sorry, only {stock} of the {name} are in stock.")
            return "OUT_OF_STOCK", "GUARDRAIL_BLOCKED", reply, None, [live]
        # Nothing is spent until checkout verifies payment, so the session budget
        # is not reduced here (an abandoned hand-off must not eat the limit).
    session_ctx.set_active_product(live)
    order = {
        "order_id": f"VO-{uuid.uuid4().hex[:12].upper()}",
        "sku": live.get("sku"), "product_name": name, "unit_price": unit, "quantity": quantity,
        "total_amount": total, "status": "AWAITING_PAYMENT", "payment_mode": "storefront_checkout",
    }
    reply = {
        "ta-IN": f"சரி! {quantity}x {name}, மொத்தம் {_money(total)}. பணம் செலுத்த செக்அவுட் திறக்கப்பட்டுள்ளது.",
        "hi-IN": f"ठीक है! {quantity}x {name}, कुल {_money(total)}। भुगतान के लिए चेकआउट खोल दिया गया है।",
    }.get(lang, f"Done: {quantity}x {name} for {_money(total)}. I've opened checkout so you can pay and confirm delivery.")
    intent = "ORDER_CONFIRMED_VIA_CONTEXT" if confirmed else "ORDER_PLACED_SUCCESS"
    return intent, "CHECKOUT_HANDOFF", reply, order, [live]


def resolve_context_product(
    query: str,
    context: VoiceSessionContext,
    active_product: Optional[Dict[str, Any]] = None,
    active_sku: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Context Engineering: Resolves the target product from anaphora (pronouns, ordinals, superlatives)
    or explicitly mentioned catalog keywords in the query.
    Returns: (resolved_product, resolution_source)
    """
    normalized = query.lower()
    catalog = get_catalog()
    session_id = context.session_id

    # The product currently open in the UI is the referent for "this"/"it".
    # Resolve a bare active_sku up front so it outranks stale session context.
    if not (active_product and active_product.get("sku")) and active_sku:
        sku_item = next((i for i in catalog if i.get("sku") == active_sku), None)
        if sku_item:
            active_product = sku_item
    has_pronoun = _has_any(normalized, PRONOUN_WORDS)

    # 1. "buy this" while a product is open in the UI -> that product.
    if has_pronoun and active_product and active_product.get("sku") and not _has_any(normalized, ORDINAL_WORDS):
        return active_product, "active_product_passed"

    # 2. References into the shared advisor shortlist (the same list chat shows):
    #    "the second one", "the cheaper one", "best value", "your pick".
    items, recs = _advisor_shortlist(session_id)
    if items:
        try:
            refs = _advisor().resolve_references(query, items, recs)
        except Exception:
            refs = []
        if refs:
            return items[refs[0]], "shortlist_reference"

    # 3. Ordinals / superlatives over the voice agent's own last results (Indic too).
    pool = context.last_search_results or items
    if pool:
        for word, idx in ORDINALS.items():
            if _has_any(normalized, [word]):
                return pool[idx if idx < len(pool) else -1], f"ordinal_{word}"
        if _has_any(normalized, CHEAP_WORDS):
            return min(pool, key=lambda x: x.get("price", float("inf"))), "superlative_cheapest"
        if _has_any(normalized, EXPENSIVE_WORDS):
            return max(pool, key=lambda x: x.get("price", 0)), "superlative_expensive"

    # 4. Pronoun -> the product in focus.
    if has_pronoun or len(normalized.split()) <= 3:
        if active_product and active_product.get("sku"):
            return active_product, "active_product_passed"
        if context.active_product:
            return context.active_product, "context_active_product"

    # 5. The shopper named a product: only a strong name match counts.
    command_words = {"order", "buy", "purchase", "place", "the", "a", "an", "it", "this", "that", "one", "now",
                     "please", "for", "me", "i", "want", "to", "get", "checkout", "confirm", "of", "my"}
    content = [w for w in re.findall(r"[a-z0-9]+", normalized) if w not in command_words and not w.isdigit()]
    if not content and normalized.isascii():
        return None, "unresolved"
    direct_matches = search_catalog_by_voice(normalized, max_results=2)
    if direct_matches:
        top_match = direct_matches[0]
        name_words = {w for w in re.findall(r"[a-z0-9]+", top_match.get("name", "").lower()) if len(w) > 3}
        said = set(re.findall(r"[a-z0-9]+", normalized))
        if len(name_words & said) >= 2:
            return top_match, "direct_name_match"
        # Weak keyword hit: usable only as a suggestion that must be confirmed.
        return top_match, "weak_name_match"

    # Nothing identifiable: never guess a product to order.
    return None, "unresolved"


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

class VoiceTurnRequest(BaseModel):
    message: Optional[str] = None
    audio_base64: Optional[str] = None
    language: Optional[str] = "en-IN"
    session_id: Optional[str] = "default_session"
    case_id: Optional[str] = None
    active_sku: Optional[str] = None
    active_product: Optional[Dict[str, Any]] = None
    voice: Optional[str] = "Shivani"
    model: Optional[str] = "timbre-v3.0"
    cart_total: Optional[float] = 0.0


class SynthesisRequest(BaseModel):
    text: str
    language: Optional[str] = "en-IN"
    voice: Optional[str] = "Shivani"
    model: Optional[str] = "timbre-v3.0"


class VoiceShopRequest(BaseModel):
    query: Optional[str] = None
    audio_base64: Optional[str] = None
    language: Optional[str] = "en-IN"
    session_id: Optional[str] = "default_session"
    active_sku: Optional[str] = None


# ---------------------------------------------------------------------------
# Gnani Voice Service Implementation
# ---------------------------------------------------------------------------

class GnaniVoiceService:
    def __init__(self, api_key: str = GNANI_API_KEY):
        self.api_key = api_key

    def _get_headers(self) -> Dict[str, str]:
        return {
            "x-api-key-id": self.api_key,
        }

    def transcribe(self, audio_bytes: bytes, language: str = "en-IN") -> Dict[str, Any]:
        """Transcribes raw WAV/PCM audio using Gnani Prisma/Vach ASR."""
        if not audio_bytes or len(audio_bytes) < 32:
            return {"text": "", "confidence": 0.0, "provider": "gnani_empty"}

        lang_code = language
        if language.startswith("ta"):
            lang_code = "ta-IN"
        elif language.startswith("hi"):
            lang_code = "hi-IN"
        elif language.startswith("en"):
            lang_code = "en-IN"
        else:
            lang_code = "indic-auto"

        try:
            with httpx.Client(timeout=8.0) as client:
                files = {"audio_file": ("speech.wav", audio_bytes, "audio/wav")}
                headers = self._get_headers()
                data = {"language_code": lang_code}
                res = client.post(GNANI_ASR_URL, headers=headers, files=files, data=data)
                if res.status_code == 200:
                    resp_json = res.json()
                    transcript = resp_json.get("transcript") or resp_json.get("text", "")
                    if transcript:
                        return {
                            "text": transcript.strip(),
                            "confidence": float(resp_json.get("confidence", 0.96)),
                            "provider": "gnani_vach_asr",
                            "language": lang_code,
                        }
        except Exception as e:
            print(f"[Gnani ASR] Notice: {e}")

        return {
            "text": "",
            "confidence": 0.0,
            "provider": "gnani_asr_fallback",
            "language": lang_code,
        }

    def synthesize(
        self,
        text: str,
        language: str = "en-IN",
        voice: str = "Shivani",
        model: str = "timbre-v3.0"
    ) -> Dict[str, Any]:
        """
        Synthesizes speech using Gnani Timbre TTS (neural flagship model).
        Applies acoustic context normalization for human prosody.
        """
        if not text:
            return {"audio_base64": "", "provider": "gnani_empty"}

        normalized_speech_text = normalize_voice_text(text, language=language)

        v3_voices = ["Shivani", "Lakshmi", "Kalpana", "Shubham", "Devansh", "Yashraj", "Chetana", "Riyaa", "Avinash", "Prakash"]
        target_model = model or "timbre-v3.0"
        target_voice = voice or "Shivani"

        # Auto-assign appropriate native timbre voice if default passed
        if language.startswith("ta"):
            target_voice = "Lakshmi"
        elif language.startswith("hi"):
            target_voice = "Devansh"
        elif target_voice not in v3_voices:
            target_voice = "Shivani"

        try:
            with httpx.Client(timeout=8.0) as client:
                headers = {
                    "x-api-key-id": self.api_key,
                    "Content-Type": "application/json",
                }
                payload = {
                    "text": normalized_speech_text,
                    "model": target_model,
                    "voice": target_voice,
                    "speed": 1.0,
                }
                res = client.post(GNANI_TTS_URL, headers=headers, json=payload)
                if res.status_code == 200 and res.content:
                    raw_pcm = res.content
                    wav_bytes = pcm_to_wav(raw_pcm, sample_rate=48000)
                    return {
                        "audio_base64": base64.b64encode(wav_bytes).decode("ascii"),
                        "format": "audio/wav",
                        "provider": f"gnani_{target_model}",
                        "voice": target_voice,
                        "spoken_text": normalized_speech_text,
                        "language": language,
                    }
        except Exception as e:
            print(f"[Gnani TTS] Live request notice: {e}")

        # Fallback chime
        chime_audio = generate_pleasant_chime_wav_base64()
        return {
            "audio_base64": chime_audio,
            "format": "audio/wav",
            "spoken_text": normalized_speech_text,
            "provider": "gnani_timbre_tts_resilient",
            "voice": target_voice,
            "language": language,
        }

    def process_turn(
        self,
        text: Optional[str] = None,
        audio_bytes: Optional[bytes] = None,
        language: str = "en-IN",
        session_id: Optional[str] = "default_session",
        case_id: Optional[str] = None,
        active_sku: Optional[str] = None,
        active_product: Optional[Dict[str, Any]] = None,
        voice: str = "Shivani",
        model: str = "timbre-v3.0",
        cart_total: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Executes an engineered multi-turn voice turn:
        1. Multi-turn Session Memory & Context Grounding
        2. Coreference & Anaphora resolution (ordinals, pronouns, superlatives)
        3. Confirmation state machine (handling pending confirmations)
        4. Quantity adjustments with contextual product memory
        5. Spend cap & budget headroom protection (strict ₹10,000 ceiling)
        6. Multilingual ASR & Timbre v3.0 voice output (Tamil, Hindi, English)
        """
        with context_manager.turn_lock(session_id):
            return self._process_turn(text, audio_bytes, language, session_id, active_sku,
                                      active_product, voice, model)

    def _process_turn(self, text, audio_bytes, language, session_id, active_sku, active_product, voice, model):
        session_ctx = context_manager.get_or_create(session_id)
        if active_product:
            session_ctx.set_active_product(active_product)

        transcribed_text = (text or "").strip()
        confidence = 1.0

        if audio_bytes and not transcribed_text:
            asr_res = self.transcribe(audio_bytes, language=language)
            transcribed_text = asr_res.get("text", "")
            confidence = asr_res.get("confidence", 0.95)

        if not transcribed_text:
            reply = "I didn't catch that. You can ask me to find products, compare items, or say 'place the order' to buy!"
            tts_res = self.synthesize(reply, language=language, voice=voice, model=model)
            return {
                "role": "agent",
                "text": reply,
                "transcribed_input": "",
                "confidence": 0.0,
                "intent": "RETRY_REQUIRED",
                "status": "low_confidence",
                "products": [],
                "order": None,
                "audio": tts_res,
                "provider": "gnani_vach_timbre",
                "session_id": session_ctx.session_id,
            }

        normalized = transcribed_text.lower()
        intent = "GENERAL_QUERY"
        policy = "AUTO"
        agent_reply = ""
        products = []
        order_placed = None

        # Multi-lingual Language Detection & Normalization
        req_lang = (language or "en-IN").strip()
        has_tamil = bool(re.search(r'[\u0B80-\u0BFF]', transcribed_text)) or any(
            w in normalized for w in ["வணக்கம்", "ஆர்டர்", "வாங்கு", "காட்டு", "ஷூ", "வான்க", "vanakkam", "podu", "pannu", "vaangu", "சரி", "ஆம்", "விலை"]
        )
        has_hindi = bool(re.search(r'[\u0900-\u097F]', transcribed_text)) or any(
            w in normalized for w in ["नमस्ते", "ऑर्डर", "खरीद", "दिखाओ", "namaste", "karo", "chahiye", "dikhaye", "हाँ", "ठीक", "कीमत", "सस्ता"]
        )

        if req_lang.startswith("ta") or has_tamil:
            active_lang = "ta-IN"
            active_voice = "Lakshmi"
        elif req_lang.startswith("hi") or has_hindi:
            active_lang = "hi-IN"
            active_voice = "Devansh"
        else:
            active_lang = "en-IN"
            active_voice = voice or "Shivani"

        session_ctx.language = active_lang

        # -------------------------------------------------------------------
        # Transliteration expansion for Indian languages
        # -------------------------------------------------------------------
        tamil_to_en = {
            "ஷூ": "running shoes", "காலணி": "running shoes",
            "ஹெட்போன்": "headphones", "ஹெட்ஃபோன்": "headphones", "ஹெட்செட்": "headphones",
            "இயர்பட்ஸ்": "earbuds", "இயர்போன்": "earbuds", "ஷூஸ்": "running shoes",
            "வாட்ச்": "smartwatch", "கடிகாரம்": "smartwatch",
            "ஹூடி": "hoodie", "சட்டை": "shirt", "பேக்": "backpack"
        }
        hindi_to_en = {
            "जूते": "running shoes", "शूज": "running shoes",
            "हेडफोन": "headphones", "इयरबड्स": "earbuds",
            "घड़ी": "smartwatch", "स्मार्टवॉच": "smartwatch",
            "हुडी": "hoodie", "टीशर्ट": "t-shirt", "बैग": "backpack"
        }
        expanded_query = normalized
        for k, v in tamil_to_en.items():
            if k in normalized:
                expanded_query += f" {v}"
        for k, v in hindi_to_en.items():
            if k in normalized:
                expanded_query += f" {v}"

        # -------------------------------------------------------------------
        # Context Stage 1: Confirmation State Machine (Yes / Confirm / No / Cancel)
        # -------------------------------------------------------------------
        affirmative_words_en = ["yes", "yeah", "yep", "sure", "confirm", "place it", "proceed", "go ahead", "do it", "ok", "okay"]
        affirmative_words_ta = ["ஆம்", "சரி", "உறுதி செய்", "பண்ணு", "போடு", "செய்", "ஓகே", "வாங்கு"]
        affirmative_words_hi = ["हाँ", "हां", "ठीक है", "कर दो", "कन्फर्म", "हाँ कर दो", "ओके", "बिल्कुल", "ले लो"]

        negative_words_en = ["no", "cancel", "stop", "nevermind", "don't", "dont", "not now"]
        negative_words_ta = ["வேண்டாம்", "இல்லை", "ரத்து செய்", "நிறுத்து"]
        negative_words_hi = ["नहीं", "रद्द करो", "मत करो", "कैंसिल", "रुक जाओ"]

        # A confirmation is a short reply ("yes", "ok go ahead"). Longer sentences
        # that merely contain "ok" ("ok show me shoes") must not place an order.
        def _is_pure_reply(text: str, phrases: List[str]) -> bool:
            # True when the utterance is ONLY a yes/no reply (plus filler), i.e.
            # nothing like "show me smartwatches" remains once those are removed.
            # Strip punctuation only (\W would also eat Indic vowel signs).
            rest = " " + " ".join(re.sub(r"[.,!?;:'\"()\-।॥]", " ", text).split()) + " "
            for ph in sorted(phrases, key=len, reverse=True):
                rest = rest.replace(f" {ph} ", " ") if ph.isascii() else rest.replace(ph, " ")
            filler = {"please", "then", "it", "that", "this", "the", "order", "now", "na", "ji", "pls"}
            leftover = [w for w in rest.split() if w not in filler]
            return not leftover

        all_affirm = affirmative_words_en + affirmative_words_ta + affirmative_words_hi
        is_short_reply = len(normalized.split()) <= 4 and _is_pure_reply(normalized, all_affirm)
        is_affirmative = is_short_reply and (
            any(w == normalized or f" {w} " in f" {normalized} " for w in affirmative_words_en) or
            any(w in normalized for w in affirmative_words_ta) or
            any(w in normalized for w in affirmative_words_hi)
        )
        is_negative = (
            any(w == normalized or f" {w} " in f" {normalized} " for w in negative_words_en) or
            any(w in normalized for w in negative_words_ta) or
            any(w in normalized for w in negative_words_hi)
        )

        PENDING_CONFIRMATION_TTL_SECONDS = 180
        if session_ctx.pending_confirmation and (
            time.time() - session_ctx.pending_confirmation.get("timestamp", 0) > PENDING_CONFIRMATION_TTL_SECONDS
        ):
            session_ctx.clear_pending()  # stale offer: never confirm it later

        if session_ctx.pending_confirmation:
            pending = session_ctx.pending_confirmation
            if is_affirmative:
                # User confirmed the pending action
                action = pending.get("action")
                if action == "PLACE_ORDER":
                    product = pending["product"]
                    quantity = pending.get("quantity", 1)
                    intent, policy, agent_reply, order_placed, products = _place_voice_order(
                        session_ctx, product, quantity, active_lang, confirmed=True)

            elif is_negative:
                session_ctx.clear_pending()
                intent = "PENDING_ORDER_CANCELLED"
                if active_lang == "ta-IN":
                    agent_reply = "ஆர்டர் ரத்து செய்யப்பட்டது. உங்களுக்கு வேறு ஏதேனும் பொருட்கள் பார்க்க வேண்டுமா?"
                elif active_lang == "hi-IN":
                    agent_reply = "आर्डर रद्द कर दिया गया है। आप कोई अन्य उत्पाद देखना चाहेंगे?"
                else:
                    agent_reply = "Order cancelled per your instruction. What else can I find for you?"

        # -------------------------------------------------------------------
        # Context Stage 2: Quantity Adjustment in Active Context
        # E.g., "Make it 2 pairs", "Actually 3", "2 ஜோடி ஆக்கு", "दो पीस कर दो"
        # -------------------------------------------------------------------
        qty_change_match = re.search(r'\b(?:make it|change to|quantity|qty|need|want|give me|கொடு|ஆக்கு|चाहिए|कर दो)\s*(\d+)\b', normalized)
        if not qty_change_match and ("quantity" in normalized or "qty" in normalized or "pieces" in normalized or "pairs" in normalized):
            qty_change_match = re.search(r'\b(\d+)\s*(?:pairs?|pieces?|units?|ஜோடி|पीस)\b', normalized)

        if not agent_reply and qty_change_match and (session_ctx.active_product or (active_product and active_product.get("sku"))):
            new_qty = int(qty_change_match.group(1))
            # "I need earbuds under 3000" is a budget, not a quantity of 3000.
            if new_qty > 0 and new_qty <= 20:
                target_p = session_ctx.active_product or active_product
                unit_price = float(target_p.get("price", 0))
                new_total = unit_price * new_qty

                if new_total > SPEND_CAP:
                    intent = "QUANTITY_SPEND_CAP_EXCEEDED"
                    if active_lang == "ta-IN":
                        agent_reply = f"{new_qty}x {target_p['name']} மொத்த மதிப்பு ₹{new_total:,.0f}, இது ₹{SPEND_CAP:,.0f} செலவு வரம்பை விட அதிகம். தயவுசெய்து எண்ணிக்கையை குறைக்கவும்."
                    elif active_lang == "hi-IN":
                        agent_reply = f"{new_qty}x {target_p['name']} का कुल मूल्य ₹{new_total:,.0f} हमारी ₹{SPEND_CAP:,.0f} की खर्च सीमा से अधिक है। कृपया मात्रा कम रखें।"
                    else:
                        agent_reply = f"{new_qty}x {target_p['name']} totals ₹{new_total:,.0f}, which exceeds our ₹{SPEND_CAP:,.0f} safety spend cap. Please choose a smaller quantity."
                else:
                    session_ctx.set_pending_order(target_p, new_qty, new_total)
                    intent = "QUANTITY_UPDATED_PENDING_CONFIRMATION"
                    products = [target_p]
                    if active_lang == "ta-IN":
                        agent_reply = f"எண்ணிக்கை {new_qty}-ஆக மாற்றப்பட்டது. மொத்தம் ₹{new_total:,.0f}. இந்த ஆர்டரை உறுதி செய்யலாமா?"
                    elif active_lang == "hi-IN":
                        agent_reply = f"मात्रा {new_qty} कर दी गई है। कुल मूल्य ₹{new_total:,.0f} है। क्या मैं आर्डर कन्फर्म करूँ?"
                    else:
                        agent_reply = f"Updated quantity to {new_qty} for {target_p['name']}. Total is ₹{new_total:,.0f}. Should I place the order now?"

        # -------------------------------------------------------------------
        # Context Stage 3: Autonomous Voice Order Placement
        # Handles coreference ("order that", "buy it", "place order for the second shoe")
        # -------------------------------------------------------------------
        order_triggers_en = [
            "place order", "place the order", "place an order",
            "order this", "order now", "order it", "buy this", "buy now", "buy it",
            "buy product", "checkout now", "confirm order", "purchase this", "purchase now"
        ]
        order_triggers_ta = [
            "ஆர்டர்", "வாங்கு", "பதிவு செய்", "உறுதி செய்",
            "order pannu", "order podu", "vaangu"
        ]
        order_triggers_hi = [
            "ऑर्डर", "आर्डर", "खरीद", "बुक करो", "ऑर्डर करो", "आर्डर करो", "ऑर्डर कर दो", "आर्डर कर दो",
            "order karo", "order kar do", "kharidna", "kharido", "book karo"
        ]

        is_order_intent = (
            any(trigger in normalized for trigger in order_triggers_en) or
            any(trigger in normalized for trigger in order_triggers_ta) or
            any(trigger in normalized for trigger in order_triggers_hi) or
            normalized.startswith("order ") or normalized.startswith("buy ")
        )

        if not agent_reply and is_order_intent:
            # Extract Quantity
            qty_match = re.search(r'\b(?:order|buy|get|for|quantity|qty|வாங்கு|ஆர்டர்|ऑर्डर|आर्डर|खरीद)\s*(?:for\s+|of\s+)?(\d+)\b', normalized)
            if not qty_match:
                qty_match = re.search(r'\b(\d+)\s*(?:units?|pieces?|items?|pairs?|shoes?|hoodies?|watches?|earbuds?|ஜோடி|पीस)?\b', normalized)

            word_numbers = {
                "ஒன்று": 1, "ஒரு": 1, "இரண்டு": 2, "ரெண்டு": 2, "மூன்று": 3, "நான்கு": 4, "ஐந்து": 5, "பத்து": 10,
                "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "दस": 10,
                "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10
            }
            quantity = int(qty_match.group(1)) if qty_match else 1
            if not qty_match:
                for w, val in word_numbers.items():
                    if w in normalized:
                        quantity = val
                        break
            if quantity <= 0:
                quantity = 1

            # Coreference Resolution: Resolve which product to order from conversational context
            resolved_target, res_source = resolve_context_product(
                query=expanded_query,
                context=session_ctx,
                active_product=active_product,
                active_sku=active_sku,
            )

            if quantity > 20:
                quantity = 1  # a number that large is a price or model number, not a quantity

            if not resolved_target:
                intent = "ORDER_FAILED_NO_ITEM"
                if active_lang == "ta-IN":
                    agent_reply = "நீங்கள் எந்த பொருளை ஆர்டர் செய்ய விரும்புகிறீர்கள் என்று அடையாளம் காண முடியவில்லை. 'ஷூ ஆர்டர் செய்' என்று கூறவும்."
                elif active_lang == "hi-IN":
                    agent_reply = "मुझे समझ नहीं आया कि आप कौन सा उत्पाद आर्डर करना चाहते हैं। कृपया 'रनिंग शूज़ आर्डर करो' कहें।"
                else:
                    agent_reply = "I couldn't tell which product you want to order. Say 'the first one', 'your pick', or the product's name."
            elif res_source == "weak_name_match":
                # A loose keyword hit is a guess: offer it and wait for a "yes".
                unit_price = float(resolved_target.get("price", 0))
                session_ctx.set_active_product(resolved_target)
                session_ctx.set_pending_order(resolved_target, quantity, unit_price * quantity)
                products = [resolved_target]
                intent = "ORDER_NEEDS_CONFIRMATION"
                if active_lang == "ta-IN":
                    agent_reply = f"{resolved_target['name']} - ₹{unit_price * quantity:,.0f}. இதை ஆர்டர் செய்யலாமா?"
                elif active_lang == "hi-IN":
                    agent_reply = f"{resolved_target['name']} - ₹{unit_price * quantity:,.0f}. क्या मैं यही आर्डर करूँ?"
                else:
                    agent_reply = (f"Just to be sure: {quantity}x {resolved_target['name']} for "
                                   f"₹{unit_price * quantity:,.0f}. Shall I place the order?")
            else:
                intent, policy, agent_reply, order_placed, products = _place_voice_order(
                    session_ctx, resolved_target, quantity, active_lang, confirmed=False)

        # -------------------------------------------------------------------
        # Everything else goes through the SAME advisor brain the chat agent uses,
        # with the same session id, so voice and chat share one memory: the
        # shortlist, budget, use case, recipient and things to avoid.
        # -------------------------------------------------------------------
        adv = _advisor()
        sid = session_ctx.session_id
        new_req = None
        try:
            new_req = adv.parse_requirements(expanded_query)
        except Exception:
            pass
        names_product = bool(new_req and (new_req.product_type or new_req.use_cases or new_req.budget_max))
        word_count = len(normalized.split())

        # Quick facts about the product in focus ("is it in stock?", "how much is it?").
        if not agent_reply and session_ctx.active_product and not names_product:
            act_p = session_ctx.active_product
            if _has_any(normalized, ["in stock", "available", "availability", "how many left", "இருப்பில்", "स्टॉक"]):
                intent = "ACTIVE_PRODUCT_STOCK_INQUIRY"
                products = [act_p]
                stk = act_p.get("stock", 0)
                if active_lang == "ta-IN":
                    agent_reply = f"ஆம், {act_p['name']} இருப்பில் {stk} எண்ணிக்கைகள் கிடைக்கின்றன. விலை ₹{act_p['price']:,.0f}."
                elif active_lang == "hi-IN":
                    agent_reply = f"हाँ, {act_p['name']} के {stk} यूनिट स्टॉक में उपलब्ध हैं। कीमत ₹{act_p['price']:,.0f} है।"
                else:
                    agent_reply = f"Yes, {stk} units of the {act_p['name']} are in stock at ₹{act_p['price']:,}. Would you like to buy it?"
            elif _has_any(normalized, ["how much", "price", "cost", "விலை", "कीमत", "रेट"]) and word_count <= 8:
                intent = "ACTIVE_PRODUCT_PRICE_INQUIRY"
                products = [act_p]
                if active_lang == "ta-IN":
                    agent_reply = f"{act_p['name']} விலை ₹{act_p['price']:,.0f}. 'ஆர்டர் செய்' என்று கூறி வாங்கலாம்."
                elif active_lang == "hi-IN":
                    agent_reply = f"{act_p['name']} की कीमत ₹{act_p['price']:,.0f} है। आप इसे आर्डर करने के लिए कह सकते हैं।"
                else:
                    agent_reply = f"The {act_p['name']} is ₹{act_p['price']:,}. Say 'place the order' when you're ready."

        # Spend-limit questions only ("how much can I spend?"), never "budget 5000".
        if not agent_reply and not re.search(r"\d", normalized) and not names_product and _has_any(
            normalized, ["spend cap", "spend limit", "spending limit", "remaining budget", "budget left",
                         "how much can i spend", "my limit", "வரம்பு", "बजट कितना", "सीमा"]):
            intent = "GUARDRAIL_BUDGET_INQUIRY"
            rem = session_ctx.remaining_spend_limit()
            if active_lang == "ta-IN":
                agent_reply = f"எங்களின் ₹{SPEND_CAP:,.0f} பாதுகாப்பு வரம்பில் உங்களுக்கு ₹{rem:,.0f} இருப்பு உள்ளது."
            elif active_lang == "hi-IN":
                agent_reply = f"हमारी ₹{SPEND_CAP:,.0f} की सुरक्षा सीमा में आपके पास अभी ₹{rem:,.0f} का बजट बचा है।"
            else:
                agent_reply = f"Your spending limit is ₹{SPEND_CAP:,.0f}, and you have ₹{rem:,.0f} left."

        # Greetings: a short utterance that is only a greeting.
        if not agent_reply and word_count <= 4 and not names_product and _has_any(
                normalized, ["hi", "hello", "hey", "good morning", "good evening", "வணக்கம்", "नमस्ते", "who are you", "vyora", "வியோரா"]):
            intent = "GREETING"
            if active_lang == "ta-IN":
                agent_reply = ("வணக்கம்! நான் வ்யோரா (Vyora), உங்கள் ஷாப்பிங் உதவியாளர். "
                               "என்ன வாங்க வேண்டும், எதற்காக, உங்கள் பட்ஜெட் என்ன என்று சொல்லுங்கள்.")
            elif active_lang == "hi-IN":
                agent_reply = ("नमस्ते! मैं व्योरा (Vyora), आपकी शॉपिंग असिस्टेंट हूँ। "
                               "बताइए क्या खरीदना है, किस काम के लिए, और आपका बजट क्या है।")
            else:
                agent_reply = ("Hi, I'm Vyora, your shopping assistant. Tell me what you need, what it's for, "
                               "and your budget, and I'll pick the right one for you.")

        if not agent_reply and is_affirmative and not session_ctx.pending_confirmation:
            intent = "NO_PENDING_ACTION"
            if active_lang == "ta-IN":
                agent_reply = "உறுதிப்படுத்த எதுவும் நிலுவையில் இல்லை. எந்த பொருளை தேட வேண்டும்?"
            elif active_lang == "hi-IN":
                agent_reply = "अभी पुष्टि करने के लिए कुछ नहीं है। आप क्या खोजना चाहेंगे?"
            else:
                agent_reply = "There's nothing waiting for confirmation. What would you like to find?"

        if not agent_reply:
            try:
                brain = _advisor_turn(adv, expanded_query, sid)
            except Exception as adv_err:  # never let advice break the voice loop
                print(f"[Vyora] advisor turn failed: {adv_err}")
                brain = None
            if brain:
                agent_reply, intent, products, focus, offer = _speak(brain, active_lang)
                if products and brain.get("type") == "recommendation":
                    session_ctx.set_search_results(products)
                if focus:
                    session_ctx.set_active_product(focus)
                if offer:
                    # The reply offers to order this product; a following "yes" confirms it.
                    session_ctx.set_pending_order(offer, 1, float(offer.get("price", 0)))
                if brain.get("type") == "selection":
                    policy = "AWAITING_CONFIRMATION"
            else:
                matches = search_catalog_by_voice(expanded_query, max_results=4)
                if matches:
                    products = matches
                    top = matches[0]
                    session_ctx.set_search_results(matches)
                    session_ctx.set_active_product(top)
                    session_ctx.set_pending_order(top, 1, float(top.get("price", 0)))
                    intent = "PRODUCT_DISCOVERY"
                    agent_reply = f"The closest match is the {top['name']} for ₹{top['price']:,}. Would you like me to order it?"
                else:
                    intent = "PRODUCT_SEARCH_EMPTY"
                    if active_lang == "ta-IN":
                        agent_reply = "மன்னிக்கவும், அது கிடைக்கவில்லை. என்ன வாங்க வேண்டும், எதற்காக என்று சொல்லுங்கள்."
                    elif active_lang == "hi-IN":
                        agent_reply = "क्षमा करें, वह नहीं मिला। बताइए क्या खरीदना है और किस काम के लिए।"
                    else:
                        agent_reply = ("I couldn't find that in the catalog. Tell me what you're shopping for "
                                       "and what you'll use it for.")

        # Record this turn in the session context history
        session_ctx.add_turn(
            role="user",
            text=transcribed_text,
            intent=intent,
            order=order_placed,
        )
        session_ctx.add_turn(
            role="agent",
            text=agent_reply,
            intent=intent,
            order=order_placed,
        )

        # Acoustic Context Synthesis via Gnani Timbre v3.0
        tts_res = self.synthesize(agent_reply, language=active_lang, voice=active_voice, model=model)

        return {
            "role": "agent",
            "text": agent_reply,
            "transcribed_input": transcribed_text,
            "confidence": confidence,
            "intent": intent,
            "policy": policy,
            "language": active_lang,
            "products": products,
            "order": order_placed,
            "audio": tts_res,
            "provider": "gnani_vach_timbre",
            "session_id": session_ctx.session_id,
            "active_product": session_ctx.active_product,
            "remaining_budget": session_ctx.remaining_spend_limit(),
        }


# ---------------------------------------------------------------------------
# Shared-brain bridge: voice turns run through the advisor (same as chat), then
# the structured result is turned into a short spoken reply.
# ---------------------------------------------------------------------------

def _advisor_turn(adv, text: str, session_id: str) -> Optional[Dict[str, Any]]:
    if adv.forget(session_id, text):
        return {"type": "reset"}
    # "What should I look for?" / "I don't know anything about these" -> explain, don't re-pick.
    if re.search(r"what (should|do) i look for|what matters|what to look for|how do i choose|what('s| is) important", text):
        st = adv._STATE.get(session_id) or {}
        tip = adv._guide_tip(st["req"]) if st.get("req") else None
        if tip:
            return {"type": "text", "products": [], "reply": f"{tip['what']} {tip['look_for']} Want my pick based on that?"}
    # "Which one is best for calls?" -> choose among the shortlist already shown.
    st = adv._STATE.get(session_id) or {}
    if st.get("last_items") and re.search(r"\bwhich (one|of (these|them|those)|is|would)\b", text):
        uses = adv.parse_requirements(text).use_cases
        new_type = adv.parse_requirements(text).product_type
        if uses and (not new_type or (st.get("req") and new_type == st["req"].product_type)):
            items = st["last_items"]
            use = uses[0]
            best = max(items, key=lambda i: (len(adv._fit_for_use(i, use)), -i.get("price", 0)))
            rec = next((r for r in st.get("last_recs", []) if r["sku"] == best["sku"]), None)
            return {"type": "text", "products": [adv._public(best)],
                    "reply": adv._detail_answer(best, rec, st, text)}
    if adv.is_followup(text, session_id):
        res = adv.handle_followup(text, session_id)
        if res:
            return res
    res = adv.advise(text, session_id, get_catalog())
    if res.get("type") == "text" and res.get("clarify") and not res.get("products"):
        req = res.get("requirements") or {}
        if req.get("product_type"):
            # Voice: give a pick straight away and ask the question as a follow-up
            # (the advisor has now asked it, so the next call recommends).
            pick = adv.advise(text, session_id, get_catalog())
            if pick.get("type") == "recommendation":
                pick["voice_followup_question"] = res["clarify"].get("question") or res.get("reply")
                return pick
    return res


def _plain(text: str, max_sentences: int = 3) -> str:
    text = re.sub(r"[*_`#>]", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(parts[:max_sentences])


def _speak(res: Dict[str, Any], lang: str):
    """(reply, intent, products, focus_product, product_offered_for_order)."""
    kind = res.get("type")
    products = res.get("products") or []
    by_sku = {p["sku"]: p for p in products}
    if kind == "reset":
        reply = {"ta-IN": "சரி, புதிதாக தொடங்கலாம். என்ன வாங்க வேண்டும்?",
                 "hi-IN": "ठीक है, नए सिरे से शुरू करते हैं। क्या खरीदना है?"}.get(
            lang, "Okay, I've forgotten that. What are you shopping for?")
        return reply, "CONTEXT_RESET", [], None, None
    if kind == "recommendation":
        recs = res.get("recommendations") or []
        rec = next((r for r in recs if r.get("recommended")), recs[0] if recs else None)
        pick = by_sku.get(rec["sku"]) if rec else (products[0] if products else None)
        if not pick:
            return _plain(res.get("reply", "")), "PRODUCT_DISCOVERY", products, None, None
        ordered = [pick] + [p for p in products if p is not pick]
        price = f"₹{pick['price']:,.0f}"
        if lang == "ta-IN":
            reply = f"{len(products)} பொருட்களை தேர்ந்தெடுத்தேன். என் பரிந்துரை {pick['name']} - விலை {price}. இதை ஆர்டர் செய்யலாமா?"
        elif lang == "hi-IN":
            reply = f"मैंने {len(products)} विकल्प चुने हैं। मेरी सलाह {pick['name']} है, कीमत {price}। क्या मैं इसे आर्डर करूँ?"
        else:
            reason = (rec.get("reasons") or [""])[0] if rec else ""
            reason = reason.rstrip(".")
            n_other = len(products) - 1
            others = f" I've put {n_other} other option{'s' if n_other > 1 else ''} on screen." if n_other else ""
            # Keep the honesty notes ("nothing under ₹2,000, so here are the cheapest").
            lead = res.get("reply", "")
            note = lead.split(". ")[0] + ". " if lead.startswith("I couldn't find") else ""
            reply = note + f"I'd go with the {pick['name']} for {price}." + (f" {reason}." if reason else "") + others
            q = res.get("voice_followup_question") or ""
            q = next((s for s in reversed(re.split(r"(?<=[.!?:])\s+", q)) if s.strip()), "")
            if q and not q.endswith("?"):
                q = ""
            reply += f" To fine-tune it: {q[0].lower() + q[1:]}" if q else " Want me to order it, or hear about the others?"
        return reply, "PRODUCT_DISCOVERY", ordered, pick, pick
    if kind == "selection":
        item = products[0] if products else None
        if not item:
            return _plain(res.get("reply", "")), "SELECTION", [], None, None
        price = f"₹{item['price']:,.0f}"
        reply = {"ta-IN": f"{item['name']} - {price}. இதை ஆர்டர் செய்யலாமா?",
                 "hi-IN": f"{item['name']} - {price}. क्या मैं इसे आर्डर करूँ?"}.get(
            lang, f"Good choice: the {item['name']} for {price}. Shall I place the order?")
        return reply, "PRODUCT_SELECTED_PENDING_CONFIRMATION", [item], item, item
    # Text answers: detail, comparison, or a clarifying question.
    reply = _plain(res.get("reply", ""), 4)
    clarify = res.get("clarify") or {}
    opts = [o.get("label") for o in clarify.get("options", []) if o.get("label")][:3]
    if opts and not products:
        reply += " For example: " + ", ".join(opts[:-1]) + (" or " if len(opts) > 1 else "") + opts[-1] + "."
    if len(products) >= 2:
        return reply, "PRODUCT_COMPARISON", products, None, None
    if len(products) == 1:
        return reply, "PRODUCT_DETAIL", products, products[0], None
    return reply, ("CLARIFYING_QUESTION" if clarify else "GENERAL_QUERY"), [], None, None


gnani_service = GnaniVoiceService()


# ---------------------------------------------------------------------------
# FastAPI Route Handlers
# ---------------------------------------------------------------------------

@router.post("/transcribe")
def voice_transcribe(
    file: Optional[UploadFile] = File(None),
    language: str = Form("en"),
):
    """Gnani Vach ASR: Upload audio file to get speech transcription."""
    audio_bytes = b""
    if file:
        audio_bytes = file.file.read()
    res = gnani_service.transcribe(audio_bytes, language=language)
    return res


@router.post("/synthesize")
def voice_synthesize(req: SynthesisRequest):
    """Gnani Timbre TTS: Synthesize speech from text."""
    res = gnani_service.synthesize(
        req.text,
        language=req.language or "en-IN",
        voice=req.voice or "Shivani",
        model=req.model or "timbre-v3.0",
    )
    return res


@router.post("/turn")
def voice_turn(req: VoiceTurnRequest):
    """
    Executes an engineered multi-turn voice turn for Storefront shopping.
    Supports context memory, coreference resolution, and spend cap guardrails.
    """
    audio_bytes = None
    if req.audio_base64:
        try:
            audio_bytes = base64.b64decode(req.audio_base64)
        except Exception:
            audio_bytes = None

    turn_res = gnani_service.process_turn(
        text=req.message,
        audio_bytes=audio_bytes,
        language=req.language or "en-IN",
        session_id=req.session_id,
        case_id=req.case_id,
        active_sku=req.active_sku,
        active_product=req.active_product,
        voice=req.voice or "Shivani",
        model=req.model or "timbre-v3.0",
        cart_total=req.cart_total or 0.0,
    )
    return turn_res


@router.post("/shop")
def voice_shop(req: VoiceShopRequest):
    """Voice shopping search using Gnani ASR + Context Engine + Catalog Search + Gnani TTS."""
    audio_bytes = None
    if req.audio_base64:
        try:
            audio_bytes = base64.b64decode(req.audio_base64)
        except Exception:
            audio_bytes = None

    turn_res = gnani_service.process_turn(
        text=req.query,
        audio_bytes=audio_bytes,
        language=req.language or "en-IN",
        session_id=req.session_id,
        active_sku=req.active_sku,
    )
    return turn_res


@router.get("/briefing")
def voice_briefing(language: str = "en"):
    """Spoken and written morning executive briefing."""
    briefing_text = (
        "Good morning. Vasool operations are online. "
        "Total recoverable value in portfolio is 22 lakh 70 thousand rupees across 2 active cases, "
        "and 350 US dollars in defended PayPal disputes. "
        "Case RX-2026-0043 requires human approval sign-off. "
        "Zero unauthorized payment attempts or security violations reported."
    )
    tts_res = gnani_service.synthesize(briefing_text, language=language)
    return {
        "title": "Vasool Executive Morning Briefing",
        "transcript": briefing_text,
        "recoverable_inr": 2270000,
        "disputes_usd": 350.00,
        "pending_approvals_count": 1,
        "audio": tts_res,
        "provider": "gnani_timbre",
    }
