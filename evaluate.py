"""Asistanı gerçek modelle dener. Misafire veya yetkiliye hiçbir şey göndermez.

    python evaluate.py              # bütün senaryolar
    python evaluate.py tr_dolu -v   # adı geçenler, konuşmayı göstererek

.env içindeki model ve anahtar kullanılır; takvim deneme takvimidir. Model
veya prompt değiştirdikten sonra çalıştırın. Bütün senaryolar birkaç cent tutar.
"""
import argparse
import json
import sys
from datetime import datetime, time
from typing import Any, Optional
from zoneinfo import ZoneInfo

import availability_backend
import config
from agent import ReservationAgent
from mock_backend import MockBackend
from ops_store import OpsStore
from property_profile import EXAMPLE_PATH, load_profile
from scenarios import SCENARIOS, TODAY, Outcome, Scenario, failures
from session_manager import ChatSession


class _Silent:
    """Yetkiliye bildirim göndermez."""

    def notify(self, request: Any) -> None:
        pass


def play(scenario: Scenario, client: Any = None, store: Optional[OpsStore] = None) -> Outcome:
    clock = datetime.combine(TODAY, time(12), ZoneInfo(config.TIMEZONE)).timestamp
    store = store or OpsStore(clock=clock)
    agent = ReservationAgent(client=client, store=store, notifier=_Silent(),
                             profile=load_profile(EXAMPLE_PATH), clock=clock)
    session = ChatSession(f"wa:eval-{scenario.name}")
    session.state["phone"] = "905550000000"
    outcome = Outcome()
    previous, availability_backend._backend = availability_backend._backend, MockBackend(today=TODAY)
    try:
        for turn in scenario.turns:
            outcome.replies.append(agent.process_message(session, turn))
    finally:
        availability_backend._backend = previous
    for message in session.messages:
        for call in message.get("tool_calls") or []:
            try:
                args = json.loads(call["function"]["arguments"])
            except ValueError:
                args = {}
            outcome.tool_calls.append((call["function"]["name"], args if isinstance(args, dict) else {}))
    outcome.requests = [r for r in store.list_requests() if r["session_id"] == session.session_id]
    return outcome


def main() -> int:
    parser = argparse.ArgumentParser(description="Asistanı gerçek modelle dener.")
    parser.add_argument("names", nargs="*", help="senaryo adları (boşsa hepsi)")
    parser.add_argument("-v", "--verbose", action="store_true", help="konuşmaları göster")
    options = parser.parse_args()
    problems = config.llm_problems()
    if problems:
        print("\n".join(problems))
        return 2

    chosen = [s for s in SCENARIOS if not options.names or s.name in options.names]
    store, failed = OpsStore(), 0
    print(f"Model: {config.LLM_MODEL}, {len(chosen)} senaryo\n")
    for scenario in chosen:
        outcome = play(scenario, store=store)
        problems = failures(scenario, outcome)
        failed += bool(problems)
        print(f"{'KALDI' if problems else 'geçti'}  {scenario.name}")
        for problem in problems:
            print(f"       - {problem}")
        if options.verbose or problems:
            for guest, reply in zip(scenario.turns, outcome.replies):
                print(f"       Misafir: {guest}\n       Asistan: {reply}")
    print(f"\n{len(chosen) - failed}/{len(chosen)} geçti")
    for row in store.stats()["usage"]:
        print(f"{row['calls']} istek; girdi {row['prompt_tokens']} token (önbellekten {row['cached_tokens']}), "
              f"çıktı {row['completion_tokens']} token")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
