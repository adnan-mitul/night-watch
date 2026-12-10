"""Judge: re-run build_rule offline on every IR recorded in live_results.jsonl to see each model's AST + warnings."""
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from app.compiler.core import IRError, build_rule, canonical, mask_literals  # noqa: E402
from live_probe import norm  # noqa: E402

for line in open(os.path.join(os.path.dirname(__file__), "live_results.jsonl"), encoding="utf-8"):
    r = json.loads(line)
    masked, lits = mask_literals(r["text"])
    print(f"== {r['case']}  verdict={r['verdict']}  latency={r['latency_s']}s")
    for c in r["calls"]:
        if not c["ok"]:
            print(f"   {c['model']:24} ERROR {c['err'][:160]}")
            continue
        try:
            when, out, w = build_rule(c["ir"], masked, lits)
            g = r.get("gold_when")
            ok = g is not None and canonical(norm(when)) == canonical(norm(g))
            print(f"   {c['model']:24} repair={c['repair']} when_ok={ok} out={out} warnings={w}")
            if not ok:
                print(f"      when={canonical(when)}")
        except IRError as e:
            print(f"   {c['model']:24} repair={c['repair']} IRError {e}")
