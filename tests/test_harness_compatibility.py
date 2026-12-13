"""Offline project and portable skill contracts, including installed host loaders."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import yaml


PROJECT = Path(__file__).resolve().parents[1]
NAME = "requirements-to-markdown"
BUNDLE = PROJECT / ".agents" / "skills" / NAME
BRIDGE = PROJECT / ".qoder" / "skills" / NAME / "SKILL.md"
BUILDER = PROJECT / "tools/build_skill.py"
RAW = PROJECT / "AI_Skills" / "Reviews" / "NZ-Evidence-Priorities.docx"
DSH = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DeepSeek Harness"
DSH_PY = DSH / "resources/runtime/primary-runtime/dependencies/python/python.exe"
QODER = PROJECT / ".venv/harness-clients/qoder/node_modules/@qoder-ai/qodercli"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def frontmatter(path):
    header, declaration, _ = path.read_text(encoding="utf-8").split("---", 2)
    if header:
        raise ValueError("Skill frontmatter must begin at byte zero")
    return yaml.safe_load(declaration)


def remove_qoder_log_link(profile):
    # On Windows Qoder creates a directory symlink. Remove the link before
    # TemporaryDirectory removes its target, which can break path-based lstat.
    logs = profile / "logs"
    if os.name != "nt" or not logs.is_dir():
        return
    with os.scandir(logs) as entries:
        for entry in entries:
            if entry.name == "latest":
                link = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(link.st_mode) and link.st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                    os.rmdir(entry.path)
                return


class HarnessCompatibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The source tree must work on a checkout with no pre-built ZIP.
        sandbox = tempfile.TemporaryDirectory(prefix="独立构建 ")
        cls.addClassCleanup(sandbox.cleanup)
        cls.checkout = Path(sandbox.name) / "源码 目录"
        skill = cls.checkout / ".agents" / "skills" / NAME
        shutil.copytree(BUNDLE, skill, ignore=shutil.ignore_patterns("__pycache__"))
        (skill / "scripts/local-only.py").write_text("local_only = True\n", encoding="utf-8")
        (skill / ".env").write_text("private_test_fixture\n", encoding="utf-8")
        tool = cls.checkout / "tools" / BUILDER.name
        tool.parent.mkdir()
        shutil.copyfile(BUILDER, tool)
        cls.build_command = [sys.executable, "-B", "-I", "-S", "-X", "utf8", str(tool)]
        subprocess.run(cls.build_command, cwd=sandbox.name, check=True, timeout=30, capture_output=True)
        cls.archive = cls.checkout / "dist" / (NAME + ".zip")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="跨宿主 skill ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "用户 工作区"
        self.workspace.mkdir()
        self.install = self.root / "宿主 目录" / "skills"
        with ZipFile(self.archive) as archive:
            for part in archive.namelist():
                relative = Path(part)
                if relative.is_absolute() or ".." in relative.parts or relative.parts[0] != NAME:
                    self.fail(f"Unexpected bundle member {part}")
            archive.extractall(self.install)
        self.entry = self.install / NAME / "scripts/convert.py"

    def call(self, *args, python=sys.executable, standalone=False, expect=0):
        cmd = [str(python), "-B", "-X", "utf8"]
        if standalone:
            cmd.extend(["-E", "-S"])
        result = subprocess.run([*cmd, str(self.entry), *map(str, args)], cwd=self.workspace,
                                capture_output=True, timeout=90)
        self.assertEqual(result.returncode, expect, result.stderr.decode("utf-8", "replace")[-1100:])
        if expect:
            self.assertEqual(result.stdout, b"")
            return result.stderr.decode("utf-8")
        return result.stdout

    def test_project_entry_and_portable_resources(self):
        meta = frontmatter(BUNDLE / "SKILL.md")
        self.assertEqual(meta["name"], NAME)
        self.assertEqual(frontmatter(BRIDGE)["name"], NAME)
        paths = re.findall(r"\]\(([^)]+SKILL\.md)\)", BRIDGE.read_text(encoding="utf-8"))
        self.assertEqual([(BRIDGE.parent / path).resolve() for path in paths], [BUNDLE / "SKILL.md"])
        expected = {p.relative_to(BUNDLE) for p in BUNDLE.rglob("*") if p.is_file()
                    and "__pycache__" not in p.parts and p.suffix in {".py", ".md", ".txt"}}
        with ZipFile(self.archive) as archive:
            self.assertCountEqual(archive.namelist(), [(Path(NAME) / p).as_posix() for p in expected])
            for part in archive.namelist():
                self.assertNotIn(Path(part).suffix.lower(), {".ps1", ".psm1"})
                self.assertNotRegex(archive.read(part).lower(), rb"\b(?:powershell|pwsh)(?:\.exe)?\b")
        deployed = self.install / NAME
        for resource in expected:
            self.assertEqual((deployed / resource).read_bytes(), (BUNDLE / resource).read_bytes())
            if resource.suffix == ".md":
                source = deployed / resource
                for link in re.findall(r"\]\(([^)]+)\)", source.read_text(encoding="utf-8")):
                    if link.startswith("https://"):
                        continue
                    dest = (source.parent / link.partition("#")[0]).resolve()
                    self.assertTrue(dest.is_relative_to(deployed.resolve()) and dest.is_file(), link)

    def test_rebuild_outside_project_and_ignore_release(self):
        self.assertFalse((self.checkout / self.archive.name).exists())
        initial = self.archive.read_bytes()
        subprocess.run(self.build_command, cwd=self.workspace, check=True, capture_output=True, timeout=30)
        self.assertEqual(self.archive.read_bytes(), initial)
        self.assertFalse((self.workspace / "dist").exists())
        if (PROJECT / ".git").exists():
            for path in ("dist/" + self.archive.name, self.archive.name, "dist/example.txt"):
                ignored = subprocess.run(["git", "check-ignore", "--no-index", "-q", "--", path],
                                         cwd=PROJECT, capture_output=True, timeout=10)
                self.assertEqual(ignored.returncode, 0, path)
            builder = subprocess.run(["git", "check-ignore", "--no-index", "-q", "--", "tools/build_skill.py"],
                                     cwd=PROJECT, capture_output=True, timeout=10)
            self.assertEqual(builder.returncode, 1, "The builder must be publishable")

    def test_doctor_in_bare_python(self):
        info = json.loads(self.call("doctor", standalone=True))
        skill_root = Path(info["skill_root"])
        self.assertTrue(skill_root.is_absolute())
        self.assertTrue(skill_root.samefile(self.install / NAME))
        self.assertTrue((skill_root / "scripts/convert.py").samefile(self.entry))
        self.assertTrue(info["python_supported"])
        self.assertIn("lxml", info["missing"]["docx_xlsx"])
        self.assertIn("pypdf", info["missing"]["pdf"])
        ready = json.loads(self.call("doctor"))
        self.assertIn("lxml", ready["installed"])
        self.assertEqual(Path(ready["python"]).resolve(), Path(sys.executable).resolve())

    def convert_and_review(self):
        # Independently established public fixture and labels from its source table 3.
        self.assertEqual(hashlib.sha256(RAW.read_bytes()).hexdigest(),
                         "7a12c7781441622758ccda55bffdc05010da82f08a06f07f9be0cf0d10737f7c")
        source = self.workspace / "含 空格 公开报告.docx"
        shutil.copyfile(RAW, source)
        capture = self.workspace / "第一次转换"
        final = self.workspace / "复验 快照"
        queue = self.workspace / "独立 回验队列"
        self.call("convert", source, "--no-office", "--no-ocr", "--out", capture)
        self.call("compose", capture, "--config", capture / "config.json", "--out", final, standalone=True)
        response = json.loads(self.call("review", final, "--out", queue, standalone=True))
        self.assertGreater(response["packets"]["shallow"], 0)
        self.assertGreater(response["packets"]["deep"], 0)
        self.assertGreater(response["issues"], 0, "Office access explicitly unavailable")
        text = "\n".join(p.read_text(encoding="utf-8") for p in (final / "chapters").glob("*.md"))
        self.assertIn("Drives all evidence priorities", text)
        self.assertIn("does not constitute legal advice", text)
        return final, queue

    def test_relocated_packet_and_report_without_extraction_libraries(self):
        final, queue = self.convert_and_review()
        # The reviewer can receive a snapshot under a different absolute path.
        receiver = self.root / "只读接收端"
        snapshot = receiver / "snapshot"
        plans = receiver / "queue"
        shutil.copytree(final, snapshot)
        shutil.copytree(queue, plans)
        rows = [json.loads(line) for line in (plans / "queue.jsonl").read_text(encoding="utf-8").splitlines()]
        for i in (1, len(rows) // 2, len(rows)):
            packet = self.call("packet", plans, "--index", i, standalone=True)
            record = rows[i-1]
            self.assertEqual(packet, (plans / "packets" / (record["packet"] + ".json")).read_bytes())
            self.assertEqual(hashlib.sha256(packet).hexdigest(), record["sha256"])
            self.assertEqual([item["unit"] for item in json.loads(packet)["core"]], record["units"])
        summary = json.loads(self.call("report", snapshot, "--queue", plans,
                                       "--out", receiver / "summary", standalone=True))
        self.assertEqual(summary["agent_counts"], {"PENDING": len(rows)})
        self.assertTrue(summary["open_evidence"])
        self.assertNotEqual(summary["conversion"], "PASS")

    def test_reject_wrong_position_and_altered_packet(self):
        _, queue = self.convert_and_review()
        count = sum(read_json(queue / "snapshot.json")["packets"].values())
        for index in (0, count + 1):
            self.assertIn("序号", self.call("packet", queue, "--index", index, expect=2))
        packet = json.loads(self.call("packet", queue, "--index", 1))
        selected = queue / "packets" / (packet["packet"] + ".json")
        selected.write_bytes(selected.read_bytes() + b" ")
        self.assertIn("回验材料发生变化", self.call("packet", queue, "--index", 1, expect=2))
        with (queue / "queue.jsonl").open("ab") as handle:
            handle.write(b"\n")
        self.assertIn("清单发生变化", self.call("packet", queue, "--index", count, expect=2))

    def test_real_receipt_across_json_and_jsonl(self):
        # A reviewer independently checked this one packet against the original
        # report's table 9. Its previous verified snapshot contains 341 packets.
        reviews = PROJECT / "AI_Skills/Reviews"
        snapshot = reviews / "blind-195351ac8e"
        original = reviews / "review-20261213/nz.jsonl"
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),
                         "7f5a4586dff6bacab61854364976f24e3f673b7e81296188aae1a115c5976a4e")
        receipt = read_json(original)
        args = ("report", snapshot / "nz", "--queue", snapshot / "nz-queue", "--answers")
        before = json.loads(self.call(*args, original, "--out", self.root / "jsonl", standalone=True))
        self.assertEqual(before["agent_counts"], {"PASS": 1, "PENDING": 340})
        answers = self.root / "回执"
        answers.mkdir()
        single = answers / (receipt["packet"] + ".json")
        single.write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf-8-sig")
        after = json.loads(self.call(*args, answers, "--out", self.root / "json", standalone=True))
        self.assertEqual(after["agent_counts"], {"PASS": 1, "PENDING": 340})
        self.assertEqual(before["items"], after["items"])
        duplicate = answers / "same.jsonl"
        shutil.copyfile(original, duplicate)
        self.assertIn("重复", self.call(*args, answers, "--out", self.root / "dupe", expect=2))
        duplicate.unlink()
        single.rename(answers / ("0" * 64 + ".json"))
        self.assertIn("文件名", self.call(*args, answers, "--out", self.root / "wrong", expect=2))

    def test_office_restricted_reports_each_embedded_book(self):
        # The two relationships share a DOCX but carry independent Excel evidence.
        from io import BytesIO
        from openpyxl import Workbook

        source = self.workspace / "共享字段表.docx"
        with ZipFile(source, "w") as document:
            document.writestr("word/document.xml", """
                <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                  xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
                  xmlns:o="urn:schemas-microsoft-com:office:office"><w:body>
                  <w:p><w:r><w:t>REQ-08 核对</w:t></w:r></w:p>
                  <w:p><w:r><w:object><o:OLEObject ProgID="Excel.Sheet.12" r:id="a"/></w:object></w:r></w:p>
                  <w:p><w:r><w:object><o:OLEObject ProgID="Excel.Sheet.12" r:id="b"/></w:object></w:r></w:p>
                </w:body></w:document>""")
            document.writestr("word/_rels/document.xml.rels", """
                <Relationships>
                  <Relationship Id="a" Target="embeddings/fees.xlsx"/>
                  <Relationship Id="b" Target="embeddings/tax.xlsx"/>
                </Relationships>""")
            for name, field in (("fees", "手续费"), ("tax", "税率")):
                workbook = Workbook()
                workbook.active["A1"] = field
                payload = BytesIO()
                workbook.save(payload)
                document.writestr(f"word/embeddings/{name}.xlsx", payload.getvalue())

        out = self.workspace / "静态读取"
        self.call("convert", source, "--no-office", "--out", out)
        report = (out / "verification.md").read_text(encoding="utf-8")
        for file in ("fees.xlsx", "tax.xlsx"):
            self.assertIn(file, report)
        self.assertNotIn("snapshot.xlsx", report)
        records = (out / "sources.jsonl").read_text(encoding="utf-8")
        self.assertIn("手续费", records)
        self.assertIn("税率", records)

    def native_run(self, program, *args):
        # Only the active Python interpreter may be spawned by the test driver.
        # The Office and OCR workers themselves are the real packaged programs.
        guard = """
import os
from pathlib import Path
import subprocess
import sys
sys.path.insert(0, sys.argv.pop(1))

python_command = subprocess.list2cmdline([sys.executable])

def enforce_python(event, args):
    if event == "os.system":
        raise PermissionError("Shell calls are disabled in this test")
    if event != "subprocess.Popen":
        return
    executable, command = args[:2]
    if executable is None:
        # Windows CreateProcess may take its executable from the first
        # command-line argument. Require the complete quoted interpreter path.
        if isinstance(command, str) and command.startswith(python_command + " "):
            return
    elif os.path.samefile(executable, sys.executable):
        return
    raise PermissionError("Only Python workers are permitted")

sys.addaudithook(enforce_python)
for denied in ("powershell.exe -File unused.ps1", python_command + ".other worker.py"):
    try:
        enforce_python("subprocess.Popen", (None, denied))
    except PermissionError:
        continue
    raise AssertionError("The process guard accepted a different executable")
"""
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", guard + program,
                                 str(self.entry.parent), *map(str, args)], cwd=self.workspace,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace")[-900:])
        return json.loads(result.stdout.decode("utf-8"))

    @unittest.skipUnless(os.name == "nt", "Requires desktop Word and Excel")
    def test_native_office_and_legacy_excel(self):
        from openpyxl import Workbook
        from win32com.client import DispatchEx

        source = self.workspace / "实际输入"
        source.mkdir()
        shutil.copyfile(RAW, source / "真实文档.docx")
        workbook = Workbook()
        workbook.active.append(["编号", "费率"])
        workbook.active.append([12, 0.125])
        workbook.active["A2"].number_format = "0000"
        workbook.active["B2"].number_format = "0.0%"
        workbook.create_sheet("隐藏页").sheet_state = "hidden"
        workbook.save(source / "口径 新版.xlsx")

        # Create an independent Excel 97-2003 fixture with the native application.
        legacy = source / "历史 口径.xls"
        app = DispatchEx("Excel.Application")
        try:
            app.Visible = False
            app.DisplayAlerts = False
            app.EnableEvents = False
            app.AutomationSecurity = 3
            book = app.Workbooks.Add()
            try:
                book.Worksheets.Item(1).Range("A1").Value = "旧版独立字段"
                book.Worksheets.Item(1).Range("B1").Value = 317
                book.SaveAs(str(legacy), 56)
            finally:
                book.Close(False)
        finally:
            app.Quit()

        hashes = {p: hashlib.sha256(p.read_bytes()).digest() for p in source.iterdir() if p.is_file()}
        result = self.workspace / "办公软件"
        self.native_run("from convert import main\nmain()\n", "convert", source, "--no-ocr", "--out", result)
        for path, before in hashes.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)
        docs = {doc["file"]: doc for doc in read_json(result / "documents.json")}
        word = docs["真实文档.docx"]
        self.assertFalse(word["issues"])
        self.assertTrue((result / word["office"][0]["render"]).read_bytes().startswith(b"%PDF-"))
        current = docs["口径 新版.xlsx"]
        self.assertFalse(current["issues"])
        excel = current["office"][0]
        self.assertEqual(excel["workbook"], "口径 新版.xlsx")
        sheet, hidden = excel["sheets"]
        self.assertEqual(hidden["name"], "隐藏页")
        self.assertEqual(hidden["visible"], 0)
        cells = {c["address"]: c["displayed"] for c in sheet["displayedSamples"]}
        self.assertEqual(cells["$A$2"], "0012")
        self.assertEqual(cells["$B$2"], "12.5%")
        records = (result / "sources.jsonl").read_text(encoding="utf-8").splitlines()
        previous = [json.loads(line) for line in records if json.loads(line)["doc"] == docs[legacy.name]["id"]]
        self.assertTrue(any(r.get("cells") == ["旧版独立字段", "317"] for r in previous),
                        docs[legacy.name]["issues"])
        self.assertTrue(any("兼容副本" in problem["reason"] for problem in docs[legacy.name]["issues"]))

    @unittest.skipUnless(os.name == "nt", "Requires a Windows OCR language")
    def test_system_ocr_when_rapidocr_is_unavailable(self):
        from PIL import Image, ImageDraw

        file = self.workspace / "数字 条件.png"
        page = Image.new("RGB", (710, 210), "white")
        ImageDraw.Draw(page).text((45, 18), "500 317", fill="black", font_size=105)
        page.save(file)
        # Only simulate the primary engine missing. The fallback must actually
        # recognize the two values, not just return an exit code or a label.
        observed = self.native_run("""
from unittest.mock import patch
import json
import capture
with patch.object(capture, "ocr_engine", side_effect=ImportError("no primary OCR")):
    print(json.dumps(capture.recognize(Path(sys.argv[1]))))
""", file)
        self.assertTrue(observed["language"])
        self.assertNotEqual(observed["language"], "RapidOCR")
        self.assertEqual("".join(observed["text"].split()), "500317")

    @unittest.skipUnless(DSH_PY.is_file(), "DeepSeek bundled Python is unavailable")
    def test_deepseek_python_reads_project_review(self):
        info = json.loads(self.call("doctor", python=DSH_PY))
        self.assertEqual(Path(info["python"]).resolve(), DSH_PY.resolve())
        self.assertTrue(info["python_supported"])
        _, queue = self.convert_and_review()
        payload = self.call("packet", queue, "--index", 2, python=DSH_PY)
        self.assertEqual(payload, self.call("packet", queue, "--index", 2))

    @unittest.skipUnless((DSH / "DeepSeek Harness.exe").is_file(), "DeepSeek desktop is unavailable")
    def test_installed_deepseek_skill_provider(self):
        # Load the shipped filesystem provider without a UI, model, user profile
        # or active session. The provider does all discovery and parsing itself.
        probe = """
        const {pathToFileURL} = require("node:url");
        const path = require("node:path");
        const [pkg, project, home, wanted] = process.argv.slice(1);
        (async () => {
            const {FileSystemSkillProvider} = await import(pathToFileURL(pkg).href);
            const controller = new AbortController();
            const ctx = {get: () => undefined, logger: {warn: console.error}};
            const provider = new FileSystemSkillProvider(ctx,
                {signal: controller.signal, invalidate() {}},
                {dshHome: path.join(home, "dsh"), agentsHome: path.join(home, "agents"), watch: false});
            try {
                const options = {cwd: project, signal: controller.signal};
                const result = await provider.list(options);
                const all = Array.isArray(result) ? result : result.candidates;
                const found = all.find(item => item.name === wanted);
                if (!found) throw Error("Missing project skill");
                const entry = await provider.get(found, options);
                console.log(JSON.stringify({name: entry.name, source: entry.source,
                    root: entry.resourceBase.path, content: entry.content}));
            } finally {
                controller.abort();
            }
        })().catch(error => {console.error(error.message); process.exitCode = 1});
        """
        library = DSH / "resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-skill-filesystem/lib/index.js"
        result = subprocess.run([str(DSH / "DeepSeek Harness.exe"), "--expose-internals", "-e", probe,
                                 str(library), str(PROJECT), str(self.root), NAME],
                                env={**os.environ, "ELECTRON_RUN_AS_NODE": "1"},
                                cwd=self.workspace, capture_output=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace")[-700:])
        loaded = json.loads(result.stdout.decode("utf-8").strip().splitlines()[-1])
        self.assertEqual((loaded["name"], loaded["source"]), (NAME, "project-agents"))
        self.assertEqual(Path(loaded["root"]).resolve(), BUNDLE.resolve())
        self.assertIn("references/harness.md", loaded["content"])
        self.assertIn("scripts/convert.py", loaded["content"])

    @unittest.skipUnless((QODER / "bundle/qodercli.js").is_file(), "Isolated Qoder CLI is unavailable")
    def test_qoder_cli_discovers_imported_bundle(self):
        node = shutil.which("node") or str(Path(os.environ["ProgramFiles"]) / "nodejs/node.exe")
        profile = self.install.parent
        self.addCleanup(remove_qoder_log_link, profile)
        settings = {"general": {"enableAutoUpdate": False}, "telemetry": {"enabled": False}}
        (profile / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        result = subprocess.run([node, str(QODER / "bundle/qodercli.js"), "--config-dir",
                                 str(profile), "skills", "list"], cwd=self.workspace,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=50)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace")[-700:])
        self.assertIn(NAME, result.stdout.decode("utf-8"))
