import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest import mock

import availability_backend
from agent import ReservationAgent
from mock_backend import MockBackend
from ops_store import OpsStore
from property_profile import PropertyProfile

# 27 Aralık 2026 Pazar, 12:00 (İstanbul)
NOW = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc).timestamp()
PROFILE = PropertyProfile(name="Test Villa", facts={"Evcil hayvan": "Kabul edilir, 1.500 TL temizlik ücreti"})


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def notify(self, request):
        self.sent.append(request)


def tool_call(call_id, name, arguments):
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments)
    return NS(id=call_id, function=NS(name=name, arguments=arguments))


def reply(content=None, tool_calls=None, **extra):
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls, **extra))])


class FakeClient:
    """OpenAI istemcisinin yerine geçer. Her istekte mesaj geçmişinin API'nin
    kabul edeceği biçimde olduğunu doğrular, sonra sıradaki yanıtı döner."""

    def __init__(self, responder):
        self.responder = responder
        self.requests = []
        self.options = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        messages = kwargs["messages"]
        assert_valid_history(messages)
        self.requests.append([dict(m) for m in messages])
        self.options.append({k: v for k, v in kwargs.items() if k != "messages"})
        return self.responder(messages)


def make_agent(responder, clock=None, profile=PROFILE):
    """Ağa çıkmayan ajan. Takvim için use_calendar() ile birlikte kullanın."""
    clock = clock or Clock()
    return ReservationAgent(client=FakeClient(responder), store=OpsStore(clock=clock),
                            notifier=FakeNotifier(), profile=profile, clock=clock)


def use_calendar(test, backend=None):
    """Testi sabit tarihli deneme takvimine bağlar."""
    backend = backend or MockBackend(today=datetime.fromtimestamp(NOW, timezone.utc).date())
    patch = mock.patch.object(availability_backend, "_backend", backend)
    patch.start()
    test.addCleanup(patch.stop)
    return backend


def assert_valid_history(messages):
    open_calls = set()
    for m in messages:
        assert isinstance(m, dict), f"dict olmayan mesaj: {type(m)}"
        if m["role"] == "assistant" and m.get("tool_calls"):
            open_calls = {tc["id"] for tc in m["tool_calls"]}
        elif m["role"] == "tool":
            assert m["tool_call_id"] in open_calls, "sahipsiz tool mesajı"
            open_calls.discard(m["tool_call_id"])
        else:
            assert not open_calls, "yanıtsız tool_call kaldı"


def tool_then_text(arguments, name="check_reservation_status", text="tamam"):
    """Her misafir mesajında önce aracı çağıran, sonra metin dönen model."""
    counter = {"n": 0}

    def responder(messages):
        if messages[-1]["role"] == "user":
            counter["n"] += 1
            return reply(tool_calls=[tool_call(f"c{counter['n']}", name, arguments)])
        return reply(content=text)
    return responder


def script(*steps):
    """Sırayla verilen cevapları dönen model. Adım metin, (araç, argümanlar)
    ya da istisna olabilir."""
    steps = list(steps)

    def responder(messages):
        step = steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, tuple):
            return reply(tool_calls=[tool_call(f"call_{len(steps)}_{len(messages)}", *step)])
        return reply(content=step)
    responder.left = steps
    return responder
