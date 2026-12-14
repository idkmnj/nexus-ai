#!/usr/bin/env python3
"""Sable training CLI (stdlib only, no downloads, no keys).

  python3 training/cli.py advise --examples 1000 --gpu t4 --price 0.5
  python3 training/cli.py advise --examples 5000 --params 14 --epochs 5 \
      --method qlora --gpu a100-80 --price 1.5     # your choice, no cap
  python3 training/cli.py prepare --workspace DIR --consent
  python3 training/cli.py tiny                      # real local training
  python3 training/cli.py distill-check --teacher Qwen/Qwen2.5-32B-Instruct \
      --teacher-license Apache-2.0 --source-dataset my-docs \
      --source-license "user-owned" --generated-at 2026-12-14 --method sft
  python3 training/cli.py export --params 3 --quant Q4_K_M
  python3 training/cli.py eval --pairs pairs.jsonl  # {prediction, reference}
"""
import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from modules import training as T  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("advise")
    a.add_argument("--examples", type=int); a.add_argument("--tokens", type=int)
    a.add_argument("--params", type=float); a.add_argument("--epochs", type=int)
    a.add_argument("--method"); a.add_argument("--seq", type=int)
    a.add_argument("--gpu", default="t4"); a.add_argument("--vram", type=float)
    a.add_argument("--price", type=float); a.add_argument("--budget", type=float)
    a.add_argument("--goal", default="balanced")
    p = sub.add_parser("prepare")
    p.add_argument("--workspace", required=True)
    p.add_argument("--consent", action="store_true",
                   help="required: you approve building data from your files")
    p.add_argument("--redact-pii", action="store_true")
    t = sub.add_parser("tiny")
    t.add_argument("--epochs", type=int, default=60)
    t.add_argument("--save", default="",
                   help="dir to write router_model.json + tiny_router_report.json")
    d = sub.add_parser("distill-check")
    for f in ("teacher", "teacher-license", "source-dataset",
              "source-license", "generated-at", "method"):
        d.add_argument("--" + f, default="")
    e = sub.add_parser("export")
    e.add_argument("--params", type=float, default=3.0)
    e.add_argument("--quant", default="Q4_K_M")
    e.add_argument("--name", default="sable-model")
    v = sub.add_parser("eval"); v.add_argument("--pairs", required=True)
    args = ap.parse_args()

    if args.cmd == "advise":
        adv = T.advise_training(examples=args.examples, tokens=args.tokens,
                                params_b=args.params, epochs=args.epochs,
                                method=args.method, seq_len=args.seq,
                                gpu=args.gpu, vram_gb=args.vram,
                                price_per_hour=args.price, budget=args.budget,
                                goal=args.goal)
        print(T.advisor_reply(adv))
        print(json.dumps(adv, ensure_ascii=False, indent=2))
    elif args.cmd == "prepare":
        if not args.consent:
            sys.exit("refusing: pass --consent to approve using your own files")
        r = T.build_dataset("cli", Path(args.workspace),
                            redact_pii=args.redact_pii)
        print(json.dumps(r["manifest"], ensure_ascii=False, indent=2))
    elif args.cmd == "tiny":
        out = T.train_tiny_router(epochs=args.epochs)
        r = out["report"]
        if args.save:
            d = Path(args.save); d.mkdir(parents=True, exist_ok=True)
            (d / "router_model.json").write_text(
                json.dumps(out["model"].to_dict(), ensure_ascii=False),
                encoding="utf-8")
            (d / "tiny_router_report.json").write_text(
                json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"saved model+report -> {d}", file=sys.stderr)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    elif args.cmd == "distill-check":
        meta = {k.replace("-", "_"): getattr(args, k.replace("-", "_"))
                for k in ("teacher", "teacher_license", "source_dataset",
                          "source_license", "generated_at", "method")}
        print(json.dumps(T.validate_distillation(meta), ensure_ascii=False, indent=2))
    elif args.cmd == "export":
        plan = T.export_plan(args.params, args.quant, args.name)
        print("\n".join(plan["steps"])); print(plan["modelfile"]); print(plan["note"])
    elif args.cmd == "eval":
        pairs = [json.loads(l) for l in Path(args.pairs).read_text(
            encoding="utf-8").splitlines() if l.strip()]
        print(json.dumps(T.evaluate_heldout(pairs), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
