"""Checks for scripts/build_dependency_graph.py (static code/data map)."""
from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import build_dependency_graph as dg  # noqa: E402


def test_path_literal_joins_div_chain_and_fstrings():
    expr = ast.parse('REPO / "nn_meta" / "data_cache_uv1" / "forward"', mode="eval").body
    assert dg.store_of(dg.path_literal(expr)) == "nn_meta/data_cache_uv1"
    f = ast.parse('f"nn_meta/validation/{run}/report.json"', mode="eval").body
    assert dg.store_of(dg.path_literal(f)) == "nn_meta/validation"
    assert dg.store_of(["src/data"]) is None  # bare "data" segments are too generic


def test_import_cycles_skip_lazy_and_tests():
    e = lambda s, t, lazy=False: {"source": s, "target": t, "lazy": lazy, "tc": False}
    edges = [e("a", "b"), e("b", "c"), e("c", "a"), e("c", "d"), e("d", "c", lazy=True),
             e("tests.x", "a"), e("a", "tests.x")]
    assert dg.import_cycles(edges) == [["a", "b", "c"]]


def test_family_grouping():
    assert dg.group_of("scripts.run_v8_h1_paper") == "scripts · v8"
    assert dg.group_of("tests.test_uv1_forward") == "tests · uv1"
    assert dg.group_of("nn_meta.v7.rows") == "nn_meta.v7"


def test_resolve_bare_sibling_script_import():
    mods = {"scripts": Path("s"), "scripts.run_uv1_midday_fade": Path("x"), "nn_meta.config": Path("c")}
    assert dg.resolve("run_uv1_midday_fade", [], mods, "scripts.run_uv3_full_grid") == ["scripts.run_uv1_midday_fade"]
    # an external package must not collapse onto the `scripts` package
    assert dg.resolve("numpy", [], mods, "scripts.run_uv3_full_grid") == []
    assert dg.resolve("nn_meta", ["config"], mods, "scripts.x") == ["nn_meta.config"]


def test_reduce_edges_drops_only_implied_links():
    import render_dependency_graph as rd

    kept, dropped = rd.reduce_edges({("a", "b"), ("b", "c"), ("a", "c"), ("c", "d")})
    assert kept == {("a", "b"), ("b", "c"), ("c", "d")} and dropped == 1
    # in a cycle, no edge is implied by another path of the same length; nothing is lost
    kept, _ = rd.reduce_edges({("x", "y"), ("y", "x")})
    assert kept == {("x", "y"), ("y", "x")}


def test_scan_records_loads_by_file_path():
    tree = ast.parse('spec = importlib.util.spec_from_file_location("x", REPO / "scripts" / "build_v8_sec.py")\n'
                     'mod = importlib.import_module("nn_meta.v8_vol")\n')
    s = dg.ModuleScan("scripts.demo", False)
    s.visit(tree)
    assert ("file", "build_v8_sec.py", 1) in s.dynamic
    assert ("module", "nn_meta.v8_vol", 2) in s.dynamic
