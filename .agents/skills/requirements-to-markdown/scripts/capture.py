"""Shared capture records, immutable output folders and local Office tools."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZipFile


def digest(value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def file_digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path, data):
    path.write_text(encode(data) + "\n", encoding="utf-8")


def load_json(path):
    return Path(path).read_text(encoding="utf-8-sig")


def read_json(path):
    return json.loads(load_json(path))


def read_lines(path):
    with Path(path).open(encoding="utf-8-sig") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


@contextmanager
def new_folder(path):
    """Publish only complete snapshots. Never replace an existing user directory."""
    path = Path(path).resolve()
    if path.exists():
        raise ValueError(f"请选择新的输出目录，已有位置 {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=".extract-", dir=path.parent))
    try:
        yield scratch
        if path.exists():
            raise FileExistsError(path)
        scratch.rename(path)
    finally:
        if scratch.exists():
            shutil.rmtree(scratch)


def xml(data):
    # Reviewing an existing snapshot does not require a document parser.
    from lxml import etree as ET

    return ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True))


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def attr(node, name, default=""):
    if node is not None:
        for key, value in node.attrib.items():
            if local(key) == name:
                return value
    return default


def parts(archive: ZipFile):
    # Limit expanded data before feeding it to the XML or spreadsheet reader.
    sizes = [i.file_size for i in archive.infolist()]
    if sum(sizes) > 1_500_000_000 or max(sizes, default=0) > 500_000_000:
        raise ValueError("压缩包展开后超出单次处理容量")
    return set(archive.namelist())


def local_tool(action, source, target=None, *, timeout=None):
    if os.name != "nt":
        raise OSError("需要本机 Windows 工具")
    if action == "word":
        args = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).with_name("word_office.py")),
                str(source.resolve()), str(target.resolve())]
    else:
        engine = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        script = Path(__file__).with_name("local-office.ps1")
        args = [str(engine), "-NoProfile", "-NonInteractive", "-File", str(script),
                "-Action", action, "-Source", str(source.resolve())]
        if target:
            args += ["-Target", str(target.resolve())]
    if timeout is None:
        timeout = 60 if action == "ocr" else 180
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as error:
        progress = (error.stderr or b"").decode("utf-8", errors="replace").splitlines()
        last = next((v for v in reversed(progress) if v.startswith("stage=")), action)
        if action == "word":
            # The COM server may still hold the staging copy after its client exits.
            try:
                subprocess.run(args[:5] + ["--close-copy", str(source.resolve())],
                               capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                last += " · 临时副本关闭状态待核"
        raise OSError(f"Office/OCR 超时 {error.timeout}s · {last}") from error
    if result.returncode:
        messages = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        cause = " ".join(line.strip() for line in messages if not line.startswith("stage="))[-310:]
        raise OSError(f"{action} 调用失败 " + cause)
    return json.loads(result.stdout.decode("utf-8-sig"))


@lru_cache(maxsize=1)
def ocr_engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def recognize(path):
    try:
        lines, _ = ocr_engine()(str(path))
    except Exception as error:
        # Native Windows OCR can read some formats unsupported by the local model.
        try:
            return local_tool("ocr", path)
        except (OSError, ValueError) as native:
            raise OSError(f"RapidOCR {type(error).__name__}，Windows OCR {native}") from native
    if not lines:
        return {"text": "", "language": "RapidOCR"}
    return {"text": "\n".join(line[1] for line in lines), "language": "RapidOCR",
            "regions": [{"box": line[0], "text": line[1], "score": float(line[2])} for line in lines]}


class Capture:
    def __init__(self, path, output, options):
        self.path = path
        self.output = output
        self.options = options
        self.blocks = []
        self.prefix = "D" + digest(path.name)[:10]
        self.info = {"file": path.name, "sha256": file_digest(path), "id": self.prefix,
                     "issues": [], "inventory": {}, "assets": {}}

    def issue(self, where, message):
        self.info["issues"].append({"at": where, "reason": str(message)[:400]})

    def add(self, locator, text="", kind="text", **data):
        block = {"id": f"{self.prefix}-{len(self.blocks) + 1}", "doc": self.prefix,
                 "at": locator, "kind": kind, "text": text, **data}
        self.blocks.append(block)
        return block

    def asset(self, content, suffix):
        ext = suffix.lower() if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", suffix) else ".bin"
        fingerprint = digest(content)
        name = f"assets/{fingerprint[:24]}{ext}"
        if name not in self.info["assets"]:
            (self.output / name).write_bytes(content)
            self.info["assets"][name] = fingerprint
        return name

    def image(self, locator, data, ext, alt="", run_ocr=True):
        name = self.asset(data, ext)
        block = self.add(locator, alt, "image", assets=[name], risk=["图像规则"], needs="visual")
        if run_ocr and self.options["ocr"]:
            try:
                result = recognize(self.output / name)
                if result["text"]:
                    block["text"] = (alt + "\n" + result["text"]).strip()
                    block["risk"].append("OCR")
                    block["ocr_language"] = result["language"]
                    block["ocr_regions"] = result.get("regions", [])
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                block["ocr_issue"] = str(exc)[:200]
        return block

    def office_preview(self, action, path):
        if not self.options["office"]:
            self.issue(path.name, "本批关闭 Office 版面核对")
            return
        with tempfile.TemporaryDirectory(prefix="requirements-office-", ignore_cleanup_errors=True) as folder:
            preview = Path(folder) / "render.pdf"
            try:
                if action == "word":
                    # Isolate Word's lock files and application recovery data from the original.
                    copy = Path(folder) / "source.docx"
                    shutil.copyfile(path, copy)
                    inventory = self.info["inventory"]
                    paragraphs = inventory.get("word/document.xml", {}).get("p", 0)
                    objects = len(inventory.get("embeddings", []))
                    # Allow for pagination and drawing conversion on long specifications.
                    budget = min(900, 180 + paragraphs // 50 + 2 * objects)
                    info = local_tool(action, copy, preview, timeout=budget)
                    info["timeout_seconds"] = budget
                else:
                    info = local_tool(action, path, preview)
                if info.get("issue"):
                    self.issue(path.name, info["issue"])
                if preview.is_file():
                    info["render"] = self.asset(preview.read_bytes(), ".pdf")
                    info["views"] = {}
                    for label, variant in (("原始状态", "original"), ("无标记", "final")):
                        file = preview.with_name(variant + ".pdf")
                        if file.is_file():
                            info["views"][label] = self.asset(file.read_bytes(), ".pdf")
                self.info.setdefault("office", []).append(info)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                self.issue(path.name, exc)
        if Path(folder).exists():
            self.issue(path.name, f"Office 临时目录尚未释放 {folder}")
