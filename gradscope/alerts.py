from typing import List, Tuple, Optional, Dict, Any

from .utils import RollingWindow, EMA, RateLimiter
from .storage import Storage
from .config import get_config


class AlertRules:
    """Calibrated, explainable training anomaly rules."""

    def __init__(
        self,
        vanish_thresh: Optional[float] = None,
        explode_thresh: Optional[float] = None,
        spike_factor: Optional[float] = None,
        metric_spike_factor: Optional[float] = None,
        window_size: Optional[int] = None,
        rate_limit_steps: Optional[int] = None,
        z_thresh: Optional[float] = None,
        cv_thresh: Optional[float] = None,
        per_layer_thresholds: Optional[Dict[str, Tuple[float, float]]] = None,
    ):
        cfg = get_config()
        self.vanish_thresh = cfg.vanish_thresh if vanish_thresh is None else vanish_thresh
        self.explode_thresh = cfg.explode_thresh if explode_thresh is None else explode_thresh
        self.spike_factor = cfg.spike_factor if spike_factor is None else spike_factor
        self.metric_spike_factor = cfg.metric_spike_factor if metric_spike_factor is None else metric_spike_factor
        self.window_size = max(cfg.window_size if window_size is None else window_size, 2)
        self.rate_limit_steps = cfg.rate_limit_steps if rate_limit_steps is None else rate_limit_steps
        self.z_thresh = cfg.z_thresh if z_thresh is None else z_thresh
        self.cv_thresh = cfg.cv_thresh if cv_thresh is None else cv_thresh
        self.warmup_steps = cfg.alert_warmup_steps
        self.baseline_min_samples = max(1, min(cfg.alert_baseline_min_samples, self.window_size - 1))
        self.per_layer_thresholds = per_layer_thresholds or {}
        self._grad_ema: Dict[str, EMA] = {}
        self._grad_win: Dict[str, RollingWindow] = {}
        self._upd_ema: Dict[str, EMA] = {}
        self._upd_win: Dict[str, RollingWindow] = {}
        self._metric_ema: Dict[str, EMA] = {}
        self._metric_win: Dict[str, RollingWindow] = {}
        self._streaks: Dict[str, int] = {}
        self._recent_metrics: Dict[str, List[float]] = {}
        self._rate = RateLimiter(rate_limit_steps)

    def _emit(self, run_id: str, step: int, epoch: Optional[int], type_: str, subject: str,
              severity: str, message: str, evidence: Dict[str, Any], confidence: float,
              key: str, critical: bool = False) -> None:
        if not critical and step < self.warmup_steps:
            return
        if not self._rate.allow(key, step):
            return
        confidence = max(0.0, min(1.0, float(confidence)))
        Storage.insert_alert(
            run_id, step, epoch, type_, message, severity,
            evidence=evidence, confidence=confidence, dedupe_key=key,
        )

    def _streak(self, key: str, condition: bool) -> int:
        self._streaks[key] = self._streaks.get(key, 0) + 1 if condition else 0
        return self._streaks[key]

    @staticmethod
    def _ratio(current: float, baseline: Optional[float]) -> Optional[float]:
        if baseline is None or abs(baseline) < 1e-12:
            return None
        return current / abs(baseline)

    def evaluate_gradients(self, run_id: str, step: int, epoch: Optional[int], stats: List[Tuple[str, float, float, float]], ema: Optional[float]):
        for name, norm, mean, maxv in stats:
            vt, et = self._layer_thresholds(name)
            win = self._grad_win.get(name) or RollingWindow(self.window_size)
            self._grad_win[name] = win
            prior_mu, prior_sd = win.mean_std()
            prior_count = len(win.buf)
            ema_obj = self._grad_ema.get(name) or EMA(0.95)
            baseline = ema_obj.value if ema_obj.value is not None else (prior_mu if prior_count else None)
            ema_obj.update(norm)
            self._grad_ema[name] = ema_obj
            win.add(norm)
            ratio = self._ratio(norm, baseline)

            vanish = norm < vt
            vanish_streak = self._streak(f"vanish_gradient:{name}", vanish)
            if vanish:
                self._emit(run_id, step, epoch, "vanish_gradient", name, "high",
                           f"{name} gradient norm is {norm:.4g}, below the {vt:.4g} threshold for {vanish_streak} step(s).",
                           {"layer": name, "current": norm, "threshold": vt, "baseline": baseline, "consecutive_steps": vanish_streak},
                           0.75 if ratio is None else min(0.99, 0.75 + max(0.0, 1.0 - ratio) * 0.2), f"grad_vanish:{name}")

            explode = norm > et
            explode_streak = self._streak(f"explode_gradient:{name}", explode)
            if explode:
                ratio_text = f"{ratio:.1f}x above its baseline" if ratio is not None else f"above the {et:.4g} threshold"
                loss_context = self._recent_metrics.get("loss", [])
                loss_increased = len(loss_context) >= 2 and loss_context[-1] > loss_context[-2]
                loss_suffix = " while loss increased" if loss_increased else ""
                evidence = {"layer": name, "current": norm, "threshold": et, "baseline": baseline, "ratio": ratio, "consecutive_steps": explode_streak, "mean": mean, "max": maxv}
                if loss_increased:
                    evidence["loss_previous"] = loss_context[-2]
                    evidence["loss_current"] = loss_context[-1]
                self._emit(run_id, step, epoch, "explode_gradient", name, "critical",
                           f"{name} gradient increased {ratio_text} for {explode_streak} step(s){loss_suffix}; current norm is {norm:.4g}.",
                           evidence,
                           min(0.99, 0.8 + max(0.0, (ratio or 1.0) - 1.0) * 0.05), f"grad_explode:{name}", critical=True)

            if prior_count >= self.baseline_min_samples and prior_sd > 1e-12:
                z = abs((norm - prior_mu) / prior_sd)
                if z > self.z_thresh:
                    self._emit(run_id, step, epoch, "grad_z_spike", name, "warning",
                               f"{name} gradient is a {z:.1f}σ spike versus its calibrated baseline ({prior_mu:.4g}).",
                               {"layer": name, "current": norm, "baseline_mean": prior_mu, "baseline_std": prior_sd, "z_score": z, "baseline_samples": prior_count},
                               min(0.98, 0.65 + min(0.3, (z - self.z_thresh) * 0.05)), f"grad_z_spike:{name}")

            if baseline is not None and norm > baseline * self.spike_factor:
                self._emit(run_id, step, epoch, "grad_layer_spike", name, "warning",
                           f"{name} gradient is {ratio:.1f}x its EMA baseline.",
                           {"layer": name, "current": norm, "baseline": baseline, "ratio": ratio, "factor": self.spike_factor},
                           min(0.95, 0.65 + max(0.0, (ratio or 1.0) - self.spike_factor) * 0.04), f"grad_layer_spike:{name}")

        if stats:
            norms = [s[1] for s in stats]
            mu = sum(norms) / len(norms)
            sd = (sum((v - mu) ** 2 for v in norms) / len(norms)) ** 0.5
            if mu > 0 and sd / mu > self.cv_thresh:
                self._emit(run_id, step, epoch, "grad_cv_instability", "layers", "warning",
                           f"Gradient norms vary sharply across layers (coefficient of variation {sd / mu:.2f}).",
                           {"mean": mu, "std": sd, "coefficient_of_variation": sd / mu, "layer_count": len(norms)},
                           0.72, "grad_cv_instability")
        if ema is not None and stats:
            avg_norm = sum(s[1] for s in stats) / len(stats)
            if avg_norm > ema * self.spike_factor:
                self._emit(run_id, step, epoch, "instability_spike", "avg_grad_norm", "warning",
                           f"Average gradient norm is {avg_norm / max(ema, 1e-12):.1f}x above its EMA baseline.",
                           {"current": avg_norm, "baseline": ema, "ratio": avg_norm / max(ema, 1e-12)},
                           0.75, "instability_spike")

    def attribute_failure(self, run_id: str, step: int, epoch: Optional[int], stats: List[Tuple[str, float, float, float]]):
        if not stats:
            Storage.insert_alert(run_id, step, epoch, "failure_attribution", "no_gradients", "info", evidence={"reason": "no gradient statistics available"}, confidence=0.4, dedupe_key="failure_attribution")
            return
        max_entry = max(stats, key=lambda x: x[1])
        Storage.insert_alert(run_id, step, epoch, "failure_attribution", f"gradient_issue:{max_entry[0]}", "info", evidence={"layer": max_entry[0], "gradient_norm": max_entry[1]}, confidence=0.7, dedupe_key="failure_attribution")

    def evaluate_metric(self, run_id: str, step: int, epoch: Optional[int], name: str, value: float, ema: Optional[float]):
        if value != value:
            self._emit(run_id, step, epoch, "metric_nan", name, "critical", f"Metric {name} is NaN.", {"metric": name, "value": "nan"}, 0.99, f"metric_nan:{name}", critical=True)
            return
        if value == float("inf") or value == float("-inf"):
            self._emit(run_id, step, epoch, "metric_inf", name, "critical", f"Metric {name} is infinite.", {"metric": name, "value": str(value)}, 0.99, f"metric_inf:{name}", critical=True)
            return
        self._recent_metrics.setdefault(name, []).append(float(value))
        self._recent_metrics[name] = self._recent_metrics[name][-5:]
        win = self._metric_win.get(name) or RollingWindow(self.window_size)
        self._metric_win[name] = win
        prior_mu, prior_sd = win.mean_std()
        prior_count = len(win.buf)
        if ema is not None and value > ema * self.metric_spike_factor:
            self._emit(run_id, step, epoch, "metric_spike", name, "warning", f"Metric {name} is {value / max(abs(ema), 1e-12):.1f}x above its EMA baseline.", {"metric": name, "current": value, "baseline": ema, "ratio": value / max(abs(ema), 1e-12)}, 0.8, f"metric_spike:{name}")
        win.add(value)
        if prior_count >= self.baseline_min_samples:
            z = abs((value - prior_mu) / prior_sd) if prior_sd > 1e-12 else (float("inf") if value != prior_mu else 0.0)
            if z > self.z_thresh:
                z_text = "infinite" if z == float("inf") else f"{z:.1f}"
                self._emit(run_id, step, epoch, "metric_z_spike", name, "warning", f"Metric {name} is a {z_text}σ spike versus its calibrated baseline.", {"metric": name, "current": value, "baseline_mean": prior_mu, "baseline_std": prior_sd, "z_score": z}, 0.75, f"metric_z_spike:{name}")
        if len(win.buf) >= self.window_size and max(win.buf) - min(win.buf) < 1e-8:
            self._emit(run_id, step, epoch, "metric_plateau", name, "info", f"Metric {name} has plateaued across {len(win.buf)} samples.", {"metric": name, "samples": len(win.buf), "range": max(win.buf) - min(win.buf)}, 0.7, f"metric_plateau:{name}")

    def evaluate_weight_updates(self, run_id: str, step: int, epoch: Optional[int], updates: List[Tuple[str, float]]):
        for name, u in updates:
            win = self._upd_win.get(name) or RollingWindow(self.window_size)
            self._upd_win[name] = win
            ema = self._upd_ema.get(name) or EMA(0.95)
            prev = ema.value
            ema.update(u)
            self._upd_ema[name] = ema
            win.add(u)
            if prev is not None and u > prev * self.spike_factor:
                self._emit(run_id, step, epoch, "update_spike", name, "warning", f"{name} weight update is {u / max(abs(prev), 1e-12):.1f}x above its EMA baseline.", {"layer": name, "current": u, "baseline": prev, "ratio": u / max(abs(prev), 1e-12)}, 0.75, f"update_spike:{name}")
            if prev is not None and u < prev * 0.1:
                self._emit(run_id, step, epoch, "update_stall", name, "info", f"{name} weight update fell below 10% of its EMA baseline.", {"layer": name, "current": u, "baseline": prev, "ratio": u / max(abs(prev), 1e-12)}, 0.7, f"update_stall:{name}")

    def _layer_thresholds(self, name: str):
        th = self.per_layer_thresholds.get(name)
        if th:
            return th[0], th[1]
        return self.vanish_thresh, self.explode_thresh
