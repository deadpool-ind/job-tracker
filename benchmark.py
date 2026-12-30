"""Offline, single-request Scout scoring benchmark. Run with Scout's Python."""
import argparse
import json
import logging
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parent
HOST = Path.home() / "models"
ROLES = ["Backend Engineer", "Data Engineer"]
PROFILE = dict(roles=ROLES, locations=["Remote"], resume=dict(
    skills=["Python", "SQL", "PostgreSQL", "AWS", "Docker"],
    experience=["4 years building backend APIs and ETL pipelines"],
    projects=["Reduced data import latency by 30%"], education=["BS Computer Science"]))


def sample(jobs, count):
    ordered = sorted(jobs, key=lambda j: len(j.get("description") or ""))
    n = min(len(ordered), count)
    return [ordered[(2*i+1)*len(ordered)//(2*n)] for i in range(n)]


def snapshot(repo):
    paths = sorted((HOST / "cache" / repo / "snapshots").glob("*/config.json"))
    if len(paths) != 1:
        raise RuntimeError(f"Expected one local snapshot for {repo}, found {len(paths)}")
    return paths[0].parent


def load_engine(engine):
    sys.path.insert(0, str(HOST))
    if engine == "torch":
        from run_model import load_model
        gen, device, _ = load_model(str(snapshot("models--Qwen--Qwen3.5-4B")),
                                    offline=True, four_bit=True)
        if device != "mps":
            raise RuntimeError("Expected Apple MPS for the PyTorch comparison")

        class Capture(logging.Handler):
            metrics = None

            def emit(self, record):
                if record.msg == "inference.metrics %s":
                    self.metrics = json.loads(record.args[0])

        capture = Capture()
        logger = logging.getLogger("uvicorn.error")
        logger.setLevel(logging.INFO)
        logger.addHandler(capture)

        def run(prompt, limit):
            capture.metrics = None
            answer = gen(prompt, limit, enable_thinking=False)
            m = capture.metrics
            return answer, m["input_tokens"], m["generated_tokens"], m["first_token_ms"], m["mps_allocated_mib"]
    else:
        import mlx.core as mx
        from mlx_lm import load, stream_generate
        model, tokenizer = load(str(snapshot("models--mlx-community--Qwen3.5-4B-4bit")))

        def run(prompt, limit):
            start = perf_counter()
            ids = tokenizer.apply_chat_template([{"role": "user", "content": prompt}],
                tokenize=True, add_generation_prompt=True, enable_thinking=False)
            if hasattr(ids, "input_ids"):
                ids = ids.input_ids
            parts = []
            for chunk in stream_generate(model, tokenizer, ids, max_tokens=limit):
                if not parts:
                    first = (perf_counter()-start)*1000
                parts.append(chunk.text)
            mx.synchronize()
            return "".join(parts).strip(), chunk.prompt_tokens, chunk.generation_tokens, first, mx.get_active_memory()/2**20
    return run


def worker(engine, limit):
    # Keep generated text in a private pipe. Only aggregate metrics reach the console.
    import resource
    import contextlib
    with contextlib.redirect_stdout(sys.stderr):
        start = perf_counter()
        run = load_engine(engine)
        load_s = perf_counter()-start
        run("Return only the number 1.", 2)
        for prompt in json.load(sys.stdin):
            start = perf_counter()
            answer, inputs, outputs, first, memory = run(prompt, limit)
            duration = perf_counter()-start
            record = dict(answer=answer, inputs=inputs, outputs=outputs, first_ms=first,
                          seconds=duration, load_s=load_s, active_mib=memory,
                          peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20)
            print(json.dumps(record), file=sys.__stdout__, flush=True)


def measure(engine, prompts, jobs, limit):
    from scoring import validate_assessment
    rows = []
    command = [str(HOST / ".venv/bin/python"), str(Path(__file__).resolve()),
               "--worker", engine, "--max-tokens", str(limit)]
    with subprocess.Popen(command, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env=dict(os.environ, HF_HUB_OFFLINE="1")) as process:
        try:
            process.stdin.write(json.dumps(prompts))
            process.stdin.close()
            for line in process.stdout:
                row = json.loads(line)
                try:
                    assessment = validate_assessment(row.pop("answer"), jobs[len(rows)], ROLES)
                    row["score"] = assessment.overall_score
                except ValueError:
                    row["score"] = None
                rows.append(row)
                print(f"{engine} {len(rows)}/{len(jobs)}  {row['seconds']:.2f}s  "
                      f"tokens={row['inputs']}/{row['outputs']}  valid={row['score'] is not None}", flush=True)
        except BaseException:
            process.terminate()
            raise
    if process.returncode or len(rows) != len(jobs):
        raise RuntimeError(f"{engine} benchmark incomplete")
    total = sum(r["seconds"] for r in rows)
    valid = sum(r["score"] is not None for r in rows)
    print(f"{engine}  load={rows[0]['load_s']:.1f}s  median={median(r['seconds'] for r in rows):.2f}s  "
          f"median_first_token={median(r['first_ms'] for r in rows):.0f}ms  "
          f"valid={valid}/{len(rows)}  valid/min={60*valid/total:.2f}  "
          f"peak_RSS={max(r['peak_rss_mib'] for r in rows):.0f}MiB  "
          f"max_active_sample={max(r['active_mib'] for r in rows):.0f}MiB", flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--engine", choices=["both", "mlx", "torch"], default="both")
    parser.add_argument("--worker", choices=["mlx", "torch"], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.jobs < 1 or not 1 <= args.max_tokens <= 256:
        parser.error("Use positive job count and 1–256 output tokens")
    if args.worker:
        return worker(args.worker, args.max_tokens)
    from personalized_agent import scoring_prompt, scoring_prefix
    jobs = sample(json.loads((ROOT / "jobs.json").read_text()), args.jobs)
    if not jobs:
        parser.error("Fetch jobs before benchmarking")
    prompts = [scoring_prompt(scoring_prefix(PROFILE), job) for job in jobs]
    engines = ["mlx", "torch"] if args.engine == "both" else [args.engine]
    data = {e: measure(e, prompts, jobs, args.max_tokens) for e in engines}
    if len(data) == 2:
        pairs = list(zip(data["mlx"], data["torch"]))
        if any(a["inputs"] != b["inputs"] for a, b in pairs):
            raise RuntimeError("Input lengths differ. Check tokenizer and template parity.")
        delta = [abs(a["score"]-b["score"]) for a,b in pairs if None not in (a["score"], b["score"])]
        ratio = sum(b["seconds"] for _,b in pairs)/sum(a["seconds"] for a,_ in pairs)
        print(f"Torch time / MLX time = {ratio:.2f}x. Paired valid scores = {len(delta)}.")
        if delta:
            print(f"Median absolute score difference = {median(delta):.1f} points.")


if __name__ == "__main__":
    main()
