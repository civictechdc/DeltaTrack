"""Pages deploys the committed examples that test_committed_examples verifies."""

from pathlib import Path

import yaml


def test_pages_publishes_committed_examples():
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/update-examples.yml"
    jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    steps = [step for job in jobs.values() for step in job["steps"]]
    actions = {step["uses"].split("@")[0] for step in steps if "uses" in step}
    assert {
        "actions/checkout",
        "actions/configure-pages",
        "actions/upload-pages-artifact",
        "actions/deploy-pages",
    } <= actions
    commands = "\n".join(line.split("#", 1)[0] for step in steps for line in step.get("run", "").splitlines())
    assert "examples/" in commands
    for renderer in ("fetch_bills", "diff_bill.py compare", "render_examples.py"):
        assert renderer not in commands
