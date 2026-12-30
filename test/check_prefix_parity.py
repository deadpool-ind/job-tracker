"""Run manually using ~/models/.venv/bin/python. No network or trained weights."""
import sys
from pathlib import Path
from unittest.mock import patch

import torch
from transformers import AutoModelForCausalLM, Qwen3_5TextConfig, Qwen3_5ForCausalLM

root = Path.home() / "models"
sys.path.insert(0, str(root))
from run_model import load_model

torch.set_num_threads(1)
torch.manual_seed(42)
config = Qwen3_5TextConfig(hidden_size=32, intermediate_size=64, num_attention_heads=2,
    num_key_value_heads=1, head_dim=16, num_hidden_layers=2,
    layer_types=["linear_attention", "full_attention"], linear_num_key_heads=1,
    linear_num_value_heads=2, linear_key_head_dim=16, linear_value_head_dim=16)
mini = Qwen3_5ForCausalLM(config).eval()
mini.generation_config.do_sample = False
snapshot = next(root.glob("cache/models--Qwen--Qwen3.5-4B/snapshots/*"))
with patch.object(AutoModelForCausalLM, "from_pretrained", return_value=mini):
    gen, _, _ = load_model(str(snapshot), cpu=True, offline=True)
prefix = "Synthetic candidate " * 60 + "\nJob:\n"
outputs = []


def record(**kwargs):
    result = original(**kwargs)
    outputs.append(result.tolist())
    return result


original = mini.generate
with patch.object(mini, "generate", side_effect=record) as g:
    for jobs in [["A", "a bit longer role"], ["a third job"], ["new", "different job"]]:
        prompts = [prefix + job for job in jobs]
        gen(prompts, 3, enable_thinking=False)
        for _ in range(2):
            gen(prompts, 3, enable_thinking=False, prefix_scope="a"*32, prefix_chars=len(prefix))
            assert "cache" in g.call_args.kwargs
            assert outputs[-1] == outputs[-2]
print("Cached and uncached token IDs agree.")

import json
import logging
from unittest import TestCase

with TestCase().assertLogs("uvicorn.error", logging.INFO) as logs:
    for limit in (1, 3):
        gen(prompts, limit, enable_thinking=False, prefix_scope="b"*32,
            prefix_chars=len(prefix), batch_id=limit)
cold, warm = [json.loads(r.getMessage().split(" ", 1)[1]) for r in logs.records
              if r.getMessage().startswith("inference.metrics ")]
assert cold["cache_hit"] is False and warm["cache_hit"] is True
assert warm["cached_tokens"] == 2 * cold["cached_tokens"] > 0
assert cold["decode_tokens_s"] is None
assert warm["generated_tokens"] == 6 and warm["decode_tokens_s"] > 0
assert warm["prefill_tokens"] + warm["cached_tokens"] == warm["input_tokens"]
assert warm["batch_id"] == 3 and warm["process_peak_rss_mib"] > 0
assert warm["generation_ms"] >= warm["first_token_ms"] >= warm["prefill_ms"] > 0
print("Verified CPU timing, token counts, cache reuse, throughput and RSS.")
