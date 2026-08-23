import argparse
import json
import sys
from typing import List

from .report import list_runs, run_summary, compare_runs, investigate_run, render_investigation


def _cmd_list(args: argparse.Namespace):
    runs = list_runs(limit=args.limit)
    out = []
    for r in runs:
        env = r.get("env", {})
        git = env.get("git")
        branch = env.get("git_branch")
        dirty = env.get("git_dirty")
        if args.git is not None and git != args.git:
            continue
        if args.git_branch is not None and branch != args.git_branch:
            continue
        if args.dirty and not dirty:
            continue
        if args.clean and dirty:
            continue
        out.append(r)
    for r in out:
        rid = r["run_id"]
        name = r.get("name") or ""
        fw = r.get("framework")
        print(f"{rid}  [{fw}]  {name}")


def _cmd_summary(args: argparse.Namespace):
    s = run_summary(args.run_id)
    print(json.dumps(s, indent=2, sort_keys=True))


def _cmd_compare(args: argparse.Namespace):
    res = compare_runs(args.run_ids)
    print(json.dumps(res, indent=2, sort_keys=True))


def _cmd_serve(args: argparse.Namespace):
    from .server import serve

    serve(host=args.host, port=args.port)


def _cmd_diff_epoch(args: argparse.Namespace):
    from .diff import grad_diff_summary, grad_diff_ranked

    summary = grad_diff_summary(args.run_id, args.epoch_a, args.epoch_b, top_k=args.top_k)
    ranked = grad_diff_ranked(args.run_id, args.epoch_a, args.epoch_b, top_k=args.top_k, by_abs=args.by_abs)
    out = {"summary": summary, "ranked": ranked}
    print(json.dumps(out, indent=2, sort_keys=True))


def _cmd_diff_cross(args: argparse.Namespace):
    from .diff import grad_diff_cross_run

    delta = grad_diff_cross_run(args.run_a, args.run_b, epoch_a=args.epoch_a, epoch_b=args.epoch_b)
    items = sorted(delta.items(), key=lambda x: abs(x[1]), reverse=True)[: args.top_k]
    print(json.dumps(items, indent=2))


def _cmd_export(args: argparse.Namespace):
    from .export import export_run_json

    blob = export_run_json(
        args.run_id,
        path=args.path,
        include_metrics=not args.no_metrics,
        include_alerts=not args.no_alerts,
    )
    if args.path is None:
        print(blob)


def _cmd_diagnose(args: argparse.Namespace):
    from .report import quick_diagnostics

    diag = quick_diagnostics(args.run_id)
    print(json.dumps(diag, indent=2, sort_keys=True))


def _cmd_explain(args: argparse.Namespace):
    report = investigate_run(args.run_id, baseline_run_id=args.baseline)
    print(render_investigation(report, args.format))


def _cmd_leaderboard(args: argparse.Namespace):
    from .leaderboard import leaderboard

    result = leaderboard(
        kind=args.kind,
        metric=args.metric,
        limit=args.limit,
        direction=args.direction,
        threshold=args.threshold,
        baseline_run_id=args.baseline,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


def _cmd_reproduce(args: argparse.Namespace):
    from .reproduce import create_reproduction_bundle

    bundle = create_reproduction_bundle(args.run_id, command=args.command)
    if args.output_dir:
        import os
        os.makedirs(args.output_dir, exist_ok=True)
        path = os.path.join(args.output_dir, "bundle.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(bundle, handle, indent=2, sort_keys=True)
        with open(os.path.join(args.output_dir, "reproduce.sh"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(bundle["launchers"]["posix"])
        with open(os.path.join(args.output_dir, "reproduce.ps1"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(bundle["launchers"]["powershell"])
        print(args.output_dir)
    else:
        path = args.path or f"gradscope-reproduce-{args.run_id}.json"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(bundle, handle, indent=2, sort_keys=True)
        print(path)


def _cmd_diff_run(args: argparse.Namespace):
    report = investigate_run(args.run_id, baseline_run_id=args.baseline)
    print(render_investigation(report, args.format))


def _cmd_version(args: argparse.Namespace):
    from . import __version__

    print(f"gradscope {__version__}")


def _cmd_migrate(args: argparse.Namespace):
    import os
    from .postgres import PostgresDatabase
    dsn = args.dsn or os.environ.get("GRADSCOPE_POSTGRES_DSN")
    if not dsn:
        raise SystemExit("Provide --dsn or GRADSCOPE_POSTGRES_DSN")
    db = PostgresDatabase(dsn)
    try:
        db.migrate()
        print("postgres migrations applied")
    finally:
        db.close()

def _cmd_dataset(args: argparse.Namespace):
    from .repositories import get_dataset_repository
    repo=get_dataset_repository()
    if args.dataset_action == "create": result=repo.create_dataset(args.org_id,args.project_id,args.name,args.description,args.actor_id)
    elif args.dataset_action == "commit":
        with open(args.manifest,encoding="utf-8") as h: manifest=json.load(h)
        result=repo.create_commit(args.dataset_id,manifest,args.source_uri,args.message,args.actor_id,args.run_id)
    elif args.dataset_action == "list": result=repo.list_commits(args.dataset_id,args.limit)
    elif args.dataset_action == "diff": result=repo.diff(args.dataset_id,args.commit_a,args.commit_b)
    elif args.dataset_action in {"tag","rollback"}:
        result=repo.set_ref(args.dataset_id,args.ref_name,args.commit_id,args.actor_id)
    else: raise SystemExit("unsupported dataset action")
    print(json.dumps(result,indent=2,sort_keys=True))


def main(argv: List[str] | None = None):
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(prog="gradscope", description="GradScope CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ver = sub.add_parser("version", help="Show version")
    p_ver.set_defaults(func=_cmd_version)

    p_migrate = sub.add_parser("migrate", help="Apply PostgreSQL migrations")
    p_migrate.add_argument("--dsn")
    p_migrate.set_defaults(func=_cmd_migrate)

    p_dataset=sub.add_parser("dataset",help="Manage dataset commits")
    ds=p_dataset.add_subparsers(dest="dataset_action",required=True)
    d=ds.add_parser("create"); d.add_argument("org_id"); d.add_argument("project_id"); d.add_argument("name"); d.add_argument("--description",default=""); d.add_argument("--actor-id",default="cli"); d.set_defaults(func=_cmd_dataset)
    d=ds.add_parser("commit"); d.add_argument("dataset_id"); d.add_argument("manifest"); d.add_argument("--source-uri"); d.add_argument("--message",default=""); d.add_argument("--run-id"); d.add_argument("--actor-id",default="cli"); d.set_defaults(func=_cmd_dataset)
    d=ds.add_parser("list"); d.add_argument("dataset_id"); d.add_argument("--limit",type=int,default=100); d.set_defaults(func=_cmd_dataset)
    d=ds.add_parser("diff"); d.add_argument("dataset_id"); d.add_argument("commit_a"); d.add_argument("commit_b"); d.set_defaults(func=_cmd_dataset)
    for action in ("tag","rollback"):
        d=ds.add_parser(action); d.add_argument("dataset_id"); d.add_argument("ref_name"); d.add_argument("commit_id"); d.add_argument("--actor-id",default="cli"); d.set_defaults(func=_cmd_dataset)

    p_list = sub.add_parser("list", help="List recent runs")
    p_list.add_argument("--limit", type=int, default=20)
    p_list.add_argument("--git", dest="git", help="Filter by git commit hash")
    p_list.add_argument("--git-branch", dest="git_branch", help="Filter by git branch")
    p_list.add_argument("--dirty", action="store_true", help="Only runs with dirty git state")
    p_list.add_argument("--clean", action="store_true", help="Only runs with clean git state")
    p_list.set_defaults(func=_cmd_list)

    p_sum = sub.add_parser("summary", help="Show summary for a run")
    p_sum.add_argument("run_id")
    p_sum.set_defaults(func=_cmd_summary)

    p_cmp = sub.add_parser("compare", help="Compare multiple runs")
    p_cmp.add_argument("run_ids", nargs="+")
    p_cmp.set_defaults(func=_cmd_compare)

    p_board = sub.add_parser("leaderboard", help="Rank completed experiments")
    p_board.add_argument("--kind", choices=("best_validation_score", "fastest_convergence", "lowest_gpu_cost", "most_stable_training", "lowest_memory_usage", "best_improvement"), default="best_validation_score")
    p_board.add_argument("--metric")
    p_board.add_argument("--direction", choices=("min", "max"))
    p_board.add_argument("--threshold", type=float)
    p_board.add_argument("--baseline")
    p_board.add_argument("--limit", type=int, default=10)
    p_board.set_defaults(func=_cmd_leaderboard)

    p_srv = sub.add_parser("serve", help="Run web server")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8000)
    p_srv.set_defaults(func=_cmd_serve)

    p_diff = sub.add_parser("diff", help="Gradient diffs")
    diff_sub = p_diff.add_subparsers(dest="mode", required=False)
    p_diff_run = diff_sub.add_parser("run", help="Explain a run against a baseline")
    p_diff_run.add_argument("run_id")
    p_diff_run.add_argument("--baseline")
    p_diff_run.add_argument("--format", choices=("markdown", "json", "github"), default="markdown")
    p_diff_run.set_defaults(func=_cmd_diff_run)

    p_diff_epoch = diff_sub.add_parser("epoch", help="Diff epochs in a run")
    p_diff_epoch.add_argument("run_id")
    p_diff_epoch.add_argument("epoch_a", type=int)
    p_diff_epoch.add_argument("epoch_b", type=int)
    p_diff_epoch.add_argument("--top-k", type=int, default=10)
    p_diff_epoch.add_argument("--by-abs", action="store_true", default=True)
    p_diff_epoch.set_defaults(func=_cmd_diff_epoch)

    p_diff_cross = diff_sub.add_parser("cross", help="Diff gradients across runs")
    p_diff_cross.add_argument("run_a")
    p_diff_cross.add_argument("run_b")
    p_diff_cross.add_argument("--epoch-a", type=int)
    p_diff_cross.add_argument("--epoch-b", type=int)
    p_diff_cross.add_argument("--top-k", type=int, default=10)
    p_diff_cross.set_defaults(func=_cmd_diff_cross)

    p_exp = sub.add_parser("export", help="Export run to JSON")
    p_exp.add_argument("run_id")
    p_exp.add_argument("--path")
    p_exp.add_argument("--no-metrics", action="store_true")
    p_exp.add_argument("--no-alerts", action="store_true")
    p_exp.set_defaults(func=_cmd_export)

    p_reproduce = sub.add_parser("reproduce", help="Create a portable run reproduction bundle")
    p_reproduce.add_argument("run_id")
    p_reproduce.add_argument("--path")
    p_reproduce.add_argument("--output-dir")
    p_reproduce.add_argument("--command")
    p_reproduce.set_defaults(func=_cmd_reproduce)

    p_diag = sub.add_parser("diagnose", help="Quick diagnostics for a run")
    p_diag.add_argument("run_id")
    p_diag.set_defaults(func=_cmd_diagnose)

    p_explain = sub.add_parser("explain", help="Investigate a training failure")
    p_explain.add_argument("run_id")
    p_explain.add_argument("--baseline", help="Baseline run ID; defaults to the previous run")
    p_explain.add_argument("--format", choices=("markdown", "json", "github"), default="markdown")
    p_explain.set_defaults(func=_cmd_explain)

    # Keep the concise documented form ``diff RUN_ID`` while retaining the
    # existing explicit ``diff epoch/cross`` modes.
    if len(raw_argv) > 1 and raw_argv[0] == "diff" and raw_argv[1] not in {"run", "epoch", "cross", "-h", "--help"}:
        raw_argv.insert(1, "run")
    args = parser.parse_args(raw_argv)
    args.func(args)


if __name__ == "__main__":  # pragma: no cover
    main()
