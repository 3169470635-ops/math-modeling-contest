#!/usr/bin/env python3
"""Read-only DOCX structural checks; not a proof of layout or model correctness."""
import argparse
import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path
import xml.etree.ElementTree as ET

NS = {
    'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'm': 'http://schemas.openxmlformats.org/officeDocument/2006/math',
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
}

W = f"{{{NS['w']}}}"


def unconverted_math(text):
    return bool(re.search(
        r'\$[^$\n]+\$|\[公式\s*[:：]|\\(?:frac|sum|begin|operatorname|leq|geq)\b', text
    ))


def _text(paragraph):
    return ''.join(node.text or '' for node in paragraph.findall('.//w:t', NS))


def _on_off(node):
    if node is None:
        return False
    return node.get(f'{W}val', '1').lower() not in {'0', 'false', 'off', 'no'}


def _dominant_run_format(paragraph):
    candidates = []
    for run in paragraph.findall('./w:r', NS):
        visible = ''.join(node.text or '' for node in run.findall('.//w:t', NS))
        if not visible.strip():
            continue
        rpr = run.find('./w:rPr', NS)
        fonts = rpr.find('./w:rFonts', NS) if rpr is not None else None
        size = rpr.find('./w:sz', NS) if rpr is not None else None
        signature = (
            fonts.get(f'{W}ascii') if fonts is not None else None,
            fonts.get(f'{W}hAnsi') if fonts is not None else None,
            fonts.get(f'{W}eastAsia') if fonts is not None else None,
            size.get(f'{W}val') if size is not None else None,
            _on_off(rpr.find('./w:b', NS)) if rpr is not None else False,
        )
        candidates.append((len(visible.strip()), signature))
    return max(candidates, default=(0, None), key=lambda item: item[0])[1]


def _paragraph_layout_signature(paragraph):
    ppr = paragraph.find('./w:pPr', NS)
    if ppr is None:
        return (None, (), (), None)
    style = ppr.find('./w:pStyle', NS)
    indent = ppr.find('./w:ind', NS)
    spacing = ppr.find('./w:spacing', NS)
    align = ppr.find('./w:jc', NS)
    return (
        style.get(f'{W}val') if style is not None else None,
        tuple(sorted(indent.attrib.items())) if indent is not None else (),
        tuple(sorted(spacing.attrib.items())) if spacing is not None else (),
        align.get(f'{W}val') if align is not None else None,
    )


def find_body_style_outliers(root, min_text_chars=20, max_body_gap=6):
    """Find local direct-format anomalies without treating them as proof of an error."""
    paragraphs = []
    for index, paragraph in enumerate(root.findall('./w:body/w:p', NS), 1):
        visible = _text(paragraph).strip()
        if len(visible) < min_text_chars:
            continue
        paragraphs.append({
            'index': index,
            'text': visible,
            'layout': _paragraph_layout_signature(paragraph),
            'format': _dominant_run_format(paragraph),
        })

    by_layout = {}
    for paragraph in paragraphs:
        by_layout.setdefault(paragraph['layout'], []).append(paragraph)

    outliers = []
    for group in by_layout.values():
        for offset in range(1, len(group) - 1):
            previous = group[offset - 1]
            current = group[offset]
            following = group[offset + 1]
            if current['index'] - previous['index'] > max_body_gap:
                continue
            if following['index'] - current['index'] > max_body_gap:
                continue
            if previous['format'] == following['format'] and current['format'] != previous['format']:
                outliers.append({
                    'paragraph': current['index'],
                    'snippet': current['text'][:80],
                    'observed': current['format'],
                    'neighbor_format': previous['format'],
                })
    return outliers


def find_caption_order_anomalies(root):
    groups = {"figure": [], "table": []}
    patterns = [
        re.compile(r"^\s*(图|表)\s*(\d+)(?=\s|[：:])"),
        re.compile(r"^\s*(Figure|Table)\s+(\d+)(?=\s|[：:])", re.IGNORECASE),
    ]
    for index, paragraph in enumerate(root.findall('./w:body/w:p', NS), 1):
        visible = _text(paragraph).strip()
        for pattern in patterns:
            match = pattern.match(visible)
            if not match:
                continue
            label = match.group(1).casefold()
            kind = "figure" if label in {"图", "figure"} else "table"
            groups[kind].append({"paragraph": index, "number": int(match.group(2)), "text": visible[:80]})
            break

    anomalies = []
    for kind, captions in groups.items():
        numbers = [item["number"] for item in captions]
        expected = list(range(1, len(numbers) + 1))
        if numbers and numbers != expected:
            anomalies.append({"kind": kind, "numbers": numbers, "expected": expected, "captions": captions})
    return anomalies


def inspect_docx(
    path,
    min_chars=0,
    min_equations=0,
    min_images=0,
    style_audit=False,
    fail_on_style_outliers=False,
    caption_audit=False,
    fail_on_caption_order=False,
):
    issues = []
    warnings = []
    metrics = {
        'characters': 0,
        'equations': 0,
        'images': 0,
        'tables': 0,
        'body_style_outliers': 0,
        'caption_order_anomalies': 0,
    }
    try:
        with zipfile.ZipFile(path) as archive:
            bad_member = archive.testzip()
            if bad_member:
                raise ValueError(f'Corrupt ZIP member: {bad_member}')
            names = set(archive.namelist())
            root = ET.fromstring(archive.read('word/document.xml'))
            texts = [''.join(p.itertext()) for p in root.findall('.//w:p', NS)]
            metrics['characters'] = len(''.join(texts).strip())
            metrics['equations'] = len(root.findall('.//m:oMath', NS))
            metrics['tables'] = len(root.findall('.//w:tbl', NS))
            blips = root.findall('.//a:blip', NS)
            metrics['images'] = len(blips)
            if not metrics['characters'] and not blips:
                issues.append('Document is empty')
            for index, paragraph in enumerate(root.findall('.//w:p', NS), 1):
                visible = ''.join(t.text or '' for t in paragraph.findall('.//w:t', NS))
                if unconverted_math(visible):
                    issues.append(f'Paragraph {index}: possible unconverted math or formula placeholder')
            if style_audit or fail_on_style_outliers:
                outliers = find_body_style_outliers(root)
                metrics['body_style_outliers'] = len(outliers)
                for item in outliers:
                    message = (
                        f"Body paragraph {item['paragraph']}: direct font/size formatting differs from "
                        f"matching neighboring body paragraphs: {item['snippet']}"
                    )
                    (issues if fail_on_style_outliers else warnings).append(message)
            if caption_audit or fail_on_caption_order:
                anomalies = find_caption_order_anomalies(root)
                metrics['caption_order_anomalies'] = len(anomalies)
                for item in anomalies:
                    label = 'Figure' if item['kind'] == 'figure' else 'Table'
                    message = (
                        f"{label} captions are not sequential in body order: "
                        f"observed {item['numbers']}, expected {item['expected']}"
                    )
                    (issues if fail_on_caption_order else warnings).append(message)
            rels = {}
            rel_path = 'word/_rels/document.xml.rels'
            if rel_path in names:
                rels = {node.attrib['Id']: node.attrib for node in ET.fromstring(archive.read(rel_path))}
            for blip in blips:
                rid = blip.get(f"{{{NS['r']}}}embed")
                if not rid:
                    issues.append('Externally linked image must be embedded for portable delivery')
                    continue
                relationship = rels.get(rid)
                if not relationship:
                    issues.append(f'Missing image relationship: {rid}')
                    continue
                target = relationship['Target']
                member = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('word', target))
                if relationship.get('TargetMode') == 'External' or member not in names:
                    issues.append(f'Missing or external image data: {target}')
                elif not archive.read(member):
                    issues.append(f'Empty image data: {target}')
    except (OSError, zipfile.BadZipFile, KeyError, ET.ParseError, ValueError) as exc:
        issues.append(f'Cannot inspect DOCX: {exc}')

    for key, minimum in [('characters', min_chars), ('equations', min_equations), ('images', min_images)]:
        if minimum < 0:
            issues.append(f'{key} minimum must be nonnegative')
        elif metrics[key] < minimum:
            issues.append(f'{key}: {metrics[key]} below requested minimum {minimum}')
    return {
        'status': 'fail' if issues else 'static_checks_passed',
        'file': str(Path(path).resolve()),
        'metrics': metrics,
        'issues': issues,
        'warnings': warnings,
        'not_checked': [
            'visual layout and pagination on every page',
            'numerical correctness and source provenance',
            'citation authenticity',
            'font correctness when neighboring paragraphs do not share one stable direct format',
            'caption-reference correctness beyond detected caption order',
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('docx', help='Explicit DOCX path; no project-specific defaults')
    parser.add_argument('--min-chars', type=int, default=0)
    parser.add_argument('--min-equations', type=int, default=0)
    parser.add_argument('--min-images', type=int, default=0)
    parser.add_argument(
        '--style-audit', action='store_true',
        help='Report local body-paragraph direct font/size outliers as warnings',
    )
    parser.add_argument(
        '--fail-on-style-outliers', action='store_true',
        help='Promote detected local body style outliers to failures; implies --style-audit',
    )
    parser.add_argument(
        '--caption-audit', action='store_true',
        help='Report nonsequential numbered figure/table captions as warnings',
    )
    parser.add_argument(
        '--fail-on-caption-order', action='store_true',
        help='Promote nonsequential numbered captions to failures; implies --caption-audit',
    )
    parser.add_argument('--json', action='store_true', dest='as_json')
    args = parser.parse_args()
    report = inspect_docx(
        args.docx,
        args.min_chars,
        args.min_equations,
        args.min_images,
        style_audit=args.style_audit,
        fail_on_style_outliers=args.fail_on_style_outliers,
        caption_audit=args.caption_audit,
        fail_on_caption_order=args.fail_on_caption_order,
    )
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"STATIC CHECKS: {report['status']}")
        for key, count in report['metrics'].items():
            print(f'  {key}: {count}')
        for issue in report['issues']:
            print(f'  FAIL: {issue}')
        for warning in report['warnings']:
            print(f'  WARN: {warning}')
        print('Still required: ' + '; '.join(report['not_checked']))
    return 1 if report['issues'] else 0


if __name__ == '__main__':
    sys.exit(main())
