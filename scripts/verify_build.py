#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pre-flight check for paper build. Run before build_docx.py to catch issues early."""

import sys, os, re, argparse
from pathlib import Path

LOCAL_DEPS = Path(__file__).resolve().parents[1] / '.deps'
if LOCAL_DEPS.is_dir():
    sys.path.insert(0, str(LOCAL_DEPS))

def check_encoding():
    """Verify stdout can handle UTF-8."""
    sys.stdout.reconfigure(encoding="utf-8")
    return True, "UTF-8 stdout configured"

def check_dependencies():
    """Check all required Python packages."""
    deps = {
        "docx": "python-docx",
        "latex2mathml.converter": "latex2mathml",
        "mathml2omml": "mathml2omml",
        "lxml": "lxml",
        "markdown_it": "markdown-it-py",
    }
    missing = []
    for mod, pkg in deps.items():
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        return False, f"Missing packages: {', '.join(missing)}\n  Install: pip install {' '.join(missing)}"
    return True, "All dependencies installed"

def check_markdown(path, min_chars=0):
    """Validate markdown file exists, is UTF-8, and has minimum content."""
    if not os.path.isfile(path):
        return False, f"File not found: {path}"
    
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
    except (OSError, UnicodeDecodeError):
        return False, f"File is not UTF-8 encoded: {path}"
    
    if not content.strip():
        return False, "File is empty"
    
    from build_docx import count_substantive_chars
    substance = count_substantive_chars(content)
    if min_chars < 0:
        return False, "Requested minimum cannot be negative"
    if substance < min_chars:
        return False, f"Substantive characters {substance} below requested minimum {min_chars}"
    return True, f"OK ({substance} substantive characters)"


def check_images(md_path):
    """Check [FIGURE:] references point to existing files."""
    base_dir = os.path.dirname(os.path.abspath(md_path))
    
    with open(md_path, "r", encoding="utf-8") as f:
        content = f.read()
    
    figures = re.findall(r"\[FIGURE:\s*(.+?)\s*\|", content)
    figures.extend(re.findall(r"^!\[[^\]]*\]\((.+)\)\s*$", content, re.MULTILINE))
    missing = []
    for fig in figures:
        # Try relative to base_dir, then absolute
        if not os.path.isfile(os.path.join(base_dir, fig)):
            missing.append(fig)
    
    if missing:
        return False, f"Missing images: {', '.join(missing)}"
    return True, f"All {len(figures)} figures found"

def check_formulas(md_path):
    """Quick check for common LaTeX issues in the markdown."""
    with open(md_path, "r", encoding="utf-8") as f:
        content = f.read()
    
    issues = []
    
    # Check for unclosed $$
    opens = len(re.findall(r"(?<!\$)\$\$(?!\$)", content))
    if opens % 2 != 0:
        return False, f"Unclosed $$ display math ({opens} occurrences)"
    
    # Check for raw aligned that would fail
    aligned_count = content.count(r"\begin{aligned}")
    if aligned_count > 0:
        issues.append(f"Found {aligned_count} aligned environments; verify converted OMML visually")
    
    if issues:
        return True, "Minor notes: " + "; ".join(issues)
    return True, "No formula issues detected"

def main():
    ap = argparse.ArgumentParser(description="Pre-flight check for paper build")
    ap.add_argument("markdown", help="Path to markdown paper")
    ap.add_argument("--strict", action="store_true", help="Fail on warnings")
    ap.add_argument("--min-chars", type=int, default=0, help="Explicit project minimum; default is no floor")
    args = ap.parse_args()
    
    print("=" * 60)
    print("  PRE-FLIGHT CHECK - Paper Build Verification")
    print("=" * 60)
    
    checks = [
        ("Encoding", check_encoding),
        ("Dependencies", check_dependencies),
        ("Markdown file", lambda: check_markdown(args.markdown, args.min_chars)),
        ("Images", lambda: check_images(args.markdown)),
        ("Formulas", lambda: check_formulas(args.markdown)),
    ]
    
    passed = 0
    failed = 0
    for name, check_fn in checks:
        try:
            ok, msg = check_fn()
        except Exception as exc:
            ok, msg = False, f"Check could not run: {exc}"
        if args.strict and ok and ('warnings:' in msg or 'Minor notes:' in msg):
            ok = False
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {name}: {msg}")
        if ok:
            passed += 1
        else:
            failed += 1
    
    print("-" * 60)
    if failed == 0:
        print(f"  PRE-FLIGHT CHECKS PASSED ({passed}/{len(checks)}). Build and render QA still required.")
        print(f"  Run: python scripts/build_docx.py {args.markdown} output/paper.docx")
        return 0
    else:
        print(f"  {failed} CHECK(S) FAILED. Fix issues above before building.")
        return 1

if __name__ == "__main__":
    sys.exit(main())
