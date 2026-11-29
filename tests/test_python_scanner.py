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
