"""Model downloader driven by config/models.yaml. MLX -> ~/models (served by oMLX),
GGUF -> ~/models-gguf (served by llama-server)."""
import argparse
import subprocess
import sys
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
CAT = yaml.safe_load((ROOT / "config" / "models.yaml").read_text())


def exists(repo: str) -> bool:
    try:
        return httpx.get(f"https://huggingface.co/api/models/{repo}", timeout=15).status_code == 200
    except httpx.HTTPError:
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("profile", nargs="?", default="default")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    if a.list:
        for name, members in CAT["profiles"].items():
            gb = sum(CAT["models"][m].get("weights_gb", 0) for m in members)
            print(f"{name:16} ~{gb:>3} GB  {', '.join(members)}")
        return

    members = CAT["profiles"].get(a.profile) or [a.profile]
    missing = []
    for key in members:
        m = CAT["models"].get(key)
        if not m:
            sys.exit(f"unknown model or profile: {key}")
        ok = exists(m["repo"])
        print(f"{'ok ' if ok else 'MISSING'} {key:20} {m['repo']}  (~{m.get('weights_gb', '?')} GB)")
        if not ok:
            missing.append((key, m))
    if missing:
        print("\nThese repo ids were not found (quantized repos get renamed often). Find the current one at")
        for key, m in missing:
            base = m.get("base_repo", m["repo"]).split("/")[-1]
            print(f"  {key}: https://huggingface.co/models?search={base}")
        print("then edit config/models.yaml and re-run.")
        if a.check:
            sys.exit(1)
    if a.check:
        return

    for key in members:
        m = CAT["models"][key]
        if (key, m) in missing:
            continue
        dest = Path.home() / ("models-gguf" if m["format"] == "gguf" else "models") / m["repo"].split("/")[-1]
        cmd = ["hf", "download", m["repo"], "--local-dir", str(dest)]
        if m.get("include"):
            cmd += ["--include", m["include"]]
        print("\n$", " ".join(cmd))
        subprocess.run(cmd, check=True)
    print("\nDone. oMLX names each MLX model after its folder in ~/models; check with:"
          "\n  curl -s localhost:8000/v1/models | jq '.data[].id'"
          "\nand make config/litellm.yaml point at those names.")


if __name__ == "__main__":
    main()
