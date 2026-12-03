import json

from conftest import git
from typer.testing import CliRunner

from impactanalyser.cli.main import app


def test_diverged_comparison_uses_committed_consumer_and_effective_base(repository):
    repo, _, _ = repository
    schema = repo / "schema.sql"
    consumer = repo / "customer.py"
    prefix = "CREATE TABLE public.unrelated (id integer); "
    schema.write_text(prefix + "CREATE TABLE public.customer (id integer, email text);\n", "utf-8")
    consumer.write_text('def load(cur):\n    cur.execute("SELECT email FROM public.customer")\n')
    git(repo, "add", ".")
    git(repo, "commit", "-m", "common schema")
    merge_base = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "feature")
    schema.write_text(prefix + "CREATE TABLE public.customer (id integer);\n", "utf-8")
    git(repo, "commit", "-am", "main drops column")
    main = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "feature")
    schema.write_text(prefix + "CREATE TABLE public.customer (id integer);\n", "utf-8")
    git(repo, "commit", "-am", "feature independently drops column")
    dirty_source = "def load(cur):\n    pass\n"
    consumer.write_text(dirty_source, "utf-8")
    before = git(repo, "status", "--porcelain=v1")
    run = CliRunner().invoke(
        app,
        ["history", "compare", "HEAD", "--base", "main", "--repo", str(repo), "--format", "json"],
    )
    assert run.exit_code == 0, run.output
    report = json.loads(run.stdout)
    assert (report["base_tip_sha"], report["merge_base_sha"]) == (main, merge_base)
    assert any(
        f["consumer_id"] == "py://customer:load"
        and f["target_id"] == "pg://public/customer/column/email"
        and f["certainty"] == "confirmed"
        for f in report["findings"]
    )
    assert git(repo, "status", "--porcelain=v1") == before
    assert report["findings"][0]["evidence"][1]["snippet"] == (
        "CREATE TABLE public.customer (id integer)"
    )
    assert consumer.read_text("utf-8") == dirty_source
