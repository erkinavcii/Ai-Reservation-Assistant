import json
from types import SimpleNamespace as NS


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
