from __future__ import annotations

import json
import math
import statistics
import time


class PostgresAnalyticsRepository:
    """Tenant-ready read repository for comparisons, rankings, and exports."""
    def __init__(self, database):
        self.database = database
        self.database.migrate()

    def _runs(self, run_ids=None):
        with self.database.connection() as c:
            if run_ids:
                rows = c.execute("SELECT run_id,ts,framework,config,env,status,owner_id,org_id,team_id,project_id,failure_context FROM runs WHERE run_id = ANY(%s)", (list(run_ids),)).fetchall()
            else:
                rows = c.execute("SELECT run_id,ts,framework,config,env,status,owner_id,org_id,team_id,project_id,failure_context FROM runs").fetchall()
        return rows

    def compare(self, run_ids):
        rows = self._runs(run_ids)
        found = {r[0] for r in rows}
        if found != set(run_ids):
            raise ValueError("unknown run_id")
        out, matrix = [], {}
        with self.database.connection() as c:
            for r in rows:
                counts = c.execute("SELECT type,severity,count(*) FROM alerts WHERE run_id=%s GROUP BY type,severity", (r[0],)).fetchall()
                alerts = {f"{a}:{s}": n for a,s,n in counts}
                out.append({"run_id": r[0], "status": r[5], "last_step": c.execute("SELECT max(step) FROM grad_stats WHERE run_id=%s", (r[0],)).fetchone()[0], "last_epoch": c.execute("SELECT max(epoch) FROM grad_stats WHERE run_id=%s", (r[0],)).fetchone()[0], "alert_counts": alerts, "top_drift": [], "hot_layers": []})
                for key, value in alerts.items(): matrix.setdefault(key, {})[r[0]] = value
        return {"runs": out, "alert_matrix": matrix}

    def run_summary(self, run_id):
        summary=self.compare([run_id])["runs"][0]
        with self.database.connection() as c:
            summary["top_drift"]=[list(x) for x in c.execute("SELECT name,avg(drift_norm) FROM drift WHERE run_id=%s GROUP BY name ORDER BY avg(drift_norm) DESC LIMIT 10",(run_id,))]
            summary["hot_layers"]=[list(x) for x in c.execute("SELECT name,avg(norm) FROM grad_stats WHERE run_id=%s GROUP BY name ORDER BY avg(norm) DESC LIMIT 10",(run_id,))]
        return summary

    def compare_detailed(self, run_ids):
        rows = {r[0]: r for r in self._runs(run_ids)}
        if set(rows) != set(run_ids): raise ValueError("unknown run_id")
        details = []
        from ..reproduce import _redact
        with self.database.connection() as c:
            for run_id in run_ids:
                row = rows[run_id]
                config = row[3] if isinstance(row[3], dict) else json.loads(row[3] or "{}")
                env = row[4] if isinstance(row[4], dict) else json.loads(row[4] or "{}")
                values = {}
                for name, value in c.execute("SELECT name,value FROM metrics WHERE run_id=%s ORDER BY step", (run_id,)):
                    values.setdefault(name, []).append(value)
                metrics, signals = {}, {}
                for name, series in values.items():
                    finite = [float(v) for v in series if v is not None and math.isfinite(float(v))]
                    if finite:
                        metrics[name] = finite[-1]
                        signals[name] = {"first": finite[0], "last": finite[-1], "min": min(finite), "max": max(finite), "samples": len(finite)}
                issues = [x[0] for x in c.execute("SELECT issue_id FROM run_issues WHERE run_id=%s", (run_id,))]
                details.append({"run_id":run_id,"status":row[5],"git":{"commit":env.get("git"),"branch":env.get("git_branch"),"dirty":env.get("git_dirty")},"config":_redact(config),"metrics":metrics,"signals":signals,"issue_ids":issues})
        baseline = details[0]
        return {"runs":details,"deltas":[{"run_id":item["run_id"],"baseline_run_id":baseline["run_id"],"metric_delta":{n:(item["metrics"].get(n)-baseline["metrics"].get(n)) if n in item["metrics"] and n in baseline["metrics"] else None for n in sorted(set(item["metrics"])|set(baseline["metrics"]))},"config_changes":{k:(baseline["config"].get(k),item["config"].get(k)) for k in set(baseline["config"])|set(item["config"]) if baseline["config"].get(k)!=item["config"].get(k)},"git_changed":item["git"].get("commit")!=baseline["git"].get("commit"),"shared_issue_ids":sorted(set(item["issue_ids"])&set(baseline["issue_ids"])),"failure_repeatability":"same_issue" if set(item["issue_ids"])&set(baseline["issue_ids"]) else "different_or_unresolved"} for item in details[1:]]}

    def leaderboard(self, kind, metric, limit, direction, threshold=None, baseline_run_id=None, run_ids=None):
        rows = self._runs(run_ids)
        entries = []
        with self.database.connection() as c:
            for r in rows:
                if r[5] != "completed":
                    continue
                values = [float(x[0]) for x in c.execute("SELECT value FROM metrics WHERE run_id=%s AND name=%s AND value IS NOT NULL", (r[0], metric)).fetchall() if math.isfinite(float(x[0]))]
                if not values: continue
                value = min(values) if direction == "min" else max(values)
                score = value
                evidence = {"metric": metric, "value": value}
                if kind == "fastest_convergence":
                    if threshold is None: continue
                    reached = c.execute("SELECT step,value FROM metrics WHERE run_id=%s AND name=%s AND value IS NOT NULL AND ((%s='min' AND value<=%s) OR (%s='max' AND value>=%s)) ORDER BY step ASC LIMIT 1", (r[0],metric,direction,threshold,direction,threshold)).fetchone()
                    if not reached: continue
                    score, evidence = reached[0], {"metric":metric,"value":reached[1],"threshold":threshold}
                elif kind == "most_stable_training":
                    if len(values) < 2: continue
                    score = statistics.pstdev(values) / max(abs(statistics.fmean(values)), 1e-12); evidence["samples"] = len(values)
                elif kind == "lowest_memory_usage":
                    score = max(values); evidence["samples"] = len(values)
                elif kind == "lowest_gpu_cost":
                    started, finished = c.execute("SELECT started_at,finished_at FROM runs WHERE run_id=%s",(r[0],)).fetchone() or (None,None)
                    duration = max((finished or started or 0)-(started or 0),0)
                    if not duration: continue
                    score = max(values)*duration; evidence.update({"duration_seconds":duration})
                elif kind == "best_improvement":
                    if not baseline_run_id: continue
                    base = [float(x[0]) for x in c.execute("SELECT value FROM metrics WHERE run_id=%s AND name=%s AND value IS NOT NULL",(baseline_run_id,metric))]
                    if not base: continue
                    baseline = min(base) if direction == "min" else max(base); score = baseline-value if direction == "min" else value-baseline; evidence["baseline"] = baseline
                entries.append({"run_id": r[0], "name": (r[3] or {}).get("name") if isinstance(r[3], dict) else json.loads(r[3] or "{}").get("name"), "status": r[5], "score": score, **evidence})
        entries.sort(key=lambda x: x["score"], reverse=direction == "max")
        for n, item in enumerate(entries[:limit], 1): item["rank"] = n
        return entries[:limit]

    def export_run(self, run_id, include_metrics=True, include_alerts=True):
        rows = self._runs([run_id])
        if not rows: raise ValueError("unknown run_id")
        r = rows[0]
        def obj(value): return value if isinstance(value, (dict,list)) else json.loads(value or "{}")
        with self.database.connection() as c:
            grads = [{"step":a,"epoch":b,"name":n,"norm":x,"mean":y,"max":z} for a,b,n,x,y,z in c.execute("SELECT step,epoch,name,norm,mean,max FROM grad_stats WHERE run_id=%s",(run_id,))]
            updates = [{"step":a,"epoch":b,"name":n,"update_norm":x} for a,b,n,x in c.execute("SELECT step,epoch,name,update_norm FROM weight_updates WHERE run_id=%s",(run_id,))]
            drift = [{"epoch":a,"name":n,"drift_norm":x} for a,n,x in c.execute("SELECT epoch,name,drift_norm FROM drift WHERE run_id=%s",(run_id,))]
            alerts = [{"step":a,"epoch":b,"type":t,"message":m,"severity":s} for a,b,t,m,s in c.execute("SELECT step,epoch,type,message,severity FROM alerts WHERE run_id=%s",(run_id,))] if include_alerts else []
            metrics = [{"step":a,"epoch":b,"name":n,"value":v} for a,b,n,v in c.execute("SELECT step,epoch,name,value FROM metrics WHERE run_id=%s",(run_id,))] if include_metrics else []
            events = [{"id":a,"ts_ns":b,"step":c1,"epoch":d,"event_type":e,"severity":f,"message":g,"payload":obj(h)} for a,b,c1,d,e,f,g,h in c.execute("SELECT id,ts_ns,step,epoch,event_type,severity,message,payload FROM run_events WHERE run_id=%s ORDER BY id",(run_id,))]
        return {"run":{"run_id":run_id,"ts":r[1],"framework":r[2],"config":obj(r[3]),"env":obj(r[4]),"status":r[5],"failure_context":obj(r[10]) if r[10] else None},"grad_stats":grads,"weight_updates":updates,"alerts":alerts,"drift":drift,"metrics":metrics,"events":events}

    def training_health(self, run_id):
        rows = self._runs([run_id])
        if not rows: raise ValueError("run not found")
        status = rows[0][5]
        with self.database.connection() as c:
            alerts = [{"type":a,"severity":s,"step":st} for st,se,a in c.execute("SELECT step,severity,type FROM alerts WHERE run_id=%s",(run_id,))]
            values = [float(v) for v in c.execute("SELECT value FROM metrics WHERE run_id=%s AND name IN ('loss','train_loss','val_loss') AND value IS NOT NULL",(run_id,)) if math.isfinite(float(v[0]))]
        score=100; factors=[]; recommendations=[]
        for severity, penalty, cap in (("critical",35,70),("high",15,30),("warning",8,30)):
            count=sum(a["severity"]==severity for a in alerts)
            if count:
                impact=min(cap,count*penalty); score-=impact; factors.append({"name":f"{severity}_alerts","impact":-impact,"explanation":f"{count} {severity} alert(s)"})
        if status in {"failed","cancelled"}: score-=25; factors.append({"name":"run_status","impact":-25,"explanation":f"run ended with status {status}"})
        if len(values)>=4:
            cv=statistics.pstdev(values)/max(abs(statistics.fmean(values)),1e-12)
            if cv>.5: score-=15; factors.append({"name":"metric_volatility","impact":-15,"explanation":f"loss volatility is high (CV {cv:.2f})"}); recommendations.append("Inspect the last stable window and consider lowering the learning rate.")
        types={a["type"] for a in alerts}
        if "explode_gradient" in types: recommendations.append("Inspect affected layers and consider gradient clipping or a smaller learning rate.")
        if {"metric_nan","metric_inf"}&types: recommendations.append("Check numerical stability, mixed precision, loss inputs, and preprocessing.")
        score=max(0,min(100,round(score))); return {"run_id":run_id,"score":score,"level":"healthy" if score>=85 else "degraded" if score>=60 else "critical","run_status":status,"factors":factors,"recommendations":list(dict.fromkeys(recommendations)),"alert_count":len(alerts),"sample_count":len(values),"confidence":round(min(1,.35+min(len(values),100)/200+min(len(alerts),10)/50),2),"score_version":2}

    def root_cause(self, run_id):
        health=self.training_health(run_id)
        with self.database.connection() as c:
            alerts=[{"type":a,"step":s,"message":m,"evidence":e or {}} for s,a,m,e in c.execute("SELECT step,type,message,evidence FROM alerts WHERE run_id=%s ORDER BY step",(run_id,))]
            events=[r[0] for r in c.execute("SELECT event_type FROM run_events WHERE run_id=%s ORDER BY id DESC LIMIT 100",(run_id,))]
        by={}; [by.setdefault(a["type"],[]).append(a) for a in alerts]
        specs=[("numerical_instability","Numerical instability or overflow",{"metric_nan","metric_inf"},.92,"Check mixed precision, loss inputs, data preprocessing, and NaN/Inf propagation."),("gradient_explosion","Exploding gradients",{"explode_gradient"},.88,"Inspect affected layers; reduce learning rate or enable gradient clipping."),("vanishing_gradient","Vanishing gradients",{"vanish_gradient"},.82,"Inspect activation saturation, initialization, and learning-rate warmup."),("optimization_plateau","Optimization has plateaued",{"metric_plateau"},.64,"Review learning-rate decay, regularization, and model capacity.")]
        candidates=[]
        for code,title,types,confidence,action in specs:
            related=[a for a in alerts if a["type"] in types]
            if related:
                candidates.append({"code":code,"title":title,"confidence":confidence,"evidence":related[:5],"recommended_action":action,"occurrence_count":len(related),"first_step":related[0].get("step"),"last_step":related[-1].get("step"),"supporting_signals":[f["name"] for f in health["factors"]],"temporal_context":"timeline corroborates alert sequence" if events else "alert evidence only"})
        candidates.sort(key=lambda x:(-x["confidence"],x["code"]))
        primary=candidates[0] if candidates else None
        return {"run_id":run_id,"conclusion":f"Most likely cause: {primary['title']}." if primary else "Insufficient evidence to identify a root cause.","primary":primary,"alternatives":candidates[1:3],"confidence":round(min(primary["confidence"],health["confidence"]+.25) if primary else min(.35,health["confidence"]),2),"health_score":health["score"],"evidence_alert_count":len(alerts),"evidence_quality":"strong" if primary and primary["confidence"]>=.8 else "moderate" if primary else "weak","limitations":([] if alerts else ["No persisted alerts were available for causal analysis."]),"summary_version":2}
