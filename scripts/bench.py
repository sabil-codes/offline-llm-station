"""Measure YOUR Mac's real numbers: prefill (prompt processing) and decode speed per model.

  uv run --with httpx python scripts/bench.py local-worker local-planner
  uv run --with httpx python scripts/bench.py --base http://127.0.0.1:8000/v1 Qwen3.6-35B-A3B-6bit

Prefill is where an M1 Ultra is weakest compared with M3/M5 chips, and coding agents send
big prompts, so look at both columns. Run twice: the second run shows the prompt cache effect.
"""
import argparse
import json
import os
import time

import httpx

FILLER = ("def handler(event, context):\n    # process the event and return a response\n"
          "    return {'status': 200, 'body': str(event)}\n\n") * 400   # ~16K tokens


def bench(base: str, key: str, model: str, prompt_tokens_hint: str) -> None:
    prompt = FILLER[: {"short": 2000, "long": len(FILLER)}[prompt_tokens_hint]]
    body = {"model": model, "stream": True, "max_tokens": 400, "temperature": 0,
            "stream_options": {"include_usage": True},
            "messages": [{"role": "user", "content": prompt + "\nSummarize the code above in 300 words."}]}
    t0 = time.time()
    first = None
    n_chunks = 0
    usage = {}
    with httpx.stream("POST", f"{base}/chat/completions", json=body, timeout=1800,
                      headers={"Authorization": f"Bearer {key}"}) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            d = json.loads(line[6:])
            usage = d.get("usage") or usage
            if d.get("choices") and (d["choices"][0].get("delta", {}).get("content")
                                     or d["choices"][0].get("delta", {}).get("reasoning_content")):
                n_chunks += 1
                first = first or time.time()
    end = time.time()
    p = usage.get("prompt_tokens", len(prompt) // 4)
    c = usage.get("completion_tokens", n_chunks)
    ttft = (first or end) - t0
    print(f"{model:28} {prompt_tokens_hint:5} prompt={p:>6} tok  TTFT={ttft:6.1f}s  "
          f"prefill≈{p / max(ttft, 1e-6):7.0f} tok/s  decode≈{c / max(end - (first or end), 1e-6):5.1f} tok/s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--base", default="http://127.0.0.1:4000/v1")
    ap.add_argument("--key", default=os.environ.get("LITELLM_MASTER_KEY", "none"))
    a = ap.parse_args()
    for m in a.models:
        for size in ("short", "long"):
            bench(a.base, a.key, m, size)
