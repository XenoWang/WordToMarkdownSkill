"""Read stored workbook values before asking the desktop application for metadata."""
import io
import re
import tempfile
from pathlib import Path
from zipfile import ZipFile

from openpyxl.formula.translate import Translator
from openpyxl.styles.numbers import BUILTIN_FORMATS
from openpyxl.utils.cell import coordinate_from_string, column_index_from_string, get_column_letter
from openpyxl.utils.datetime import from_excel, MAC_EPOCH, WINDOWS_EPOCH
from openpyxl.styles.numbers import is_date_format

from capture import xml, attr, parts


def display(raw, fmt, epoch):
    if not raw or fmt in ("General", "@"):
        return raw
    try:
        if is_date_format(fmt):
            return str(from_excel(float(raw), epoch))
        if re.fullmatch(r"0+", fmt) and raw.isdecimal():
            return raw.zfill(len(fmt))
        if re.fullmatch(r"0(\.0+)?%", fmt):
            return f"{float(raw):.{fmt.count('0') - 1}%}"
    except (ValueError, OverflowError):
        pass
    return raw


def string_text(node):
    return "".join(t.text or "" for t in node.iter("{*}t"))


def number_formats(archive, names):
    if "xl/styles.xml" not in names:
        return ["General"]
    root = xml(archive.read("xl/styles.xml"))
    formats = dict(BUILTIN_FORMATS)
    for f in root.findall("{*}numFmts/{*}numFmt"):
        formats[int(f.get("numFmtId"))] = f.get("formatCode", "")
    return [formats.get(int(x.get("numFmtId", "0")), "General")
            for x in root.findall("{*}cellXfs/{*}xf")] or ["General"]


def unpack_cell(cell, address, strings, formats, epoch, shared):
    raw = cell.findtext("{*}v", "")
    kind = cell.get("t", "n")
    fmt = formats[int(cell.get("s", "0"))]
    if kind == "s":
        raw = strings[int(raw)]
    elif kind == "inlineStr":
        raw = string_text(cell)
    value = display(raw, fmt, epoch) if kind == "n" else raw
    formula = cell.find("{*}f")
    details = {"cell": address, "raw": raw, "type": kind, "format": fmt, "display": value}
    if formula is not None:
        expr = formula.text or ""
        if formula.get("t") == "shared":
            key = formula.get("si")
            if expr:
                shared[key] = Translator("=" + expr, origin=address)
            elif key in shared:
                expr = shared[key].translate_formula(address).lstrip("=")
        details["formula"] = expr
        details["has_cache"] = cell.find("{*}v") is not None and (bool(raw) or kind == "str")
        cached = value if details["has_cache"] else "缓存缺失"
        value = f"={expr or '【公式待核】'} ⟶ {cached}"
    if fmt != "General" and raw:
        value += f" 〔原值 {raw}，格式 {fmt}〕"
    return details, value


def worksheet(cap, archive, part, label, sheet, strings, formats, epoch, legacy):
    root = xml(archive.read(part))
    title = sheet.get("name")
    group = f"{label} / {title}"
    merges = [m.get("ref") for m in root.findall("{*}mergeCells/{*}mergeCell")]
    hidden = [(x.get("min"), x.get("max")) for x in root.findall("{*}cols/{*}col")
              if x.get("hidden") in ("1", "true")]
    state = sheet.get("state", "visible")
    summary = f"{title}〔{state}〕"
    if hidden:
        summary += " 隐藏列 " + str(hidden)
    if merges:
        summary += " 合并 " + "、".join(merges)
    cap.add(group, summary, "sheet", risk=["工作表结构"], group=group, merges=merges)
    shared = {}
    row_count = 0
    header = []
    for row in root.findall("{*}sheetData/{*}row"):
        row_no = row.get("r", str(row_count + 1))
        columns, cells = [], []
        for cell in row.findall("{*}c"):
            address = cell.get("r", get_column_letter(len(columns) + 1) + row_no)
            if not len(cell):
                continue
            col = column_index_from_string(coordinate_from_string(address)[0])
            try:
                detail, value = unpack_cell(cell, address, strings, formats, epoch, shared)
            except (ValueError, KeyError, IndexError, ArithmeticError, TypeError) as error:
                cap.issue(f"{group}!{address}", "单元格解析异常 " + str(error))
                raw_value = cell.findtext("{*}v", "")
                detail = {"cell": address, "raw": raw_value, "formula": cell.findtext("{*}f", "")}
                value = "〔待核〕" + raw_value
            cells.append(detail)
            if col > 512 or col - len(columns) > 64:
                value = address + " " + value
            else:
                columns.extend([""] * max(0, col - len(columns) - 1))
            columns.append(value)
        if not cells:
            continue
        row_count += 1
        risk = ["工作簿公式"] if any("formula" in c for c in cells) else []
        if legacy:
            risk.append("兼容转换值")
        if merges:
            risk.append("合并单元格")
        where = f"{group}!{cells[0]['cell']}:{cells[-1]['cell']}"
        if row.get("hidden") in ("1", "true"):
            where += "〔隐藏行〕"
            risk.append("隐藏行")
        if not header:
            header = columns
        cap.add(where, " | ".join(columns), "row", cells=columns, header=header,
                group=group, row=row_count, values=cells, risk=risk)
    cap.info["inventory"][group] = {"rows": row_count, "state": state, "merges": merges}
    if cap.options.get("revisions"):
        cap.info["inventory"][group]["hidden_columns"] = hidden


def workbook(cap, data, label, legacy=False):
    with ZipFile(io.BytesIO(data)) as archive:
        names = parts(archive)
        book = xml(archive.read("xl/workbook.xml"))
        relations = xml(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {r.get("Id"): r.get("Target") for r in relations if r.get("TargetMode") != "External"}
        properties = book.find("{*}workbookPr")
        epoch = MAC_EPOCH if attr(properties, "date1904") in ("true", "1") else WINDOWS_EPOCH
        strings = []
        if "xl/sharedStrings.xml" in names:
            strings = [string_text(s) for s in xml(archive.read("xl/sharedStrings.xml")).findall("{*}si")]
        formats = number_formats(archive, names)
        sheets = book.findall("{*}sheets/{*}sheet")
        if cap.options.get("revisions"):
            cap.info["sheets"] = [s.get("name") for s in sheets]
            cap.info["revision_parts"] = sorted(n for n in names if n.startswith("xl/revisions/"))
        for sheet in sheets:
            try:
                target = targets[attr(sheet, "id")]
                part = target.lstrip("/") if target.startswith("/") else "xl/" + target
                if "/worksheets/" not in part:
                    cap.issue(label, "非网格工作表 " + sheet.get("name", ""))
                    continue
                worksheet(cap, archive, part, label, sheet, strings, formats, epoch, legacy)
            except Exception as error:
                cap.issue(label + "/" + sheet.get("name", ""), error)
        if cap.options.get("revisions"):
            return  # Keep the original stored values. Never launch a desktop preview.
        if "xl/connections.xml" in names or "xl/vbaProject.bin" in names:
            cap.issue(label, "含外部连接或宏，仅静态读取文件内保存值")
        elif not legacy:
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "snapshot.xlsx"
                path.write_bytes(data)
                cap.office_preview("excel", path, source_label=label)


def embedded(cap, data, label):
    """Recognise OOXML packages, optional OLE Package streams and legacy Excel."""
    from capture import local_tool

    if data.startswith(b"PK"):
        workbook(cap, data, label)
        return
    if not data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        raise ValueError("嵌入对象格式待核")
    try:
        import olefile
    except ImportError:
        olefile = None
    if olefile:
        with olefile.OleFileIO(io.BytesIO(data)) as binary:
            if binary.exists("Package"):
                workbook(cap, binary.openstream("Package").read(), label)
                return
            if not any(binary.exists(n) for n in ("Workbook", "Book")):
                raise ValueError("OLE 对象内没有可识别的 Excel 数据流")
    elif "Workbook".encode("utf-16le") not in data and "Book".encode("utf-16le") not in data:
        raise ValueError("提取 OLE Package 需本机 olefile 支持，已保留附件")
    if not cap.options["office"]:
        raise ValueError("旧版内嵌 Excel 需要本机 Office")
    with tempfile.TemporaryDirectory() as temp:
        source, target = Path(temp) / "embedded.xls", Path(temp) / "copy.xlsx"
        source.write_bytes(data)
        local_tool("legacy", source, target)
        cap.issue(label, "旧版 Excel 兼容副本，缓存为打开后读数，原始缓存待核")
        workbook(cap, target.read_bytes(), label, legacy=True)
