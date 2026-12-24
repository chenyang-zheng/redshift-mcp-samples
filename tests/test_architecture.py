"""Who may import what (principle P5 in docs/PRINCIPLES.md), read from the import statements."""

import ast
import sys
from graphlib import TopologicalSorter
from pathlib import Path

import redshift_mcp_skeleton

PACKAGE = "redshift_mcp_skeleton"
SRC = Path(redshift_mcp_skeleton.__file__).parent

# part of the package -> (other parts it may use, third-party libraries it may use)
ALLOWED = {
    "core": (set(), {"mcp", "pydantic"}),
    "redshift": ({"core"}, {"boto3", "botocore"}),
    "instructions": (set(), set()),
    "tools": ({"core", "redshift", "instructions"}, set()),
    "server": ({"core", "redshift", "instructions", "tools"}, {"mcp"}),
}


def imports(path):
    """(module, names) of every import in a file, with relative imports spelled out."""
    here = (PACKAGE, *path.relative_to(SRC).with_suffix("").parts)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from ((alias.name, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = ".".join(here[: len(here) - node.level]) if node.level else ""
            yield ".".join(filter(None, [base, node.module])), [alias.name for alias in node.names]


def files():
    for path in sorted(SRC.rglob("*.py")):
        part = path.relative_to(SRC).with_suffix("").parts[0]
        if part != "__init__":
            yield part, path


def test_dependencies_point_one_way_and_no_library_is_added_unnoticed():
    wrong = []
    for part, path in files():
        parts, libraries = ALLOWED[part]  # a new part of the package has to be added to the table
        for module, _ in imports(path):
            top, *inside = module.split(".")
            if top == PACKAGE:
                ok = bool(inside) and (inside[0] == part or inside[0] in parts)
            else:
                ok = top in sys.stdlib_module_names or top in libraries
            if not ok:
                wrong.append(f"{path.relative_to(SRC)} imports {module}")
    assert wrong == []


def test_packages_use_only_what_the_other_one_exports():
    public = {f"{PACKAGE}.core", f"{PACKAGE}.core.params", f"{PACKAGE}.redshift", f"{PACKAGE}.tools"}
    wrong = [
        f"{path.relative_to(SRC)} imports {module}"
        for part, path in files()
        for module, _ in imports(path)
        if module.startswith(PACKAGE + ".") and module.split(".")[1] not in (part, "instructions") and module not in public
    ]
    assert wrong == []


def test_the_instructions_for_a_module_are_under_the_same_path():
    folder = SRC / "instructions"
    texts = {p.relative_to(folder) for p in folder.rglob("*.py") if p.name != "__init__.py"}
    used = {
        (path.relative_to(SRC), Path(*module.split(".")[2:]).with_suffix(".py"))
        for _, path in files()
        for module, _ in imports(path)
        if module.startswith(f"{PACKAGE}.instructions")
    }
    assert texts and used == {(text, text) for text in texts}


def test_no_module_imports_itself_through_others():
    modules = {".".join((PACKAGE, *p.relative_to(SRC).with_suffix("").parts)): p for _, p in files() if p.stem != "__init__"}
    graph = {
        name: {m for module, names in imports(path) for m in (module, *(f"{module}.{n}" for n in names)) if m in modules}
        for name, path in modules.items()
    }
    TopologicalSorter(graph).prepare()  # raises CycleError
