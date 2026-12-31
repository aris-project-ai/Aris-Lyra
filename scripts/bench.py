#!/usr/bin/env python3
"""本地推理基准：写 JSON 历史，**不设阈值、不进 CI**（S5 §13「基准」）。

用法::

    uv run python scripts/bench.py                    # 跑全部能跑的项
    uv run python scripts/bench.py --model <id>       # 只测某个模型
    uv run python scripts/bench.py --out bench.json   # 指定历史文件

只比同机同配置的相对值：换机、换后端变体的绝对值不可比，不做跨机对比。
记录项：运行时安装耗时（不主动触发）、模型加载耗时、首 token 延迟、
embedding 单条延迟、摄入吞吐。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path


def _embed_bench(model_id: str, runs: int) -> dict[str, object] | None:
    """embedding：加载耗时 + 单条延迟 + 批量吞吐。"""
    from aris.inference.embed import service as embed_service

    svc = embed_service()
    started = time.perf_counter()
    try:
        svc.ensure_loaded()
    except Exception as exc:  # noqa: BLE001 —— 基准脚本不该因模型缺失中断
        print(f"[skip] embedding {model_id}: {exc}", file=sys.stderr)
        return None
    load_s = time.perf_counter() - started

    svc.embed(["预热"])
    single: list[float] = []
    for index in range(runs):
        began = time.perf_counter()
        svc.embed([f"基准测试文本第 {index} 条，长度大致相同。"])
        single.append((time.perf_counter() - began) * 1000)

    batch_size = 32
    texts = [f"批处理基准文本第 {index} 条。" for index in range(batch_size)]
    began = time.perf_counter()
    svc.embed(texts)
    batch_s = time.perf_counter() - began

    return {
        "kind": "embedding",
        "model": model_id,
        "load_s": round(load_s, 2),
        "single_p50_ms": round(statistics.median(single), 1),
        "single_min_ms": round(min(single), 1),
        "batch_size": batch_size,
        "throughput_per_s": round(batch_size / batch_s, 1) if batch_s else 0.0,
    }


def _chat_bench(model_id: str) -> dict[str, object] | None:
    """chat：加载耗时 + 首 token + 生成吞吐。"""
    from aris.inference.scheduler import ModelAlreadyLoaded, scheduler

    sched = scheduler()
    started = time.perf_counter()
    try:
        sched.load(model_id, mode="on_demand")
    except ModelAlreadyLoaded:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[skip] chat {model_id}: {exc}", file=sys.stderr)
        return None
    load_s = time.perf_counter() - started

    began = time.perf_counter()
    first_token = 0.0
    tokens = 0
    try:
        with sched.lease(model_id) as model:
            stream = model.client.stream(
                {
                    "type": "chat.start",
                    "req_id": "bench",
                    "messages": [{"role": "user", "content": "用一句话说明你在做什么。"}],
                    "params": {"max_tokens": 64},
                },
                timeout_s=300.0,
            )
            for message in stream:
                if message["type"] == "chat.delta":
                    if not first_token:
                        first_token = time.perf_counter() - began
                    tokens += 1
                elif message["type"] in ("chat.end", "chat.error"):
                    break
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] chat 生成失败：{exc}", file=sys.stderr)
    total = time.perf_counter() - began
    sched.unload(model_id)
    return {
        "kind": "chat",
        "model": model_id,
        "load_s": round(load_s, 2),
        "first_token_s": round(first_token, 2),
        "deltas": tokens,
        "total_s": round(total, 2),
        "deltas_per_s": round(tokens / total, 1) if total else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    """跑基准并追加到历史文件。"""
    parser = argparse.ArgumentParser(description="本地推理基准（不设阈值）")
    parser.add_argument("--model", default=None, help="只测这个模型 id")
    parser.add_argument("--runs", type=int, default=20, help="单条延迟的采样次数")
    parser.add_argument("--out", default="bench.json", help="历史文件（JSON 数组）")
    args = parser.parse_args(argv)

    from aris.inference.catalog import models

    entries = models.list_entries()
    if args.model:
        entries = [entry for entry in entries if entry.id == args.model]
    if not entries:
        print("没有可测的本地模型（`aris inference models list` 看看）", file=sys.stderr)
        return 1

    results: list[dict[str, object]] = []
    for entry in entries:
        if "embedding" in entry.capabilities:
            result = _embed_bench(entry.id, args.runs)
        elif "chat" in entry.capabilities:
            result = _chat_bench(entry.id)
        else:
            continue
        if result is not None:
            result["at"] = datetime.now(UTC).isoformat(timespec="seconds")
            results.append(result)
            print(json.dumps(result, ensure_ascii=False))

    out = Path(args.out)
    history: list[dict[str, object]] = []
    if out.is_file():
        try:
            history = json.loads(out.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            history = []
    history.extend(results)
    out.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已追加 {len(results)} 条到 {out}（不设阈值，只做趋势对比）")
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
