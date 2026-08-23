"""Measure GradScope overhead on a small real PyTorch training loop.

Run with: python benchmarks/benchmark_torch.py --steps 100
This is intentionally a report, not a flaky pass/fail test.
"""
import argparse
import statistics
import tempfile
import time
from pathlib import Path

import torch

from gradscope.config import GradScopeConfig, set_config
from gradscope.monitor import attach
from gradscope.storage import Storage


def train(steps: int, monitored: bool, monitor_every_n_steps: int = 1, capture_per_layer: bool = True, capture_update_norm: bool = True, hidden: int = 512, batch_size: int = 128, device: str = "cpu") -> float:
    path = Path(tempfile.mkdtemp()) / ("monitored.db" if monitored else "baseline.db")
    set_config(GradScopeConfig(db_path=str(path), flush_interval=10_000))
    Storage._db_path = None
    Storage._conn = None
    Storage._listeners.clear()
    Storage.init()
    device_obj = torch.device(device)
    model = torch.nn.Sequential(torch.nn.Linear(256, hidden), torch.nn.ReLU(), torch.nn.Linear(hidden, hidden), torch.nn.ReLU(), torch.nn.Linear(hidden, 64)).to(device_obj)
    optimizer = torch.optim.SGD(model.parameters(), lr=0.01)
    run = attach(model, optimizer, config={
        "monitor_every_n_steps": monitor_every_n_steps,
        "capture_per_layer": capture_per_layer,
        "capture_update_norm": capture_update_norm,
    }) if monitored else None
    x = torch.randn(batch_size, 256, device=device_obj)
    y = torch.randn(batch_size, 64, device=device_obj)
    if device_obj.type == "cuda":
        torch.cuda.synchronize(device_obj)
    start = time.perf_counter()
    for _ in range(steps):
        optimizer.zero_grad()
        loss = ((model(x) - y) ** 2).mean()
        loss.backward()
        optimizer.step()
        if run:
            run.log_metric("loss", float(loss.detach()))
    if device_obj.type == "cuda":
        torch.cuda.synchronize(device_obj)
    elapsed = time.perf_counter() - start
    if run:
        run.close()
    else:
        Storage.close()
    return elapsed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--steps", type=int, default=2000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--hidden", type=int, default=512)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--monitor-every", type=int, default=1)
    parser.add_argument("--no-per-layer", action="store_true")
    parser.add_argument("--no-update-norm", action="store_true")
    args = parser.parse_args()
    if args.device == "cuda" and not torch.cuda.is_available():
        raise SystemExit("CUDA was requested but is not available on this machine")
    device = "cuda" if args.device == "auto" and torch.cuda.is_available() else "cpu" if args.device == "auto" else args.device
    if device == "cpu":
        torch.set_num_threads(1)
    print(f"device={device}")
    warmup_steps = max(20, args.steps // 10)
    train(warmup_steps, False, hidden=args.hidden, batch_size=args.batch_size, device=device)
    train(warmup_steps, True, args.monitor_every, not args.no_per_layer, not args.no_update_norm, args.hidden, args.batch_size, device)
    baseline_samples = []
    monitored_samples = []
    for _ in range(args.repeats):
        baseline_samples.append(train(args.steps, False, hidden=args.hidden, batch_size=args.batch_size, device=device))
        monitored_samples.append(train(args.steps, True, args.monitor_every, not args.no_per_layer, not args.no_update_norm, args.hidden, args.batch_size, device))
    baseline = statistics.median(baseline_samples)
    monitored = statistics.median(monitored_samples)
    print(f"baseline_seconds_median={baseline:.4f}")
    print(f"monitored_seconds_median={monitored:.4f}")
    print(f"overhead_percent_median={(monitored / baseline - 1.0) * 100.0:.2f}")
    print(f"baseline_samples={[round(x, 4) for x in baseline_samples]}")
    print(f"monitored_samples={[round(x, 4) for x in monitored_samples]}")
