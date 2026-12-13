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
ARCHIVE = PROJECT / (NAME + ".zip")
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
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="跨宿主 skill ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "用户 工作区"
        self.workspace.mkdir()
        self.install = self.root / "宿主 目录" / "skills"
        with ZipFile(ARCHIVE) as archive:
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
                    and "__pycache__" not in p.parts and p.suffix in {".py", ".md", ".ps1", ".txt"}}
        with ZipFile(ARCHIVE) as archive:
            self.assertCountEqual(archive.namelist(), [(Path(NAME) / p).as_posix() for p in expected])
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
