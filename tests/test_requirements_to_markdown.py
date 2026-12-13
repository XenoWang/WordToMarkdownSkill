"""Acceptance examples for PRD V0.1. Only temporary source documents are converted."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import escape
from zipfile import ZIP_STORED, ZipFile

from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw
from reportlab.pdfgen.canvas import Canvas

PROJECT = Path(__file__).resolve().parents[1]
SKILL = PROJECT / ".agents/skills/requirements-to-markdown"
ENTRY = SKILL / "scripts/convert.py"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def lines(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")


def section(text, level=1):
    return (f'<w:p><w:pPr><w:outlineLvl w:val="{level-1}"/></w:pPr>'
            f'<w:r><w:t>{escape(text)}</w:t></w:r></w:p>')


def paragraph(text):
    return f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def word(path, body, extra=None):
    # A stored source permits testing multi-MB body content without large fixtures in the repository.
    namespaces = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                  'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                  'xmlns:o="urn:schemas-microsoft-com:office:office"')
    with ZipFile(path, "w", compression=ZIP_STORED) as archive:
        archive.writestr("word/document.xml", f"<w:document {namespaces}><w:body>{body}</w:body></w:document>")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)


def workbook_bytes():
    book = Workbook()
    sheet = book.active
    sheet.title = "费用"
    sheet.append(["编号", "费率", "计算", "未缓存"])
    sheet.append([12, 0.125, "=4+5", "=3+8"])
    sheet["A2"].number_format = "0000"
    sheet["B2"].number_format = "0.0%"
    second = book.create_sheet("隐藏基数")
    second.sheet_state = "hidden"
    second["B3"] = "排除内部账号"
    initial = io.BytesIO()
    book.save(initial)
    output = io.BytesIO()
    with ZipFile(initial) as original, ZipFile(output, "w") as archive:
        for name in original.namelist():
            data = original.read(name)
            if name == "xl/worksheets/sheet1.xml":
                data = data.replace(b"<f>4+5</f><v></v>", b"<f>4+5</f><v>9</v>")
            archive.writestr(name, data)
    return output.getvalue()


class ProjectCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = self.root / "原件"
        self.raw.mkdir()
        self.dest = self.root / "snapshot"

    def invoke(self, *args, expect=0):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ENTRY), *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8", timeout=300)
        self.assertEqual(result.returncode, expect, result.stderr[-2000:] + result.stdout[-400:])
        return result.stderr if expect else json.loads(result.stdout)

    def convert(self):
        return self.invoke("convert", self.raw, "--out", self.dest, "--no-office", "--no-ocr")

    def item(self, code, folder=None):
        folder = folder or self.dest
        items = read(folder / "manifest.json")["items"]
        selected = [item for item in items if item["code"] == code]
        self.assertEqual(len(selected), 1, [i["code"] for i in items])
        return (folder / "standalone" / (selected[0]["id"] + ".md")).read_text(encoding="utf-8")

    def test_reference_row_scope_and_parent_rule(self):
        doc = Document()
        doc.add_heading("1 订单管理", 1)
        doc.add_paragraph("本章所有操作仅管理员可用。")
        doc.add_heading("REQ-201 新建", 2)
        doc.add_paragraph("提示创建成功。")
        doc.add_heading("REQ-202 导出", 2)
        doc.add_paragraph("退款成功率详见第 8 章。")
        doc.add_heading("第 8 章 数据口径", 1)
        table = doc.add_table(rows=0, cols=2)
        for fields in [("指标", "分母"), ("退款成功率", "有效申请号去重"), ("支付率", "全部支付单")]:
            cells = table.add_row().cells
            for cell, value in zip(cells, fields):
                cell.text = value
        doc.add_paragraph("注：排除测试单，分母为零显示 —。")
        doc.save(self.raw / "订单FS.docx")
        self.convert()
        create, export = self.item("REQ-201"), self.item("REQ-202")
        self.assertIn("仅管理员可用", create)
        self.assertIn("仅管理员可用", export)
        self.assertIn("有效申请号去重", export)
        self.assertIn("分母为零显示 —", export)
        self.assertNotIn("全部支付单", export)
        self.assertNotIn("有效申请号去重", create)

    def test_unaccepted_changes_resolved_comment_and_anchor(self):
        body = section("REQ-3 审批") + """
        <w:p><w:r><w:t>期限为</w:t></w:r>
        <w:commentRangeStart w:id="8"/>
        <w:del w:id="12" w:author="产品"><w:r><w:delText>10天</w:delText></w:r></w:del>
        <w:commentRangeEnd w:id="8"/><w:r><w:commentReference w:id="8"/></w:r>
        <w:ins w:id="13" w:author="评审"><w:r><w:t>5天</w:t></w:r></w:ins></w:p>
        <w:p><w:del w:id="14"><w:r><w:delText>仅管理员审批</w:delText></w:r></w:del></w:p>"""
        word(self.raw / "FS.docx", body, {
            "word/settings.xml": '<settings><trackRevisions val="false"/></settings>',
            "word/comments.xml": """<comments><comment id="8" author="甲"><p paraId="AA"><r><t>能否缩短</t></r></p></comment>
            <comment id="9" author="乙"><p paraId="BB"><r><t>建议3天</t></r></p></comment></comments>""",
            "word/commentsExtended.xml": '<extra><item paraId="AA" done="1"/><item paraId="BB" paraIdParent="AA"/></extra>'})
        self.convert()
        text = self.item("REQ-3")
        for expected in ("期限为10天", "期限为5天", "已解决", "能否缩短", "回复 8", "建议3天", "拟删除", "仅管理员审批"):
            self.assertIn(expected, text)
        self.assertNotIn("期限为10天5天", text)
        blocks = lines(self.dest / "blocks.jsonl")
        annotated = next(b for b in blocks if b.get("notes"))
        self.assertEqual(annotated["notes"][0]["quote"], "10天")

    def test_embedded_sheet_cache_format_and_hidden(self):
        body = section("REQ-9 导出") + '<w:p><w:r><w:object><o:OLEObject r:id="book"/></w:object></w:r></w:p>'
        word(self.raw / "FS.docx", body, {
            "word/_rels/document.xml.rels": '<Relationships><Relationship Id="book" Target="embeddings/fee.xlsx"/></Relationships>',
            "word/embeddings/fee.xlsx": workbook_bytes()})
        self.convert()
        contents = "\n".join(b["text"] for b in lines(self.dest / "sources.jsonl"))
        for value in ("隐藏基数", "hidden", "排除内部账号", "0012", "12.5%", "=4+5 ⟶ 9", "=3+8 ⟶ 缓存缺失"):
            self.assertIn(value, contents)
        self.assertNotIn("排除内部账号", self.item("REQ-9"))

    def test_priority_and_scoped_override(self):
        for role, days in (("FS", 5), ("PRD", 10)):
            word(self.raw / (role + ".docx"), section("REQ-77 审批") + paragraph(f"审批时限：{days} 天"))
        self.convert()
        self.assertIn("采用口径　5 天", self.item("REQ-77"))
        cfg = read(self.dest / "config.json")
        cfg["source_priority"] = [["PRD"], ["FS"], ["Figma"]]
        save(self.root / "cfg.json", cfg)
        other = self.root / "new"
        self.invoke("compose", self.dest, "--config", self.root / "cfg.json", "--out", other)
        self.assertIn("采用口径　10 天", self.item("REQ-77", other))
        self.assertIn("5 天", self.item("REQ-77", other))

    def test_isolate_prds_and_keep_unsupported_files_visible(self):
        for name, marker in (("A-PRD", "仅A"), ("B-PRD", "仅B"), ("FS", "归属未知")):
            word(self.raw / (name + ".docx"), section("REQ-1 新建") + paragraph(marker))
        (self.raw / "旧需求.doc").write_bytes(b"legacy")
        self.convert()
        texts = [f.read_text(encoding="utf-8") for f in (self.dest / "standalone").glob("*.md")]
        self.assertEqual(len(texts), 2)
        self.assertTrue(all(("仅A" in t) != ("仅B" in t) for t in texts))
        self.assertTrue(all("归属未知" not in t for t in texts))
        self.assertIn("不支持的格式", (self.dest / "verification.md").read_text(encoding="utf-8"))

    def test_native_and_image_pdf_regions(self):
        picture = self.root / "flow.png"
        Image.new("RGB", (280, 100), "gray").save(picture)
        pdf = Canvas(str(self.raw / "FS.pdf"))
        pdf.drawString(60, 710, "REQ-8 Refund workflow")
        pdf.drawImage(str(picture), 45, 450)
        pdf.showPage()
        pdf.drawImage(str(picture), 25, 10)
        pdf.save()
        self.convert()
        blocks = lines(self.dest / "sources.jsonl")
        self.assertIn("REQ-8 Refund workflow", [b["text"] for b in blocks])
        images = [b for b in blocks if b["kind"] == "image"]
        self.assertEqual(len(images), 2)
        for b in images:
            self.assertTrue((self.dest / b["assets"][0]).is_file())
            self.assertIn("区域", b["at"])

    def test_links_and_observations_are_scoped_to_the_work_item(self):
        url = "https://www.figma.com/design/Example?node-id=1-2"
        word(self.raw / "FS.docx", section("REQ-6 审批") + paragraph("见原型 " + url))
        self.convert()
        config = read(self.dest / "config.json")
        origin = next(b for b in lines(self.dest / "blocks.jsonl") if url in b["text"])
        config["observations"] = [
            {"source": origin["id"], "kind": "figma", "url": url, "evidence": "原型 A 到 B",
             "text": "驳回后出现原因输入框", "observed_at": "2026-12-12", "complete": True},
            {"source": origin["id"], "kind": "figma-comment", "url": url, "evidence": "示例评论",
             "text": "建议去掉弹框", "observed_at": "2026-12-12"}]
        save(self.root / "data.json", config)
        other = self.root / "observed"
        self.invoke("compose", self.dest, "--config", self.root / "data.json", "--out", other)
        self.assertIn("驳回后出现原因输入框", self.item("REQ-6", other))
        self.assertIn("Figma 评论（旁证）", self.item("REQ-6", other))
        self.assertNotIn("待确认 · Figma 交互", self.item("REQ-6", other))

    def test_megabyte_overlap_and_attention_budget(self):
        boundary = "若是周末则顺延至下一个工作日。"
        terms = "原文起点。" + ("甲方核对单据。" * 52000) + boundary + ("乙方按时确认。" * 52000) + "原文末尾。"
        path = self.raw / "FS.docx"
        word(path, section("REQ-4 规则") + paragraph(terms) + section("REQ-5 其他") + paragraph("另一个工作项。"))
        self.assertGreater(path.stat().st_size, 2_000_000)
        self.convert()
        queue = self.root / "queue"
        self.invoke("review", self.dest, "--out", queue, "--shallow", "10000", "--deep", "4200", "--overlap", "128")
        work = next(i for i in read(self.dest / "manifest.json")["items"] if i["code"] == "REQ-4")
        target = "standalone/" + work["id"] + ".md"
        expected = next(b for b in lines(self.dest / "sources.jsonl") if b["text"].startswith("原文起点"))["id"]
        fragments, prior = [], None
        for row in lines(queue / "queue.jsonl"):
            if row["file"] != target:
                continue
            file = queue / "packets" / (row["packet"] + ".json")
            self.assertLessEqual(file.stat().st_size, {"shallow": 10000, "deep": 4200}[row["tier"]])
            packet = read(file)
            for unit in packet["core"]:
                if unit["id"] != expected:
                    continue
                self.assertEqual(row["tier"], "shallow")
                if prior is not None and unit is packet["core"][0]:
                    self.assertTrue(packet["context_only_before"])
                    self.assertTrue(prior.endswith(packet["context_only_before"]))
                    self.assertLessEqual(len(packet["context_only_before"].encode("utf-8")), 128)
                prior = unit["source"]
                fragments.append(prior)
            self.assertNotIn("另一个工作项", json.dumps(packet, ensure_ascii=False))
        self.assertGreater(len(fragments), 100)
        self.assertEqual("".join(fragments), terms)

    def test_high_similarity_critical_change_and_low_similarity(self):
        rule = "仅管理员可用。金额≥500元时复核。" + "普通说明。" * 60
        word(self.raw / "FS.docx", section("REQ-100 退款") + paragraph(rule) + paragraph("全部申请按提交日统计。"))
        self.convert()
        file = next((self.dest / "standalone").glob("*.md"))
        modified = file.read_text(encoding="utf-8").replace("≥500", "&gt;500").replace("全部申请按提交日统计。", "失败时发邮件。" * 60)
        file.write_text(modified, encoding="utf-8")
        queue = self.root / "queue"
        self.invoke("review", self.dest, "--out", queue)
        records = [read(p) for p in (queue / "packets").glob("*.json")]
        units = [(packet["tier"], u) for packet in records if packet["file"].startswith("standalone/") for u in packet["core"]]
        tier, critical = next((tier, u) for tier, u in units if "≥500" in u["source"])
        self.assertGreater(critical["score"], .96)
        self.assertEqual(tier, "deep")
        self.assertIn("关键字符或目标差异", critical["risk"])
        tier, low = next((tier, u) for tier, u in units if "全部申请" in u["source"])
        self.assertLess(low["score"], .96)
        self.assertEqual(tier, "deep")
        result = self.invoke("report", self.dest, "--queue", queue, "--out", self.root / "report")
        self.assertEqual(result["conversion"], "FAIL")
        self.assertGreater(result["counts"]["PENDING"], 0)

    def test_stale_duplicate_missing_receipts_and_escalation(self):
        word(self.raw / "FS.docx", section("REQ-9 退款") + paragraph("交易号用于去重。"))
        self.convert()
        queue = self.root / "queue"
        self.invoke("review", self.dest, "--out", queue)
        available = lines(queue / "queue.jsonl")
        packet = next(row for row in available if row["tier"] == "shallow")
        file = self.root / "fixture.jsonl"
        record = {"agent": "synthetic", "packet": packet["packet"],
                  "checks": [{"unit": unit, "status": "ESCALATE", "evidence": "需核实适用范围"} for unit in packet["units"]]}
        save(file, record)
        common = ("report", self.dest, "--queue", queue, "--answers", file)
        result = self.invoke(*common, "--out", self.root / "partial")
        self.assertIn("PENDING", result["counts"])
        self.assertCountEqual(result["promote"], packet["targets"])
        self.invoke("review", self.dest, "--out", self.root / "deeper", "--promote", self.root / "partial/summary.json")
        replanned = lines(self.root / "deeper/queue.jsonl")
        for target in packet["targets"]:
            self.assertTrue(any(target in row["targets"] and row["tier"] == "deep" for row in replanned))
        file.write_text(file.read_text(encoding="utf-8") * 2, encoding="utf-8")
        self.assertIn("重复", self.invoke(*common, "--out", self.root / "dup", expect=2))
        save(file, {**record, "packet": "outdated"})
        self.assertIn("过期", self.invoke(*common, "--out", self.root / "stale", expect=2))
        save(file, {**record, "checks": []})
        self.assertIn("遗漏", self.invoke(*common, "--out", self.root / "missing", expect=2))
        next((self.dest / "chapters").glob("*.md")).write_text("changed", encoding="utf-8")
        self.assertIn("变化", self.invoke(*common, "--out", self.root / "edited", expect=2))

    def test_non_overwrite_and_missing_sources(self):
        word(self.raw / "FS.docx", section("REQ-90 查看") + paragraph("条件见第 99 章。"))
        self.convert()
        before = hashlib.sha256((self.dest / "manifest.json").read_bytes()).hexdigest()
        self.assertIn("目标缺失", self.item("REQ-90"))
        self.invoke("convert", self.raw, "--out", self.dest, "--no-office", "--no-ocr", expect=2)
        self.assertEqual(hashlib.sha256((self.dest / "manifest.json").read_bytes()).hexdigest(), before)

    @unittest.skipUnless(os.name == "nt", "Windows desktop fixtures")
    def test_word_excel_and_ocr_on_synthetic_documents(self):
        # Keep a compact snapshot for actual, independent agent review after the foreground run.
        base = PROJECT / "AI_Skills" / "Reviews"
        base.mkdir(parents=True, exist_ok=True)
        evidence = Path(tempfile.mkdtemp(prefix="word-agent-", dir=base))
        source = evidence / "original"
        source.mkdir()
        doc = Document()
        doc.add_heading("REQ-31 申请导出", level=1)
        doc.add_paragraph("导出仅允许管理员操作。")
        run = doc.add_paragraph().add_run("审批金额达到 500 元时必须复核。")
        doc.add_comment(run, text="如需变更请先确认财务意见。", author="产品", initials="PM")
        doc.save(source / "FS.docx")
        (source / "口径.xlsx").write_bytes(workbook_bytes())
        image = Image.new("RGB", (900, 180), "white")
        ImageDraw.Draw(image).text((30, 25), "LIMIT 500", fill="black", font_size=84)
        img = evidence / "limit.png"
        image.save(img)
        sample = Canvas(str(source / "图示.pdf"))
        sample.drawImage(str(img), 30, 495, width=480, height=96)
        sample.save()
        snapshot = evidence / "snapshot"
        print("独立复验样例", evidence)
        self.invoke("convert", source, "--out", snapshot)
        self.invoke("review", snapshot, "--out", evidence / "queue")
        docs = {d["file"]: d for d in read(snapshot / "documents.json")}
        self.assertIn("产品", self.item("REQ-31", snapshot))
        self.assertIn("500 元时必须复核", self.item("REQ-31", snapshot))
        self.assertTrue(any((snapshot / entry["render"]).is_file() for entry in docs["FS.docx"].get("office", [])),
                        docs["FS.docx"]["issues"])
        word = docs["FS.docx"]["office"][0]
        self.assertEqual(word.get("comments"), 1, docs["FS.docx"]["issues"])
        self.assertEqual(word.get("view"), "所有标记", docs["FS.docx"]["issues"])
        self.assertEqual(set(word.get("views", {})), {"原始状态", "无标记"})
        self.assertTrue(all((snapshot / p).read_bytes().startswith(b"%PDF-") for p in word["views"].values()))
        self.assertTrue(any(sheet["name"] == "隐藏基数" for entry in docs["口径.xlsx"].get("office", [])
                            for sheet in entry.get("sheets", [])), docs["口径.xlsx"]["issues"])
        regions = [b for b in lines(snapshot / "sources.jsonl") if b["kind"] == "image"]
        self.assertTrue(any("LIMIT500" in "".join(b["text"].split()) for b in regions),
                        [b.get("ocr_issue", b["text"]) for b in regions])

    def test_independent_same_number_and_numbered_children(self):
        word(self.raw / "甲FS.docx", section("REQ-08 审批") + section("审批权限", 2)
             + paragraph("仅主管可操作。") + section("审批失败", 2) + paragraph("失败需回滚。"))
        word(self.raw / "乙FS.docx", section("REQ-08 登录") + paragraph("登录失败锁定账号。"))
        (self.raw / "旧版PRD.doc").write_bytes(b"legacy")
        word(self.raw / "统一PRD.docx", section("第8章 数据口径") + paragraph("统计说明。"))
        self.convert()
        docs = [f.read_text(encoding="utf-8") for f in (self.dest / "standalone").glob("*.md")]
        self.assertEqual(len(docs), 2)
        approval = next(d for d in docs if "仅主管" in d)
        self.assertIn("失败需回滚", approval)
        self.assertNotIn("锁定账号", approval)
        self.assertTrue(all("REQ-08" in d for d in docs))

    def test_wrong_bookmark_is_not_adopted_and_explicit_evidence_can_resolve(self):
        link = '<w:p><w:hyperlink w:anchor="wrong"><w:r><w:t>退款成功率见第8章</w:t></w:r></w:hyperlink></w:p>'
        ninth = section("第9章 统计口径").replace("<w:r>", '<w:bookmarkStart w:id="2" w:name="wrong"/><w:r>')
        word(self.raw / "FS.docx", section("REQ-3 退款") + link + section("第8章 数据口径")
             + paragraph("退款成功率：按申请号") + ninth + paragraph("支付率：按支付单"))
        self.convert()
        text = self.item("REQ-3")
        self.assertIn("显示文字与实际跳转不一致", text)
        self.assertNotIn("按支付单", text)
        self.assertNotIn("按申请号", text)
        blocks = lines(self.dest / "blocks.jsonl")
        link_id = next(b["id"] for b in blocks if b["text"] == "退款成功率见第8章")
        rule_id = next(b["id"] for b in blocks if "按申请号" in b["text"])
        cfg = read(self.dest / "config.json")
        cfg["references"] = {link_id: [{"quote": "退款成功率见第8章", "to": [rule_id], "basis": "第8章指标名称一致"}]}
        save(self.root / "cfg.json", cfg)
        curated = self.root / "curated"
        self.invoke("compose", self.dest, "--config", self.root / "cfg.json", "--out", curated)
        self.assertIn("按申请号", self.item("REQ-3", curated))
        self.assertNotIn("按支付单", self.item("REQ-3", curated))

    def test_negative_prefix_and_missing_review_are_independent(self):
        word(self.raw / "FS.docx", section("REQ-2 付款") + paragraph("通过审批后付款。" + "复核细节。" * 80))
        self.convert()
        file = next((self.dest / "standalone").glob("*.md"))
        file.write_text(file.read_text(encoding="utf-8").replace("通过审批", "未通过审批"), encoding="utf-8")
        queue = self.root / "negative"
        self.invoke("review", self.dest, "--out", queue)
        result = self.invoke("report", self.dest, "--queue", queue, "--out", self.root / "report")
        self.assertEqual(result["conversion"], "FAIL")
        self.assertEqual(result["agent_counts"]["PENDING"], len(lines(queue / "queue.jsonl")))
        meta = next(m for m in lines(queue / "queue.jsonl") if m["critical"])
        self.assertEqual(meta["tier"], "deep")

    def test_review_receipt_requires_real_positions_and_unit_evidence(self):
        word(self.raw / "FS.docx", section("REQ-21 审批") + paragraph("审批截止日见第 12 章。"))
        self.convert()
        queue = self.root / "review"
        self.invoke("review", self.dest, "--out", queue)
        meta = next(r for r in lines(queue / "queue.jsonl") if r["tier"] == "deep")
        packet = read(queue / "packets" / (meta["packet"] + ".json"))
        checks = [{"unit": u["unit"], "status": "PASS", "evidence": "这是缺失定位的反例",
                   "source_at": None, "quote": u["source"] or u["markdown"]} for u in packet["core"]]
        file = self.root / "negative.jsonl"
        save(file, {"packet": packet["packet"], "agent": "fixture", "checks": checks})
        reason = self.invoke("report", self.dest, "--queue", queue, "--answers", file,
                             "--out", self.root / "invalid", expect=2)
        self.assertIn("位置", reason)

    def test_official_skill_validator(self):
        validator = Path.home() / ".codex/skills/.system/skill-creator/scripts/quick_validate.py"
        process = subprocess.run([sys.executable, "-B", "-X", "utf8", str(validator), str(SKILL)],
                                 capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)

    def test_table_column_alignment_and_raw_escape_damage(self):
        headers = [f"订单字段{i}的业务说明和显示单位" for i in range(70)]
        values = [f"内容{i}" for i in range(70)]
        values[44] = "甲|乙"
        def row(items):
            return "<w:tr>" + "".join(f"<w:tc>{paragraph(v)}</w:tc>" for v in items) + "</w:tr>"
        word(self.raw / "FS.docx", section("REQ-7 导出") + "<w:tbl>" + row(headers) + row(values) + "</w:tbl>")
        self.convert()
        queue = self.root / "wide"
        self.invoke("review", self.dest, "--out", queue)
        rows = lines(queue / "queue.jsonl")
        units = [unit for row in rows if row["file"].startswith("standalone/")
                 for unit in read(queue / "packets" / (row["packet"] + ".json"))["core"]]
        self.assertTrue(any(u["source"] == "甲|乙" and headers[44] in u.get("header", "") for u in units))
        path = next((self.dest / "standalone").glob("*.md"))
        text = path.read_text(encoding="utf-8")
        self.assertIn("甲\\|乙", text)
        path.write_text(text.replace("甲\\|乙", "甲|乙"), encoding="utf-8")
        self.invoke("review", self.dest, "--out", self.root / "broken")
        damage = lines(self.root / "broken/queue.jsonl")
        self.assertTrue(any(row["tier"] == "deep" and row["critical"] for row in damage))

    def test_multiple_statuses_in_one_packet(self):
        word(self.raw / "FS.docx", section("REQ-5 申请") + paragraph("申请人可撤回。") + paragraph("管理员可驳回。"))
        self.convert()
        queue = self.root / "queue"
        self.invoke("review", self.dest, "--out", queue)
        meta = next(m for m in lines(queue / "queue.jsonl") if m["tier"] == "shallow" and len(m["units"]) >= 2)
        checks = [{"unit": unit, "status": "BLOCKED" if idx == 0 else "ESCALATE",
                   "evidence": "隔离样例，分别模拟证据缺失和需深验"}
                  for idx, unit in enumerate(meta["units"])]
        file = self.root / "mixed.jsonl"
        save(file, {"packet": meta["packet"], "agent": "fixture", "checks": checks})
        summary = self.invoke("report", self.dest, "--queue", queue, "--answers", file, "--out", self.root / "report")
        packet = read(queue / "packets" / (meta["packet"] + ".json"))
        self.assertCountEqual(summary["promote"], [meta["file"] + "#" + u["id"] for u in packet["core"][1:]])
