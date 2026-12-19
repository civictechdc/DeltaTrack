"""One bill pair, both surfaces, one document (#693).

Nothing ran a single input through the command line *and* the HTTP endpoint and
compared what came back. ``tests/test_pipeline_parity.py`` compares the XML and PDF
*pipelines*; ``tests/test_surface_boundary.py`` enforces import direction. Neither
looks across the two surfaces, which is why ``./diff_bill.py compare --format json``
could return the engine's internal diff dictionary while
``POST /api/compare?output=json`` returned the canonical contract, two documents
sharing two of eight top-level keys, with the whole suite green.

The gate is document equality rather than "both look canonical", because a shape check
passes on two documents that are wrong in the same way. The schema test covers the
direction equality cannot: both surfaces drifting together, away from
``schema/canonical-diff.schema.json``.

**Equality is of the parsed documents, not of the bytes**, and the two surfaces really
do serialize differently: the command writes ``json.dumps(..., indent=2)``, which
indents and escapes non-ASCII, while the endpoint returns Starlette's ``JSONResponse``,
which emits compact UTF-8. Measured on the fixture pair below, 551,433 bytes against
380,599, with ``\u2014`` on one side and raw em dash bytes on the other. Byte identity
would mean indenting the HTTP response to match a file on disk, which costs every API
caller about 45% more payload and buys nothing: ``schema/canonical-diff.md`` specifies
a document, and #691 (the epic making every surface produce the same answer) asks the
surfaces to agree on the answer, not on the whitespace. So do not "strengthen" this
into a byte comparison; it would fail on formatting while saying nothing about whether
the two agree.

Both formats are held to it. ``./diff_pdf.py`` gained ``--format json`` in the same
change, and the PDF half is the one with no prior behaviour to preserve, so pinning it
now is what keeps it from acquiring a second vocabulary the way the XML half did.

Real bill documents, so ``@pytest.mark.slow`` (see AGENTS.md). The fixture pair is
committed and manifested in both formats, so these fail closed rather than skipping.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from deltatrack.diff_bill import build_parser, cmd_compare
from deltatrack.diff_pdf import build_parser as diff_pdf_parser
from deltatrack.diff_pdf import main as diff_pdf_main
from tests.corpus_paths import FIXTURES_DIR

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "canonical-diff.schema.json"

BILL_DIR = FIXTURES_DIR / "118-hr-8752"
V1_STEM = "1_reported-in-house"
V2_STEM = "2_engrossed-in-house"


def _cli_json(tmp_dir: Path, old: Path, new: Path) -> str:
    """The command's JSON output, driven through its real argument parser.

    Dispatches on the extension, because the two commands are meant to be the same
    offer: `./diff_bill.py compare --format json` and `./diff_pdf.py --format json`.
    """
    out = tmp_dir / "cli.json"
    if old.suffix == ".xml":
        cmd_compare(build_parser().parse_args(["compare", str(old), str(new), "--format", "json", "-o", str(out)]))
    else:
        diff_pdf_main([str(old), str(new), "--format", "json", "-o", str(out)])
    return out.read_text(encoding="utf-8")


def _endpoint_json(old: Path, new: Path) -> dict:
    """``POST /api/compare?output=json``, driven through the real FastAPI route."""
    from fastapi.testclient import TestClient

    from web.app import app

    fmt = old.suffix.lstrip(".")
    with open(old, "rb") as start, open(new, "rb") as end:
        response = TestClient(app).post(
            f"/api/compare?format={fmt}&output=json",
            files={
                "start_file": (old.name, start, "application/octet-stream"),
                "end_file": (new.name, end, "application/octet-stream"),
            },
        )
    assert response.status_code == 200, response.text
    return response.json()


def _names(versions: dict) -> dict:
    """Each version's label, ordinal and source: the fields that name it. Its `bill` reading
    is the subject of tests/test_bill_identity.py; the surfaces are compared whole below."""
    return {side: {k: v[k] for k in ("label", "version_number", "source")} for side, v in versions.items()}


def _embedded_versions(html: str) -> dict:
    """``versions`` from the diff document a rendered report embeds."""
    embedded = html.split('<script type="application/json" id="diff-data">', 1)[1].split("</script>", 1)[0]
    return json.loads(embedded.replace("<\\/", "</"))["versions"]


def _endpoint_html_versions(old: Path, new: Path) -> dict:
    """``versions`` from ``POST /api/compare?output=html``, the report an upload opens."""
    from fastapi.testclient import TestClient

    from web.app import app

    fmt = old.suffix.lstrip(".")
    with open(old, "rb") as start, open(new, "rb") as end:
        response = TestClient(app).post(
            f"/api/compare?format={fmt}&output=html",
            files={
                "start_file": (old.name, start, "application/octet-stream"),
                "end_file": (new.name, end, "application/octet-stream"),
            },
        )
    assert response.status_code == 200, response.text
    return _embedded_versions(response.text)


@pytest.fixture(scope="module", params=["xml", "pdf"])
def unprefixed_pair(request, tmp_path_factory) -> tuple[Path, Path]:
    """The fixture pair copied under stems carrying no ``<n>_`` ordinal.

    The un-numbered case: a draft or a renamed upload, whose label must survive intact
    and whose ordinal is unknown on every surface. The numbered case is the corpus pair.
    """
    ext = request.param
    tmp = tmp_path_factory.mktemp(f"unprefixed-{ext}")
    old, new = tmp / f"reported-in-house.{ext}", tmp / f"engrossed-in-house.{ext}"
    shutil.copyfile(BILL_DIR / f"{V1_STEM}.{ext}", old)
    shutil.copyfile(BILL_DIR / f"{V2_STEM}.{ext}", new)
    return old, new


@pytest.fixture(scope="module", params=["xml", "pdf"])
def corpus_pair(request) -> tuple[Path, Path]:
    """The committed fixture pair under its real ``<n>_<label>`` names."""
    ext = request.param
    return BILL_DIR / f"{V1_STEM}.{ext}", BILL_DIR / f"{V2_STEM}.{ext}"


@pytest.mark.slow
def test_the_command_and_the_endpoint_return_the_same_document(tmp_path, unprefixed_pair):
    """Same two files in, the same canonical document out.

    This is the gate #693 is verified by, and reverting the routing in
    ``diff_bill.cmd_compare`` is the mutation that turns it red: the internal diff
    dictionary shares two top-level keys with the canonical document and none of its
    change fields.

    See the module docstring for why this compares parsed documents rather than bytes.
    """
    old, new = unprefixed_pair

    assert json.loads(_cli_json(tmp_path, old, new)) == _endpoint_json(old, new)


def _example_versions(monkeypatch, tmp_path: Path, fmt: str) -> dict:
    """``versions`` from the published-example renderer, run for this pair into a temp dir."""
    from scripts import render_examples

    spec = next(
        s
        for s in render_examples.EXAMPLES_TO_RENDER
        if s.bill_dir == BILL_DIR.name
        and fmt in s.formats
        and (s.v1_filename_stem, s.v2_filename_stem) == (V1_STEM, V2_STEM)
    )
    monkeypatch.setattr(render_examples, "EXAMPLES", tmp_path)
    return _embedded_versions(render_examples.RENDERERS[fmt](spec).read_text(encoding="utf-8"))


@pytest.mark.slow
def test_numbered_corpus_names_give_one_version_identity_on_every_surface(tmp_path, monkeypatch, corpus_pair):
    """The real ``<n>_<label>`` names: command, endpoint, uploaded report and published example agree.

    #692: the same pair headed itself three ways (the upload kept the ``1_`` prefix and
    every PDF surface but the examples dropped the ordinal), because six call sites each
    read the filename their own way. Whole-document equality between command and
    endpoint, ``versions`` included, is what the shared resolver buys; the expected
    identity is spelled out so the surfaces cannot agree on a wrong answer.
    """
    old, new = corpus_pair
    fmt = old.suffix.lstrip(".")
    cli = json.loads(_cli_json(tmp_path, old, new))
    endpoint = _endpoint_json(old, new)

    expected = {
        "v1": {"label": "reported-in-house", "version_number": 1, "source": fmt},
        "v2": {"label": "engrossed-in-house", "version_number": 2, "source": fmt},
    }
    assert _names(cli["versions"]) == expected
    assert cli == endpoint
    # Whole `versions`, each version's `bill` reading included, on the report surfaces too.
    assert _endpoint_html_versions(old, new) == cli["versions"]
    assert _example_versions(monkeypatch, tmp_path, fmt) == cli["versions"]


@pytest.mark.slow
def test_an_all_digit_upload_name_is_a_label_with_no_ordinal(tmp_path):
    """Uploads named ``2026.xml`` and ``2027.xml`` keep their labels and gain no ordinal.

    #756 review: the shared resolver read a stem with no ``_`` as all prefix, so the
    endpoint published ``version_number`` 2026 and headed the report
    "v2026: 2026 → v2027: 2027". Develop answered null here. The identity is spelled
    out, and the rendered line is checked, because both surfaces agreeing proves
    nothing when they share the rule that was wrong.
    """
    from fastapi.testclient import TestClient

    from web.app import app

    old, new = tmp_path / "2026.xml", tmp_path / "2027.xml"
    shutil.copyfile(BILL_DIR / f"{V1_STEM}.xml", old)
    shutil.copyfile(BILL_DIR / f"{V2_STEM}.xml", new)

    expected = {
        "v1": {"label": "2026", "version_number": None, "source": "xml"},
        "v2": {"label": "2027", "version_number": None, "source": "xml"},
    }
    assert _names(_endpoint_json(old, new)["versions"]) == expected
    assert _names(json.loads(_cli_json(tmp_path, old, new))["versions"]) == expected

    with open(old, "rb") as start, open(new, "rb") as end:
        response = TestClient(app).post(
            "/api/compare?format=xml&output=html",
            files={"start_file": (old.name, start, "text/xml"), "end_file": (new.name, end, "text/xml")},
        )
    assert response.status_code == 200, response.text
    versions_line = response.text.split('<div class="versions">', 1)[1].split("</div>", 1)[0]
    assert versions_line.startswith("2026 &rarr; 2027"), versions_line


@pytest.mark.slow
def test_the_command_output_validates_against_the_published_schema(tmp_path, unprefixed_pair):
    """The parity test says the two agree; this says what they agree on is the contract."""
    jsonschema = pytest.importorskip("jsonschema")

    old, new = unprefixed_pair
    jsonschema.validate(json.loads(_cli_json(tmp_path, old, new)), json.loads(SCHEMA.read_text()))


# ---------- A declined document: the same message on both surfaces ----------

DECLINED_DIR = FIXTURES_DIR / "115-hr-5895"


def _endpoint_decline(old: Path, new: Path, output: str) -> str:
    """The 422 ``detail`` ``POST /api/compare`` returns when it declines the pair."""
    from fastapi.testclient import TestClient

    from web.app import app

    with open(old, "rb") as start, open(new, "rb") as end:
        response = TestClient(app).post(
            f"/api/compare?format=pdf&output={output}",
            files={
                "start_file": (old.name, start, "application/pdf"),
                "end_file": (new.name, end, "application/pdf"),
            },
        )
    assert response.status_code == 422, response.text
    return response.json()["detail"]


@pytest.mark.slow
@pytest.mark.parametrize("fmt", ["html", "json"])
def test_the_command_declines_an_enrolled_print_with_the_endpoints_message(tmp_path, fmt):
    """`./diff_pdf.py` on a declined document: the endpoint's message, a decline exit status.

    Run as a real process, because the exit status is the contract a script reads and
    only the process boundary shows it: a test of ``main()``'s return value stays green
    while the wrapper drops it. Exit 3 is neither success (0), an unexpected failure (1,
    which a traceback gives) nor a usage error (2, argparse). The message is compared to
    the endpoint's 422 ``detail`` for the same pair, so the two surfaces cannot drift.
    """
    old, new = DECLINED_DIR / "1_reported-in-house.pdf", DECLINED_DIR / "5_enrolled-bill.pdf"
    out = tmp_path / f"report.{fmt}"
    result = subprocess.run(
        [sys.executable, str(ROOT / "diff_pdf.py"), str(old), str(new), "--format", fmt, "-o", str(out)],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 3, result.stderr
    assert result.returncode not in (0, 1, 2)
    assert "Traceback" not in result.stderr
    assert result.stderr.strip() == _endpoint_decline(old, new, fmt)
    assert result.stdout == ""
    assert not out.exists()


def _exit_status(argv: list[str]) -> object:
    """What ``main()`` hands the process: its ``SystemExit`` code, else what escaped it."""
    try:
        diff_pdf_main(argv)
    except SystemExit as exc:
        return exc.code
    except Exception as exc:
        return exc
    return 0


@pytest.mark.parametrize("to_file", [True, False], ids=["to-file", "to-stdout"])
@pytest.mark.parametrize("fmt", ["html", "json"])
def test_any_declined_document_is_reported_verbatim_with_the_decline_status(
    tmp_path, monkeypatch, capsys, fmt, to_file
):
    """Whatever the engine declines, and with whatever message, the command passes it on.

    The enrolled print is one decline among several (an image-only scan is another), so
    the command must not key on one file or one wording: the compare step here declines
    two placeholder files with a message no real decline uses. Without ``-o`` stdout is
    the report (``./diff_pdf.py a.pdf b.pdf > report.html``), so nothing may land there.
    """
    import deltatrack.compare.pdf as pdf_compare

    message = "A made-up decline: \u00a7 7 of this document cannot be compared."

    def decline(*_args, **_kwargs):
        raise pdf_compare.UnsupportedLayoutError(message)

    monkeypatch.setattr(pdf_compare, "_extract_and_diff", decline)
    old, new, out = tmp_path / "old.pdf", tmp_path / "new.pdf", tmp_path / f"report.{fmt}"
    old.write_bytes(b"%PDF-1.4")
    new.write_bytes(b"%PDF-1.4")
    argv = [str(old), str(new), "--format", fmt, *(["-o", str(out)] if to_file else [])]

    status = _exit_status(argv)
    captured = capsys.readouterr()

    assert status == 3, repr(status)
    assert captured.err.strip() == message
    assert captured.out == ""
    assert not out.exists()


@pytest.mark.parametrize("crash", [RuntimeError, ValueError, FileNotFoundError])
def test_a_crash_in_the_compare_step_is_not_reported_as_a_decline(tmp_path, monkeypatch, capsys, crash):
    """The other direction: a failure that is not a decline must not exit 3.

    ``UnsupportedLayoutError`` is a ``ValueError``, so a handler widened to that, or to
    ``Exception``, would tell a script "declined" about a crash it should see as one; a
    missing or unreadable input (``OSError``) is a crash too, not a decline.
    """
    import deltatrack.compare.pdf as pdf_compare

    message = "A made-up crash inside the compare step."
    raised = crash(message)

    def fail(*_args, **_kwargs):
        raise raised

    monkeypatch.setattr(pdf_compare, "_extract_and_diff", fail)
    old, new, out = tmp_path / "old.pdf", tmp_path / "new.pdf", tmp_path / "report.html"
    old.write_bytes(b"%PDF-1.4")
    new.write_bytes(b"%PDF-1.4")

    status = _exit_status([str(old), str(new), "-o", str(out)])
    captured = capsys.readouterr()

    assert status is raised, repr(status)
    assert message not in captured.err
    assert not out.exists()


def test_the_help_documents_the_decline_exit_status():
    """``--help`` names exit status 3 for a declined document; whitespace is normalised
    because argparse rewraps the epilog to the terminal width."""
    text = " ".join(diff_pdf_parser().format_help().split())

    assert re.search(r"\b3\b[^,.;]*\bdeclin", text), text
