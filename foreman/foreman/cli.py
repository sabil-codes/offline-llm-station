"""foreman CLI: add/list/show tasks, and run the daemon, API, MCP server or Telegram bot."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import actions
from . import config as config_mod
from .db import DB


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="foreman")
    p.add_argument("--config")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="queue a task")
    a.add_argument("repo")
    a.add_argument("title")
    a.add_argument("goal", help="the goal, or @file.md to read it from a file")
    a.add_argument("--test")
    a.add_argument("--base", default="main")
    a.add_argument("--priority", type=int, default=0)
    a.add_argument("--max-iters", type=int)

    ls = sub.add_parser("list")
    ls.add_argument("--status")

    sh = sub.add_parser("show")
    sh.add_argument("id", type=int)

    for name in ("cancel",):
        x = sub.add_parser(name)
        x.add_argument("id", type=int)
    bk = sub.add_parser("back", help="send back with feedback")
    bk.add_argument("id", type=int)
    bk.add_argument("feedback")
    ap = sub.add_parser("approve")
    ap.add_argument("id", type=int)
    ap.add_argument("--merge", action="store_true")

    ep = sub.add_parser("epic", help="big goals split into a task graph")
    esub = ep.add_subparsers(dest="ecmd", required=True)
    ea = esub.add_parser("add")
    ea.add_argument("repo")
    ea.add_argument("title")
    ea.add_argument("goal", help="the goal, or @file.md")
    ea.add_argument("--test")
    ea.add_argument("--base", default="main")
    esub.add_parser("list")
    es = esub.add_parser("show")
    es.add_argument("id", type=int)
    eap = esub.add_parser("approve")
    eap.add_argument("id", type=int)
    eap.add_argument("--no-merge", action="store_true")

    d = sub.add_parser("daemon", help="run the agent loop forever")
    d.add_argument("--once", action="store_true", help="drain the queue and exit")
    sub.add_parser("serve", help="run the web API + phone UI")
    sub.add_parser("mcp", help="run the MCP server on stdio (for Claude)")
    sub.add_parser("telegram", help="run the Telegram bot")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stderr)

    if args.cmd == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main()

    cfg = config_mod.load(args.config)
    db = DB(cfg.path("db"))

    if args.cmd == "add":
        goal = Path(args.goal[1:]).read_text() if args.goal.startswith("@") else args.goal
        repo = str(Path(args.repo).expanduser().resolve())
        if not Path(repo, ".git").exists():
            sys.exit(f"{repo} is not a git repo")
        print(f"queued task {db.add_task(args.title, goal, repo, args.test, args.base, args.priority, args.max_iters)}")
    elif args.cmd == "list":
        for t in db.list(args.status):
            print(actions.summary(t))
    elif args.cmd == "show":
        t = db.get(args.id)
        if not t:
            sys.exit("no such task")
        print(actions.summary(t), "\n", t["goal"], "\n\nRESULT:\n", t["result"] or "-", sep="")
        for e in db.events(args.id, limit=100000)[-12:]:
            print(f"\n--- {e['kind']} ---\n{e['message'][:2000]}")
    elif args.cmd == "cancel":
        print(actions.cancel(db, args.id))
    elif args.cmd == "back":
        print(actions.revise(db, args.id, args.feedback))
    elif args.cmd == "approve":
        print(actions.approve(db, args.id, args.merge))
    elif args.cmd == "epic":
        from . import epics
        if args.ecmd == "add":
            goal = Path(args.goal[1:]).read_text() if args.goal.startswith("@") else args.goal
            repo = str(Path(args.repo).expanduser().resolve())
            if not Path(repo, ".git").exists():
                sys.exit(f"{repo} is not a git repo")
            print(f"epic {db.add_epic(args.title, goal, repo, args.base, args.test)} queued for planning")
        elif args.ecmd == "list":
            for e in db.list_epics():
                print(epics.summary(e, db.epic_tasks(e["id"])))
        elif args.ecmd == "show":
            e = db.get_epic(args.id)
            if not e:
                sys.exit("no such epic")
            print(epics.summary(e, db.epic_tasks(args.id)), "\n", e["result"] or "", sep="")
            for t in db.epic_tasks(args.id):
                print("  " + actions.summary(t), "after", t["depends_on"])
        elif args.ecmd == "approve":
            print(epics.approve(db, args.id, merge=not args.no_merge))
    elif args.cmd == "daemon":
        from .loop import daemon
        daemon(cfg, db, once=args.once)
    elif args.cmd == "serve":
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(cfg, db), host=cfg.api.get("host", "127.0.0.1"), port=cfg.api.get("port", 7777))
    elif args.cmd == "telegram":
        from .telegram_bot import run
        run(cfg, db)


if __name__ == "__main__":
    main()
