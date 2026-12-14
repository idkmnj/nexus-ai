"""Sable training studio: build a dataset from the user's own workspace files,
generate an SFT training script, and report an honest eval checklist.
Actual GPU training runs on the user's Colab/cloud GPU; nothing is faked here."""
import json
from pathlib import Path
from . import db, files as files_mod

TEXT_EXT={".txt",".md",".py",".js",".json",".html",".css",".csv",".jsonl"}
SKIP={".sable","__pycache__","node_modules",".git"}

def build_dataset(user, workspace: Path, limit=5000):
    examples=[]; scanned=0
    for f in sorted(workspace.rglob("*")):
        if any(part in SKIP for part in f.parts): continue
        if not f.is_file() or f.suffix.lower() not in TEXT_EXT: continue
        if "training" in f.parts: continue
        scanned+=1
        try: text=f.read_text(encoding="utf-8",errors="ignore").strip()
        except Exception: continue
        for chunk in [text[i:i+1200] for i in range(0,len(text),1200)][:20]:
            if len(chunk)>40:
                examples.append({"instruction":f"اشرح أو أكمل محتوى {f.name}",
                                 "input":"","output":chunk,"source":str(f.relative_to(workspace))})
            if len(examples)>=limit: break
        if len(examples)>=limit: break
    jsonl="\n".join(json.dumps(e,ensure_ascii=False) for e in examples)
    script=(
      "# Sable SFT training — run on Colab T4 / cloud GPU (1.5B-3B full, 7B QLoRA)\n"
      "# pip install trl transformers peft datasets accelerate\n"
      "from datasets import load_dataset\n"
      "from trl import SFTTrainer\n"
      "data = load_dataset('json', data_files='training/examples.jsonl', split='train')\n"
      "print('examples:', len(data))\n"
      "# model = build_model('Qwen/Qwen2.5-1.5B-Instruct')  # اختر حجمك حسب الكرت\n"
      "# sft = SFTTrainer(model=model, train_dataset=data)\n"
      "# sft.train(); sft.save_model('my-model')  # يشتغل عندك محلياً بعدها\n")
    w1=files_mod.write(user,workspace,"training/examples.jsonl",jsonl)
    w2=files_mod.write(user,workspace,"training/train_sft.py",script)
    db.audit(user,"training.dataset",f"{len(examples)} examples from {scanned} files")
    return {"examples":len(examples),"files_scanned":scanned,
            "dataset":"training/examples.jsonl","script":"training/train_sft.py",
            "backup":w1.get("backup"),"checkpoint_id":w1.get("checkpoint_id"),
            "eval_checklist":["يفهم السؤال","يجاوب صح","ما يختصر زيادة","سرعة الرد","اختبار نهائي على أسئلة محجوبة"],
            "gpu_note":"التدريب الفعلي على Colab T4 أو كرت سحابي بحسابك؛ 1.5B-3B كامل و7B QLoRA بحذر، ثم النموذج يشتغل عندك محلياً.",
            "loss_note":"راقب منحنى loss أثناء التدريب؛ النزول المستقر يعني تعلماً فعلياً."}
