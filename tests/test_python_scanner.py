from pathlib import Path

import pytest

from impactanalyser.inventory import scan_repository
from impactanalyser.scanners.python.scanner import scan_python_file


def test_scanner_extracts_functions_and_classes(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text(
        "class Customer:\n    def get(self):\n        return 1\n"
        "\ndef load():\n    return Customer()\n",
        encoding="utf-8",
    )
    nodes = scan_python_file(source, tmp_path)
    assert {node.name for node in nodes} == {"Customer", "get", "load"}


@pytest.mark.parametrize(
    ("filename", "module"),
    [
        ("src/pkg/repo.py", "pkg.repo"),
        ("repo.py", "repo"),
        ("pkg/__init__.py", "pkg"),
        ("src/pkg/__init__.py", "pkg"),
        ("apps/merchant-api/src/merchant_api/db/models.py", "merchant_api.db.models"),
        ("apps/reconciliation-worker/recon_worker/cli.py", "recon_worker.cli"),
    ],
)
def test_canonical_definitions(tmp_path, filename, module):
    path = tmp_path / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    source = "class Outer:\n    class Inner:\n        async def read(self): pass\n"
    for shift in (0, 3):
        path.write_text("\n" * shift + source, encoding="utf-8")
        direct = scan_python_file(path, tmp_path)
        inventory = scan_repository(tmp_path).files[0].symbols
        assert direct == inventory
        assert [(n.id, n.source_file, n.source_line) for n in direct] == [
            (f"py://{module}:{qualname}", filename, line + shift)
            for line, qualname in enumerate(("Outer", "Outer.Inner", "Outer.Inner.read"), 1)
        ]


def test_nested_flat_package_uses_init_markers(tmp_path):
    package = tmp_path / "apps" / "service" / "myapp"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    path = package / "cli.py"
    path.write_text("def main(): pass\n", encoding="utf-8")
    (node,) = scan_python_file(path, tmp_path)
    assert node.id == "py://myapp.cli:main"
    assert node.source_file == "apps/service/myapp/cli.py"


def test_repeated_import_names_keep_separate_source_occurrences(tmp_path):
    paths = ("apps/a/src/app/jobs.py", "apps/b/src/app/jobs.py")
    for relative in paths:
        path = tmp_path / relative
        path.parent.mkdir(parents=True)
        path.write_text("def task(): pass\n", encoding="utf-8")
    nodes = [node for item in scan_repository(tmp_path).files for node in item.symbols]
    assert [node.source_file for node in nodes] == list(paths)
    assert {node.id for node in nodes} == {"py://app.jobs:task"}
