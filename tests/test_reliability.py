"""Regression tests for data preservation and fail-closed delivery tools."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / 'scripts'))
import build_docx as builder
import check_data
import final_vfy
import quality_gate as gates
import verify_build
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt
from openpyxl import Workbook
from PIL import Image


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.md = self.root / 'paper.md'
        self.out = self.root / 'paper.docx'

    def build(self, text, **kwargs):
        self.md.write_text(text, encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            return builder.build_paper(self.md, self.out, **kwargs)

    def cli(self, script, *args):
        return subprocess.run(
            [sys.executable, str(SKILL / 'scripts' / script), *map(str, args)],
            cwd=self.root, capture_output=True, text=True, encoding='utf-8', errors='replace',
        )

    def test_strict_preflight_accepts_short_english_section_and_units(self):
        self.md.write_text('## Methods\nA 2 m² plate at 20 °C.', encoding='utf-8')
        result = self.cli('verify_build.py', self.md, '--strict')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('pages', result.stdout)

    def test_table_empty_middle_and_edges(self):
        self.build('| a | b | c |\n| --- | --- | --- |\n| A | | C |\n| | B | |\n| | | |')
        values = [[c.text for c in row.cells] for row in Document(self.out).tables[0].rows]
        self.assertEqual(values, [['a', 'b', 'c'], ['A', '', 'C'], ['', 'B', ''], ['', '', '']])

    def test_table_blank_header(self):
        self.build('| a | | c |\n| --- | --- | --- |\n| A | B | C |')
        self.assertEqual([c.text for c in Document(self.out).tables[0].rows[0].cells], ['a', '', 'c'])

    def test_table_escaped_separator(self):
        _, rows, _ = builder.parse_md_table(['a | b', '--- | ---', r'A\|B | C'], 0)
        self.assertEqual(rows, [['A|B', 'C']])

    def test_table_without_outer_pipes(self):
        self.build('a | b | c\n--- | --- | ---\nA | | C')
        self.assertEqual([c.text for c in Document(self.out).tables[0].rows[1].cells], ['A', '', 'C'])

    def test_caption_appears_once(self):
        self.build('表1 Results\n\n| a | b |\n| --- | --- |\n| 1 | 2 |')
        doc = Document(self.out)
        self.assertEqual(sum(p.text == '表1 Results' for p in doc.paragraphs), 1)

    def test_numbering_and_spaces_are_preserved(self):
        self.build('1. Read **the data** carefully.\n2. Verify the result.')
        self.assertEqual([p.text for p in Document(self.out).paragraphs],
                         ['1. Read the data carefully.', '2. Verify the result.'])

    def test_headings_stay_with_following_content(self):
        self.build('# Title\n## Section\n### Detail\nContent.')
        self.assertTrue(all(p.paragraph_format.keep_with_next for p in Document(self.out).paragraphs[:3]))

    def test_native_display_inline_and_table_equations(self):
        self.build('Inline $x_i^2$.\n\n$$\\frac{1}{2}$$\n\n| $a$ | b |\n| --- | --- |\n| $x+y$ | 2 |')
        report = final_vfy.inspect_docx(self.out, min_equations=4)
        self.assertFalse(report['issues'], report)
        self.assertEqual(report['metrics']['equations'], 4)

    def test_accent_formula_with_local_word_converter(self):
        if builder.office_math_transform() is None:
            self.skipTest('Local Microsoft Word MathML converter not available')
        self.build(r'$$\widetilde\epsilon_{i,t}=\frac{1}{2}$$')
        self.assertFalse(final_vfy.inspect_docx(self.out, min_equations=1)['issues'])

    def test_portable_converter_fallback(self):
        with patch.object(builder, 'office_math_transform', return_value=None):
            self.build(r'$$\frac{1}{2}$$')
        self.assertFalse(final_vfy.inspect_docx(self.out, min_equations=1)['issues'])

    def test_conversion_failure_never_overwrites_existing_output(self):
        for source in ['$$x$$', 'Value $x$.', '| a |\n| --- |\n| $x$ |']:
            with self.subTest(source=source):
                self.out.write_bytes(b'original output')
                with patch.object(builder, 'latex_to_omml', return_value=''):
                    with self.assertRaises(builder.BuildError):
                        self.build(source)
                self.assertEqual(self.out.read_bytes(), b'original output')

    def test_omml_injection_failure_is_fatal(self):
        for source in ['$$x$$', 'Value $x$.', '| a |\n| --- |\n| $x$ |']:
            with self.subTest(source=source), patch.object(builder, 'inject_omml', return_value=False):
                with self.assertRaises(builder.BuildError):
                    self.build(source)
                self.assertFalse(self.out.exists())

    def test_unclosed_display_formula_cli_fails(self):
        self.md.write_text('$$\nx+1', encoding='utf-8')
        result = self.cli('build_docx.py', self.md, self.out)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.out.exists())

    def test_actual_malformed_and_unknown_latex_cli_fail(self):
        for source in [r'$$\frac{1}{$$', r'$$\nonsensecommand{x}$$', r'Value $\nonsensecommand{x}$.']:
            with self.subTest(source=source):
                self.md.write_text(source, encoding='utf-8')
                result = self.cli('build_docx.py', self.md, self.out)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertFalse(self.out.exists())

    def test_missing_image_cli_fails(self):
        self.md.write_text('[FIGURE: missing.png | Missing]', encoding='utf-8')
        self.assertNotEqual(self.cli('build_docx.py', self.md, self.out).returncode, 0)
        self.assertFalse(self.out.exists())

    def test_relative_images_resolve_against_markdown(self):
        Image.new('RGB', (16, 16), 'white').save(self.root / 'figure.png')
        for source in ['[FIGURE: figure.png | Figure 1]', '![Figure 1](figure.png)']:
            with self.subTest(source=source):
                self.build(source)
                self.assertEqual(len(Document(self.out).inline_shapes), 1)

    def test_invalid_image_preserves_output(self):
        (self.root / 'invalid.png').write_bytes(b'not an image')
        self.out.write_bytes(b'original')
        with self.assertRaises(builder.BuildError):
            self.build('[FIGURE: invalid.png | Bad]')
        self.assertEqual(self.out.read_bytes(), b'original')

    def test_short_complete_artifact_has_no_universal_floor(self):
        self.build('# A short report\n\nOne verified result.')
        self.assertTrue(self.out.is_file())
        self.assertTrue(verify_build.check_markdown(self.md)[0])

    def test_explicit_length_failure_sets_nonzero_exit(self):
        self.md.write_text('Short.', encoding='utf-8')
        result = self.cli('build_docx.py', self.md, self.out, '--min-chars', 100)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.out.exists())
        self.assertFalse(verify_build.check_markdown(self.md, 100)[0])

    def test_empty_source_fails(self):
        with self.assertRaises(builder.BuildError):
            self.build(' \n ')

    def test_preflight_missing_source_fails(self):
        self.assertNotEqual(self.cli('verify_build.py', self.md).returncode, 0)

    def test_preflight_unclosed_math_fails(self):
        self.md.write_text('$$\nx+1', encoding='utf-8')
        self.assertFalse(verify_build.check_formulas(self.md)[0])

    def test_missing_and_empty_numerical_output_fail(self):
        path = self.root / 'result.txt'
        self.assertFalse(gates.gate_numerical_sanity(path)[0])
        path.write_text('', encoding='utf-8')
        self.assertFalse(gates.gate_numerical_sanity(path)[0])

    def test_nonfinite_numerical_output_fails(self):
        path = self.root / 'result.txt'
        for text in ['profit=nan', 'profit=inf', 'profit=1e300']:
            path.write_text(text, encoding='utf-8')
            self.assertFalse(gates.gate_numerical_sanity(path)[0])
        path.write_text('profit=42.5', encoding='utf-8')
        self.assertTrue(gates.gate_numerical_sanity(path)[0])

    def test_missing_model_evidence_fails(self):
        with patch.object(gates, 'WORKSPACE', self.root):
            self.assertFalse(gates.gate_consistency(2)[0])
            self.assertFalse(gates.gate_verify_pairing('model_1_build')[0])
            models = self.root / 'src' / 'models'
            models.mkdir(parents=True)
            self.assertFalse(gates.gate_verify_pairing('model_1_build')[0])
            (models / 'problem1_model.py').write_text('AREA = 20\n', encoding='utf-8')
            self.assertFalse(gates.gate_consistency(2)[0])

    def test_unknown_gate_and_missing_dependency_fail(self):
        self.assertFalse(gates.run_gate('typo', SimpleNamespace()))
        with patch.object(gates, '_HAS_GATE_CONTRACTS', False):
            for gate in ['g2_poc', 'g4_stale', 'g6_audit', 'contracts', 'propagate']:
                self.assertFalse(gates.run_gate(gate, SimpleNamespace()))

    def test_registered_docx_commands_actually_run(self):
        for gate in ['depth', 'formula', 'figure_ctx', 'model_formulation', 'integrity', 'table_formula']:
            with self.subTest(gate=gate):
                result = self.cli('quality_gate.py', gate, '--docx-path', self.out)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_enhanced_gate_commands_actually_run(self):
        for gate in ['g2_poc', 'g4_stale']:
            result = self.cli('quality_gate.py', '--workspace', self.root, gate)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_all_verify_does_not_skip_missing_report(self):
        result = self.cli('quality_gate.py', '--workspace', self.root, 'all', '--stage', 'model_1_verify')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_invalid_render_image_fails(self):
        (self.root / 'page-1.png').write_bytes(b'not PNG')
        self.assertFalse(gates.gate_render_qa(self.root)[0])

    def test_page_limit_only_when_explicit(self):
        for i in range(31):
            Image.new('RGB', (2, 2), 'white').save(self.root / f'page-{i+1}.png')
        self.assertTrue(gates.gate_render_qa(self.root)[0])
        self.assertFalse(gates.gate_render_qa(self.root, max_pages=30)[0])

    def test_final_verifier_has_no_project_specific_requirements(self):
        self.build('An independently verified short report.')
        report = json.loads(self.cli('final_vfy.py', self.out, '--json').stdout)
        self.assertEqual(report['status'], 'static_checks_passed')
        self.assertTrue(report['not_checked'])

    def test_final_verifier_missing_and_invalid_files_fail(self):
        self.assertEqual(self.cli('final_vfy.py', self.out).returncode, 1)
        self.out.write_bytes(b'not DOCX')
        self.assertEqual(self.cli('final_vfy.py', self.out).returncode, 1)

    def test_body_style_audit_finds_outlier_across_heading(self):
        doc = Document()

        def add_body(text, formatted=True):
            paragraph = doc.add_paragraph()
            run = paragraph.add_run(text)
            if formatted:
                run.font.name = 'Times New Roman'
                run._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '宋体')
                run.font.size = Pt(10.5)
            return run

        add_body('第一段正文用于建立稳定的直接字体格式参照，文字长度足以进入检查范围。')
        add_body('第二段正文故意缺少直接字体格式，用来模拟工单漏修的真实情况。', formatted=False)
        doc.add_heading('中间标题', level=2)
        add_body('第三段正文与第一段格式相同，即使中间存在标题也应识别第二段异常。')
        doc.save(self.out)

        report = final_vfy.inspect_docx(self.out, style_audit=True)
        self.assertEqual(report['metrics']['body_style_outliers'], 1, report)
        self.assertFalse(report['issues'], report)
        self.assertEqual(len(report['warnings']), 1)

        failed = self.cli('final_vfy.py', self.out, '--fail-on-style-outliers', '--json')
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertEqual(json.loads(failed.stdout)['metrics']['body_style_outliers'], 1)

    def test_body_style_audit_passes_after_format_is_repaired(self):
        doc = Document()
        for text in [
            '第一段正文用于建立统一的直接字体格式，文字长度足以进入检查范围。',
            '第二段正文已经应用相同的直接字体格式，因此不应再被判定为异常。',
            '第三段正文继续采用相同格式，为局部一致性检查提供后向参照。',
        ]:
            run = doc.add_paragraph().add_run(text)
            run.font.name = 'Times New Roman'
            run._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '宋体')
            run.font.size = Pt(10.5)
        doc.save(self.out)

        report = final_vfy.inspect_docx(self.out, style_audit=True)
        self.assertEqual(report['metrics']['body_style_outliers'], 0, report)
        self.assertFalse(report['warnings'], report)

    def test_caption_audit_detects_nonsequential_body_order(self):
        doc = Document()
        for caption in ['表1  输入数据', '表3  中间结果', '表2  最终结果',
                        '图1  总体流程', '图2  结果比较']:
            doc.add_paragraph(caption)
        doc.save(self.out)

        report = final_vfy.inspect_docx(self.out, caption_audit=True)
        self.assertEqual(report['metrics']['caption_order_anomalies'], 1, report)
        self.assertEqual(len(report['warnings']), 1)
        failed = self.cli('final_vfy.py', self.out, '--fail-on-caption-order', '--json')
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)

    def test_caption_audit_accepts_sequential_figures_and_tables(self):
        doc = Document()
        for caption in ['表1  输入数据', '表2  最终结果',
                        '图1  总体流程', '图2  结果比较']:
            doc.add_paragraph(caption)
        doc.save(self.out)
        report = final_vfy.inspect_docx(self.out, caption_audit=True)
        self.assertEqual(report['metrics']['caption_order_anomalies'], 0, report)
        self.assertFalse(report['warnings'], report)

    def test_raw_table_formula_split_across_runs_fails(self):
        doc = Document()
        p = doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
        p.add_run('$x')
        p.add_run('+y$')
        doc.save(self.out)
        self.assertFalse(gates.gate_table_formula(self.out)[0])
        self.assertTrue(final_vfy.inspect_docx(self.out)['issues'])

    def test_native_formula_presence_does_not_require_legacy_headings(self):
        self.build('$$x+y=1$$')
        self.assertTrue(gates.gate_formula_presence(self.out)[0])
        self.assertTrue(gates.gate_table_formula(self.out)[0])

    def test_broken_embedded_image_link_fails(self):
        Image.new('RGB', (16, 16), 'white').save(self.root / 'figure.png')
        self.build('![Figure](figure.png)')
        broken = self.root / 'broken.docx'
        with zipfile.ZipFile(self.out) as source, zipfile.ZipFile(broken, 'w') as target:
            for name in source.namelist():
                if not name.startswith('word/media/'):
                    target.writestr(name, source.read(name))
        self.assertTrue(final_vfy.inspect_docx(broken)['issues'])

    def test_data_csv_preserves_zero_and_reports_columns(self):
        path = self.root / 'data.csv'
        path.write_text('a,b,c\n0,,4\n', encoding='utf-8')
        report = check_data.inspect_data(path, ['a', 'b'])
        self.assertFalse(report['issues'])
        self.assertEqual(report['sheets']['data']['data_rows'], 1)
        self.assertTrue(check_data.inspect_data(path, ['missing'])['issues'])

    def test_data_missing_empty_and_nonfinite_fail(self):
        path = self.root / 'data.csv'
        self.assertTrue(check_data.inspect_data(path)['issues'])
        for content in ['', 'a,b\n', 'a,b\n1,inf\n', 'a,b\n1,#DIV/0!\n']:
            path.write_text(content, encoding='utf-8')
            self.assertTrue(check_data.inspect_data(path)['issues'])

    def test_data_checks_all_xlsx_sheets(self):
        path = self.root / 'data.xlsx'
        book = Workbook()
        book.active.title = '2024'
        book.active.append(['crop', 'area'])
        book.active.append(['A', 5])
        book.create_sheet('2025')
        book.save(path)
        report = check_data.inspect_data(path)
        self.assertEqual(set(report['sheets']), {'2024', '2025'})
        self.assertTrue(report['issues'])
        book['2025'].append(['crop', 'area'])
        book['2025'].append(['B', '#REF!'])
        book.save(path)
        self.assertTrue(check_data.inspect_data(path)['issues'])


if __name__ == '__main__':
    unittest.main()
