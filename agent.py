"""Misafir mesajını modele götürüp denetlenmiş cevabı döndüren ajan."""
import json
import logging
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

import openai

import availability_backend
import config
import texts
from config import get_openai_client
from log_utils import mask_id, message_content_enabled
from notifier import OwnerNotifier
from ops_store import create_ops_store
from prompts import build_system_prompt, facts_text, request_line, request_status
from property_profile import PropertyProfile, load_profile
from reply_guard import find_problems, promises_follow_up
from session_manager import ChatSession
from tools import TOOLS, ToolBox

logger = logging.getLogger("agent")

# Tek mesajda en fazla bu kadar model isteği (araç çağrıları dahil)
MAX_MODEL_CALLS = 6


class ModelUnavailable(Exception):
    """Model cevap veremedi; misafire sabit bir metin gider."""


def _reasoning(message: Any) -> Dict[str, str]:
    """Düşünme modu açıksa DeepSeek, araç kullanılan konuşmalarda bu metnin
    sonraki isteklerde aynen geri gönderilmesini ister; yoksa 400 döner."""
    text = getattr(message, "reasoning_content", None)
    return {"reasoning_content": text} if isinstance(text, str) and text else {}


class ReservationAgent:
    def __init__(self, client: Any = None, store: Any = None, notifier: Any = None,
                 profile: Optional[PropertyProfile] = None, clock: Callable[[], float] = time.time,
                 panel: Any = None):
        self.client = client or get_openai_client()
        self.store = store or create_ops_store()
        self.notifier = notifier or OwnerNotifier(self.store)
        # otel-projesi paneli. Sunucular açılışta bağlar; terminal denemesi ve
        # evaluate.py bağlamaz, uydurma misafirler panele yazılmaz.
        self.panel = panel
        self._profile = profile or load_profile()
        self.clock = clock

    @property
    def profile(self) -> PropertyProfile:
        return self._profile.merged_with(availability_backend.known_property_info())

    def process_message(self, session: ChatSession, user_message: str) -> str:
        """Misafirin mesajını işler. Mesaj sınırı aşıldıysa boş metin dönebilir;
        o durumda misafire hiçbir şey gönderilmemelidir."""
        logger.info("%s: mesaj geldi (%d karakter)", mask_id(session.session_id), len(user_message))
        if message_content_enabled():
            logger.info("%s: %r", mask_id(session.session_id), user_message)

        with session.lock:
            try:
                return self._process(session, user_message)
            finally:
                session.save()

    def _process(self, session: ChatSession, user_message: str) -> str:
        now = self.clock()
        state = session.state
        state["language"] = language = texts.detect_language(user_message, state.get("language"))
        toolbox = ToolBox(session, self.store, self.notifier, now, self.panel)
        self.store.add_message(session.session_id)

        if self._over_limit(session, now):
            return self._limit_reply(session, toolbox, now)
        availability_backend.warm_up()
        if self.panel:
            self.panel.refresh_guest(session.session_id)

        profile = self.profile
        today = datetime.fromtimestamp(now, ZoneInfo(config.TIMEZONE)).date()
        request = self.store.latest_booking(session.session_id)
        status = request_status(request, now)
        session.set_system_prompt(build_system_prompt(
            profile, today, session.known_details(), request_line(request, status, now) if status else ""))
        session.add_message("user", user_message)

        try:
            reply = self._checked_reply(session, toolbox, profile, status, request)
        except ModelUnavailable:
            toolbox.hand_off("system_error")
            return texts.text("connection", language)

        if reply is None:
            toolbox.hand_off("blocked_reply", user_message[:300])
            reply = texts.text("handed_off", language)
            session.add_message("assistant", reply)
        elif promises_follow_up(reply) and not toolbox.handed_off:
            # Model aracı çağırmadan "ilettim" dediyse söz boşa çıkmasın.
            toolbox.hand_off("question", user_message[:300])

        return self._with_extras(reply, session, toolbox, profile, language)

    # --- Model --------------------------------------------------------------

    def _checked_reply(self, session: ChatSession, toolbox: ToolBox, profile: PropertyProfile,
                       status: str = "", request: Optional[Dict[str, Any]] = None) -> Optional[str]:
        """Denetimden geçen cevabı geçmişe ekleyip döner. Model bir kez
        düzeltme şansı alır; yine geçmezse None."""
        facts = facts_text(profile)
        # Misafirin kendi talebinin tutarı, fiyat geçerliliği dolsa da söylenebilir.
        own_price = [request["total_price"]] if status in ("pending", "held", "confirmed") and request["total_price"] else []
        corrections: List[Dict[str, Any]] = []
        budget = MAX_MODEL_CALLS
        for _ in range(2):
            message, budget = self._run_model(session, toolbox, corrections, budget)
            if message is None:
                return None
            reply = (message.content or "").strip()
            problems = (find_problems(reply, self._quoted_amounts(session, toolbox.now) + own_price, facts,
                                      toolbox.booked or status)
                        if reply else ["Boş cevap verdin. Misafire kısa bir cevap yaz."])
            if not problems:
                session.append({"role": "assistant", "content": reply, **_reasoning(message)})
                return reply
            logger.warning("%s: cevap denetimden geçmedi (%d sorun)", mask_id(session.session_id), len(problems))
            corrections = [
                {"role": "assistant", "content": reply, **_reasoning(message)},
                {"role": "system", "content": "Bu cevap misafire GÖNDERİLMEDİ. " + " ".join(problems)
                                              + " Gerekirse aracı yeniden çağır ve misafirin dilinde düzeltilmiş "
                                                "cevabı yaz. Bu düzeltmeden söz etme."},
            ]
        return None

    def _run_model(self, session: ChatSession, toolbox: ToolBox, corrections: List[Dict[str, Any]], budget: int):
        """Araç çağrıları bitene kadar modeli çalıştırır. (son mesaj, kalan hak) döner."""
        while budget > 0:
            budget -= 1
            message = self._call(session, corrections)
            if not message.tool_calls:
                return message, budget
            # SDK nesnesi değil düz dict saklanır; geçmiş JSON olarak kaydedilir.
            session.append({
                "role": "assistant",
                "content": message.content or "",
                **_reasoning(message),
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in message.tool_calls
                ],
            })
            # Her çağrıya mutlaka bir yanıt eklenir; aksi halde sonraki istek hata alır.
            for tc in message.tool_calls:
                logger.info("%s: araç çağrısı %s", mask_id(session.session_id), tc.function.name)
                result = toolbox.run(tc.function.name, tc.function.arguments)
                session.append({"role": "tool", "tool_call_id": tc.id, "name": tc.function.name,
                                "content": json.dumps(result, ensure_ascii=False, separators=(",", ":"))})
        logger.error("%s: araç çağrısı sınırına ulaşıldı", mask_id(session.session_id))
        return None, 0

    def _call(self, session: ChatSession, corrections: List[Dict[str, Any]]) -> Any:
        if config.LLM_DAILY_CALL_LIMIT and self.store.calls_today() >= config.LLM_DAILY_CALL_LIMIT:
            logger.error("Günlük model çağrısı sınırı (%d) doldu", config.LLM_DAILY_CALL_LIMIT)
            raise ModelUnavailable()
        try:
            try:
                response = self._request(session.messages + corrections)
            except openai.BadRequestError as e:
                # Geçmiş sağlayıcının kabul etmediği bir hale geldiyse misafir
                # her mesajda hata almasın; yalnızca son mesajla yeniden denenir.
                logger.error("Model isteği reddetti, geçmiş sıfırlanıyor: %s", type(e).__name__)
                session.keep_last_user_message()
                response = self._request(session.messages)
        except openai.AuthenticationError as e:
            logger.error("Model API anahtarı geçersiz: %s", type(e).__name__)
            raise ModelUnavailable() from e
        except Exception as e:
            logger.error("Model API hatası: %s: %s", type(e).__name__, e)
            raise ModelUnavailable() from e
        self._count_usage(response)
        return response.choices[0].message

    def _request(self, messages: List[Dict[str, Any]]) -> Any:
        return self.client.chat.completions.create(
            messages=messages, tools=TOOLS, tool_choice="auto", **config.llm_request_options())

    def _count_usage(self, response: Any) -> None:
        usage = getattr(response, "usage", None)
        details = getattr(usage, "prompt_tokens_details", None)
        cached = (getattr(usage, "prompt_cache_hit_tokens", None)
                  or getattr(details, "cached_tokens", None) or 0)
        try:
            self.store.add_usage(config.LLM_MODEL, int(getattr(usage, "prompt_tokens", 0) or 0),
                                 int(cached), int(getattr(usage, "completion_tokens", 0) or 0))
        except Exception:
            logger.exception("Kullanım kaydedilemedi")

    # --- Cevap ve sınırlar --------------------------------------------------

    @staticmethod
    def _quoted_amounts(session: ChatSession, now: float) -> List[float]:
        """Geçerliliği dolmamış, takvimden gelmiş tutarlar. Eski fiyat burada
        düşer; model onu tekrar ederse takvime yeniden bakması istenir."""
        oldest = now - config.QUOTE_VALID_HOURS * 3600
        quotes = [q for q in session.state.get("quotes", []) if q[1] >= oldest]
        session.state["quotes"] = quotes
        return [amount for amount, _ in quotes]

    @staticmethod
    def _with_extras(reply: str, session: ChatSession, toolbox: ToolBox,
                     profile: PropertyProfile, language: str) -> str:
        parts = [reply]
        if toolbox.confirmed_stay:
            parts.append(texts.stay_summary(toolbox.confirmed_stay, toolbox.confirmed_stay["guest_count"], language))
        if not session.state.get("notice_sent"):
            session.state["notice_sent"] = True
            notice = texts.text("ai_notice", language)
            if profile.privacy_url:
                notice += "\n" + texts.text("privacy", language).format(url=profile.privacy_url)
            parts.append(notice)
        return "\n\n".join(parts)

    @staticmethod
    def _over_limit(session: ChatSession, now: float) -> bool:
        recent = [t for t in session.state.get("recent", []) if now - t < 86400]
        recent.append(now)
        session.state["recent"] = recent[-500:]
        last_hour = sum(now - t < 3600 for t in recent)
        return bool((config.MAX_MESSAGES_PER_HOUR and last_hour > config.MAX_MESSAGES_PER_HOUR)
                    or (config.MAX_MESSAGES_PER_DAY and len(recent) > config.MAX_MESSAGES_PER_DAY))

    @staticmethod
    def _limit_reply(session: ChatSession, toolbox: ToolBox, now: float) -> str:
        """Sınır aşıldığında bir kez haber verir, sonra susar."""
        if now - session.state.get("limit_notice_at", 0) < 3600:
            return ""
        session.state["limit_notice_at"] = now
        toolbox.hand_off("limit")
        return texts.text("limit", session.state.get("language"))
