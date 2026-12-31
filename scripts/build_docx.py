#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Markdown to DOCX builder with OMML equations, three-line tables with captions."""
import sys
if sys.stdout.encoding != 'utf-8' and hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
import argparse, re, os
from functools import lru_cache
from pathlib import Path

LOCAL_DEPS = Path(__file__).resolve().parents[1] / '.deps'
if LOCAL_DEPS.is_dir():
    sys.path.insert(0, str(LOCAL_DEPS))

# Dependencies
for pkg, mod in [("python-docx","docx"),("latex2mathml","latex2mathml.converter"),("mathml2omml","mathml2omml"),("lxml","lxml"),("markdown-it-py","markdown_it")]:
    try: __import__(mod)
    except ImportError:
        print(f"[ERROR] Missing: {pkg}"); sys.exit(1)

from docx import Document
from docx.shared import Pt, Cm, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from latex2mathml.converter import convert as l2m_convert
from mathml2omml import convert as m2o
from lxml import etree
from markdown_it import MarkdownIt

MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"

class BuildError(ValueError):
    """A source defect that must not produce a deliverable."""


@lru_cache(maxsize=1)
def office_math_transform():
    """Prefer the local Word converter when available; do not redistribute it."""
    override = os.environ.get('MATH_MODELING_OMML_XSL')
    candidates = [Path(override)] if override else []
    if not override:
        for variable in ('ProgramFiles', 'ProgramFiles(x86)'):
            base = os.environ.get(variable)
            if base:
                for relative in ('Microsoft Office/root/Office16', 'Microsoft Office/Office16'):
                    candidates.append(Path(base) / relative / 'MML2OMML.XSL')
    for candidate in candidates:
        if candidate.is_file():
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            return etree.XSLT(etree.parse(str(candidate), parser), access_control=etree.XSLTAccessControl.DENY_ALL)
    if override:
        raise BuildError(f'MATH_MODELING_OMML_XSL does not exist: {override}')
    return None

# ── OMML Pipeline ────────────────────────────────────────────
def latex_to_omml(latex):
    latex = latex.strip()
    if not latex: return ""
    try:
        mathml = l2m_convert(latex)
        transform = office_math_transform()
        if transform is not None:
            return str(transform(etree.fromstring(mathml.encode('utf-8'))))
        return m2o(mathml)
    except Exception as e:
        print(f"  [WARN] LaTeX->OMML: {latex[:50]}... ({e})")
        return ""

def inject_omml(para, omml_xml):
    if not omml_xml: return False
    try:
        omml_xml = omml_xml.replace("<m:oMath>", f'<m:oMath xmlns:m="{MATH_NS}">')
        element = etree.fromstring(omml_xml.encode("utf-8"))
        # Converters sometimes leave unknown LaTeX commands as visible math text.
        for text in element.iter(f"{{{MATH_NS}}}t"):
            if re.search(r'\\[A-Za-z]+', text.text or ''):
                raise BuildError(f"Unconverted command in OMML: {text.text}")
        para._p.append(element)
        return True
    except Exception as e:
        print(f"  [WARN] OMML inject: {e}")
        return False

def add_equation(paragraph, latex):
    omml = latex_to_omml(latex)
    if not omml or not inject_omml(paragraph, omml):
        raise BuildError(f"Equation conversion failed: {latex}")

# ── Markdown cleanup ─────────────────────────────────────────
def clean_md_text(text, strip=True):
    """Remove Markdown syntax that should not appear in the final DOCX text."""
    text = str(text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = text.replace("\\*", "*").replace("\\_", "_").replace("\\`", "`")
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s*>\s*", "", text)
    text = re.sub(r"^\s*[-*+]\s+", "", text)
    text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)
    text = re.sub(r"(?<!\w)(\*|_)([^*_]+)\1(?!\w)", r"\2", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip() if strip else text

def add_markdown_runs(paragraph, text, size=12):
    """Add cleaned text while preserving simple bold markdown."""
    text = str(text)
    pos = 0
    pattern = re.compile(r"(\*\*|__)(.+?)\1")
    for m in pattern.finditer(text):
        before = clean_md_text(text[pos:m.start()], strip=False)
        if before:
            r = paragraph.add_run(before)
            set_font(r, size)
        bold_text = clean_md_text(m.group(2))
        if bold_text:
            r = paragraph.add_run(bold_text)
            set_font(r, size, bold=True)
        pos = m.end()
    rest = clean_md_text(text[pos:], strip=False)
    if rest:
        r = paragraph.add_run(rest)
        set_font(r, size)

def count_substantive_chars(text):
    """Approximate paper substance, excluding Markdown/code scaffolding."""
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"\$\$.*?\$\$", "", text, flags=re.DOTALL)
    text = re.sub(r"\|[-:\s|]+\|?", "", text)
    text = clean_md_text(text)
    return len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))

# ── Three-line Table ─────────────────────────────────────────
def _add_table_cell_text(cell, text):
    """Add text to a table cell, converting $...$ inline formulas to OMML."""
    INLINE_EQ = re.compile(r"\$(.+?)\$")
    segments = INLINE_EQ.split(str(text))
    
    # Clear cell
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    
    for k, seg in enumerate(segments):
        if k % 2 == 1:
            # Equation segment - convert to OMML
            add_equation(p, seg)
        else:
            # Text segment
            cleaned = clean_md_text(seg)
            if cleaned:
                r = p.add_run(cleaned)
                r.font.name = "Times New Roman"
                r._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
                r.font.size = Pt(9)

def add_three_line_table(doc, headers, rows, caption_text=None):
    """CUMCM three-line table with optional caption."""
    if caption_text:
        cap = doc.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        cap.paragraph_format.keep_with_next = True
        r = cap.add_run(clean_md_text(caption_text))
        r.font.name = "Times New Roman"
        r._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
        r.font.size = Pt(10)
        r.font.bold = True

    table = doc.add_table(rows=len(rows)+1, cols=len(headers))
    table.alignment = WD_ALIGN_PARAGRAPH.CENTER
    table.autofit = True
    for row in table.rows:
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))

    # Borders: top+bottom thick, no vertical
    tbl = table._tbl
    tblPr = tbl.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tblPr")
    if tblPr is None:
        tblPr = OxmlElement("w:tblPr"); tbl.insert(0, tblPr)
    borders = OxmlElement("w:tblBorders")
    for tag, val, sz in [("top","single","12"),("bottom","single","12"),
                          ("left","none","0"),("right","none","0"),
                          ("insideH","none","0"),("insideV","none","0")]:
        e = OxmlElement(f"w:{tag}"); e.set(qn("w:val"),val); e.set(qn("w:sz"),sz)
        e.set(qn("w:space"),"0"); e.set(qn("w:color"),"000000"); borders.append(e)
    tblPr.append(borders)

    # Header row - with inline formula support
    for j, h in enumerate(headers):
        cell = table.rows[0].cells[j]
        _add_table_cell_text(cell, h)
        # Make header bold
        for run in cell.paragraphs[0].runs:
            run.font.bold = True
        # Thin bottom border on header cells
        tcPr = cell._tc.get_or_add_tcPr()
        tcBorders = OxmlElement("w:tcBorders")
        be = OxmlElement("w:bottom"); be.set(qn("w:val"),"single")
        be.set(qn("w:sz"),"4"); be.set(qn("w:color"),"000000")
        tcBorders.append(be); tcPr.append(tcBorders)

    # Data rows - with inline formula support
    for i, row in enumerate(rows):
        for j, val in enumerate(row):
            cell = table.rows[i+1].cells[j]
            _add_table_cell_text(cell, str(val))

    doc.add_paragraph()  # spacing after table
    return table

# ── Markdown Table Parser ────────────────────────────────────
def parse_md_table(lines, idx):
    """Parse Markdown table. Returns (headers, rows, next_idx) or (None,None,idx)."""
    if idx >= len(lines):
        return None, None, idx
    tokens = MarkdownIt("commonmark").enable("table").parse("\n".join(lines[idx:]))
    if not tokens or tokens[0].type != "table_open":
        return None, None, idx
    end = idx + tokens[0].map[1]
    rows, row = [], None
    for token in tokens[1:]:
        if token.type == "table_close":
            break
        if token.type == "tr_open":
            row = []
        elif token.type == "inline" and row is not None:
            row.append(token.content)
        elif token.type == "tr_close":
            rows.append(row)
            row = None
    return rows[0], rows[1:], end

# ── Font helper ──────────────────────────────────────────────
def set_font(run, size=12, bold=False, cn="宋体", en="Times New Roman"):
    run.font.name = en; run._element.rPr.rFonts.set(qn("w:eastAsia"), cn)
    run.font.size = Pt(size); run.font.bold = bold

# ── Main Builder ─────────────────────────────────────────────
def build_paper(md_path, output_path, min_chars=0):
    with open(md_path, "r", encoding="utf-8") as f:
        raw = f.read()
    lines = raw.split("\n")
    source_chars = count_substantive_chars(raw)
    if not raw.strip():
        raise BuildError("Markdown source is empty")
    if min_chars < 0:
        raise BuildError("min_chars must be nonnegative")
    if source_chars < min_chars:
        raise BuildError(f"Substantive characters {source_chars} below requested minimum {min_chars}")
    base_dir = Path(md_path).resolve().parent

    doc = Document()
    for s in doc.sections:
        s.top_margin = Cm(2.54); s.bottom_margin = Cm(2.54)
        s.left_margin = Cm(3.18); s.right_margin = Cm(3.18)

    i = 0; eq_ok = tbl_n = fig_n = 0
    INLINE_EQ = re.compile(r"\$(.+?)\$")
    in_code_block = False

    while i < len(lines):
        line = lines[i].strip()

        # Code fence - skip fenced code content entirely.
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            i += 1
            continue
        if in_code_block:
            i += 1
            continue

        # Skip empty
        if not line: i += 1; continue

        # Horizontal rule / separator - skip silently
        if line.strip() in ("---", "***", "___"):
            i += 1; continue

        # Leave table captions for the table branch; do not emit them twice.
        if re.match(r"(?:\*\*)?表\s*\d+\s*", line):
            next_line = i + 1
            while next_line < len(lines) and not lines[next_line].strip():
                next_line += 1
            headers, _, _ = parse_md_table(lines, next_line)
            if headers is not None:
                i += 1
                continue

        # Heading
        if line.startswith("## "):
            p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.keep_with_next = True
            r = p.add_run(clean_md_text(line[3:])); set_font(r, 14, True, "黑体"); i += 1; continue
        if line.startswith("### "):
            p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.keep_with_next = True
            r = p.add_run(clean_md_text(line[4:])); set_font(r, 12, True, "黑体"); i += 1; continue
        if line.startswith("#### "):
            p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.keep_with_next = True
            r = p.add_run(clean_md_text(line[5:])); set_font(r, 12, True, "宋体"); i += 1; continue
        if line.startswith("# "):
            p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_before = Pt(40)
            r = p.add_run(clean_md_text(line[2:])); set_font(r, 18, True, "黑体"); i += 1; continue

        # Table
        if "|" in line and i+1 < len(lines) and re.match(r"^[\|\s\-:]+$", lines[i+1].strip()):
            # Check for caption in preceding non-empty line
            caption = None
            j = i - 1
            while j >= 0 and not lines[j].strip(): j -= 1
            if j >= 0:
                prev = lines[j].strip()
                cm = re.match(r"(?:\*\*)?表\s*(\d+)\s*[：:\s]?\s*(.+?)(?:\*\*)?$", prev)
                if cm:
                    caption = f"表{cm.group(1)} {clean_md_text(cm.group(2))}"
                    # Remove caption line from output (already consumed)
                    lines[j] = ""

            headers, rows, next_i = parse_md_table(lines, i)
            if headers is not None:
                tbl_n += 1
                if caption is None:
                    caption = f"表{tbl_n}"
                add_three_line_table(doc, headers, rows, caption)
                i = next_i; continue

        # Display equation: $$...$$ (single or multi-line)
        if line.startswith("$$"):
            if len(line) > 4 and line.endswith("$$"):
                # Single-line $$...$$
                latex = line[2:-2].strip()
            else:
                # Multi-line $$ block
                latex_lines = []
                j = i + 1
                while j < len(lines) and not lines[j].strip() == "$$":
                    latex_lines.append(lines[j])
                    j += 1
                if j == len(lines):
                    raise BuildError("Unclosed display equation")
                latex = "\n".join(latex_lines).strip()
                i = j  # skip to closing $$
            p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            add_equation(p, latex)
            eq_ok += 1
            i += 1; continue

        # FIGURE: [FIGURE: path | caption]
        fm = re.fullmatch(r"\[FIGURE:\s*(.+?)\s*\|\s*(.+?)\]", line)
        standard_image = re.fullmatch(r"!\[([^\]]*)\]\((.+)\)", line)
        if standard_image:
            line = f"[FIGURE: {standard_image.group(2)} | {standard_image.group(1)}]"
            fm = re.fullmatch(r"\[FIGURE:\s*(.+?)\s*\|\s*(.*?)\]", line)
        if fm:
            fname = Path(fm.group(1).strip()); cap_text = clean_md_text(fm.group(2))
            if not fname.is_absolute():
                fname = base_dir / fname
            if fname.is_file():
                fig_n += 1
                p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.keep_with_next = True
                try:
                    r = p.add_run(); r.add_picture(str(fname), width=Inches(5.0))
                    cap = doc.add_paragraph(); cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    rc = cap.add_run(cap_text); set_font(rc, 10)
                    print(f"  [FIG-{fig_n}] {os.path.basename(fname)}")
                except Exception as e:
                    raise BuildError(f"Image failed: {fname} - {e}") from e
            else:
                raise BuildError(f"Image not found: {fname}")
            i += 1; continue

        # Regular paragraph - process **bold** and $inline$ equations
        p = doc.add_paragraph()
        p.paragraph_format.first_line_indent = Pt(24)
        p.paragraph_format.line_spacing = 1.5

        # First, process inline equations: split by $...$
        eq_segments = INLINE_EQ.split(line)
        for k, seg in enumerate(eq_segments):
            if k % 2 == 1:
                # Equation segment
                add_equation(p, seg)
                eq_ok += 1
            else:
                add_markdown_runs(p, seg, 12)
        i += 1

    if in_code_block:
        raise BuildError("Unclosed code fence")
    # Length is descriptive unless the caller explicitly supplies a minimum.
    all_text = " ".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
    chars = len(all_text)
    print(f"\n[CHECK] Total chars: {chars} | source substance: {source_chars}")
    # Save only a complete build; a failed conversion must not replace an older file.
    import tempfile
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(suffix=".docx", dir=output.parent)
    os.close(fd)
    try:
        doc.save(temporary)
        os.replace(temporary, output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print(f"[DONE] {output_path}")
    print(f"  Equations: {eq_ok} OK")
    print(f"  Tables: {tbl_n} | Figures: {fig_n}")
    print("  Structural build complete. Render and inspect all pages before delivery.")
    return output_path

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("markdown"); ap.add_argument("output")
    ap.add_argument("--min-chars", type=int, default=0, help="Explicit project minimum; no universal floor")
    args = ap.parse_args()
    try:
        build_paper(args.markdown, args.output, args.min_chars)
    except (BuildError, OSError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
