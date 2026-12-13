"""Preselected facts from released documents; marked snapshots never supply expected values."""
from html import unescape
from pathlib import Path
import hashlib
import json
import re
import subprocess
import sys
import time
import unicodedata
import unittest
import uuid
from xml.etree import ElementTree
from zipfile import ZipFile


PROJECT = Path(__file__).resolve().parents[1]
SOURCES = PROJECT / "AI_Skills" / "Reviews"
ENTRY = PROJECT / ".agents/skills/requirements-to-markdown/scripts/convert.py"

# Downloaded public artifacts are outside the shipped skill. Compare the original
# bytes with these commitments BEFORE executing the converter on each file.
ORIGINALS = {
    "nz": ("NZ-Evidence-Priorities.docx", "7A12C7781441622758CCDA55BFFDC05010DA82F08A06F07F9BE0CF0D10737F7C"),
    "uk": ("UK-Council-Award-Application.docx", "CAB2BB4D7D898261D8310CED2162053CF52AF49120F6DC201971ADE78736278F"),
    "spec": ("23502-id0.docx", "1B094EDF875C4E061C12C3BF73FA9913282576D87A624486D2F784E28BF32DDA"),
    "word": ("MS-DOCX-260818.docx", "ED5D74BB33232D083742949D8072766E99F02FC3FBC6B7DC8B73264965DCCE3A"),
    "wp": ("WPIS-v1.10.pdf", "E85A47334E73B93228693E8DD3E84BD94B33B274C2B35B5E97598076A4A72783"),
    "sd": ("SanDiego-10090138-24-B.pdf", "187199717D7D55E9AB2804A726ED40FA302FBBEB69CD5249CD4B4935FBF41437"),
}


def compact(s):
    # Original Chinese PDF includes compatibility ideographs. Preserve digits,
    # signs, polarity and case while removing PDF line layout.
    return "".join(unicodedata.normalize("NFKC", unescape(s)).split())


def read_jsonl(path):
    with path.open(encoding="utf-8") as src:
        return [json.loads(line) for line in src if line.strip()]


def original_word_text(element, namespace):
    # WordprocessingML: w:noBreakHyphen occupies a character
    # position of its own. Reading only w:t joins unrelated word parts.
    pieces = []
    for node in element.iter():
        if node.tag == namespace + "t":
            pieces.append(node.text or "")
        elif node.tag == namespace + "noBreakHyphen":
            pieces.append("-")
    return "".join(unicodedata.normalize("NFKC", "".join(pieces)).split())


class PublishedDocuments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = SOURCES / ("blind-" + uuid.uuid4().hex[:10])
        cls.evidence.mkdir()
        print("Published document evidence", cls.evidence, flush=True)

    def extract(self, tag):
        filename, expected = ORIGINALS[tag]
        origin = SOURCES / filename
        self.assertEqual(hashlib.sha256(origin.read_bytes()).hexdigest().upper(), expected)
        self.snapshot = self.evidence / tag
        for action, source, dest in (("convert", origin, self.snapshot),
                                     ("review", self.snapshot, self.evidence / (tag + "-queue"))):
            started = time.perf_counter()
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ENTRY), action,
                                     str(source), "--out", str(dest)], timeout=1500,
                                    text=True, encoding="utf-8", capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr[-900:])
            print(action, round(time.perf_counter() - started, 2), "s", result.stdout.strip(), flush=True)
        self.blocks = read_jsonl(self.snapshot / "blocks.jsonl")
        self.manifest = json.loads((self.snapshot / "manifest.json").read_text(encoding="utf-8"))
        self.doc = self.manifest["sources"][0]
        self.assertFalse([e["reason"] for e in self.doc["issues"] if "提取中断" in e["reason"]])
        self.assertEqual(self.doc["sha256"].upper(), expected)
        self.assertGreater(len(self.manifest["items"]), 0)
        queue = read_jsonl(self.evidence / (tag + "-queue") / "queue.jsonl")
        self.assertGreater(len(queue), 1)
        self.assertTrue(all(row["tokens"] <= row["limit"] for row in queue))
        self.assertTrue(any(row["tier"] == "deep" for row in queue))
        self.assertTrue(all((self.snapshot / f).is_file() for f in self.manifest["outputs"]))
        # Read the final Markdown on disk. A correct raw capture by itself cannot pass.
        self.body = {}
        self.markdown_rows = {}
        self.markdown_headers = {}
        start = re.compile(r"^<!-- evidence ([A-Za-z0-9-]+) -->\n", re.M)
        for chapter in (self.snapshot / "chapters").glob("*.md"):
            pieces = start.split(chapter.read_text(encoding="utf-8"))
            for key, text in zip(pieces[1::2], pieces[2::2]):
                self.assertNotIn(key, self.body)
                # Exclude headings added purely for traceability. Coordinates and
                # file names must never count as a requirement ID or a content hit.
                content = re.sub(r'^<a id="[^"]+"></a>\n\n\*\*[^\n]*\*\*\n+', "", text)
                self.body[key] = compact(content)
                # Isolate the visible data row from the repeated header, links and review notes.
                table_lines = [line for line in content.splitlines() if line.startswith("| ")]
                if len(table_lines) >= 3:
                    self.markdown_rows[key] = compact(table_lines[2])
                    self.markdown_headers[key] = [c.strip() for c in table_lines[0][1:-1].split("|")]
        self.assertCountEqual(self.body, [b["id"] for b in self.blocks])

    def large_docx(self, tag, paragraphs, tables, rows, cells, media, attachments):
        """Compare released bytes, all non-empty source cells and placed media."""
        filename, _ = ORIGINALS[tag]
        source = SOURCES / filename
        self.assertGreater(source.stat().st_size, 10_000_000)
        self.extract(tag)
        counts = self.doc["inventory"]["word/document.xml"]
        self.assertEqual([counts[k] for k in ("p", "tbl", "tr", "tc")], [paragraphs, tables, rows, cells])
        with self.subTest(office=tag):
            renderings = [self.snapshot / item["render"] for item in self.doc.get("office", [])
                          if item.get("type") == "word" and item.get("render")]
            self.assertEqual(len(renderings), 1, self.doc["issues"][-2:])
            pdf = renderings[0].read_bytes()
            self.assertTrue(pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF"))
            self.assertFalse(self.doc["issues"], self.doc["issues"][:2])
        physical = {b["at"]: b for b in self.blocks
                    if b["kind"] == "row" and b["at"].startswith("document/")}
        self.assertEqual(len(physical), rows)
        with ZipFile(source) as package:
            payloads = [n for n in package.namelist() if n.startswith(("word/media/", "word/embeddings/"))]
            self.assertEqual(sum(n.startswith("word/media/") for n in payloads), media)
            self.assertEqual(len(payloads), media + attachments)
            evidence = {hashlib.sha256((self.snapshot / path).read_bytes()).digest()
                        for b in self.blocks for path in b.get("assets", [])}
            missing = [name for name in payloads if hashlib.sha256(package.read(name)).digest() not in evidence]
            self.assertEqual(missing, [], "原件中可见的图片和内嵌对象须有可定位的原始副本")

            # Use an independent XML reader. These releases have no nested tables
            # or deleted text. Compare in row order with the data line of the
            # final Markdown, excluding metadata, duplicated headers and links.
            root = ElementTree.fromstring(package.read("word/document.xml"))
            namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            lost = []
            examined = 0
            for table_no, table in enumerate(root.iter(namespace + "tbl"), 1):
                for row_no, row in enumerate(table.findall(namespace + "tr"), 1):
                    at = f"document/表{table_no}/行{row_no}"
                    b = physical[at]
                    printed = self.markdown_rows[b["id"]].replace("<br>", "")
                    printed = printed.replace("\\|", "|").replace("\\\\", "\\")
                    position = 0
                    for col, cell in enumerate(row.findall(namespace + "tc"), 1):
                        value = original_word_text(cell, namespace)
                        if not value:
                            continue
                        examined += 1
                        start = printed.find(value, position)
                        if start < 0:
                            lost.append((at, col))
                        else:
                            position = start + len(value)
            self.assertEqual(examined, {"nz": 31, "uk": 357, "spec": 22781}[tag])
            self.assertFalse(lost, f"{len(lost)} 个原始单元格内容缺失或错行，前 10 项 {lost[:10]}")
            # These two sources have no alternate text-box copies. Map each
            # top-level paragraph to its position in the original XML stream.
            if tag in ("nz", "spec"):
                body_paragraphs = set(root.find(namespace + "body").findall(namespace + "p"))
                locations = {b["at"]: b for b in self.blocks}
                omitted = []
                checked = 0
                for no, para in enumerate(root.iter(namespace + "p"), 1):
                    if para not in body_paragraphs:
                        continue
                    expected = original_word_text(para, namespace)
                    if not expected:
                        continue
                    checked += 1
                    record = locations.get(f"document/段{no}")
                    if record is None:
                        omitted.append(no)
                        continue
                    actual = self.body[record["id"]].replace("<br>", "")
                    if expected not in actual.replace("\\|", "|").replace("\\\\", "\\"):
                        omitted.append(no)
                self.assertEqual(checked, 13784 if tag == "spec" else 147)
                self.assertFalse(omitted, f"有 {len(omitted)} 个段落未按原位保留，首批段号 {omitted[:10]}")
        return {at: self.markdown_rows[b["id"]] for at, b in physical.items()}

    def test_large_illustrated_report(self):
        rows = self.large_docx("nz", 237, 11, 25, 31, 14, 0)
        prose = [self.body[b["id"]] for b in self.blocks if b["kind"] == "text"]
        for phrase in ("does not constitute legal advice", "next three years",
                       "longer-term", "land-use", "co-investing",
                       "where appropriate", "collaboration and feedback"):
            self.assertTrue(any(compact(phrase) in line for line in prose), phrase)
        self.assertIn("Drivesallevidencepriorities", rows["document/表3/行5"])
        self.assertNotIn("5.1:", rows["document/表3/行5"])
        self.assertIn("5.1:", rows["document/表3/行6"])
        for token in ("2020", "2050", "MtCO2-e", "100-year", "AR5"):
            self.assertIn(token, rows["document/表9/行2"])
        linked = [edge for group in self.manifest["edges"].values() for edge in group
                  if edge["label"] == "#footnote-2"]
        self.assertTrue(any(edge["to"] and not edge["unresolved"] for edge in linked))

    def test_large_application_form(self):
        rows = self.large_docx("uk", 983, 25, 178, 644, 49, 2)
        # Choice and Fallback refer to identical Paint objects in one location.
        self.assertEqual([b["object_type"] for b in self.blocks if b["kind"] == "attachment"], ["PBrush"])
        self.assertEqual(len(self.doc["inventory"]["compatibility_copies"]), 1)
        self.assertEqual(rows["document/表2/行25"], "|Registerofassets||SeeAppendixC|")
        self.assertEqual(rows["document/表16/行2"], "||Yes|No|Idon’tuseit|")
        self.assertEqual(rows["document/表16/行10"], "|Basketballhoop||||")
        self.assertEqual(rows["document/表25/行12"], "|24/25|ReadingTheClerk||3|")
        # The form has two merged introductory rows above the real labels.
        headers = {b["at"]: self.markdown_headers[b["id"]] for b in self.blocks
                   if b["id"] in self.markdown_headers}
        # The parenthetical qualifier occupies its own paragraph in the
        # original third cell. Check the actual boundary as well as its words.
        with ZipFile(SOURCES / ORIGINALS["uk"][0]) as original:
            source_xml = ElementTree.fromstring(original.read("word/document.xml"))
        label_row = source_xml.findall(".//{*}tbl")[1].findall("{*}tr")[2]
        labels = []
        for cell in label_row.findall("{*}tc"):
            paragraphs = ["".join(t.text or "" for t in p.findall(".//{*}t"))
                          for p in cell.findall("{*}p")]
            labels.append([p for p in paragraphs if p.strip()])
        self.assertEqual(labels, [["Criteria"], ["Hyperlink or Attachment"],
                                  ["Supporting Comments ", "(if any)"]])
        for number in (25, 26):
            fields = headers[f"document/表2/行{number}"]
            self.assertEqual([field.split("<br>") for field in fields], labels)
        self.assertEqual(headers["document/表16/行10"],
                         ["Equipment", "Do you like this? / Yes", "Do you like this? / No",
                          "Do you like this? / I don’t use it"])
        parent = next(b for b in self.blocks if b["at"] == "document/表17/行5")
        images = [b for b in self.blocks if b.get("parent") == parent["id"] and b["kind"] == "image"]
        self.assertEqual(len(images), 3, "三幅图须保持在同一行，不能只剩第一幅")

    def test_large_technical_spec(self):
        rows = self.large_docx("spec", 37912, 62, 3572, 23342, 280, 280)
        objects = [b for b in self.blocks if b["kind"] == "attachment"]
        self.assertEqual(len(objects), 280)
        self.assertEqual(sum(b["object_type"].startswith("Visio.") for b in objects), 155)
        self.assertTrue(all(b["parent"] and b.get("assets") for b in objects))
        self.assertFalse(any(b["kind"] == "sheet" for b in self.blocks))
        body = {b["at"]: self.body[b["id"]] for b in self.blocks if b["kind"] == "text"}
        for first, second in (("authorisation is not granted", "step 3 is skipped"),
                              ("not used for a PIN", "more than one PEGCs")):
            hits = [value for value in body.values() if compact(first) in value and compact(second) in value]
            self.assertTrue(hits, f"条件或结论漏失 {first}")
        self.assertIn("DNN", rows["document/表15/行2"])
        self.assertIn("ListofGPSI", rows["document/表16/行2"])
        self.assertEqual(rows["document/表33/行3"], "||InternalGroupIdentifier|-|")
        history = {at: line for at, line in rows.items() if at.startswith("document/表62/")}
        self.assertEqual(len(history), 2521)
        for position, code, release in ((3, "SP-170735", "1.0.0"), (1261, "SP-200069", "16.4.0"),
                                        (2520, "SP-251322", "18.12.0"), (2521, "SP-260080", "18.13.0")):
            fields = history[f"document/表62/行{position}"].split("|")
            self.assertEqual((fields[3], fields[8]), (code, release))
        self.assertNotIn("SP-251322", history["document/表62/行2521"])
        # Row 1 is a single title spanning the full grid. Row 2 supplies
        # the eight column names needed to interpret each of 2,519 data rows.
        labels = ["Date", "Meeting", "TDoc", "CR", "Rev", "Cat", "Subject/Comment", "New version"]
        identifiers = {b["id"] for b in self.blocks if b["at"] in history and b["row"] >= 3}
        self.assertEqual(len(identifiers), 2519)
        for key in identifiers:
            self.assertEqual(self.markdown_headers[key], labels, key)
        expected_units = set(identifiers)
        folder = self.evidence / "spec-queue"
        for packet in read_jsonl(folder / "queue.jsonl"):
            if not packet["file"].startswith("chapters/"):
                continue
            if not any(t.rsplit("#", 1)[-1] in identifiers for t in packet["targets"]):
                continue
            content = (folder / "packets" / (packet["packet"] + ".json")).read_text(encoding="utf-8")
            for unit in json.loads(content)["core"]:
                if unit["id"] in identifiers:
                    self.assertEqual(unit.get("header"), " | ".join(labels), unit["unit"])
                    expected_units.discard(unit["id"])
        self.assertFalse(expected_units, "Missing rows in the review queue")

    def pages(self, total):
        self.assertEqual(self.doc["inventory"]["pages"], total)
        self.by_page = {i: [] for i in range(1, total + 1)}
        for block in self.blocks:
            page = re.match(r"PDF p\.(\d+)\b", block["at"])
            if page:
                self.by_page[int(page[1])].append(self.body[block["id"]])
        self.assertEqual([i for i in self.by_page if not self.by_page[i]], [])

    def anchors(self, expected):
        for page, terms in expected.items():
            rendered = "".join(self.by_page[page])
            for term in terms:
                with self.subTest(page=page, marker=term):
                    self.assertIn(compact(term), rendered, f"p.{page} 缺少 {term}")

    def test_word_specification(self):
        self.extract("word")
        # Counts from the release's word/document.xml, inspected separately with ElementTree.
        for key, count in {"p": 4588, "tbl": 34, "tr": 407, "tc": 950,
                           "hyperlink": 1589, "bookmarkStart": 1073}.items():
            self.assertEqual(self.doc["inventory"]["word/document.xml"][key], count)
        table_rows = [b for b in self.blocks if b["kind"] == "row" and b["at"].startswith("document/")]
        self.assertEqual(len(table_rows), 407)
        self.assertFalse(any(i["title"].strip().lower() == "index" for i in self.manifest["items"]),
                         "原文第 8 章为索引，不能整章当作功能")
        anchors = {
            "document/表1/行58": ("8/18/2026", "23.0", "Major"),
            "document/表17/行13": ("artDeco", "Art Deco"),
            "document/表20/行9": ("br", "Bottom Right"),
            "document/表34/行4": ("5.10", "2026", "cei", "Major"),
        }
        for where, columns in anchors.items():
            with self.subTest(row=where):
                row = next(b for b in table_rows if b["at"] == where)
                body = self.markdown_rows[row["id"]]
                order = [body.find(compact(value)) for value in columns]
                self.assertGreaterEqual(min(order), 0)
                self.assertEqual(order, sorted(order))
        text = "".join(self.body.values())
        for term in ("[MS-DOCX]", "CT_PositivePercentage", "ST_SchemeColorVal"):
            self.assertIn(term, text, term)
        for i, value, meaning in [(4, "0", "false"), (5, "1", "true")]:
            row = next(b for b in table_rows if b["at"] == f"document/表25/行{i}")
            self.assertEqual(row["cells"][0], value)
            self.assertTrue(row["cells"][1].strip().endswith(meaning + "."))
            printed = self.markdown_rows[row["id"]].strip("|").split("|")
            self.assertEqual(printed[0], value)
            self.assertTrue(printed[1].endswith(meaning + "."))
        compatibility = next(b for b in table_rows if b["at"] == "document/表7/行4")
        sequence = self.markdown_rows[compatibility["id"]]
        labels = ["11:", "12:", "Thisisthedefault.", "14:", "15:"]
        positions = [sequence.find(term) for term in labels]
        self.assertGreaterEqual(min(positions), 0)
        self.assertEqual(positions, sorted(positions))
        self.assertIn("2147483646", text, "§6 上限应逐位保留")
        restriction = next(b for b in self.blocks if b["text"].startswith("intelligentPlaceholder:")
                           and "paraIdParent" in b["text"])
        self.assertIn("MUSTNOTbepresent", self.body[restriction["id"]])
        single_files = (compact(path.read_text(encoding="utf-8"))
                        for path in (self.snapshot / "standalone").glob("*.md"))
        self.assertTrue(any("intelligentPlaceholder:" in body and "MUSTNOTbepresent" in body
                            for body in single_files))
        bookmark = "section_9660dacc2ceb435287d242ba1184f522"
        target = next(b for b in self.blocks if bookmark in b.get("marks", []))
        links = self.manifest["edges"][restriction["id"]]
        self.assertTrue(any(target["id"] in link["to"] and not link["unresolved"] for link in links),
                        "§2.10.3.1 中的回复限制应可定位至 §2.5.3.1")

    def test_chinese_form_spec(self):
        self.extract("wp")
        self.pages(19)
        self.anchors({1: ["1.10.00", "2009"], 3: ["1.09.00a", "1.10.00"], 5: ["WDD-6.0"],
                      8: ["不能轉換為WPIS"], 9: ["SchemaLocation", "TemplateNamespace"],
                      10: ["隱藏"], 12: ["三個必要部分", "可選", "MapperInfo", "XSLT"],
                      14: [".cnv"], 15: ["WDDToPDF", "PDFToWDD"], 17: ["8.4"],
                      18: ["ContractNumber", "<MapperInfo>"], 19: ["</Mapper>", "</Conversion>"]})
        for field, example in (("schemaLocation", "EFORM-1.1-1.0.xsd"),
                               ("templateNamespace", "WDD-1.1-1.0.pdf")):
            with self.subTest(field=field):
                self.assertTrue(any(field in line and example in line for line in self.by_page[9]),
                                f"p.9 表格行应正确对应 {field} 及示例值")
        self.assertTrue(any(b["at"].startswith("PDF p.10 ") and b.get("assets")
                            for b in self.blocks), "隐藏属性说明需要保留画面")

    def test_mixed_rfp_and_requirement_matrix(self):
        self.extract("sd")
        self.pages(127)
        self.anchors({1: ["10090138-24-B", "05/06/2024"], 64: ["nine-month timeline"],
                      70: ["2,424", "61,432", "25 hrs."], 101: ["0.01", "Android", "iOS"],
                      102: ["4.05", "CSV"], 103: ["5.05", "User Accounts"], 127: ["$8.00"]})
        # Section numbers bound each assertion so a neighbouring compliant row cannot satisfy it.
        for page, code, next_code, title, status in (
            (102, "2.15", "2.16", "Versioning Display", "Partially Compliant"),
            (102, "4.05", "4.06", "Table Export", "Fully Compliant"),
            (102, "4.09", "4.10", "Locked Output", "Partially Compliant"),
            (103, "5.05", "5.06", "User Accounts", "Not Compliant"),
        ):
            with self.subTest(page=page, code=code):
                rendered = "".join(self.by_page[page])
                region = rendered.split(code, 1)[-1].split(next_code, 1)[0]
                self.assertIn(code, rendered)
                self.assertIn(next_code, rendered)
                self.assertIn(compact(title), region, f"{code} 功能名称错位")
                self.assertIn(compact(status), region, f"{code} 符合度错位")
                # In the original visual matrix, the colour-coded result and
                # the vendor's explanation occupy separate columns 5 and 6.
                blocks = [b for b in self.blocks if b["at"].startswith(f"PDF p.{page} ")
                          and b.get("cells") and b["cells"][0] == code]
                self.assertEqual(len(blocks), 1)
                block = blocks[0]
                self.assertEqual(len(block["header"]), 6)
                self.assertEqual(block["header"][4:], ["Solution Compliance", "Proposer Comments"])
                columns = self.markdown_rows[block["id"]].strip("|").split("|")
                self.assertEqual(len(columns), 6)
                self.assertEqual(columns[4], compact(status))
                self.assertIn(compact(title), columns[2])
                self.assertEqual(columns[3], "HD" if code in ("2.15", "5.05") else "M")
                self.assertTrue(columns[5])
                if code == "2.15":
                    self.assertIn("notavailable", columns[5])
                    self.assertEqual(columns[1], "")
                    folder = self.evidence / "sd-queue"
                    wanted = self.manifest["chapters"][block["id"]] + "#" + block["id"]
                    checks = [u for meta in read_jsonl(folder / "queue.jsonl") if wanted in meta["targets"]
                              for u in json.loads((folder / "packets" / (meta["packet"] + ".json")).read_text(encoding="utf-8"))["core"]
                              if u["id"] == block["id"]]
                    self.assertTrue(checks)
                    self.assertTrue(all(u["source"].strip() and u["markdown"].strip(" |\n")
                                        for u in checks), "不能把行末分隔符单独分给 Agent")
        for page in (48, 58, 60, 62, 109, 112, 114, 116):
            with self.subTest(image=page):
                self.assertTrue(any(b["at"].startswith(f"PDF p.{page} ") and b.get("assets")
                                    and b["kind"] == "image" for b in self.blocks))
        self.assertTrue(any("transaction" in b["text"].lower() and b["at"].startswith("PDF p.48 ")
                            for b in self.blocks if b["kind"] == "image"),
                        "p.48 有页码文字层，扫描正文也须识别")
