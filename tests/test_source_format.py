"""Protect the core sources from whole-file line-ending churn."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOM = b"\xef\xbb\xbf"
PKG = ROOT / "il2cpp"


def test_launcher_keeps_its_bom_and_crlf_contract():
    launcher = (ROOT / "il2csharp.py").read_bytes()

    assert launcher.startswith(BOM)
    assert launcher.count(b"\r\n") == launcher.count(b"\n")


def test_package_sources_are_lf_without_bom():
    sources = sorted(PKG.rglob("*.py"))
    assert len(sources) > 30

    total = 0
    for path in sources:
        data = path.read_bytes()
        assert not data.startswith(BOM), path
        assert data.count(b"\r") == 0, path
        total += data.count(b"\n")

    # the two monoliths were ~18k lines between them; the package keeps them
    assert total > 17_000


def test_tests_tools_and_docs_are_lf_without_bom():
    """The same contract OUTSIDE the package.

    `.gitattributes` pins `*.py` and `*.md` to LF, so a worktree byte that
    disagrees with it is churn some tool wrote, not content: round 8's
    `Add-Content` put one CR into a doc, and round 9 found a test file
    rewritten CRLF in the worktree (normalized in the same session). The
    package gate above cannot see these trees, so a whole-file line-ending
    flip there would stay invisible until someone diffed it by hand.
    """
    groups = ((ROOT / "tests", "*.py"),
              (ROOT / "tools", "*.py"),
              (ROOT / "docs", "*.md"))
    for root, pattern in groups:
        files = sorted(root.rglob(pattern))
        assert len(files) > 20, (str(root), len(files))
        for path in files:
            data = path.read_bytes()
            assert not data.startswith(BOM), path
            assert data.count(b"\r") == 0, path
