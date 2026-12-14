"""Interactive terminal chat: `support-agent --customer C-1001`."""

import argparse
import json

from .metrics import compute_metrics
from .service import SupportService


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the AI support agent")
    parser.add_argument(
        "--customer", default="C-1001", help="signed-in customer id (C-1001, C-1002, C-1003) or 'none'"
    )
    args = parser.parse_args()
    customer_id = None if args.customer.lower() == "none" else args.customer

    service = SupportService.from_settings()
    session_id = None
    print(f"Support agent ready (customer: {customer_id or 'guest'}). Commands: /metrics, /new, /quit\n")
    while True:
        try:
            text = input("you > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text == "/quit":
            break
        if text == "/new":
            session_id = None
            print("(new conversation)\n")
            continue
        if text == "/metrics":
            print(json.dumps(compute_metrics(service.repo.list_interactions()), indent=2), "\n")
            continue

        result = service.handle(text, session_id=session_id, customer_id=customer_id)
        session_id = result.session_id
        meta = f"{result.intent} · {result.resolution.value} · {result.latency_ms} ms"
        if result.tools_used:
            meta += f" · tools: {', '.join(result.tools_used)}"
        if result.ticket_id:
            meta += f" · ticket {result.ticket_id}"
        print(f"agent> {result.reply}\n      [{meta}]\n")


if __name__ == "__main__":
    main()
