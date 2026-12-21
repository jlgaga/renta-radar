"""rag-tax CLI: doctor|ingest|inspect|demo|ask|chat|eval|charts|verify-rebuild. Math lives in the MCP tools."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import sys
import time
import urllib.request
from importlib.util import find_spec
from pathlib import Path

from src.client import service
from src.client.planner import (
    Plan,
    all_citations,
    collect_values,
    overall_status,
    plan,
    run_plan,
)
from src.client.render import export_csv, render_calls, render_sources
from src.client.service import llm_payload  # noqa: F401 (re-exported)
from src.config import Settings, charts_demo_db, load_settings
from src.ingestion.pii_scrubber import format_receipt, strip_filing_text  # noqa: F401 (re-exported)


# --- wiring ---------------------------------------------------------------------------------
def _tools(settings: Settings, with_vectors: bool = True):
    from src.mcp_servers.tax_rag_server import make_tools

    return make_tools(settings, with_vectors=with_vectors)


def _ingest(settings: Settings, paths: list[Path], dry_run: bool, with_vectors: bool = True,
            relabel: bool = False):
    from src.adapters import get_adapter
    from src.ingestion.embedder import get_embedder
    from src.ingestion.indexer import ingest_paths
    from src.storage.qdrant_store import QdrantStore
    from src.storage.sqlite_db import Ledger

    adapter = get_adapter(settings.raw["adapter"], settings.aliases_path)
    ledger = Ledger(settings.db_path)
    store = emb = None
    cfg = settings.embeddings
    if with_vectors and not dry_run:
        emb = get_embedder(cfg)
        store = QdrantStore(settings.qdrant_url, settings.qdrant_collection, emb.dim, emb.id,
                            settings.qdrant_timeout)
    rep = ingest_paths(paths, ledger, adapter, extensions=settings.ingestion["accepted_extensions"],
                       max_chars=settings.ingestion["chunk_max_chars"], store=store, embedder=emb,
                       batch_size=cfg.get("batch_size", 16), dry_run=dry_run,
                       relabel=relabel)
    ledger.close()
    return rep


def _print_ingest(rep) -> None:
    for label, items in (("ingested", rep.ingested), ("would ingest", rep.would_ingest),
                         ("skipped (unchanged)", rep.skipped_unchanged),
                         ("skipped (unrecognised)", rep.skipped_unrecognized)):
        if items:
            print(f"{label}: {len(items)}\n  " + "\n  ".join(items))
    if rep.ingested:
        print(f"vectors indexed: {rep.vectors_indexed} | PII entities masked in stored text: {rep.pii_masked}")
    if rep.relabelled:
        print(f"box names added: {rep.relabelled}")
    if rep.sections_masked:
        print(f"stored headings re-masked: {rep.sections_masked}")
    for w in rep.warnings:
        print(f"warning: {w}")
    if not (rep.ingested or rep.would_ingest or rep.skipped_unchanged or rep.skipped_unrecognized):
        print("nothing to ingest")


# --- ask / chat -----------------------------------------------------------------------------
def answer(question: str, tools, settings: Settings, mode: str, no_llm: bool,
           prior: Plan | None = None, csv_path: Path | None = None,
           force_llm: bool = False) -> tuple[Plan, str]:
    t0 = time.perf_counter()
    d = service.draft(question, tools, settings, mode, prior, force_llm)
    model_used = "none"
    if d.summary:
        print(f"{d.summary}\n\n(verified facts)\n{d.facts_md}")
    else:
        if d.prep.receipt:
            print(format_receipt(d.prep.receipt, preview=no_llm))
        if no_llm:
            print(f"[mode={mode}, LLM disabled — showing verified facts]\n")
            print(d.facts_md)
        else:
            reply = service.complete(d)
            model_used = reply.model
            if reply.warning:
                print(f"warning: {reply.warning}\nfalling back to verified facts:\n")
                print(d.facts_md)
            else:
                print(reply.text)
                print("\n(verified facts used)\n" + d.facts_md)
    print("\n" + d.sources_md)
    if csv_path:
        try:
            print(f"csv: {export_csv(d.calls, csv_path)} rows -> {csv_path}")
        except ValueError as exc:
            print(f"csv: {exc}")
    tools.ledger.log_run(mode, model_used, int((time.perf_counter() - t0) * 1000), len(d.calls), d.status)
    return d.plan, d.status


def _mode(args, settings: Settings) -> str:
    return args.mode or settings.mode


def cmd_ask(args) -> int:
    s = load_settings("demo" if args.demo else "default")
    tools = _tools(s)
    csv_path = (s.outputs / args.csv) if args.csv else None
    _, status = answer(args.question, tools, s, _mode(args, s), args.no_llm, csv_path=csv_path, force_llm=args.llm)
    return 0 if status in ("ok", "not_found", "ambiguous") else 1


def cmd_chat(args) -> int:
    s = load_settings("demo" if args.demo else "default")
    tools = _tools(s)
    mode = _mode(args, s)
    print(f"rag-tax chat (mode={mode}). Type 'exit' to quit. Not tax advice.")
    prior = None
    while True:
        try:
            q = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if q.lower() in ("exit", "quit", ":q"):
            return 0
        if q:
            prior, _ = answer(q, tools, s, mode, args.no_llm, prior, force_llm=args.llm)


# --- ingest / demo --------------------------------------------------------------------------
def cmd_ingest(args) -> int:
    s = load_settings("demo" if args.demo else "default")
    paths = [Path(p) for p in args.paths] or [s.raw_pdfs]
    if not any(p.exists() for p in paths):
        print(f"no input found at {', '.join(map(str, paths))} — put PDFs in data/raw_pdfs/ (gitignored)")
        return 0
    _print_ingest(_ingest(s, paths, args.dry_run, relabel=args.relabel))
    return 0


def cmd_inspect(args) -> int:
    from src.adapters import get_adapter
    from src.ingestion.diagnose import inspect_file
    from src.ingestion.indexer import discover

    s = load_settings()
    adapter = get_adapter(s.raw["adapter"], s.aliases_path)
    files = discover([Path(p) for p in args.paths] or [s.raw_pdfs], s.ingestion["accepted_extensions"])
    if not files:
        print("nothing to inspect")
    for i, f in enumerate(files, 1):
        print(f"== file {i} of {len(files)} ({f.suffix.lower()}) ==")
        try:
            print("\n".join(inspect_file(f, adapter, args.lines)))
        except Exception as exc:  # message omitted: it could quote file content
            print(f"extraction failed: {type(exc).__name__}")
    return 0


DEMO_QUESTIONS = [
    "What was my salary in 2022?",
    "Compare CD interest, bonds and treasury bills from 2021 to 2023",
    "What was the effective tax rate in 2023?",
    "Reconcile the 2022 filing",
]


def cmd_demo(args) -> int:
    s = load_settings("demo")
    print(f"== ingesting synthetic samples from {s.sample_dir.relative_to(s.root)} ==")
    _print_ingest(_ingest(s, [s.sample_dir], dry_run=False))
    tools = _tools(s)
    bad = 0
    for q in DEMO_QUESTIONS:
        print(f"\n== {q} ==")
        p = plan(q, tools.adapter, tools.ledger.years())
        calls = run_plan(p, tools)
        print(render_calls(calls))
        print(render_sources(calls))
        if not all_citations(calls):
            bad += 1
    print("\nDemo OK: all answers carry source citations." if not bad
          else f"\nDemo FAILED: {bad} answer(s) without citations")
    print("To see the demo in Grafana: make charts DEMO=1  (Docker only: ./renta-radar.sh charts --demo)")
    return 1 if bad else 0


# --- eval -----------------------------------------------------------------------------------
def cmd_eval(args) -> int:
    from src.adapters import get_adapter
    from src.ingestion.indexer import ingest_paths
    from src.storage.sqlite_db import Ledger

    s = load_settings("demo")  # synthetic data needs the demo catalogue
    qfile = Path(args.queries) if args.queries else s.root / "tests" / "eval_queries.json"
    cases = json.loads(qfile.read_text(encoding="utf-8"))
    tmp = s.root / "data" / "eval_tmp" / "ledger.db"
    tmp.unlink(missing_ok=True)
    adapter = get_adapter(s.raw["adapter"], s.aliases_path)
    ledger = Ledger(tmp)
    ingest_paths([s.sample_dir], ledger, adapter)
    from src.mcp_servers.tax_rag_server import TaxTools

    tools = TaxTools(ledger, adapter, retrieval_cfg=s.retrieval)
    failures = 0
    for case in cases:
        t0 = time.perf_counter()
        p = plan(case["question"], adapter, ledger.years())
        calls = run_plan(p, tools)
        ms = int((time.perf_counter() - t0) * 1000)
        exp = case["expect"]
        errs: list[str] = []
        if "tool" in exp and calls[0].name != exp["tool"]:
            errs.append(f"tool {calls[0].name} != {exp['tool']}")
        if "status" in exp and overall_status(calls) != exp["status"]:
            errs.append(f"status {overall_status(calls)} != {exp['status']}")
        vals = collect_values(calls)
        for k, v in exp.get("values", {}).items():
            if vals.get(k) != v:
                errs.append(f"{k}: {vals.get(k)} != {v}")
        if len(all_citations(calls)) < exp.get("min_citations", 0):
            errs.append("too few citations")
        if exp.get("no_values") and vals:
            errs.append(f"expected abstention but got {vals}")
        ledger.log_run("local", "none", ms, len(calls), "eval-pass" if not errs else "eval-fail")
        failures += bool(errs)
        verdict = "PASS" if not errs else "FAIL"
        print(f"{verdict}  {case['id']:<32} {ms:>4} ms" + (f"  {errs}" if errs else ""))
    ledger.close()
    print(f"\n{len(cases) - failures}/{len(cases)} golden queries passed")
    return 1 if failures else 0


# --- charts ---------------------------------------------------------------------------------
def _runs(ledger) -> list[dict]:
    return [dict(r) for r in ledger.telemetry(limit=-1)]


def cmd_charts(args) -> int:
    """Export what Grafana draws. `--demo` uses the synthetic samples and records some runs to show."""
    from src.storage.sqlite_db import Ledger
    from src.viz.catalogue import load_charts
    from src.viz.export import export_metrics

    s = load_settings("demo" if args.demo else "default")
    if args.demo:
        # a ledger of its own, rebuilt each time: earlier demo runs never reach screenshots
        s.db_path = charts_demo_db(s)
        s.db_path.unlink(missing_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            _ingest(s, [s.sample_dir], dry_run=False, with_vectors=False)
            cmd_eval(argparse.Namespace(queries=None))
            demo_tools = _tools(s, with_vectors=False)
            for q in DEMO_QUESTIONS:
                answer(q, demo_tools, s, "local", True)
    tools = _tools(s, with_vectors=False)
    runs = _runs(tools.ledger)
    evals = s.root / "data" / "eval_tmp" / "ledger.db"
    if evals.exists():
        ledger = Ledger(evals)
        runs += _runs(ledger)
        ledger.close()
    out = s.outputs / "charts" / "metrics.db"
    try:
        dataset = "synthetic" if args.demo else "real"
        counts = export_metrics(tools, load_charts(), out, runs=runs, dataset=dataset, lang=args.lang)
    except ValueError as exc:
        print(exc)
        return 1
    except PermissionError:
        print(f"cannot write {out.parent}: it belongs to another user (chown it back, or remove it)")
        return 1
    print(f"charts: {counts['tax_points']} points, {counts['runs']} runs -> {out}")
    return 0


def cmd_verify_rebuild(args) -> int:
    from src.ingestion.verify import verify_rebuild

    report = verify_rebuild(load_settings())
    print(report.text())
    return 0 if report.ok else 1


def _ollama_models(base: str) -> list[str] | None:
    """Names of pulled models, or None if Ollama is unreachable."""
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=2) as r:  # noqa: S310
            return [m["name"] for m in json.load(r).get("models", [])]
    except Exception:
        return None


# --- doctor ---------------------------------------------------------------------------------
def _http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 (fixed http(s) urls)
            return 200 <= r.status < 300
    except Exception:
        return False


def cmd_doctor(args) -> int:
    from src.adapters import get_adapter
    from src.storage.sqlite_db import LATEST_VERSION, Ledger

    results: list[tuple[str, str, str]] = []  # (level, name, detail)

    def add(level: str, name: str, detail: str) -> None:
        results.append((level, name, detail))

    try:
        s = load_settings()
        add("ok", "config", "config/app.yaml loaded")
    except Exception as exc:
        print(f"FAIL config: {exc}")
        return 1

    missing = [m for m in ("pydantic", "yaml", "pypdf", "qdrant_client", "fastembed", "fastmcp", "litellm")
               if find_spec(m) is None]
    add("fail" if missing else "ok", "dependencies",
        f"missing: {', '.join(missing)} (run `uv sync`)" if missing else "all importable")

    try:
        get_adapter(s.raw["adapter"], s.aliases_path)
        add("ok", "adapter+aliases", f"{s.raw['adapter']} / {s.aliases_path.name}")
    except Exception as exc:
        add("fail", "adapter+aliases", str(exc))

    try:
        models = s.load_models()
        bad = [m for m, c in models["modes"].items() if c["alias"] not in models["aliases"]]
        add("fail" if bad else "ok", "models.yaml", f"bad alias for mode(s) {bad}" if bad else
            f"public={models['modes']['public']['alias']}, local={models['modes']['local']['alias']}")
    except Exception as exc:
        add("fail", "models.yaml", str(exc))

    try:
        ledger = Ledger(s.db_path, migrate_on_open=False)
        before = ledger.version
        from src.storage.sqlite_db import migrate

        after = migrate(ledger.conn)
        ledger.close()
        add("ok" if after == LATEST_VERSION else "fail", "sqlite",
            f"schema v{after}/{LATEST_VERSION}" + (f" (migrated from v{before})" if before != after else "")
            + f" at {s.db_path.relative_to(s.root) if s.db_path.is_relative_to(s.root) else s.db_path}")
    except Exception as exc:
        add("fail", "sqlite", str(exc))

    add("ok" if (s.root / ".env").exists() else "warn", ".env",
        "present" if (s.root / ".env").exists() else "missing — `cp .env.example .env` (optional for local/demo)")
    mode = args.mode or s.mode
    if mode not in ("local", "public"):
        add("fail", "mode", f"invalid mode {mode!r}")
    else:
        import os
        if mode == "public":
            has_key = bool(os.getenv("GEMINI_API_KEY"))
            add("ok" if has_key else "warn", "public LLM",
                "GEMINI_API_KEY set" if has_key else "GEMINI_API_KEY unset (use --no-llm or set it)")
        else:
            base = os.getenv("OLLAMA_API_BASE", "http://localhost:11434")
            pulled = _ollama_models(base)
            cfg = s.load_models()
            want = cfg["aliases"][cfg["modes"]["local"]["alias"]]["model"].split("/", 1)[-1]
            if pulled is None:
                add("warn", "local LLM", f"Ollama at {base} not running (`make up-local`)")
            elif want not in pulled:
                add("warn", "local LLM", f"model {want} not downloaded (`make pull-model`)")
            else:
                add("ok", "local LLM", f"Ollama at {base}, model {want}")
    add("ok" if shutil.which("docker") else "warn", "docker", "found" if shutil.which("docker") else "not found")

    deadline = time.time() + (args.wait_qdrant or 0)
    q_ok = _http_ok(s.qdrant_url + "/readyz")
    while not q_ok and time.time() < deadline:
        time.sleep(1)
        q_ok = _http_ok(s.qdrant_url + "/readyz")
    if args.wait_qdrant:
        add("ok" if q_ok else "fail", "qdrant",
            f"{s.qdrant_url} " + ("ready" if q_ok else f"not ready after {args.wait_qdrant}s"))
    else:
        add("ok" if q_ok else "warn", "qdrant",
            f"{s.qdrant_url} " + ("ready" if q_ok else "unreachable — `make up` (lexical-only search until then)"))
    add("ok", "embeddings", f"provider={s.embeddings['provider']} ({s.embeddings['model']})")

    for level, name, detail in results:
        if args.quiet and level == "ok":
            continue
        print(f"{level.upper():<5} {name:<16} {detail}")
    fails = sum(1 for r in results if r[0] == "fail")
    warns = sum(1 for r in results if r[0] == "warn")
    print(f"doctor: {'FAILED' if fails else 'passed'} ({fails} fail, {warns} warn)")
    return 1 if fails else 0


# --- entrypoint -----------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="rag-tax", description="Tax filings RAG + deterministic ledger (not tax advice)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--mode", choices=["local", "public"], help="LLM mode (default: RAG_TAX_MODE or local)")
        llm = p.add_mutually_exclusive_group()
        llm.add_argument("--no-llm", action="store_true", help="skip the LLM; print verified facts only")
        llm.add_argument("--llm", action="store_true",
                         help="let the LLM word multi-year answers too (default: written in Python)")
        p.add_argument("--demo", action="store_true", help="use the demo ledger (data/demo)")

    d = sub.add_parser("doctor", help="preflight checks")
    d.add_argument("--mode", choices=["local", "public"])
    d.add_argument("--wait-qdrant", type=int, default=0, metavar="SECONDS")
    d.add_argument("--quiet", action="store_true")
    d.set_defaults(fn=cmd_doctor)

    i = sub.add_parser("ingest", help="ingest filings (default: data/raw_pdfs)")
    i.add_argument("paths", nargs="*")
    i.add_argument("--dry-run", action="store_true")
    i.add_argument("--demo", action="store_true")
    i.add_argument("--relabel", action="store_true", help="add missing box names to filings already loaded")
    i.set_defaults(fn=cmd_ingest)

    g = sub.add_parser("charts", help="export the figures the Grafana dashboards draw")
    g.add_argument("--demo", action="store_true", help="synthetic samples only")
    g.add_argument("--lang", choices=("en", "es"), default="en", help="language of the dashboards")
    g.set_defaults(fn=cmd_charts)

    sub.add_parser("verify-rebuild", help="rebuild from the source files and compare").set_defaults(
        fn=cmd_verify_rebuild)

    n = sub.add_parser("inspect", help="masked layout diagnostics for filings that fail to parse")
    n.add_argument("paths", nargs="*")
    n.add_argument("--lines", type=int, default=40, help="max masked lines per file")
    n.set_defaults(fn=cmd_inspect)

    sub.add_parser("demo", help="ingest synthetic samples + smoke queries").set_defaults(fn=cmd_demo)

    a = sub.add_parser("ask", help="single-shot question")
    a.add_argument("question")
    a.add_argument("--csv", metavar="NAME", help="export get/compare rows to outputs/NAME")
    common(a)
    a.set_defaults(fn=cmd_ask)

    c = sub.add_parser("chat", help="interactive chat")
    common(c)
    c.set_defaults(fn=cmd_chat)

    e = sub.add_parser("eval", help="run golden queries")
    e.add_argument("--queries")
    e.set_defaults(fn=cmd_eval)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


def cli() -> None:  # console-script entry point
    sys.exit(main())


if __name__ == "__main__":
    cli()
