from pathlib import Path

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
