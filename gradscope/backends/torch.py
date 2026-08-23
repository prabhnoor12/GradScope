from typing import Optional, List, Tuple

from ..config import get_config


class TorchMonitor:
    def __init__(self, run_id: str, model, optimizer, config=None):
        import torch
        from ..storage import Storage
        from ..alerts import AlertRules

        self.torch = torch
        self.Storage = Storage
        self.AlertRules = AlertRules
        self.run_id = run_id
        self.model = model
        self.optimizer = optimizer
        self.epoch: Optional[int] = None
        self.step: int = 0
        self.buffer_stats: List[Tuple[str, float, float, float]] = []
        self.buffer_updates: List[Tuple[str, float]] = []
        self.param_names = [n for n, p in model.named_parameters()]
        self.capture_update_norm = bool((config or {}).get("capture_update_norm", get_config().capture_update_norm))
        self.prev_params = [p.data.detach().clone() for _, p in model.named_parameters()] if self.capture_update_norm else []
        self.rules = AlertRules()
        self.ema_norm: Optional[float] = None
        self.last_grad_stats: List[Tuple[str, float, float, float]] = []
        self.last_update_stats: List[Tuple[str, float]] = []
        self._event_callback = None
        self.last_epoch_params = [p.data.detach().clone() for _, p in model.named_parameters()]
        cfg = get_config()
        config = config or {}
        self.flush_interval = max(int(config.get("flush_interval", cfg.flush_interval)), 1)
        self.monitor_every_n_steps = max(int(config.get("monitor_every_n_steps", cfg.monitor_every_n_steps)), 1)
        self.capture_per_layer = bool(config.get("capture_per_layer", cfg.capture_per_layer))
        self._wrap_optimizer()
        self._closed = False

    def _wrap_optimizer(self):
        orig_step = self.optimizer.step

        def wrapped_step(*args, **kwargs):
            sampled = self.step % self.monitor_every_n_steps == 0
            if sampled:
                self._collect_grad_stats()
            out = orig_step(*args, **kwargs)
            if sampled:
                self._collect_weight_updates()
            if self._event_callback is not None:
                self._event_callback("optimizer_step", {"step": self.step, "epoch": self.epoch, "sampled": sampled, "grad_stats": self.last_grad_stats if sampled else [], "update_stats": self.last_update_stats if sampled else []})
            if sampled:
                self._flush_if_needed()
            self.step += 1
            return out

        self.optimizer.step = wrapped_step

    def _collect_grad_stats(self):
        stats: List[Tuple[str, float, float, float]] = []
        total_sq = 0.0
        total_sq_tensor = None
        total_zero = 0
        total_numel = 0
        layer_names = []
        layer_norms = []
        layer_means = []
        layer_maxima = []
        layer_zero_counts = []
        for name, p in self.model.named_parameters():
            if p.grad is None:
                continue
            g = p.grad.detach()
            if self.capture_per_layer:
                layer_names.append(name)
                layer_norms.append(g.norm())
                layer_means.append(g.mean())
                layer_maxima.append(g.abs().max())
                layer_zero_counts.append((g == 0).sum())
            else:
                norm = mean = maxv = 0.0
            numel = g.numel()
            if not self.capture_per_layer:
                total_sq_tensor = (g * g).sum() if total_sq_tensor is None else total_sq_tensor + (g * g).sum()
            total_numel += numel
        if self.capture_per_layer and layer_names:
            # One device-to-host transfer for all per-layer scalar values.
            values = self.torch.stack([self.torch.stack(layer_norms), self.torch.stack(layer_means), self.torch.stack(layer_maxima)], dim=1).detach().cpu().tolist()
            total_zero = int(self.torch.stack(layer_zero_counts).sum().item())
            stats = [(name, float(row[0]), float(row[1]), float(row[2])) for name, row in zip(layer_names, values)]
            total_sq = sum(row[0] * row[0] for row in values)
        self.buffer_stats.extend(stats)
        self.last_grad_stats = stats
        avg = sum(s[1] for s in stats) / max(len(stats), 1) if stats else 0.0
        if self.ema_norm is None:
            self.ema_norm = avg
        else:
            self.ema_norm = 0.95 * self.ema_norm + 0.05 * avg
        if self.capture_per_layer:
            self.rules.evaluate_gradients(self.run_id, self.step, self.epoch, stats, self.ema_norm)
        if total_numel:
            global_norm = total_sq ** 0.5 if self.capture_per_layer else total_sq_tensor.sqrt().item()
            self.Storage.insert_metric(self.run_id, self.step, self.epoch, "grad_global_norm", float(global_norm))
            if self.capture_per_layer:
                sparsity = float(total_zero) / float(total_numel)
                self.Storage.insert_metric(self.run_id, self.step, self.epoch, "grad_sparsity", float(sparsity))

    def _collect_weight_updates(self):
        if not self.capture_update_norm:
            return
        updates: List[Tuple[str, float]] = []
        total_sq = 0.0
        total_sq_tensor = None
        parameter_count = 0
        layer_names = []
        layer_norms = []
        for (name, p), prev in zip(self.model.named_parameters(), self.prev_params):
            delta = p.data.detach() - prev
            if self.capture_per_layer:
                layer_names.append(name)
                layer_norms.append(delta.norm())
            else:
                piece = (delta * delta).sum()
                total_sq_tensor = piece if total_sq_tensor is None else total_sq_tensor + piece
            parameter_count += 1
            prev.copy_(p.data.detach())
        if self.capture_per_layer and layer_names:
            values = self.torch.stack(layer_norms).detach().cpu().tolist()
            updates = [(name, float(value)) for name, value in zip(layer_names, values)]
            total_sq = sum(value * value for value in values)
        self.buffer_updates.extend(updates)
        self.last_update_stats = updates
        if self.capture_per_layer and updates:
            self.rules.evaluate_weight_updates(self.run_id, self.step, self.epoch, updates)
        if parameter_count:
            global_upd = total_sq ** 0.5 if self.capture_per_layer else total_sq_tensor.sqrt().item()
            self.Storage.insert_metric(self.run_id, self.step, self.epoch, "update_global_norm", float(global_upd))

    def _flush_if_needed(self):
        if (self.step + 1) % self.flush_interval != 0:
            return
        rows_stats = [(self.run_id, self.step, self.epoch, n, a, b, c) for (n, a, b, c) in self.buffer_stats]
        rows_upd = [(self.run_id, self.step, self.epoch, n, u) for (n, u) in self.buffer_updates]
        self.Storage.insert_grad_stats_batch(rows_stats)
        self.Storage.insert_weight_updates_batch(rows_upd)
        self.buffer_stats.clear()
        self.buffer_updates.clear()
        self.Storage.heartbeat(self.run_id)

    def set_epoch(self, epoch: int):
        if self.epoch is not None:
            drift_rows = []
            total_sq = 0.0
            for (name, p), prev in zip(self.model.named_parameters(), self.last_epoch_params):
                d = (p.data.detach() - prev).norm().item()
                drift_rows.append((self.run_id, self.epoch, name, d))
                total_sq += d * d
                prev.copy_(p.data.detach())
            self.Storage.insert_drift_batch(drift_rows)
            global_drift = total_sq ** 0.5
            self.Storage.insert_metric(self.run_id, self.epoch, self.epoch, "drift_global_norm", float(global_drift))
        self.epoch = epoch

    def close(self):
        if self._closed:
            return
        self._closed = True
        rows_stats = [(self.run_id, self.step, self.epoch, n, a, b, c) for (n, a, b, c) in self.buffer_stats]
        rows_upd = [(self.run_id, self.step, self.epoch, n, u) for (n, u) in self.buffer_updates]
        self.Storage.insert_grad_stats_batch(rows_stats)
        self.Storage.insert_weight_updates_batch(rows_upd)
        self.buffer_stats.clear()
        self.buffer_updates.clear()
        self.Storage.heartbeat(self.run_id)
