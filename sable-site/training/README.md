# Sable training pipeline

**Policy: no artificial training limits from Sable.** Any model size, epochs,
or dataset size you choose is allowed. Before starting, the agent *advises*
on a sensible resource/cost bound (model size, time, GPU/VRAM, approximate
cost) and **you choose**. The advisor warns about physical facts only
(VRAM OOM, time, money) — it never blocks your choice. Starting needs your
explicit choice + dataset consent; that records your decision, it is not our
permission.

## Flow

1. **Advise** — chat `/train advise examples=1000 gpu=t4 price=0.5`, or
   `POST /api/training/advise`, or `python3 training/cli.py advise ...`.
   You get three options (quick / recommended / max_quality) plus your own
   custom choice echoed with warnings, e.g.
   `/train advise params=14 epochs=5 method=qlora gpu=a100-80 price=1.5`.
   Cost = estimated hours × the price/hour *you* enter (Colab free = 0, but
   sessions can disconnect and the GPU is not guaranteed). Estimates are
   ranges (15–35% GPU utilisation), not quotes, and quality is never
   guaranteed by size — held-out evaluation decides.
2. **Dataset** — `/train dataset` (your visible approval) or
   `POST /api/training/dataset {"approved": true}`. Builds from *your own*
   workspace files: secret files (`.env`, credentials, keys) excluded
   outright, secret shapes scrubbed and counted, duplicates/repetitive junk
   dropped, split `train/val/heldout` grouped by source file so the same
   file never leaks across splits, leakage checked, `manifest.json` records
   consent/provenance/counts. Optional `redact_pii` scrubs emails/phones.
3. **Train (GPU, your account)** — `training/colab/train_sft_lora.py`
   (or the notebook). Real TRL/PEFT SFT: LoRA for 1.5B–3B, QLoRA for 7B on
   a T4 15GB, `--full` or any bigger model on a bigger GPU if you choose.
   Honest resources: local box here is ~7.8GB RAM / no GPU — no local LLM
   training; Colab T4 = 15GB VRAM, ~12.7GB RAM, session can die, save
   checkpoints to Drive. A 30B model does not fit a T4; that is physics,
   not a Sable limit — rent a bigger GPU and the same script runs it.
4. **Evaluate held-out** — generate answers for `heldout.jsonl` prompts
   (never trained on), compare vs the base model on the same set,
   `POST /api/training/eval` for token-F1/ROUGE-L/exact. Read samples too.
5. **Export** — `--merge`, then llama.cpp GGUF convert + quantize
   (Q4_K_M ≈ 0.6GB per 1B params), `ollama create sable-model -f Modelfile`.
   `/train export params=3` prints the exact commands.

## Distillation rule (fixed)

Only from an **open teacher model + documented data**. Outputs of
Claude / Groq-hosted models / Gemini / GPT are never training data here.
`POST /api/training/distill/check` or `/train distill <teacher>` validates:
known open teacher (Qwen, Llama*, Mistral, DeepSeek, …) plus full provenance
(teacher, teacher license, source dataset, source license, date, method).
Unknown teachers need review; missing provenance is rejected. *Verify the
exact checkpoint license yourself (e.g. Llama/Gemma have conditions).

## Tiny local model (real, measured)

`/train tiny` (approval) or `python3 training/cli.py tiny` trains an
agent-router (multinomial logistic regression, hashed word+char n-grams,
stdlib only) on a hand-written documented seed
(`training/data/seed_router.jsonl`, 256 train) and measures it on 128
held-out examples with **unseen phrasings and topics**:
loss 1.92 → 0.039, held-out accuracy **0.641** (82/128, 95% CI
0.55–0.72) vs untrained/majority baseline 0.125, macro-F1 0.636.
Config (dim=16384 hashed features + IDF) was selected by grouped 4-fold
CV over train templates only (CV 0.754 vs 0.715 for dim=4096/no-IDF;
word-dropout augmentation was tried and rejected, CV 0.719) — the
held-out phrasings were never used for selection. Previous config scored
0.586 held-out, so the measured gain is +5.5 points on the same set. It is a classifier that routes requests to
the right agent — not an LLM, and not presented as one. It proves the
data → train → held-out-eval loop locally; LLM training is the Colab step.
Report: `training/results/tiny_router_report.json`, model:
`training/results/router_model.json` (also saved to your workspace
`training/` when run via chat/API, where `route_with_router` can use it).

## Commands

| Where | Command |
|---|---|
| Chat | `/train help · advise · dataset · tiny · eval · export · distill <teacher> · status` |
| API | `POST /api/training/advise` (no approval, read-only), `POST /api/training/dataset` + `/tiny` (approved), `POST /api/training/eval`, `POST /api/training/distill/check`, `GET /api/training/status`, `/export` |
| CLI | `python3 training/cli.py advise|prepare|tiny|distill-check|export|eval` |

No weights are downloaded by Sable, no keys are used or stored, nothing is
published. The Colab script downloads only the open base model *you* name,
on *your* GPU account.
