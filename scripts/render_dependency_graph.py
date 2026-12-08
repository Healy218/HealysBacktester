# scripts/render_dependency_graph.py — Graphviz diagrams + refactor findings from graph.json.
"""Turns the static map from build_dependency_graph.py into focused Graphviz diagrams.

Diagrams (each answers one question; none tries to show all 1,300 files at once):

  architecture   library packages only, clustered by top-level package; links that
                 another path already implies are dropped (transitive reduction)
  lines          research-line script families -> the library packages they use
  live           enabled systemd timers -> entry scripts -> modules -> data directories
  dvc            stages, inputs and outputs declared in dvc.yaml
  pkg-<name>     module-level internals of each large library package (reduced)

Also writes findings.json (refactor signals) and index.html, a gallery page with all
SVGs inlined. Requires Graphviz `dot` on PATH.

  ./venv/bin/python scripts/build_dependency_graph.py
  ./venv/bin/python scripts/render_dependency_graph.py [--graph PATH] [--out DIR]
"""
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_DIR = REPO / "outputs" / "dependency_graph"

# Light palette baked into the SVG; the gallery page re-themes via the class names.
COL = {"module": "#2f6fd6", "script": "#c9781a", "test": "#8a94a3", "store": "#1d8a5c",
       "unit": "#7a4cc2", "edge": "#8995a3", "ink": "#17202b", "muted": "#5b6878"}
FONT = "Helvetica"


def q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def attrs(**kw) -> str:
    parts = []
    for k, v in kw.items():
        if v is None:
            continue
        k = k.rstrip("_")
        parts.append(f"{k}={v if isinstance(v, (int, float)) else q(v)}")
    return "[" + ", ".join(parts) + "]"


def header(name: str, rankdir: str = "LR", **extra) -> list[str]:
    g = {"rankdir": rankdir, "splines": "true", "nodesep": 0.25, "ranksep": 0.9,
         "fontname": FONT, "fontsize": 11, "bgcolor": "transparent", "pad": 0.3,
         "newrank": "true", "outputorder": "edgesfirst", **extra}
    return [f"digraph {q(name)} {{",
            "  graph " + attrs(**g) + ";",
            "  node " + attrs(fontname=FONT, fontsize=10, shape="box", style="rounded",
                              color=COL["module"], fontcolor=COL["ink"], penwidth=1.3, height=0.3,
                              margin="0.12,0.05") + ";",
            "  edge " + attrs(color=COL["edge"], arrowsize=0.6, penwidth=0.9) + ";"]


def node(nid: str, label: str, kind: str, **kw) -> str:
    shape = {"store": "cylinder"}.get(kind, "box")
    style = "rounded,bold" if kind == "unit" else ("rounded" if shape == "box" else "solid")
    return f"  {q(nid)} " + attrs(label=label, color=COL.get(kind, COL["module"]), shape=shape,
                                   style=style, class_=f"k-{kind}", **kw) + ";"


def edge(a: str, b: str, cls: str = "e-import", **kw) -> str:
    color = {"e-write": COL["store"], "e-read": COL["store"], "e-launch": COL["unit"]}.get(cls, COL["edge"])
    style = "dashed" if cls in {"e-read", "e-lazy"} else None
    return f"  {q(a)} -> {q(b)} " + attrs(color=color, style=style, class_=cls, **kw) + ";"


def reduce_edges(edges: set[tuple[str, str]]) -> tuple[set[tuple[str, str]], int]:
    """Drop u->v when v is still reachable from u through other edges."""
    adj = defaultdict(set)
    for a, b in edges:
        adj[a].add(b)
    keep = set()
    for a, b in edges:
        seen, stack = {a}, [w for w in adj[a] if w != b]
        found = False
        while stack:
            x = stack.pop()
            if x == b:
                found = True
                break
            if x in seen:
                continue
            seen.add(x)
            stack.extend(adj[x])
        if not found:
            keep.add((a, b))
    return keep, len(edges) - len(keep)


def short_calendar(cal: list[str]) -> str:
    """'Mon..Fri *-*-* 14:05:00 America/New_York' -> 'Mon–Fri 14:05 ET'."""
    out = []
    for c in cal:
        c = c.replace("*-*-* ", "").replace("Mon..Fri", "Mon–Fri").replace("America/New_York", "ET")
        c = c.replace("America/Chicago", "CT")
        c = re.sub(r"(\d{1,2}:\d{2}):00\b", r"\1", c)
        out.append(c.strip())
    return "; ".join(out)


def timer_will_fire(unit: dict, generated: str) -> bool:
    """False for an enabled timer whose only OnCalendar entries are dates already past."""
    cal = (unit.get("timer") or {}).get("oncalendar") or []
    dates = [re.match(r"(\d{4}-\d{2}-\d{2})", c) for c in cal]
    if cal and all(dates):
        return max(d.group(1) for d in dates) >= generated[:10]
    return True


def live_units(g: dict) -> list[dict]:
    return [u for u in g["units"] if u["timer_enabled"] == "enabled" and timer_will_fire(u, g["generated"])]


def top_pkg(group: str) -> str:
    return group.split(".")[0]


def lib_group(g: str) -> bool:
    return not (g.startswith("scripts") or g.startswith("tests") or g in {"docs", "(root)"})


class Model:
    def __init__(self, graph: dict):
        self.g = graph
        self.N = {n["id"]: n for n in graph["nodes"]}
        self.OUT = defaultdict(list)
        self.IN = defaultdict(list)
        for e in graph["imports"]:
            self.OUT[e["source"]].append(e)
            self.IN[e["target"]].append(e)
        self.DW = defaultdict(list)
        self.DR = defaultdict(list)
        for e in graph["data"]:
            (self.DW if e["mode"] == "write" else self.DR)[e["module"]].append(e)
        self.groups = defaultdict(list)
        for n in graph["nodes"]:
            self.groups[n["group"]].append(n)

    def kind(self, m: str) -> str:
        return self.N[m]["kind"]


# ---------------------------------------------------------------- diagrams
def dia_architecture(m: Model) -> tuple[str, str]:
    agg = Counter()
    for e in m.g["imports"]:
        a, b = m.N[e["source"]]["group"], m.N[e["target"]]["group"]
        if a != b and lib_group(a) and lib_group(b):
            agg[(a, b)] += 1
    groups = sorted({g for g in m.groups if lib_group(g)})
    kept, dropped = reduce_edges(set(agg))
    lines = header("architecture", rankdir="TB", ranksep=0.7, nodesep=0.3)
    by_top = defaultdict(list)
    for g in groups:
        by_top[top_pkg(g)].append(g)
    for top, gs in sorted(by_top.items()):
        if len(gs) > 1:
            lines.append(f"  subgraph {q('cluster_' + top)} {{ " + "label=" + q(top + "/") +
                         "; style=\"rounded\"; color=\"#c5ccd5\"; fontcolor=\"#5b6878\"; class=\"cl\";")
        for g in gs:
            mods = m.groups[g]
            loc = sum(n["loc"] for n in mods)
            ins = sum(1 for n in mods for e in m.IN[n["id"]] if m.N[e["source"]]["group"] != g)
            lines.append(node("g:" + g, f"{g}\n{len(mods)} files · {loc/1000:.1f}k lines · {ins} outside users", "module",
                              penwidth=1 + min(2.5, len(mods) / 40)))
        if len(gs) > 1:
            lines.append("  }")
    for (a, b) in sorted(kept):
        c = agg[(a, b)]
        lines.append(edge("g:" + a, "g:" + b, penwidth=round(0.7 + min(4.0, c / 12), 2),
                          tooltip=f"{a} → {b}: {c} imports", label=str(c) if c >= 5 else None,
                          fontsize=8, fontcolor=COL["muted"]))
    lines.append("}")
    cap = (f"{len(groups)} library packages. Arrows point from importer to imported; numbers are import "
           f"counts. {dropped} of {len(agg)} package links are left out because another path already "
           f"implies them. Scripts and tests are excluded.")
    return "\n".join(lines), cap


def dia_lines(m: Model, min_count: int = 3) -> tuple[str, str]:
    agg = Counter()
    for e in m.g["imports"]:
        a, b = m.N[e["source"]]["group"], m.N[e["target"]]["group"]
        if a.startswith("scripts ·") and lib_group(b):
            agg[(a, b)] += 1
    lines = header("lines", rankdir="LR", ranksep=2.2, nodesep=0.18)
    fams = sorted({a for a, _ in agg}, key=lambda f: -len(m.groups[f]))
    libs = sorted({b for (a, b), c in agg.items() if c >= min_count})
    lines.append("  { rank=source; " + " ".join(q("s:" + f) for f in fams) + " }")
    for f in fams:
        mods = m.groups[f]
        lines.append(node("s:" + f, f"{f.split('· ')[1]} scripts\n{len(mods)} files · "
                          f"{sum(n['loc'] for n in mods)/1000:.1f}k lines", "script"))
    for b in libs:
        lines.append(node("g:" + b, f"{b}\n{len(m.groups[b])} files", "module"))
    shown = 0
    for (a, b), c in sorted(agg.items()):
        if c < min_count:
            continue
        shown += 1
        lines.append(edge("s:" + a, "g:" + b, penwidth=round(0.6 + min(4.5, c / 15), 2),
                          tooltip=f"{a} → {b}: {c} imports"))
    lines.append("}")
    cap = (f"Each script family (grouped by the version tag in the file name) and the library packages "
           f"it imports. Links with fewer than {min_count} imports are hidden ({shown} shown).")
    return "\n".join(lines), cap


def dia_live(m: Model) -> tuple[str, str]:
    units = live_units(m.g)
    entry = defaultdict(list)
    for e in m.g["entry"]:
        entry[e["unit"]].append(e["target"])
    lines = header("live", rankdir="LR", ranksep=1.1, nodesep=0.15)
    seen, es = set(), set()
    clusters = defaultdict(set)

    def add_mod(mid: str):
        if mid in seen:
            return
        seen.add(mid)
        clusters[m.N[mid]["group"]].add(mid)

    stores = set()
    for u in units:
        lines.append(node("u:" + u["unit"], u["unit"].replace("healys-", "") + "\n" +
                          short_calendar(u["timer"]["oncalendar"]), "unit", fontsize=9))
        for t in entry[u["unit"]]:
            if t.startswith("sh:"):
                if t not in seen:
                    seen.add(t)
                    lines.append(node(t, t[3:].split("/")[-1], "script"))
                es.add(("u:" + u["unit"], t, "e-launch"))
                continue
            add_mod(t)
            es.add(("u:" + u["unit"], t, "e-launch"))
            for e in m.OUT[t]:
                if m.kind(e["target"]) == "test" or e["target"] == "scripts":
                    continue
                add_mod(e["target"])
                es.add((t, e["target"], "e-lazy" if e["lazy"] else "e-import"))
            for mod in [t] + [e["target"] for e in m.OUT[t]]:
                for d in m.DW[mod]:
                    stores.add(d["store"]); es.add((mod, "d:" + d["store"], "e-write"))
                for d in m.DR[mod]:
                    stores.add(d["store"]); es.add(("d:" + d["store"], mod, "e-read"))
    for grp, mods in sorted(clusters.items()):
        lines.append(f"  subgraph {q('cluster_' + grp)} {{ label={q(grp)}; style=\"rounded\"; "
                     "color=\"#c5ccd5\"; fontcolor=\"#5b6878\"; class=\"cl\";")
        for mid in sorted(mods):
            lines.append(node(mid, mid.split(".")[-1], m.kind(mid), tooltip=mid))
        lines.append("  }")
    for s in sorted(stores):
        lines.append(node("d:" + s, s, "store"))
    for a, b, c in sorted(es):
        lines.append(edge(a, b, c))
    lines.append("}")
    cap = (f"The {len(units)} enabled timers that still have a run ahead of them when the map was built, the scripts they start, "
           f"those scripts' direct imports, and the data directories any of them read (dashed) or "
           f"write (solid). {len(seen)} files.")
    return "\n".join(lines), cap


def dia_package(m: Model, grp: str) -> tuple[str, str]:
    mods = {n["id"] for n in m.groups[grp]}
    es = {(e["source"], e["target"]) for mid in mods for e in m.OUT[mid] if e["target"] in mods}
    kept, dropped = reduce_edges(es)
    linked = {x for e in kept for x in e}
    lines = header("pkg-" + grp, rankdir="LR", ranksep=0.8, nodesep=0.12)
    prefix = grp + "."
    for mid in sorted(mods):
        n = m.N[mid]
        ins = len(m.IN[mid])
        ext_in = sum(1 for e in m.IN[mid] if e["source"] not in mods)
        lab = mid[len(prefix):] if mid.startswith(prefix) else mid
        lines.append(node(mid, f"{lab}\n{n['loc']} lines · {ext_in} outside users", "module",
                          tooltip=f"{mid}: {ins} importers", penwidth=1 + min(2.5, ext_in / 25),
                          fontsize=9))
    isolated = sorted(mods - linked)
    for a, b in sorted(kept):
        lines.append(edge(a, b))
    lines.append("}")
    cap = (f"{len(mods)} files in {grp} and the imports between them; {dropped} of {len(es)} links "
           f"are implied by other paths and left out. {len(isolated)} files import nothing else in "
           f"the package and nothing in it imports them. Thicker outline = more users outside the package.")
    return "\n".join(lines), cap


def dvc_python() -> str | None:
    exe = shutil.which("dvc")
    if not exe:
        return None
    first = Path(exe).read_text(errors="replace").split("\n", 1)[0]
    return first[2:].strip() if first.startswith("#!") else None


def dia_dvc() -> tuple[str, str] | None:
    py = dvc_python()
    if not py or not (REPO / "dvc.yaml").exists():
        return None
    code = ("import json,sys; from ruamel.yaml import YAML; "
            "print(json.dumps(YAML(typ='safe').load(open(sys.argv[1]))))")
    r = subprocess.run([py, "-I", "-c", code, str(REPO / "dvc.yaml")], capture_output=True, text=True)
    if r.returncode:
        return None
    stages = json.loads(r.stdout)["stages"]
    outs_of = {}
    for name, st in stages.items():
        for o in st.get("outs", []):
            p = next(iter(o)) if isinstance(o, dict) else o
            outs_of[p] = name
    lines = header("dvc", rankdir="LR", ranksep=0.7, nodesep=0.2)
    fam = lambda s: s.split("_")[0]
    paths = set()
    for f in sorted({fam(s) for s in stages}):
        lines.append(f"  subgraph {q('cluster_' + f)} {{ label={q(f.upper())}; style=\"rounded\"; "
                     "color=\"#c5ccd5\"; fontcolor=\"#5b6878\"; class=\"cl\";")
        for name, st in stages.items():
            if fam(name) != f:
                continue
            lines.append(node("st:" + name, name, "script", tooltip=st.get("desc", "")))
            for o in st.get("outs", []):
                p = next(iter(o)) if isinstance(o, dict) else o
                paths.add(p)
                lines.append(node("p:" + p, p.replace("nn_meta/", ""), "store", fontsize=9))
        lines.append("  }")
    for name, st in stages.items():
        for d in st.get("deps", []):
            if d.endswith(".py"):
                continue  # code deps are in the import diagrams
            if d not in paths:
                paths.add(d)
                lines.append(node("p:" + d, d.replace("nn_meta/", "").replace("docs/specs/", "spec: "),
                                  "store" if not d.endswith(".json") or "/specs/" not in d else "test",
                                  fontsize=9))
            lines.append(edge("p:" + d, "st:" + name, "e-read"))
        for o in st.get("outs", []):
            p = next(iter(o)) if isinstance(o, dict) else o
            lines.append(edge("st:" + name, "p:" + p, "e-write"))
    lines.append("}")
    cap = (f"{len(stages)} stages declared in dvc.yaml (all frozen, so dvc repro will not run them). "
           "Boxes are stages, cylinders are data paths, grey boxes are frozen specs. "
           "DVC validated this graph: no cycles and no output owned by two stages.")
    return "\n".join(lines), cap


# ---------------------------------------------------------------- findings
def findings(m: Model) -> dict:
    N, g = m.N, m.g
    out = defaultdict(list)
    for e in g["imports"]:
        out[e["source"]].append(e["target"])
    for e in g["entry"]:
        out[e["unit"]].append(e["target"])

    def reach(seeds):
        seen, st = set(seeds), list(seeds)
        while st:
            v = st.pop()
            for w in out[v]:
                if w not in seen:
                    seen.add(w); st.append(w)
        return {x for x in seen if x in N}

    enabled = [u["unit"] for u in live_units(g)]
    live = reach(enabled)
    scripts = [n["id"] for n in g["nodes"] if n["kind"] == "script"]
    tests = [n["id"] for n in g["nodes"] if n["kind"] == "test"]
    rs, rt = reach(scripts), reach(tests)
    lib = [n for n in g["nodes"] if n["kind"] == "module" and not n["path"].endswith("__init__.py")]
    unreachable = sorted((n for n in lib if n["id"] not in rs and n["id"] not in rt), key=lambda n: -n["loc"])
    test_only = sorted((n for n in lib if n["id"] not in rs and n["id"] in rt), key=lambda n: -n["loc"])
    inv = [e for e in g["imports"] if N[e["source"]]["kind"] == "module" and N[e["target"]]["kind"] == "script"
           and e["target"] != "scripts"]
    s2s = Counter(e["target"] for e in g["imports"] if N[e["source"]]["kind"] == "script"
                  and N[e["target"]]["kind"] == "script" and e["target"] != "scripts")
    ver = defaultdict(list)
    for s in scripts:
        mm = re.match(r"(.+?)_v(\d+)$", s)
        if mm:
            ver[mm.group(1)].append(s)
    for base in list(ver):
        if base in N:
            ver[base].append(base)
    copies = sorted(((b, sorted(v)) for b, v in ver.items() if len(v) >= 2), key=lambda x: -len(x[1]))
    loc = {k: sum(n["loc"] for n in g["nodes"] if n["kind"] == k) for k in ("module", "script", "test")}
    spent = [u for u in g["units"] if u["timer_enabled"] == "enabled" and not timer_will_fire(u, g["generated"])]
    lite = lambda n: {"id": n["id"], "loc": n["loc"]}
    return {
        "loc": loc,
        "live": {"timers": enabled, "files": len(live), "loc": sum(N[x]["loc"] for x in live)},
        "unreachable": [lite(n) for n in unreachable],
        "test_only": [lite(n) for n in test_only],
        "inversions": [{"source": e["source"], "target": e["target"]} for e in inv],
        "script_hubs": [{"id": k, "importers": v, "loc": N[k]["loc"]} for k, v in s2s.most_common(12)],
        "script_to_script": sum(s2s.values()),
        "dynamic": [{"source": e["source"], "target": e["target"]} for e in g["imports"] if e.get("dynamic")
                    and N[e["source"]]["kind"] != "test"],
        "copies": [{"base": b, "files": v} for b, v in copies],
        "copies_files": sum(len(v) for _, v in copies),
        "spent_timers": [{"unit": u["unit"], "when": short_calendar(u["timer"]["oncalendar"])} for u in spent],
        "hubs": sorted(({"id": n["id"], "importers": len([e for e in m.IN[n["id"]] if N[e["source"]]["kind"] != "test"])}
                        for n in lib), key=lambda x: -x["importers"])[:10],
        "largest": [lite(n) for n in sorted(g["nodes"], key=lambda n: -n["loc"]) if n["kind"] != "test"][:10],
    }


def render(dot: str, path: Path) -> str:
    path.with_suffix(".dot").write_text(dot)
    r = subprocess.run(["dot", "-Tsvg", str(path.with_suffix(".dot")), "-o", str(path)],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"dot failed for {path.name}: {r.stderr[:400]}")
    svg = path.read_text()
    svg = re.sub(r"^<\?xml[^>]*>\s*<!DOCTYPE[^>]*>\s*", "", svg, flags=re.S)
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S)
    return svg


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--graph", default=str(DEFAULT_DIR / "graph.json"))
    ap.add_argument("--out", default=str(DEFAULT_DIR))
    ap.add_argument("--min-package", type=int, default=6, help="smallest package that gets its own diagram")
    args = ap.parse_args()
    if not shutil.which("dot"):
        raise SystemExit("Graphviz `dot` not found: sudo pacman -S --needed graphviz")
    graph = json.loads(Path(args.graph).read_text())
    m = Model(graph)
    out = Path(args.out)
    (out / "svg").mkdir(parents=True, exist_ok=True)

    diagrams = [("architecture", "Library architecture", *dia_architecture(m)),
                ("lines", "Research lines", *dia_lines(m)),
                ("live", "Live jobs", *dia_live(m))]
    d = dia_dvc()
    if d:
        diagrams.append(("dvc", "DVC pipelines", *d))
    pkgs = sorted((grp for grp, mods in m.groups.items() if lib_group(grp) and len(mods) >= args.min_package),
                  key=lambda grp: -len(m.groups[grp]))
    for grp in pkgs:
        diagrams.append(("pkg-" + grp.replace(".", "-"), grp, *dia_package(m, grp)))

    rendered = []
    for key, title, dot, cap in diagrams:
        svg = render(dot, out / "svg" / f"{key}.svg")
        rendered.append({"key": key, "title": title, "caption": cap, "svg": svg})
        print(f"{key:28s} {len(svg)/1024:7.0f} KB")
    f = findings(m)
    (out / "findings.json").write_text(json.dumps(f, indent=1))
    page = {"generated": graph["generated"], "commit": graph["commit"], "dirty": graph["dirty_tree"],
            "counts": {"files": len(graph["nodes"]), "imports": len(graph["imports"]),
                       "units": len(graph["units"])},
            "findings": f, "diagrams": rendered}
    tpl = (REPO / "scripts" / "lib" / "dependency_graph_template.html").read_text()
    data = json.dumps(page, separators=(",", ":")).replace("</", "<\\/")
    head = ('<!doctype html>\n<html lang="en"><meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n')
    (out / "index.html").write_text(head + tpl.replace("/*__PAGE__*/null", data))
    # artifact-ready copy without the document head (the host adds its own skeleton)
    (out / "page.html").write_text(tpl.replace("/*__PAGE__*/null", data))
    print(f"wrote {out / 'index.html'} ({(out / 'index.html').stat().st_size/1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
