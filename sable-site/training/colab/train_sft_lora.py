#!/usr/bin/env python3
"""Sable SFT / LoRA / QLoRA training — run on YOUR Colab/cloud GPU.

No artificial limits from Sable: pass any --model/--epochs you choose.
Before starting, get advice:  /train advise  (chat) or
POST /api/training/advise — the agent estimates size/time/GPU/cost and
YOU pick. This script only warns if the GPU looks too small (OOM).

Setup (Colab cell):
  !pip install -q "trl>=0.12" "transformers>=4.44" "peft>=0.12" \
      "datasets>=2.20" "accelerate>=0.33" bitsandbytes
  # upload training/train.jsonl, val.jsonl, heldout.jsonl next to this file
Examples:
  python train_sft_lora.py --model Qwen/Qwen2.5-1.5B-Instruct --epochs 3
  python train_sft_lora.py --model Qwen/Qwen2.5-3B-Instruct  --epochs 3
  python train_sft_lora.py --model Qwen/Qwen2.5-7B-Instruct  --qlora --epochs 2
  python train_sft_lora.py --model <your-choice-any-size> --qlora --merge
Data rule: your own files / documented open data / open-teacher distillation
only. Never Claude/Groq/Gemini/GPT outputs.
"""
import argparse, json, os, sys

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct",
                   help="any open HF model id you choose (verify its license)")
    p.add_argument("--train", default="training/train.jsonl")
    p.add_argument("--val", default="training/val.jsonl")
    p.add_argument("--heldout", default="training/heldout.jsonl")
    p.add_argument("--output", default="sable-adapter")
    p.add_argument("--epochs", type=float, default=3.0)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--seq-len", type=int, default=1024)
    p.add_argument("--batch", type=int, default=4)
    p.add_argument("--grad-accum", type=int, default=4)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--qlora", action="store_true",
                   help="4-bit base (needed for 7B on a T4 15GB)")
    p.add_argument("--full", action="store_true", help="full fine-tune, no LoRA")
    p.add_argument("--merge", action="store_true",
                   help="merge adapter into base -> merged/ for GGUF export")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--resume", default=None,
                   help="checkpoint dir to resume from (Colab disconnects: "
                        "save checkpoints to Drive and resume, do not restart)")
    return p.parse_args()

def load_rows(path):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows

def to_text(row, tokenizer):
    msgs = [{"role": "user",
             "content": row["instruction"] + ("\n" + row["input"] if row.get("input") else "")},
            {"role": "assistant", "content": row["output"]}]
    if getattr(tokenizer, "chat_template", None):
        return tokenizer.apply_chat_template(msgs, tokenize=False)
    return f"### Instruction:\n{msgs[0]['content']}\n\n### Response:\n{msgs[1]['content']}"

def main():
    args = parse_args()
    import torch
    from datasets import Dataset
    from transformers import AutoModelForCausalLM, AutoTokenizer
    if not torch.cuda.is_available():
        print("WARNING: no CUDA GPU visible. Training will be extremely slow on CPU; "
              "use a Colab GPU runtime (T4) or your own cloud GPU.")
    else:
        props = torch.cuda.get_device_properties(0)
        print(f"GPU: {props.name}  VRAM: {props.total_memory/1e9:.1f}GB")
        if args.qlora is False and not args.full and "7B" in args.model and props.total_memory < 20e9:
            print("WARNING: 7B bf16 LoRA likely OOMs here; add --qlora (your choice, not a block).")
    train_rows, val_rows = load_rows(args.train), load_rows(args.val)
    if not train_rows:
        sys.exit(f"no training rows in {args.train} — build the dataset first (/train dataset)")
    print(f"train={len(train_rows)} val={len(val_rows)} model={args.model} "
          f"epochs={args.epochs} qlora={args.qlora} full={args.full}")
    import hashlib
    for path in (args.train, args.val, args.heldout):
        if os.path.exists(path):
            digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
            print(f"dataset fingerprint {path} sha256={digest}")
    if not val_rows:
        print("WARNING: no val rows: overfitting will be invisible. "
              "Rebuild the dataset so val/heldout splits exist.")
    tokenizer = AutoTokenizer.from_pretrained(args.model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    kwargs = {"torch_dtype": torch.bfloat16, "device_map": "auto"}
    if args.qlora:
        from transformers import BitsAndBytesConfig
        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True)
    model = AutoModelForCausalLM.from_pretrained(args.model, **kwargs)
    model.config.use_cache = False
    peft_config = None
    if not args.full:
        from peft import LoraConfig
        peft_config = LoraConfig(
            r=args.lora_r, lora_alpha=args.lora_r * 2, lora_dropout=0.05,
            bias="none", task_type="CAUSAL_LM",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                            "gate_proj", "up_proj", "down_proj"])
    def make_ds(rows):
        return Dataset.from_list([{"text": to_text(r, tokenizer)} for r in rows])
    from trl import SFTConfig, SFTTrainer
    # TRL renamed max_seq_length -> max_length and added assistant-only
    # loss across versions: pass only what the installed version accepts,
    # so the same script runs on old and new Colab images.
    import inspect
    cfg_kwargs = dict(
        output_dir=args.output, num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr, lr_scheduler_type="cosine", warmup_ratio=0.03,
        logging_steps=10, save_strategy="epoch",
        eval_strategy="epoch" if val_rows else "no",
        bf16=True, packing=False,
        gradient_checkpointing=True, report_to=[], seed=args.seed,
        dataset_text_field="text")
    accepted = inspect.signature(SFTConfig.__init__).parameters
    if "max_length" in accepted:
        cfg_kwargs["max_length"] = args.seq_len
    elif "max_seq_length" in accepted:
        cfg_kwargs["max_seq_length"] = args.seq_len
    if "assistant_only_loss" in accepted:
        # Train on the assistant reply only, not on the user's prompt:
        # better SFT signal per step (needs a chat template with
        # generation markers; TRL falls back loudly if unsupported).
        cfg_kwargs["assistant_only_loss"] = True
    cfg = SFTConfig(**cfg_kwargs)
    trainer = SFTTrainer(model=model, args=cfg, train_dataset=make_ds(train_rows),
                         eval_dataset=make_ds(val_rows) if val_rows else None,
                         peft_config=peft_config, processing_class=tokenizer)
    trainer.train(resume_from_checkpoint=args.resume)
    trainer.save_model(args.output)
    tokenizer.save_pretrained(args.output)
    print(f"saved adapter/model -> {args.output}")
    print("Watch: train loss down + val loss down = learning; val up = overfitting, stop earlier.")
    if args.merge and not args.full:
        print("merging LoRA into base (CPU bf16) -> merged/")
        from peft import PeftModel
        base = AutoModelForCausalLM.from_pretrained(
            args.model, torch_dtype=torch.bfloat16)
        merged = PeftModel.from_pretrained(base, args.output).merge_and_unload()
        merged.save_pretrained("merged"); tokenizer.save_pretrained("merged")
        print("merged/ ready. GGUF export:")
        print("  git clone --depth 1 https://github.com/ggml-org/llama.cpp")
        print("  pip install -r llama.cpp/requirements.txt")
        print("  python llama.cpp/convert_hf_to_gguf.py merged --outfile sable-f16.gguf --outtype f16")
        print("  cmake -S llama.cpp -B llama.cpp/build && cmake --build llama.cpp/build -j --target llama-quantize")
        print("  ./llama.cpp/build/bin/llama-quantize sable-f16.gguf sable-q4_k_m.gguf Q4_K_M")
        print("  ollama create sable-model -f Modelfile")
    print("Final check: generate answers for heldout.jsonl prompts (never trained on) "
          "and compare vs the base model before claiming improvement.")

if __name__ == "__main__":
    main()
