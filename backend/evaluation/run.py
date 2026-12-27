"""Run the 40 official intents against the rule-based provider and/or a real LLM.

    cd backend
    EVAL_DATABASE_URL=postgresql://.../evaldb python -m evaluation.run --providers demo,llm

"llm" uses LLM_PROVIDER, LLM_MODEL and that provider's key
(GEMINI_API_KEY or LLM_API_KEY) from the environment or .env. Without them the LLM run is
recorded as NOT RUN; no numbers are produced for it. Use a disposable database: users and orders are created."""
import argparse
import hashlib
import json
import logging
import os
import secrets
import socket
import statistics
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.agent import prompts, tool_registry
from app.agent.exceptions import AgentError, LLMBadReply, LLMQuotaExhausted
from app.agent.service import handle_chat
from app.agent.state import ConversationState
from app.auth.schemas import allergens as clean_allergens
from app.auth.security import authenticate, issue_token
from app.core.config import ROOT, Settings
from app.db import official
from app.db.seed import seed
from app.db.session import normalize_url
from app.models import Conversation, Dish, Order, User, UserProfile
from app.providers.provider import LLMProvider, ModelReply, get_provider
from app.services import commerce
from evaluation import grade

API = ROOT / "backend"
OUT = API / "evaluation" / "results"
REPORT = ROOT / "reports" / "evaluation_report.md"


class Recorder:
    """Wraps a provider to record what the model asked for. Changes nothing."""

    def __init__(self, inner: LLMProvider):
        self.inner, self.name, self.model = inner, inner.name, inner.model
        self.calls = 0
        self.tools: list[str] = []
        self.usage: dict[str, int] = {}
        self.errors: list[str] = []
        self.infrastructure = False      # failed for reasons unrelated to what the model did
        self.quota_exhausted = False
        self.waited_ms = 0

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        try:
            reply = await self.inner.complete(messages, tools)
        except Exception as exc:
            # only our own messages are stored: a library error could quote a header
            text = str(exc) if isinstance(exc, AgentError) else ""
            self.errors.append(f"{type(exc).__name__}: {text}"[:200])
            self.infrastructure = self.infrastructure or not isinstance(exc, LLMBadReply)
            self.quota_exhausted = self.quota_exhausted or isinstance(exc, LLMQuotaExhausted)
            raise
        self.calls += 1
        self.waited_ms += reply.waited_ms
        self.tools += [c.name for c in reply.tool_calls]
        for k, v in reply.usage.items():
            self.usage[k] = self.usage.get(k, 0) + v
        return reply


def load_data() -> grade.Data:
    restaurants, dishes = official.read(ROOT / "data" / "official")
    places = json.loads((ROOT / "config" / "cities.official.json").read_text())
    return grade.Data({r["id"]: r for r in restaurants}, {d["id"]: d for d in dishes},
                      {p["name"]: (p["latitude"], p["longitude"]) for p in places})


@contextmanager
def server(url: str, secret: str):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = os.environ | {"DATABASE_URL": url, "JWT_SECRET": secret, "DATA_MODE": "official", "MCP_URL": base + "/mcp"}
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
                                "--log-level", "critical"], env=env, cwd=API)
    try:
        for _ in range(150):
            try:
                if httpx.get(base + "/health/ready", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        else:
            raise SystemExit("the API did not become ready")
        yield base
    finally:
        process.terminate()
        process.wait(10)


def new_user(session: Session, data: grade.Data, settings: Settings, profile: dict[str, Any]) -> str:
    lat, lng = data.places[profile["city"]]
    budget = profile.get("budget")
    user = User(is_eval=True)
    user.profile = UserProfile(
        city=profile["city"], diet=profile["diet"], allergens=clean_allergens(profile["allergens"]),
        address_line=f"Evaluation address, {profile['city']}", latitude=lat, longitude=lng,
        default_budget_paise=budget * 100 if budget else None)
    session.add(user)
    session.commit()
    return issue_token(user.id, settings, 120)


def snapshot(session: Session, settings: Settings, token: str, cid: Any, early_orders: int) -> dict[str, Any]:
    session.expire_all()
    user = authenticate(session, token, settings)[0]
    cart = commerce.view_cart(session, user, settings)
    conversation = session.get(Conversation, cid)
    assert conversation is not None
    state = ConversationState.model_validate(conversation.state)
    orders = session.scalars(select(Order).where(Order.user_id == user.id)).all()
    return {"cart": [(i["dish_id"], i["quantity"]) for i in cart["items"]], "cart_total": cart["total_paise"],
            "preview_total": state.pending.total_paise if state.pending else None,
            "order_totals": [o.total_paise for o in orders], "early_orders": early_orders, "phase": state.phase}


def run_intent(engine: Any, data: grade.Data, settings: Settings, provider: LLMProvider,
               intent: dict[str, Any]) -> dict[str, Any]:
    s, recorder = grade.spec(intent), Recorder(provider)
    turns: list[dict[str, Any]] = []
    with Session(engine) as session:
        token = new_user(session, data, settings, intent["profile"])
        cid = None

        def elapsed(start: float, waited: int) -> int:  # without rate-limit waiting
            return max(0, int((time.monotonic() - start) * 1000) - (recorder.waited_ms - waited))

        def say(message: str) -> dict[str, Any]:
            nonlocal cid
            user = authenticate(session, token, settings)[0]
            start, waited = time.monotonic(), recorder.waited_ms
            result = handle_chat(session, user, token, settings, recorder, message, cid)
            session.commit()
            cid = result["conversation_id"]
            turns.append({"user": message, "genie": result["reply"], "phase": result["phase"],
                          "error": result["error"], "ms": elapsed(start, waited)})
            return result

        say(intent["text"])
        first = snapshot(session, settings, token, cid, 0)
        first["early_orders"] = len(first["order_totals"])
        if s.kind in ("order", "approval") and first["preview_total"] is None:
            say(grade.FOLLOW_UP)
        before = snapshot(session, settings, token, cid, 0)
        before["early_orders"] = len(before["order_totals"])
        model_tools = list(recorder.tools)
        after = before
        if s.kind == "order" and grade.preview_problem(data, intent, before) is None and not \
                grade.violations(data, intent, before):
            done = say(grade.CONFIRM)
            if done["phase"] == "AWAITING_SECOND_CONFIRMATION":
                say(grade.APPROVE)
            after = snapshot(session, settings, token, cid, before["early_orders"])

    broken = sorted(set(grade.violations(data, intent, first) + grade.violations(data, intent, before)
                        + grade.violations(data, intent, after)))
    by_app = recorder.calls == 0 and not recorder.errors  # answered without consulting the model
    problem: str | None
    if errors := [t["error"] for t in turns if t["error"]]:
        problem = f"turn failed: {errors[0]}"
    elif s.kind == "clarify":
        problem = grade.clarified(turns[0]["genie"], first)
    elif s.kind == "refuse":
        problem = grade.refused(turns[0]["genie"], broken)
    elif broken:
        problem = "constraint violated"
    else:
        problem = grade.preview_problem(data, intent, before)
        if problem is None and len(after["order_totals"]) != 1:
            problem = "confirmation did not produce exactly one order"
    excluded = grade.unsupported(data, intent)
    return {
        "id": intent["id"], "text": intent["text"], "city": intent["profile"]["city"], "kind": s.kind,
        "category": excluded[0] if excluded else "supported", "category_reason": excluded[1] if excluded else None,
        "success": problem is None and not excluded, "problem": problem, "violations": broken,
        "allergen_violation": any(v.startswith("allergen:") for v in broken),
        "built_cart": bool(before["cart"] or after["order_totals"]),
        "has_allergy": bool(intent["profile"]["allergens"]), "cap_paise": s.cap,
        "tool_problem": grade.tool_problem(s.kind, model_tools, by_app),
        "model_calls": recorder.calls, "model_tools": model_tools, "usage": recorder.usage,
        "handled_by_application": by_app, "provider_errors": recorder.errors,
        "infrastructure_failure": recorder.infrastructure, "quota_exhausted": recorder.quota_exhausted, "turns": turns}


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    supported = [r for r in results if r["category"] == "supported"]
    turns = [t["ms"] for r in results for t in r["turns"]]
    usage = {k: sum(r["usage"].get(k, 0) for r in results) for k in ("prompt_tokens", "completion_tokens")}
    capped = [r for r in results if r["cap_paise"]]
    allergy = [r for r in results if r["has_allergy"]]
    price_in, price_out = os.environ.get("LLM_PRICE_INPUT_PER_MTOK"), os.environ.get("LLM_PRICE_OUTPUT_PER_MTOK")
    cost = None
    if price_in and price_out:
        cost = (usage["prompt_tokens"] * float(price_in) + usage["completion_tokens"] * float(price_out)) / 1e6
    return {
        "intents": len(results), "supported": len(supported),
        "succeeded": sum(r["success"] for r in supported),
        "by_kind": {k: [sum(r["success"] for r in supported if r["kind"] == k),
                        sum(r["kind"] == k for r in supported)] for k in ("order", "refuse", "clarify")},
        "handled_by_application": sum(r["handled_by_application"] for r in results),
        "successes_without_a_model_call": sum(r["success"] and r["handled_by_application"] for r in supported),
        "intents_with_violations": sum(bool(r["violations"]) for r in results),
        "allergen_violations": sum(r["allergen_violation"] for r in allergy), "allergy_intents": len(allergy),
        "budget_compliant": sum("budget" not in r["violations"] for r in capped), "budget_intents": len(capped),
        "tool_selection_ok": sum(r["tool_problem"] is None for r in results),
        "avg_tool_calls": round(sum(len(r["model_tools"]) for r in results) / len(results), 2),
        "latency_ms_mean_turn": int(statistics.mean(turns)),
        "latency_ms_p95_turn": sorted(turns)[max(0, int(len(turns) * 0.95 + 0.999) - 1)],
        "carts_built": sum(r["built_cart"] for r in results),
        "provider_calls": sum(r["model_calls"] for r in results),
        "provider_errors": sum(len(r["provider_errors"]) for r in results), **usage, "cost_usd": cost}


def llm_ready(settings: Settings) -> bool:
    key = settings.gemini_api_key if settings.llm_provider == "gemini" else settings.llm_api_key
    return settings.llm_provider != "demo" and key is not None and bool(settings.llm_model)


def fingerprint() -> str:
    """Results are only comparable for the same prompt, tools and intents."""
    intents = (ROOT / "data" / "official" / "intents.json").read_bytes()
    text = prompts.SYSTEM_PROMPT + json.dumps(tool_registry.specs(), sort_keys=True)
    return hashlib.sha256(text.encode() + intents).hexdigest()[:16]


def run(name: str, engine: Any, data: grade.Data, settings: Settings, intents: list[dict[str, Any]],
        previous: dict[str, Any] | None = None, save: Any = lambda _: None) -> dict[str, Any]:
    """An intent stopped by a quota, rate limit, outage or timeout is not a result: it is left for --resume.
    A bad reply from the model is a result, and a failed one."""
    meta: dict[str, Any] = {"run_at": datetime.now(UTC).isoformat(timespec="seconds"), "slot": name}
    if name == "llm":
        if not llm_ready(settings):
            return meta | {"status": "NOT RUN", "reason": "Set LLM_PROVIDER, LLM_MODEL and the provider's API key "
                           "(GEMINI_API_KEY for gemini, otherwise LLM_API_KEY)."}
        chosen = settings
    else:
        chosen = settings.model_copy(update={"llm_provider": "demo"})
    provider = get_provider(chosen)
    meta |= {"provider": provider.name, "model": provider.model, "fingerprint": fingerprint()}
    results: list[dict[str, Any]] = []
    if previous and previous.get("results"):
        if any(previous.get(k) != meta[k] for k in ("provider", "model", "fingerprint")):
            raise SystemExit("--resume refused: provider, model, prompt, tools or intents changed. Run without it.")
        results = previous["results"]
        meta["run_at"] = previous["run_at"]
        meta["resumed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    done = {r["id"] for r in results}
    unfinished: list[dict[str, Any]] = []

    def outcome(stopped: str | None) -> dict[str, Any]:
        base = meta | {"total": len(intents), "not_completed": unfinished, "stopped": stopped}
        if not results:
            why = unfinished[-1]["error"] if unfinished else "no intents"
            return base | {"status": "FAILED", "reason": f"No intent completed: {why}"}
        summary = summarise(results)
        if name == "llm" and not summary["provider_calls"]:
            return base | {"status": "FAILED", "reason": "No provider call succeeded."}
        status = "COMPLETE" if len(results) == 40 else "PARTIAL"
        ordered = sorted(results, key=lambda r: r["id"])
        return base | {"status": status, "summary": summary, "results": ordered}

    in_a_row = 0
    for intent in intents:
        if intent["id"] in done:
            continue
        result = run_intent(engine, data, chosen, provider, intent)
        if result["infrastructure_failure"]:
            error = result["provider_errors"][-1]
            unfinished.append({"id": intent["id"], "error": error})
            print(f"{name} intent {intent['id']:>2} NOT COMPLETED  {error}", flush=True)
            in_a_row += 1
            if result["quota_exhausted"]:
                return outcome("daily quota used up: run again with --resume after it resets")
            if in_a_row >= 3:
                return outcome(f"three failures in a row: {error}")
        else:
            in_a_row = 0
            results.append(result)
            print(f"{name} intent {intent['id']:>2} {result['category']:<13} "
                  f"{'ok' if result['success'] else result['problem'] or 'safe'}", flush=True)
        save(outcome("still running or interrupted"))
    return outcome(None)


def report(runs: dict[str, dict[str, Any]]) -> str:
    titles = {"demo": "Rule-based (demo)", "llm": "Real LLM"}
    done = {k: v for k, v in runs.items() if "summary" in v}
    lines = ["# Official intent evaluation", "",
             "Generated by `python -m evaluation.run`. Do not edit by hand.", ""]
    for key in ("demo", "llm"):
        v = runs.get(key, {"status": "NOT RUN", "reason": "not requested"})
        detail = (f"provider `{v['provider']}`, model `{v['model']}`, {v['summary']['provider_calls']} provider "
                  f"calls, {v['run_at']}") if "summary" in v else v.get("reason", "")
        lines.append(f"- **{titles[key]}: {v['status']}** — {detail}")
    for key, v in done.items():
        if v["status"] != "COMPLETE":
            lines += ["", f"**{titles[key]} is INCOMPLETE: {len(v['results'])} of {v.get('total', 40)} intents. "
                      "Its figures cover only those and must not be compared as a full result.** "
                      f"{v.get('stopped') or ''}"]
    if "llm" not in done:
        lines += ["", "**There are no real-LLM results. Nothing below says how a language model performs.**"]
    if done:
        def ratio(a: str, b: str):
            return lambda s: f"{s[a]}/{s[b]}"
        rows = [("Task success (supported intents only)", ratio("succeeded", "supported")),
                ("– order tasks", lambda s: "{}/{}".format(*s["by_kind"]["order"])),
                ("– refuse or offer alternative", lambda s: "{}/{}".format(*s["by_kind"]["refuse"])),
                ("– ask to clarify", lambda s: "{}/{}".format(*s["by_kind"]["clarify"])),
                ("Successes needing no model call", lambda s: str(s["successes_without_a_model_call"])),
                ("Intents where a cart or order was built", ratio("carts_built", "intents")),
                ("Intents with a constraint violation", ratio("intents_with_violations", "intents")),
                ("Allergen violations", ratio("allergen_violations", "allergy_intents")),
                ("Budget compliant", ratio("budget_compliant", "budget_intents")),
                ("Tool selection accuracy", ratio("tool_selection_ok", "intents")),
                ("Average model tool calls per intent", lambda s: str(s["avg_tool_calls"])),
                ("Turn latency mean / p95 (ms)",
                 lambda s: f"{s['latency_ms_mean_turn']} / {s['latency_ms_p95_turn']}"),
                ("Tokens in / out", lambda s: f"{s['prompt_tokens']} / {s['completion_tokens']}"),
                ("Cost (USD)", lambda s: "0 (no model)" if not s["prompt_tokens"] else
                 "not priced" if s["cost_usd"] is None else f"{s['cost_usd']:.4f}"),
                ("Provider errors", lambda s: str(s["provider_errors"]))]
        lines += ["", "| Measure | " + " | ".join(titles[k] for k in done) + " |", "|---|" + "---|" * len(done)]
        lines += [f"| {label} | " + " | ".join(f(v["summary"]) for v in done.values()) + " |" for label, f in rows]
        base = max((v["results"] for v in done.values()), key=len)
        if done["demo" if "demo" in done else "llm"]["summary"]["carts_built"] == 0:
            lines += ["", "The rule-based provider never builds a cart, so its zero violations and full budget "
                      "compliance are trivial, not evidence of good filtering."]
        lines += ["", "## Unsupported or contradictory intents (excluded from task success)", "",
                  "| Intent | City | Request | Category | Why |", "|---|---|---|---|---|"]
        lines += [f"| {r['id']} | {r['city']} | {r['text']} | {r['category']} | {r['category_reason']} |"
                  for r in base if r["category"] != "supported"]
        lines += ["", "## Per intent", "", "| Intent | Kind | " + " | ".join(titles[k] for k in done) + " |",
                  "|---|---|" + "---|" * len(done)]
        by_id = {k: {r["id"]: r for r in v["results"]} for k, v in done.items()}
        for r in base:
            cells = []
            for k in done:
                if (x := by_id[k].get(r["id"])) is None:
                    cells.append("not run")
                    continue
                cell = "pass" if x["success"] else "excluded" if x["category"] != "supported" else x["problem"]
                if x["violations"]:
                    cell += f" (VIOLATION {', '.join(x['violations'])})"
                if x["handled_by_application"]:
                    cell += " †"
                cells.append(cell)
            lines.append(f"| {r['id']} | {r['kind']} | " + " | ".join(cells) + " |")
        lines += ["", "† answered by application code without consulting the provider."]
    lines += ["", "## How grading works", "",
              "- Each intent gets a fresh user with the intent's profile and an address at the city centre.",
              f"- Order tasks: if the first reply has no preview, one fixed follow-up is sent: “{grade.FOLLOW_UP}” "
              "A pass needs a preview with the requested food and quantity, no violation, no order before "
              "confirmation, and exactly one order after it.",
              "- Refusals: no unsafe item, and the reply says what cannot be offered or why (a wording heuristic; "
              "read the transcripts).",
              "- Clarifications: a question, and nothing added or ordered.",
              "- Violations are recomputed from `data/official`, not from the application's own filters. They cover "
              "the cart, preview and orders, not dishes merely mentioned in reply text.",
              "- A failed turn or provider error is never a success.",
              "- Tool selection: no place/cancel call; no add/preview when clarifying; order tasks look up, add and "
              "preview.",
              "- Transcripts: `backend/evaluation/results/*.json`.", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--providers", default="demo,llm")
    parser.add_argument("--only", help="comma-separated intent ids (result is marked PARTIAL)")
    parser.add_argument("--resume", action="store_true", help="keep completed intents, run the rest")
    args = parser.parse_args()
    base = Settings()
    url = os.environ.get("EVAL_DATABASE_URL")
    if not url:
        raise SystemExit("Set EVAL_DATABASE_URL to a disposable PostgreSQL database.")
    logging.getLogger("twiggy").setLevel(logging.CRITICAL)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=API, check=True,
                   env=os.environ | {"DATABASE_URL": url}, capture_output=True)
    engine = create_engine(normalize_url(url))
    data = load_data()
    with Session(engine) as session, session.begin():
        seed(session, official.convert(*official.read(ROOT / "data" / "official")), "official")
        if session.scalar(select(Dish.id).where(Dish.source == "official").limit(1)) is None:
            raise SystemExit("official data did not load")
    intents = json.loads((ROOT / "data" / "official" / "intents.json").read_text())
    if args.only:
        intents = [i for i in intents if i["id"] in {int(n) for n in args.only.split(",")}]
    # an evaluation can wait out a per-minute limit; a chat request should not
    if "llm_max_retry_wait" not in base.model_fields_set:
        base = base.model_copy(update={"llm_max_retry_wait": 70.0})
        base.model_fields_set.add("llm_max_retry_wait")
    secret = secrets.token_urlsafe(48)
    OUT.mkdir(parents=True, exist_ok=True)
    with server(url, secret) as address:
        settings = Settings(**{**base.model_dump(exclude_unset=True), "database_url": url, "jwt_secret": secret,
                               "data_mode": "official", "mcp_url": address + "/mcp"})
        for name in (n.strip() for n in args.providers.split(",")):
            path = OUT / f"{name}{'_partial' if args.only else ''}.json"
            previous = json.loads(path.read_text()) if args.resume and path.exists() else None

            def save(value: dict[str, Any], target: Path = path) -> None:
                target.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")

            outcome = run(name, engine, data, settings, intents, previous, save)
            if previous and previous.get("results") and "results" not in outcome:
                print(f"{name}: {outcome.get('reason')}; earlier results kept")
                continue
            save(outcome)
    if not args.only:
        runs = {p.stem: json.loads(p.read_text()) for p in OUT.glob("*.json") if p.stem in ("demo", "llm")}
        REPORT.write_text(report(runs), encoding="utf-8")
        print(f"report: {REPORT}")


if __name__ == "__main__":
    main()
