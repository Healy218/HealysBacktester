# scripts/build_dependency_graph.py — static map of how the repo's code and data connect.
"""Builds a dependency graph of the repository without importing or running anything.

Layers (all from static parsing; nothing is executed):

  imports    module -> module edges from every ``import``/``from`` statement, resolved
             against the repo (absolute, relative, and the ``sys.path.insert(scripts)``
             style where scripts import each other by bare name). Each edge records
             whether it is top-level or lazy (inside a function) and TYPE_CHECKING-only.
  entry      systemd unit -> script/module edges parsed from ExecStart lines in
             deploy/systemd (tracked) and ~/.config/systemd/user (installed), plus
             shell script -> python script edges.
  data       module -> data-store edges (HEURISTIC). A store is a data directory such as
             nn_meta/data_cache_uv1 or nn_meta/validation. A function that mentions a
             store path (literal or a module constant built from one) and also calls a
             write API is counted as writing it; one that calls a read API as reading
             it. Paths built from env vars or runtime arguments are invisible here.

Output: one JSON file (default outputs/dependency_graph/graph.json). Draw it with
scripts/render_dependency_graph.py (Graphviz diagrams + refactor findings page).

  ./venv/bin/python scripts/build_dependency_graph.py [--out DIR]
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import shlex
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

SKIP_DIR_RE = re.compile(
    r"^(\..*|venv|node_modules|__pycache__|data_cache.*|artifacts.*|runs.*|validation|"
    r"campaigns|model_final.*|reports.*|data_v7|option_tick_.*|expanded_inputs|"
    r"data_candidates|research_plans|outputs|logs|handoff-history)$"
)
# Directory names that hold data rather than code. The first path segment matching one
# of these (after an optional nn_meta/ or v3/ prefix) names the store.
STORE_SEG_RE = re.compile(
    r"^(data_cache\w*|data_v7|artifacts\w*|model_final\w*|runs\w*|reports\w*|validation|"
    r"campaigns|option_tick_\w+|expanded_inputs|data_candidates|research_plans|outputs|"
    r"logs|data)$"
)
WRITE_ATTRS = {
    "to_parquet", "to_csv", "to_json", "to_feather", "to_pickle", "to_hdf", "write_text",
    "write_bytes", "write_table", "write_dataset", "savez", "savez_compressed", "save",
    "dump", "dumps_to", "mkdir", "touch", "replace", "rename", "copy", "copy2",
    "copyfile", "copytree", "move", "savefig", "save_model", "save_weights",
    "atomic_write", "atomic_write_json", "atomic_write_text", "write_json",
}
READ_ATTRS = {
    "read_parquet", "read_csv", "read_json", "read_feather", "read_pickle", "read_hdf",
    "read_text", "read_bytes", "read_table", "dataset", "load", "loads_from", "glob",
    "rglob", "iterdir", "exists", "is_file", "is_dir", "scan_parquet", "ParquetFile",
    "load_model", "load_weights", "read_json_file", "load_json",
}


def is_package_dir(rel: Path) -> bool:
    return not any(SKIP_DIR_RE.match(p) for p in rel.parts)


def discover() -> dict[str, Path]:
    """Return {dotted module name: path} for every source module in the repo."""
    mods: dict[str, Path] = {}
    for path in sorted(REPO.rglob("*.py")):
        rel = path.relative_to(REPO)
        if not is_package_dir(rel.parent):
            continue
        parts = list(rel.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if not parts:
            continue
        mods[".".join(parts)] = path
    return mods


def path_literal(node: ast.AST) -> list[str]:
    """Join the string pieces of a path expression: REPO / "a" / "b", "a/b", f"a/{x}"."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return path_literal(node.left) + path_literal(node.right)
    if isinstance(node, ast.JoinedStr):
        out = []
        for v in node.values:
            if isinstance(v, ast.Constant):
                out.append(str(v.value))
            else:
                out.append("{}")
        return ["".join(out)]
    if isinstance(node, ast.Call) and node.args:
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
        if name in {"Path", "joinpath", "join", "PurePath"}:
            out = []
            for a in node.args:
                out += path_literal(a)
            return out
    return []


def store_of(pieces: list[str]) -> str | None:
    """Map path pieces to a store id like nn_meta/data_cache_uv1 (+ one sub-level)."""
    segs = [s for p in pieces for s in p.replace("\\", "/").split("/") if s and s != "."]
    for i, s in enumerate(segs):
        if STORE_SEG_RE.match(s) and "{" not in s:
            prefix = segs[i - 1] if i > 0 and segs[i - 1] in {"nn_meta", "v3", "fa", "incubator"} else ""
            base = f"{prefix}/{s}" if prefix else s
            # bare "data"/"logs" segments are too generic unless clearly rooted
            if s in {"data", "logs", "outputs"} and not prefix and i > 0:
                return None
            if s == "data" and not prefix:
                return None
            return base
    return None


class ModuleScan(ast.NodeVisitor):
    def __init__(self, name: str, is_pkg: bool):
        self.name = name
        self.is_pkg = is_pkg
        self.imports: list[dict] = []  # {target, lazy, type_checking, line}
        self.depth = 0
        self.tc = 0
        self.const_stores: dict[str, set[str]] = {}  # module-level NAME -> stores
        self.const_refs: dict[str, set[str]] = {}  # module-level NAME -> names its value uses
        self.aliases: dict[str, tuple] = {}  # local name -> (module,) or (module, attr)
        self.dynamic: list[tuple[str, str, int]] = []  # ("file"|"module", value, line)
        self.func_stores: dict[str, dict] = {}  # func qualname -> {stores, names, w, r}
        self.cur: list[str] = []
        self.funcs: list[str] = []
        self.argparse = False
        self.main_guard = False
        self.docstring = ""

    # ---- imports
    def _add(self, target: str, line: int, names: list[str] | None = None):
        self.imports.append({"target": target, "names": names or [], "lazy": self.depth > 0,
                             "tc": self.tc > 0, "line": line})

    def visit_Import(self, node):
        for a in node.names:
            self._add(a.name, node.lineno)
            self.aliases[a.asname or a.name] = (a.name,)

    def visit_ImportFrom(self, node):
        if node.level:
            base = self.name.split(".")
            if not self.is_pkg:
                base = base[:-1]
            base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
            mod = ".".join(base + ([node.module] if node.module else []))
        else:
            mod = node.module or ""
        self._add(mod, node.lineno, [a.name for a in node.names])
        for a in node.names:
            self.aliases[a.asname or a.name] = (mod, a.name)

    def visit_If(self, node):
        t = node.test
        is_tc = (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (
            isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING")
        is_main = (isinstance(t, ast.Compare) and isinstance(t.left, ast.Name)
                   and t.left.id == "__name__")
        if is_main:
            self.main_guard = True
        if is_tc:
            self.tc += 1
            for n in node.body:
                self.visit(n)
            self.tc -= 1
            for n in node.orelse:
                self.visit(n)
        else:
            self.generic_visit(node)

    # ---- functions / data
    def _func(self, node):
        self.depth += 1
        self.cur.append(node.name)
        q = ".".join(self.cur)
        self.funcs.append(q)
        self.func_stores.setdefault(q, {"stores": set(), "names": set(), "w": False, "r": False})
        self.generic_visit(node)
        self.cur.pop()
        self.depth -= 1

    visit_FunctionDef = _func
    visit_AsyncFunctionDef = _func

    def visit_ClassDef(self, node):
        self.cur.append(node.name)
        self.generic_visit(node)
        self.cur.pop()

    def _slot(self):
        q = ".".join(self.cur) if self.depth else "<module>"
        return self.func_stores.setdefault(q, {"stores": set(), "names": set(), "w": False, "r": False})

    def visit_Assign(self, node):
        stores = set()
        for sub in ast.walk(node.value):
            if isinstance(sub, (ast.BinOp, ast.Constant, ast.JoinedStr, ast.Call)):
                s = store_of(path_literal(sub))
                if s:
                    stores.add(s)
        if self.depth == 0:
            refs = set()
            for sub in ast.walk(node.value):
                if isinstance(sub, ast.Name):
                    refs.add(sub.id)
                elif isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
                    refs.add(f"{sub.value.id}.{sub.attr}")
            for t in node.targets:
                if isinstance(t, ast.Name):
                    if stores:
                        self.const_stores.setdefault(t.id, set()).update(stores)
                    if refs:
                        self.const_refs.setdefault(t.id, set()).update(refs)
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            s = store_of([node.value])
            if s:
                self._slot()["stores"].add(s)

    def visit_BinOp(self, node):
        s = store_of(path_literal(node))
        if s:
            self._slot()["stores"].add(s)
        self.generic_visit(node)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self._slot()["names"].add(node.id)

    def visit_Attribute(self, node):
        if isinstance(node.value, ast.Name):
            self._slot()["names"].add(f"{node.value.id}.{node.attr}")
        self.generic_visit(node)

    def visit_Call(self, node):
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
        slot = self._slot()
        if name in {"ArgumentParser"}:
            self.argparse = True
        if name in {"spec_from_file_location", "run_path", "SourceFileLoader"}:
            for a in node.args:
                for piece in path_literal(a):
                    if piece.endswith(".py"):
                        self.dynamic.append(("file", piece, node.lineno))
        elif name == "import_module" and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            self.dynamic.append(("module", node.args[0].value, node.lineno))
        if name in WRITE_ATTRS:
            slot["w"] = True
        elif name in READ_ATTRS:
            slot["r"] = True
        elif name == "open":
            mode = None
            if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                mode = node.args[1].value
            for kw in node.keywords:
                if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                    mode = kw.value.value
            if isinstance(mode, str) and any(c in mode for c in "wax+"):
                slot["w"] = True
            else:
                slot["r"] = True
        self.generic_visit(node)


def resolve(target: str, names: list[str], mods: dict[str, Path], src: str) -> list[str]:
    """Resolve an import to internal module names (empty when external)."""
    out = []
    # (candidate, minimum number of segments a prefix match must keep)
    cands = [(target, 1)]
    # scripts/tests import siblings by bare name after sys.path.insert
    top = src.split(".")[0]
    if top in {"scripts", "tests"} and target:
        cands.append((f"{top}.{target}", 2))
        cands.append((f"scripts.{target}", 2))
    for cand, keep in cands:
        if not cand:
            continue
        hit = None
        for n in names:
            if f"{cand}.{n}" in mods:
                out.append(f"{cand}.{n}")
                hit = cand
        if hit:
            if cand in mods and any(f"{cand}.{n}" not in mods for n in names):
                out.append(cand)
            return sorted(set(out))
        parts = cand.split(".")
        while len(parts) >= keep:
            m = ".".join(parts)
            if m in mods:
                return [m]
            parts = parts[:-1]
    return []


def scan_units() -> list[dict]:
    units = {}
    dirs = [("repo", REPO / "deploy" / "systemd"), ("installed", Path.home() / ".config/systemd/user")]
    for origin, d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.service")):
            text = f.read_text(errors="replace")
            wd = re.search(r"^WorkingDirectory=(.+)$", text, re.M)
            execs = re.findall(r"^ExecStart=(.+)$", text, re.M)
            in_repo = str(REPO) in text or (wd and wd.group(1).strip() in {str(REPO), "%h/Coding/HealysBacktester"})
            if not in_repo:
                continue
            desc = re.search(r"^Description=(.+)$", text, re.M)
            u = units.setdefault(f.stem, {"unit": f.stem, "origins": [], "exec": [],
                                          "description": desc.group(1) if desc else "",
                                          "timer": None})
            u["origins"].append(origin)
            for e in execs:
                if e not in u["exec"]:
                    u["exec"].append(e)
            timer = f.with_suffix(".timer")
            if timer.exists() and not u["timer"]:
                cal = re.findall(r"^OnCalendar=(.+)$", timer.read_text(errors="replace"), re.M)
                u["timer"] = {"oncalendar": cal}
    for n, u in units.items():
        u["timer_enabled"] = ""
        if not u["timer"]:
            continue
        try:  # one call per timer: a batch call drops lines for missing units
            r = subprocess.run(["systemctl", "--user", "is-enabled", f"{n}.timer"],
                               capture_output=True, text=True, timeout=5)
            u["timer_enabled"] = (r.stdout.strip() or r.stderr.strip().split("\n")[0][:60])
        except Exception:
            pass
    return list(units.values())


def exec_targets(cmd: str, mods: dict[str, Path]) -> list[str]:
    cmd = cmd.lstrip("-@+!")
    try:
        toks = shlex.split(cmd.replace(str(REPO) + "/", ""))
    except ValueError:
        toks = cmd.split()
    out = []
    for i, t in enumerate(toks):
        if t.endswith(".py"):
            m = ".".join(Path(t).with_suffix("").parts)
            if m in mods:
                out.append(m)
        elif t.endswith(".sh"):
            out.append("sh:" + t)
        elif t == "-m" and i + 1 < len(toks):
            parts = toks[i + 1].split(".")
            while parts and ".".join(parts) not in mods:
                parts.pop()
            if parts:
                out.append(".".join(parts))
        elif "bash" in t and i + 2 < len(toks) and toks[i + 1] == "-c":
            out += exec_targets(toks[i + 2], mods)
    return out


def scan_shell(mods: dict[str, Path]) -> dict[str, list[str]]:
    out = {}
    for f in sorted((REPO / "scripts").glob("*.sh")) + sorted((REPO / "scripts" / "lib").glob("*.sh")):
        rel = str(f.relative_to(REPO))
        tg = set()
        for line in f.read_text(errors="replace").splitlines():
            if line.strip().startswith("#"):
                continue
            for m in re.findall(r"([\w./-]+\.py)\b", line):
                mm = ".".join(Path(m.lstrip("./")).with_suffix("").parts)
                if mm in mods:
                    tg.add(mm)
            for m in re.findall(r"-m\s+([\w.]+)", line):
                parts = m.split(".")
                while parts and ".".join(parts) not in mods:
                    parts.pop()
                if parts:
                    tg.add(".".join(parts))
            for m in re.findall(r"(scripts/[\w./-]+\.sh)", line):
                if m != rel:
                    tg.add("sh:" + m)
        out[rel] = sorted(tg)
    return out


def canonical_store(store: str, module: str) -> str:
    """Resolve an unprefixed store ("validation") to the directory it most likely is."""
    if store.endswith("_"):
        store += "*"
    if "/" in store:
        return store
    at_root = (REPO / store).exists()
    in_nn = (REPO / "nn_meta" / store).exists()
    if in_nn and (not at_root or module.startswith("nn_meta")):
        return f"nn_meta/{store}"
    if not at_root and module.startswith("nn_meta"):
        return f"nn_meta/{store}"  # referenced from nn_meta but not created yet
    return store


def import_cycles(edges: list[dict]) -> list[list[str]]:
    """Strongly connected components (size > 1) of the eager, non-test import graph."""
    adj: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        if e["lazy"] or e["tc"] or e["source"].startswith("tests") or e["target"].startswith("tests"):
            continue
        adj[e["source"]].append(e["target"])
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]
    for root in list(adj):
        if root in index:
            continue
        work = [(root, iter(adj.get(root, ())))]
        index[root] = low[root] = counter[0]; counter[0] += 1
        stack.append(root); on.add(root)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]; counter[0] += 1
                    stack.append(w); on.add(w)
                    work.append((w, iter(adj.get(w, ()))))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = stack.pop(); on.discard(w); comp.append(w)
                        if w == v:
                            break
                    if len(comp) > 1:
                        out.append(sorted(comp))
    return sorted(out, key=len, reverse=True)


FAMILY_RE = re.compile(r"uv\d+|v\d+[a-z]?|etfe|spx0|fa|oee|ove|incubator|alpaca|options|option|stocktwits")


def family_of(stem: str) -> str:
    """Research-line tag of a script/test file name (run_v8_h1_paper -> v8)."""
    for tok in stem.split("_"):
        if FAMILY_RE.fullmatch(tok):
            return {"option": "options"}.get(tok, tok)
    return "misc"


def group_of(name: str, is_pkg: bool = False) -> str:
    p = name.split(".")
    if p[0] in {"scripts", "tests"} and len(p) > 1:
        return f"{p[0]} · {family_of(p[-1])}"
    if is_pkg:
        p = p + ["__init__"]
    if p[0] in {"nn_meta", "options", "incubator", "integrations", "fa"} and len(p) > 2:
        return f"{p[0]}.{p[1]}"
    return p[0] if len(p) > 1 else "(root)"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(REPO / "outputs" / "dependency_graph"))
    args = ap.parse_args()

    mods = discover()
    scans: dict[str, ModuleScan] = {}
    errors = {}
    for name, path in mods.items():
        try:
            tree = ast.parse(path.read_text(errors="replace"), filename=str(path))
        except SyntaxError as e:
            errors[name] = str(e)
            continue
        s = ModuleScan(name, path.name == "__init__.py")
        s.docstring = (ast.get_docstring(tree) or "").strip().split("\n")[0][:200]
        s.visit(tree)
        scans[name] = s

    # imports
    edges = {}
    externals: dict[str, set[str]] = defaultdict(set)
    for src, s in scans.items():
        for imp in s.imports:
            tgts = resolve(imp["target"], imp["names"], mods, src)
            if not tgts:
                top = imp["target"].split(".")[0]
                if top and top not in sys.stdlib_module_names and top != "__future__":
                    externals[src].add(top)
                continue
            for t in tgts:
                if t == src:
                    continue
                key = (src, t)
                e = edges.setdefault(key, {"source": src, "target": t, "lazy": True, "tc": True, "lines": []})
                e["lazy"] = e["lazy"] and imp["lazy"]
                e["tc"] = e["tc"] and imp["tc"]
                e["lines"].append(imp["line"])

    # modules loaded by path or by name at run time (importlib/runpy)
    by_file: dict[str, list[str]] = defaultdict(list)
    for name, path in mods.items():
        by_file[str(path.relative_to(REPO))].append(name)
        by_file[path.name].append(name)
    for src, s in scans.items():
        for kind, value, line in s.dynamic:
            if kind == "file":
                v = value.replace("\\", "/").lstrip("./")
                tgts = by_file.get(v) or [m for k, ms in by_file.items() if "/" in k and k.endswith("/" + v) for m in ms] \
                    or by_file.get(Path(v).name, [])
            else:
                tgts = [value] if value in mods else []
            for t in sorted(set(tgts))[:1] if len(set(tgts)) > 1 else tgts:
                if t == src:
                    continue
                e = edges.setdefault((src, t), {"source": src, "target": t, "lazy": True, "tc": False, "lines": []})
                e["dynamic"] = True
                e["lines"].append(line)

    # constants that name a store, followed through import aliases and module-level
    # assignments (LOG = uv1.CACHE / "forward" where uv1 is `import run_uv1_midday_fade`)
    def alias_target(src: str, alias: tuple) -> tuple[str | None, str | None]:
        mod = alias[0]
        hits = resolve(mod, [alias[1]] if len(alias) > 1 else [], mods, src)
        if len(alias) > 1:
            sub = f"{hits[0] if hits else mod}.{alias[1]}"
            for h in hits:
                if h.endswith("." + alias[1]):
                    return h, None  # `from pkg import module`
            return (hits[0] if hits else None), alias[1]
        return (hits[0] if hits else None), None

    def lookup(src: str, ref: str) -> set[str]:
        s = scans[src]
        if ref in s.const_stores:
            return s.const_stores[ref]
        head, _, attr = ref.partition(".")
        if head in s.aliases:
            mod, name = alias_target(src, s.aliases[head])
            if mod in scans:
                key = name if name and not attr else (attr if not name else None)
                if key and "." not in key:
                    return scans[mod].const_stores.get(key, set())
        return set()

    for _ in range(8):
        changed = False
        for src, s in scans.items():
            for name, refs in s.const_refs.items():
                add = set()
                for r in refs:
                    if r != name:
                        add |= lookup(src, r)
                cur = s.const_stores.setdefault(name, set())
                if not add <= cur:
                    cur |= add
                    changed = True
        if not changed:
            break
    for s in scans.values():
        s.const_stores = {k: v for k, v in s.const_stores.items() if v}

    # data lineage
    data_edges = {}
    for src, s in scans.items():
        for fq, slot in s.func_stores.items():
            stores = set(slot["stores"])
            for n in slot["names"]:
                stores |= lookup(src, n)
            if fq == "<module>":
                # module scope: only count constants actually opened at import time
                if not (slot["w"] or slot["r"]):
                    continue
            for st in {canonical_store(x, src) for x in stores}:
                for mode, flag in (("write", slot["w"]), ("read", slot["r"])):
                    if not flag:
                        continue
                    key = (src, st, mode)
                    e = data_edges.setdefault(key, {"module": src, "store": st, "mode": mode, "funcs": []})
                    e["funcs"].append(fq)
    # stores referenced but with no read/write call detected
    mentions = defaultdict(set)
    for src, s in scans.items():
        for fq, slot in s.func_stores.items():
            st = set(slot["stores"]) | {x for n in slot["names"] for x in lookup(src, n)}
            mentions[src] |= {canonical_store(x, src) for x in st}

    units = scan_units()
    entry = []
    for u in units:
        for e in u["exec"]:
            for t in exec_targets(e, mods):
                entry.append({"unit": u["unit"], "target": t})
    shell = scan_shell(mods)
    for sh, tg in shell.items():
        for t in tg:
            entry.append({"unit": "sh:" + sh, "target": t})

    nodes = []
    for name, path in mods.items():
        s = scans.get(name)
        nodes.append({
            "id": name,
            "path": str(path.relative_to(REPO)),
            "group": group_of(name, path.name == "__init__.py"),
            "kind": ("test" if name.startswith("tests") else "script" if name.startswith("scripts")
                     else "module"),
            "loc": sum(1 for _ in path.open(errors="replace")),
            "doc": s.docstring if s else "",
            "cli": bool(s and (s.main_guard or s.argparse)),
            "external": sorted(externals.get(name, ())),
            "stores": sorted(mentions.get(name, ())),
            "parse_error": errors.get(name, ""),
        })

    graph = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                                 capture_output=True, text=True).stdout.strip(),
        "dirty_tree": bool(subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"],
                                          capture_output=True, text=True).stdout.strip()),
        "notes": {
            "imports": "static; lazy = only imported inside functions; tc = TYPE_CHECKING only",
            "data": "heuristic: function mentions a store path and calls a read/write API",
            "units": "systemd units whose ExecStart/WorkingDirectory is this repo; "
                     "timer_enabled is a snapshot from `systemctl --user is-enabled` at generation time",
        },
        "nodes": nodes,
        "imports": sorted(({**e, "lines": sorted(set(e["lines"]))} for e in edges.values()),
                          key=lambda e: (e["source"], e["target"])),
        "data": sorted(({**e, "funcs": sorted(set(e["funcs"]))} for e in data_edges.values()),
                       key=lambda e: (e["module"], e["store"], e["mode"])),
        "units": units,
        "entry": entry,
    }
    graph["cycles"] = import_cycles(graph["imports"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "graph.json").write_text(json.dumps(graph, indent=1))
    print(f"modules {len(nodes)}  import edges {len(graph['imports'])}  data edges {len(graph['data'])}  "
          f"units {len(units)}  entry edges {len(entry)}  cycles {len(graph['cycles'])}  "
          f"parse errors {len(errors)}")
    print(f"wrote {out / 'graph.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
