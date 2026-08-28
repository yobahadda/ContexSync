#!/usr/bin/env python3
"""The §9 scenario: two devs, one feature, two conflicts.

    python3 scripts/demo.py              # full path: session logs -> LLM extraction -> merge
    python3 scripts/demo.py --structured # skip extraction, push atoms directly (no API key needed)

Stdlib only, so it runs on the host against the compose stack.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

BASE = "http://localhost:8000"
SCOPE = "feature:checkout"

USER1_LOG = """
User: Let's implement cart totals for checkout.
Assistant: I'll implement the cart total calculation. For payments I'm going to
integrate Stripe since it's the most straightforward for card handling. The cart
itself stores items in Redis so we get fast reads and TTL-based abandonment.
Discount codes are applied at the total level, after subtotal but before tax.
I've implemented the cart totals endpoint and the tests are passing.
Still to do: the tax calculation isn't wired up yet.
"""

USER2_LOG = """
User: I need to set up payment for checkout.
Assistant: Setting up the payment flow. Going with a PayPal integration — the
finance team already has a merchant account there. For cart data I'm putting it
in PostgreSQL rather than a cache, since we need it to survive a restart for the
abandoned-cart emails. I also added the tax calculation, computing per-line-item
rates from the shipping address. That's implemented and tested.
"""

USER1_ATOMS = [
    {"type": "decision", "subject": "checkout.payment_provider", "value": "Stripe, for card handling"},
    {"type": "decision", "subject": "checkout.cart_storage", "value": "Redis, for fast reads and TTL-based abandonment"},
    {"type": "interface", "subject": "checkout.discount_codes", "value": "Applied at the total level, after subtotal, before tax",
     "depends_on_subjects": ["checkout.cart_storage"]},
    {"type": "task_state", "subject": "checkout.cart_totals", "value": "Implemented, tests passing"},
]

USER2_ATOMS = [
    {"type": "decision", "subject": "checkout.payment_provider", "value": "PayPal — finance already has a merchant account"},
    {"type": "decision", "subject": "checkout.cart_storage", "value": "PostgreSQL, so carts survive restarts for abandoned-cart email"},
    {"type": "task_state", "subject": "checkout.tax_calculation", "value": "Implemented, per-line-item rates from shipping address"},
]


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"content-type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        print(f"\n  HTTP {exc.code} on {method} {path}:\n  {exc.read().decode()[:800]}\n")
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"\n  Can't reach {BASE} ({exc.reason}). Is `docker compose up` running?\n")
        sys.exit(1)


def rule(title: str) -> None:
    print(f"\n\033[1m{'─' * 72}\n{title}\n{'─' * 72}\033[0m")


def show_propose(result: dict) -> None:
    print(f"  commit {result['commit_id']}  —  {result['message']}")
    for atom in result["merged"]:
        print(f"    \033[32m+\033[0m {atom['type']:<13} {atom['subject']:<32} {atom['value'][:44]}")
    for atom in result["superseded"]:
        print(f"    \033[90m-\033[0m {atom['type']:<13} {atom['subject']:<32} {atom['value'][:44]}")
    for conflict in result["conflicts"]:
        print(f"    \033[31m!\033[0m CONFLICT      {conflict['subject']}")
        print(f"        A ({conflict['atom_a']['author']}): {conflict['atom_a']['value']}")
        print(f"        B ({conflict['atom_b']['author']}): {conflict['atom_b']['value']}")
        if conflict.get("reason"):
            print(f"        \033[90m{conflict['reason'][:150]}\033[0m")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--structured", action="store_true",
                        help="push pre-structured atoms instead of extracting from logs (no LLM key needed for extraction)")
    args = parser.parse_args()

    health = call("GET", "/health")
    print(f"core ok — llm: {health['llm_base_url']} "
          f"(key {'set' if health['llm_key_configured'] else 'MISSING'})")
    if not args.structured and not health["llm_key_configured"]:
        print("\n  Extraction needs LLM_API_KEY in .env. Or run with --structured.\n")
        sys.exit(1)

    def payload(author: str, log: str, atoms: list) -> dict:
        base = {"scope": SCOPE, "author": author, "source_ref": f"demo:{author}"}
        return {**base, "atoms": atoms} if args.structured else {**base, "session_log": log}

    rule("1. user1's agent finishes a task and proposes")
    show_propose(call("POST", "/api/atoms/propose", payload("user1:claude-code", USER1_LOG, USER1_ATOMS)))

    rule("2. 30 minutes later — user2's agent proposes")
    show_propose(call("POST", "/api/atoms/propose", payload("user2:cursor", USER2_LOG, USER2_ATOMS)))

    rule("3. what user2's agent sees on its next context_pull")
    state = call("GET", f"/api/atoms?scope={SCOPE}")
    print(f"  {len(state['open_conflicts'])} open conflict(s), {len(state['atoms'])} active atoms\n")
    for atom in state["atoms"]:
        print(f"    {atom['type']:<13} {atom['subject']:<32} {atom['value'][:44]}")

    if state["open_conflicts"]:
        rule("4. resolving one — the team picks Stripe")
        target = next((c for c in state["open_conflicts"] if "payment" in c["subject"]),
                      state["open_conflicts"][0])
        resolved = call("POST", f"/api/conflicts/{target['id']}/resolve",
                        {"resolution": "pick_a", "reason": "already integrated and live",
                         "resolved_by": "demo"})
        print(f"  {target['subject']} -> {resolved['winner']['value']}")

    rule("scope status")
    status = call("GET", f"/api/scopes/{SCOPE}/status")
    print(json.dumps(status, indent=2, default=str))


if __name__ == "__main__":
    main()
