from typing import Optional, List, Tuple

from ..config import get_config


class TFMonitor:
    def __init__(self, run_id: str, model, optimizer, config=None):
        import tensorflow as tf
        from ..storage import Storage
        from ..alerts import AlertRules

        self.tf = tf
        self.Storage = Storage
        self.AlertRules = AlertRules
        self.run_id = run_id
        self.model = model
        self.optimizer = optimizer
        self.epoch: Optional[int] = None
        self.step: int = 0
        self.buffer_stats: List[Tuple[str, float, float, float]] = []
        self.buffer_updates: List[Tuple[str, float]] = []
        self.var_names = [v.name for v in model.trainable_variables]
        self.capture_update_norm = bool((config or {}).get("capture_update_norm", get_config().capture_update_norm))
        self.prev_vars = [self.tf.Variable(self.tf.identity(v), trainable=False) for v in model.trainable_variables] if self.capture_update_norm else []
        self.rules = AlertRules()
        self.ema_norm: Optional[float] = None
        self.last_grad_stats: List[Tuple[str, float, float, float]] = []
        self.last_update_stats: List[Tuple[str, float]] = []
        self._event_callback = None
        self.last_epoch_vars = [self.tf.Variable(self.tf.identity(v), trainable=False) for v in model.trainable_variables]
        cfg = get_config()
        config = config or {}
        self.flush_interval = max(int(config.get("flush_interval", cfg.flush_interval)), 1)
        self.monitor_every_n_steps = max(int(config.get("monitor_every_n_steps", cfg.monitor_every_n_steps)), 1)
        self.capture_per_layer = bool(config.get("capture_per_layer", cfg.capture_per_layer))
        self._wrap_apply_gradients()
        self._closed = False

    def _wrap_apply_gradients(self):
        orig_apply = self.optimizer.apply_gradients

        def wrapped_apply(grads_and_vars, *args, **kwargs):
            grads_and_vars = list(grads_and_vars)
            sampled = self.step % self.monitor_every_n_steps == 0
            if sampled:
                self._collect_grad_stats(grads_and_vars)
            out = orig_apply(grads_and_vars, *args, **kwargs)
            if sampled:
                self._collect_weight_updates()
            if self._event_callback is not None:
                self._event_callback("optimizer_step", {"step": self.step, "epoch": self.epoch, "sampled": sampled, "grad_stats": self.last_grad_stats if sampled else [], "update_stats": self.last_update_stats if sampled else []})
            if sampled:
                self._flush_if_needed()
            self.step += 1
            return out

        self.optimizer.apply_gradients = wrapped_apply

    def _collect_grad_stats(self, grads_and_vars):
        stats: List[Tuple[str, float, float, float]] = []
        total_sq = 0.0
        total_sq_tensor = None
        total_zero = 0.0
        total_numel = 0.0
        layer_names = []
        layer_norms = []
        layer_means = []
        layer_maxima = []
        layer_zero_counts = []
        for (g, v), name in zip(grads_and_vars, self.var_names):
            if g is None:
                continue
            if self.capture_per_layer:
                layer_names.append(name)
                layer_norms.append(self.tf.norm(g))
                layer_means.append(self.tf.reduce_mean(g))
                layer_maxima.append(self.tf.reduce_max(self.tf.abs(g)))
                layer_zero_counts.append(self.tf.reduce_sum(self.tf.cast(self.tf.equal(g, 0.0), self.tf.float32)))
            if not self.capture_per_layer:
                piece = self.tf.reduce_sum(g * g)
                total_sq_tensor = piece if total_sq_tensor is None else total_sq_tensor + piece
            numel = float(self.tf.size(g).numpy().item())
            total_numel += numel
        if self.capture_per_layer and layer_names:
            values = self.tf.stack([self.tf.stack(layer_norms), self.tf.stack(layer_means), self.tf.stack(layer_maxima)], axis=1).numpy().tolist()
            total_zero = float(self.tf.reduce_sum(self.tf.stack(layer_zero_counts)).numpy().item())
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
            global_norm = total_sq ** 0.5 if self.capture_per_layer else float(self.tf.sqrt(total_sq_tensor).numpy().item())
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
        for v, prev, name in zip(self.model.trainable_variables, self.prev_vars, self.var_names):
            delta = v - prev
            if self.capture_per_layer:
                layer_names.append(name)
                layer_norms.append(self.tf.norm(delta))
            else:
                piece = self.tf.reduce_sum(delta * delta)
                total_sq_tensor = piece if total_sq_tensor is None else total_sq_tensor + piece
            parameter_count += 1
            prev.assign(v)
        if self.capture_per_layer and layer_names:
            values = self.tf.stack(layer_norms).numpy().tolist()
            updates = [(name, float(value)) for name, value in zip(layer_names, values)]
            total_sq = sum(value * value for value in values)
        self.buffer_updates.extend(updates)
        self.last_update_stats = updates
        if self.capture_per_layer and updates:
            self.rules.evaluate_weight_updates(self.run_id, self.step, self.epoch, updates)
        if parameter_count:
            global_upd = total_sq ** 0.5 if self.capture_per_layer else float(self.tf.sqrt(total_sq_tensor).numpy().item())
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
            for v, prev, name in zip(self.model.trainable_variables, self.last_epoch_vars, self.var_names):
                d = self.tf.norm(v - prev).numpy().item()
                drift_rows.append((self.run_id, self.epoch, name, d))
                total_sq += d * d
                prev.assign(v)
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
