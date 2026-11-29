"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, schema
from .errors import BuildError, SpecError


def cmd_validate(args):
    from .spec import load_project

    project = load_project(args.server, args.root)
    print(f"ok: {project.server.name}: {len(project.groups)} groups, {len(project.worlds)} worlds, "
          f"{len(project.plugins)} plugins")
    if args.verbose:
        for pid, labels in project.plugins.items():
            print(f"  {pid:28} {', '.join(labels)}")
        build_only = [p for p in project.bake_plugins if p not in project.plugins]
        if build_only:
            print(f"  build-time only: {', '.join(build_only)}")


def cmd_lock(args):
    from .lock import update_lock
    from .spec import find_root

    root = Path(args.root).resolve() if args.root else find_root(Path(args.server)) if args.server else Path.cwd()
    update = "all" if args.update_all else args.update
    servers = [Path(args.server)] if args.server else None
    lock = update_lock(root, update=update, servers=servers)
    print(f"wrote {root / 'plugins.lock'}: {len(lock['plugins'])} plugins, {len(lock['paper'])} Paper build(s)")


def cmd_build(args):
    from .build import build

    build(args.server, args.out, root=args.root, offline=args.offline, baker_jar=args.baker_jar,
          accept_eula=args.accept_eula, java=args.java)


def cmd_plan(args):
    from .plandiff import diff

    for line in diff(args.server, Path(args.against), args.root):
        print(line)


def cmd_audit(args):
    from .runtime import worldspec_run as rt

    spec = Path(args.spec)
    plan = rt.load_plan(spec)
    report = rt.audit(plan, spec, Path(args.server_dir))
    if not report:
        print("Nothing outside the spec and kept folders.")
        return
    for folder, files in report.items():
        print(f"{folder}/  (would be lost on restart)")
        for f in files:
            print(f"  {f}")
    print("\nAdd directories holding player state to that plugin's `keep:` in plugins/catalog.yaml.")


def cmd_schema(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for kind, s in schema.ALL.items():
        (out / f"{kind}.schema.json").write_text(json.dumps(s, indent=2) + "\n")
    print(f"wrote {len(schema.ALL)} schemas to {out}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="worldspec", description=__doc__)
    p.add_argument("--version", action="version", version=f"worldspec {__version__}")
    p.add_argument("--root", help="repository root (default: the folder containing servers/)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("validate", help="check a server's spec files (no network)")
    s.add_argument("server")
    s.add_argument("-v", "--verbose", action="store_true", help="list plugins and why each is needed")
    s.set_defaults(fn=cmd_validate)

    s = sub.add_parser("lock", help="resolve plugins and Paper into plugins.lock")
    s.add_argument("server", nargs="?", help="only this server (default: all in servers/)")
    s.add_argument("--update", nargs="*", default=[], metavar="PLUGIN", help="re-resolve these plugins")
    s.add_argument("--update-all", action="store_true")
    s.set_defaults(fn=cmd_lock)

    s = sub.add_parser("plan", help="show what a build would change vs. a previous build")
    s.add_argument("server")
    s.add_argument("--against", default="build", help="previous build output folder")
    s.set_defaults(fn=cmd_plan)

    s = sub.add_parser("build", help="build the image folder for a server")
    s.add_argument("server")
    s.add_argument("-o", "--out", default="build")
    s.add_argument("--offline", action="store_true", help="use only the download cache")
    s.add_argument("--baker-jar", help="WorldspecBaker plugin jar (needed when worlds have builds)")
    s.add_argument("--accept-eula", action="store_true",
                   help="accept the Minecraft EULA for the throwaway server that pastes builds")
    s.add_argument("--java", default="java", help="Java used for the throwaway server")
    s.set_defaults(fn=cmd_build)

    s = sub.add_parser("audit", help="list plugin files outside the spec and kept folders")
    s.add_argument("server_dir", help="a server folder after a test run (e.g. copied out of the container)")
    s.add_argument("--spec", default="build", help="the build output used for that run")
    s.set_defaults(fn=cmd_audit)

    s = sub.add_parser("schema", help="write JSON Schemas for editor support")
    s.add_argument("--out", default="schemas")
    s.set_defaults(fn=cmd_schema)

    args = p.parse_args(argv)
    try:
        args.fn(args)
    except SpecError as e:
        print("spec errors:", file=sys.stderr)
        for m in e.messages:
            print(f"  {m}", file=sys.stderr)
        return 2
    except BuildError as e:
        print(f"build failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
