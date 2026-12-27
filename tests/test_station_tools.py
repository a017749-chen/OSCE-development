"""The builder produces a station the validator passes, and the validator catches
the problems it claims to catch."""
import copy

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))


import build_station  # noqa: E402
import osce_rules  # noqa: E402
import validate_station  # noqa: E402

RULES = osce_rules.load()
EXAMPLE = build_station.load_station(REPO / "examples" / "example_station.yaml")
EXAMPLE_NARRATIVE = build_station.load_station(REPO / "examples" / "example_narrative_station.yaml")


class StationToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def build(self, station, name="station.docx"):
        path = Path(self.tmp.name) / name
        build_station.build(station, RULES, REPO / "templates").save(str(path))
        return path

    def results(self, path):
        report = validate_station.validate(path, RULES)
        return {check: (status, detail) for status, check, detail in report.results}, report

    def test_the_example_builds_and_passes_every_check(self):
        results, report = self.results(self.build(EXAMPLE))
        failed = {k: v for k, v in results.items() if v[0] in ("FAIL", "WARN")}
        self.assertEqual(failed, {})
        self.assertEqual(report.station_type, "explanation")

    def test_communication_and_explanation_need_no_teach_back(self):
        import docx

        for kind in ("communication", "explanation"):
            with self.subTest(kind=kind):
                station = copy.deepcopy(EXAMPLE)
                station["station_type"] = kind
                path = self.build(station, kind + ".docx")
                self.assertNotRegex(docx.Document(path)._element.xml, r"(?i)teach[- ]?back|回述|複述")
                results, report = self.results(path)
                self.assertEqual(report.station_type, kind)
                self.assertNotIn("Teach-back", results)
                self.assertFalse([k for k, (status, _) in results.items() if status in ("FAIL", "WARN")])

    def test_score_total_follows_the_item_count(self):
        station = copy.deepcopy(EXAMPLE)
        station["checklist"] = station["checklist"][:10]
        results, _ = self.results(self.build(station))
        self.assertEqual(results["滿分＝N×2"], ("PASS", "20 分"))

    def test_the_builder_refuses_content_that_breaks_a_hard_rule(self):
        cases = {
            "sign": lambda s: s.update(sign="一" * 31),
            "tasks": lambda s: s["candidate"].update(tasks=["甲", "乙", "丙", "丁"]),
            "questions": lambda s: [row.update(question=True) for row in s["sp"]["dialogue"]],
            "stars": lambda s: [item.pop("star", None) for item in s["checklist"]],
            "differentials": lambda s: s["examiner"].update(differentials=["一", "二"]),
        }
        for name, spoil in cases.items():
            station = copy.deepcopy(EXAMPLE)
            spoil(station)
            with self.subTest(name), self.assertRaises(build_station.StationError):
                build_station.build(station, RULES, REPO / "templates")

    def test_the_builder_never_overwrites(self):
        target = Path(self.tmp.name) / "existing.docx"
        target.write_bytes(b"hand-edited")
        code = build_station.main([str(REPO / "examples" / "example_station.yaml"), "-o", str(target)])
        self.assertEqual(code, 2)
        self.assertEqual(target.read_bytes(), b"hand-edited")

    def test_the_validator_catches_what_it_claims_to(self):
        import docx
        from docx.oxml.ns import qn
        from docx.shared import Pt

        path = self.build(EXAMPLE)
        document = docx.Document(str(path))
        # Too many SP questions, wrong total, shrunken sign, borders stripped, PS 5.1 residue.
        dialogue = document.tables[-2]
        for row in dialogue.rows[1:]:
            row.cells[2].text = "那怎麼辦？"
        for p in document.paragraphs:
            if p.text.startswith("滿分"):
                p.runs[0].text = "滿分：30 分"
        document.tables[0].rows[0].cells[0].paragraphs[0].runs[0].font.size = Pt(36)
        border = document.tables[1]._tbl.tblPr.find(qn("w:tblBorders"))
        document.tables[1]._tbl.tblPr.remove(border)
        document.add_paragraph("血壓 120/80u3000mmHg")
        broken = Path(self.tmp.name) / "broken.docx"
        document.save(str(broken))

        results, report = self.results(broken)
        self.assertTrue(report.failed)
        self.assertEqual(results["對白表提問列 ≤2"][0], "FAIL")
        self.assertEqual(results["滿分＝N×2"][0], "FAIL")
        self.assertEqual(results["告示牌站次號 48pt"][0], "FAIL")
        self.assertEqual(results["表格有框線"][0], "FAIL")
        self.assertEqual(results["無殘留 Unicode 逸出字面"][0], "FAIL")

    def test_the_dialogue_header_follows_the_official_template_per_station_type(self):
        station = copy.deepcopy(EXAMPLE)
        station["station_type"] = "history"
        document = build_station.build(station, RULES, REPO / "templates")
        header = document.tables[-2].rows[0].cells[2].text
        self.assertEqual(header, RULES["station_types"]["history"]["dialogue_third_column"])

    def test_the_narrative_example_builds_and_passes_every_check(self):
        results, report = self.results(self.build(EXAMPLE_NARRATIVE, name="narrative.docx"))
        failed = {k: v for k, v in results.items() if v[0] in ("FAIL", "WARN")}
        self.assertEqual(failed, {})
        self.assertEqual(report.station_type, "communication")
        self.assertEqual(results["條列式評分表"][0], "SKIP")
        self.assertEqual(results["敘事評量向度完整"][0], "PASS")
        self.assertEqual(results["敘事評量滿分 12 分"][0], "PASS")
        self.assertEqual(results["質性反思與教學回饋表"][0], "PASS")
        self.assertEqual(results["表格有框線"][0], "PASS")

    def test_the_builder_refuses_invalid_narrative_station(self):
        cases = {
            "missing_narrative_block": lambda s: s.pop("narrative", None),
            "missing_dimension": lambda s: s["narrative"].pop("全心傾聽與病患故事探索", None),
            "missing_anchor_level": lambda s: s["narrative"]["同理共鳴與處境再現"].pop(4, None) or s["narrative"]["同理共鳴與處境再現"].pop("4", None),
            "unknown_rubric_mode": lambda s: s.update(rubric="invalid_mode"),
        }
        for name, spoil in cases.items():
            station = copy.deepcopy(EXAMPLE_NARRATIVE)
            spoil(station)
            with self.subTest(name), self.assertRaises(build_station.StationError):
                build_station.build(station, RULES, REPO / "templates")

    def test_the_builder_refuses_malformed_narrative_anchors(self):
        dim = "同理共鳴與處境再現"

        def set_anchor(level, value):
            def spoil(s):
                anchors = s["narrative"][dim]
                key = level if level in anchors else int(level)
                anchors[key] = value
            return spoil

        def duplicate(s):
            anchors = s["narrative"][dim]
            first = next(iter(anchors.values()))
            for key in list(anchors):
                anchors[key] = first

        cases = {
            "empty_anchor": set_anchor("3", ""),
            "whitespace_only_anchor": set_anchor("2", "　 \n\t "),
            "too_short_anchor": set_anchor("1", "未達"),
            "none_anchor": set_anchor("4", None),
            "number_anchor": set_anchor("4", 12345678901),
            "list_anchor": set_anchor("4", ["能辨識病人的情緒暗號並回應"]),
            "same_text_at_every_level": duplicate,
            "extra_level": lambda s: s["narrative"][dim].update({"5": "超出四級評分的額外錨點文字內容"}),
            "anchors_not_a_mapping": lambda s: s["narrative"].update({dim: "4 3 2 1 都寫在同一行的錨點"}),
        }
        for name, spoil in cases.items():
            station = copy.deepcopy(EXAMPLE_NARRATIVE)
            spoil(station)
            with self.subTest(name), self.assertRaises(build_station.StationError):
                build_station.build(station, RULES, REPO / "templates")

    def test_anchor_minimum_comes_from_rules(self):
        self.assertIsInstance(RULES["narrative"]["anchor_min_chars"], int)
        station = copy.deepcopy(EXAMPLE_NARRATIVE)
        shortest = min(len("".join(str(v).split()))
                       for dim in RULES["narrative"]["scored_dimensions"]
                       for v in station["narrative"][dim["name"]].values())
        self.assertGreaterEqual(shortest, RULES["narrative"]["anchor_min_chars"],
                                "the shipped example must pass its own rule")

    def test_narrative_builder_accepts_integer_and_string_keys(self):
        station = copy.deepcopy(EXAMPLE_NARRATIVE)
        for dim in RULES["narrative"]["scored_dimensions"]:
            station["narrative"][dim["name"]] = {
                int(k): v for k, v in station["narrative"][dim["name"]].items()
            }
        results, report = self.results(self.build(station, name="narrative_int_keys.docx"))
        self.assertFalse(report.failed)
        self.assertEqual(results["敘事評量向度完整"][0], "PASS")

    def test_the_validator_catches_narrative_flaws(self):
        import docx
        path = self.build(EXAMPLE_NARRATIVE, name="narrative_to_break.docx")

        # Flaw 1: stated total score is 16 instead of 12
        document = docx.Document(str(path))
        for p in document.paragraphs:
            if "滿分" in p.text:
                p.text = p.text.replace("12", "16")
        broken_score = Path(self.tmp.name) / "broken_score.docx"
        document.save(str(broken_score))
        results, _ = self.results(broken_score)
        self.assertEqual(results["敘事評量滿分 12 分"][0], "FAIL")

        # Flaw 2: missing qualitative feedback table
        document = docx.Document(str(path))
        for t in list(document.tables):
            if any("關鍵互動觀察紀錄" in c.text for r in t.rows for c in r.cells):
                t._tbl.getparent().remove(t._tbl)
        broken_feedback = Path(self.tmp.name) / "broken_feedback.docx"
        document.save(str(broken_feedback))
        results, _ = self.results(broken_feedback)
        self.assertEqual(results["質性反思與教學回饋表"][0], "FAIL")


if __name__ == "__main__":
    unittest.main()
