"""Local entry point for the requirements-to-markdown skill."""
import argparse
from importlib import metadata
import json
import shutil
import sys
from pathlib import Path

from capture import Capture, digest, encode, file_digest, new_folder, read_json, read_lines, write_json
from organize import scope_sources
from publish import publish
from review import check_capture, packet_at, prepare, summarize

SUPPORTED = {".docx", ".pdf", ".xlsx", ".xlsm", ".xls"}


def runtime_info():
    """Report only local runtime facts. No Office session or network access is needed."""
    packages = {
        "docx_xlsx": ["lxml", "openpyxl"],
        "pdf": ["pdfplumber", "pypdf", "pypdfium2", "Pillow"],
        "ole": ["olefile"],
        "ocr": ["rapidocr-onnxruntime"],
        "custom_tokenizer": ["tokenizers"],
    }
    if sys.platform == "win32":
        packages["word_com"] = ["pywin32"]
        packages["excel_com"] = ["pywin32"]
        packages["windows_ocr"] = [
            "winrt-Windows.Foundation", "winrt-Windows.Foundation.Collections",
            "winrt-Windows.Globalization", "winrt-Windows.Graphics.Imaging",
            "winrt-Windows.Media.Ocr", "winrt-Windows.Storage", "winrt-Windows.Storage.Streams",
        ]
    versions = {}
    missing = {}
    for feature, names in packages.items():
        for name in names:
            try:
                versions[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                missing.setdefault(feature, []).append(name)
    return {
        "python": sys.executable,
        "version": sys.version.split()[0],
        "python_supported": sys.version_info >= (3, 11),
        "skill_root": str(Path(__file__).resolve().parents[1]),
        "platform": sys.platform,
        "installed": versions,
        "missing": missing,
    }


def parse_source(path, out, options):
    cap = Capture(path, out, options)
    suffix = path.suffix.lower()
    try:
        if suffix == ".docx":
            from word_reader import read_word
            read_word(cap)
        elif suffix == ".pdf":
            from pdf_reader import read_pdf
            read_pdf(cap)
        elif suffix in (".xlsx", ".xlsm", ".xls"):
            from workbooks import embedded
            embedded(cap, path.read_bytes(), path.name)
        else:
            cap.issue(path.name, "不支持的格式 .doc")
    except Exception as error:
        cap.issue(path.name, f"提取中断 {type(error).__name__} {error}")
    if suffix in SUPPORTED and not cap.blocks:
        cap.issue(path.name, "没有可用内容，需核对文件")
    if file_digest(path) != cap.info["sha256"]:
        raise ValueError(f"处理期间原件发生变化 {path.name}")
    cap.info["blocks"] = len(cap.blocks)
    return cap


def capture_inputs(source, out, options):
    if not source.exists():
        raise FileNotFoundError(source)
    paths = [source] if source.is_file() else sorted(
        (p for p in source.iterdir() if p.is_file() and not p.is_symlink()
         and not p.name.startswith("~$") and p.suffix.lower() in SUPPORTED | {".doc"}),
        key=lambda p: p.name.casefold())
    if not paths or not any(p.suffix.lower() in SUPPORTED | {".doc"} for p in paths):
        raise ValueError("未找到 DOCX、PDF 或配套 Excel")
    (out / "assets").mkdir()
    docs = []
    with (out / "sources.jsonl").open("w", encoding="utf-8") as handle:
        for path in paths:
            try:
                cap = parse_source(path, out, options)
            except OSError as error:
                docs.append({"file": path.name, "id": "D" + digest(path.name)[:10], "sha256": "",
                             "blocks": 0, "assets": {}, "inventory": {},
                             "issues": [{"at": path.name, "reason": f"无法读取原件 {error}"}]})
                continue
            docs.append(cap.info)
            for block in cap.blocks:
                handle.write(encode(block) + "\n")
    write_json(out / "documents.json", docs)


def compose_snapshot(folder, out):
    manifest = read_json(folder / "manifest.json")
    check_capture(folder, manifest)
    (out / "assets").mkdir()
    for doc in manifest["sources"]:
        for asset in doc["assets"]:
            shutil.copyfile(folder / asset, out / asset)
    for file in ("sources.jsonl", "documents.json"):
        shutil.copyfile(folder / file, out / file)


def produce(args):
    source = args.input.resolve()
    config = read_json(args.config) if args.config else {}
    allowed = {"sources", "items", "headings", "references", "observations", "source_priority", "source_hashes"}
    if set(config) - allowed:
        raise ValueError("未知的编排字段 " + str(sorted(set(config) - allowed)))
    with new_folder(args.out) as folder:
        if args.action == "convert":
            capture_inputs(source, folder, {"office": not args.no_office, "ocr": not args.no_ocr})
        else:
            compose_snapshot(source, folder)
        docs = read_json(folder / "documents.json")
        actual = {d["file"]: d["sha256"] for d in docs}
        if "source_hashes" in config and config["source_hashes"] != actual:
            raise ValueError("文件快照变化，需重查编排依据")
        if any(config.get(k) for k in ("observations", "items", "headings", "references")) and "source_hashes" not in config:
            raise ValueError("使用人工来源定位时必须附上初次转换 config.json 中的 source_hashes")
        config["source_hashes"] = actual
        write_json(folder / "config.json", config)
        scope_sources(docs, config)
        result = publish(folder, docs, read_lines(folder / "sources.jsonl"), config)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="PRD、FS 转换与 Agent 回验")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor", help="查看当前 Python、技能路径和本地依赖")
    trace = sub.add_parser("revisions", help="按人工更新记录追踪多工作表变化")
    trace.add_argument("input", type=Path, help="xlsx、xlsm 或本命令已有的输出目录")
    trace.add_argument("--out", required=True, type=Path, help="新的报告目录")
    trace.add_argument("--log-sheet", help="指定更新记录表")
    trace.add_argument("--sheet", help="聚焦指定业务表，保留同一动作的其他候选")
    trace.add_argument("--from-version", help="开始版本，不含本次发布")
    trace.add_argument("--to-version", help="截止版本，含本次发布")
    trace.add_argument("--previous", type=Path, help="同一业务文档的旧工作簿或修订快照目录")
    trace.add_argument("--packet-bytes", type=int, default=8192, help="单份疑点材料的 UTF-8 字节上限")
    packet = sub.add_parser("packet", help="只取出一个已核对的回验包")
    packet.add_argument("queue", type=Path, help="review 生成的队列目录")
    packet.add_argument("--index", required=True, type=int, help="清单中的序号，从 1 开始")
    for name in ("convert", "compose", "review", "report"):
        cmd = sub.add_parser(name)
        cmd.add_argument("input", type=Path, help="原件或已有转换快照")
        cmd.add_argument("--out", required=True, type=Path, help="新建的输出目录")
        if name in ("convert", "compose"):
            cmd.add_argument("--config", type=Path, required=name == "compose")
        if name == "convert":
            cmd.add_argument("--no-office", action="store_true")
            cmd.add_argument("--no-ocr", action="store_true")
        if name == "review":
            cmd.add_argument("--shallow", type=int, default=6500)
            cmd.add_argument("--deep", type=int, default=4200)
            cmd.add_argument("--overlap", type=int, default=240)
            cmd.add_argument("--threshold", type=float, default=.96)
            cmd.add_argument("--tokenizer", type=Path, help="已有的本地 tokenizer.json")
            cmd.add_argument("--promote", type=Path, help="有待升级片段的 summary.json")
        if name == "report":
            cmd.add_argument("--queue", type=Path, required=True)
            cmd.add_argument("--answers", type=Path)
    args = parser.parse_args(argv)
    if args.action == "doctor":
        print(encode(runtime_info()))
        return
    if sys.version_info < (3, 11):
        raise ValueError("需要 Python 3.11 或更新版本")
    if args.action == "packet":
        payload = packet_at(args.queue, args.index)
        sys.stdout.buffer.write((encode(payload) + "\n").encode("utf-8"))
        return
    if args.action == "revisions":
        from excel_revisions import trace_workbook
        result = trace_workbook(args)
    elif args.action in ("convert", "compose"):
        result = produce(args)
    elif args.action == "review":
        promote = set(read_json(args.promote)["promote"]) if args.promote else set()
        result = prepare(args.input, args.out, args.shallow, args.deep, args.overlap,
                         args.threshold, args.tokenizer, promote)
    else:
        result = summarize(args.input, args.queue, args.answers, args.out)
    print(json.dumps({"output": str(args.out.resolve()), **result}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, ImportError) as exc:
        print(f"无法完成 {exc}", file=sys.stderr)
        sys.exit(2)
