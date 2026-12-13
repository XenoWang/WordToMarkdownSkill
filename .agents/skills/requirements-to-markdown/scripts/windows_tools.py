"""Isolated Windows helpers for desktop Excel and native OCR."""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
from pathlib import Path
import sys


async def read_image(source: Path):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage import StorageFile

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows OCR 缺少可用的识别语言包")
    file = await StorageFile.get_file_from_path_async(str(source))
    with closing(await file.open_read_async()) as stream:
        decoder = await BitmapDecoder.create_async(stream)
        with closing(await decoder.get_software_bitmap_async()) as bitmap:
            result = await engine.recognize_async(bitmap)
            return {
                "language": engine.recognizer_language.language_tag,
                "text": "\n".join(line.text for line in result.lines),
            }


def sheet_evidence(sheet):
    used = sheet.UsedRange
    first_and_last = sorted({1, int(used.Rows.Count)})
    sample_width = min(12, int(used.Columns.Count))
    samples = []
    for row in first_and_last:
        for column in range(1, sample_width + 1):
            cell = used.Cells.Item(row, column)
            samples.append({"address": cell.Address, "displayed": cell.Text})
    return {"name": sheet.Name, "range": used.Address, "visible": int(sheet.Visible),
            "displayedSamples": samples}


def read_workbook(source: Path, target: Path | None = None):
    import pythoncom
    from win32com.client import DispatchEx

    if target is not None and (target.suffix.lower() != ".xlsx" or target.exists()):
        raise ValueError("旧版工作簿需要一个新的 xlsx 副本路径")
    pythoncom.CoInitialize()
    try:
        print("stage=excel.create", file=sys.stderr, flush=True)
        excel = DispatchEx("Excel.Application")
        try:
            excel.Visible = False
            excel.DisplayAlerts = False
            excel.EnableEvents = False
            excel.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
            print("stage=excel.open", file=sys.stderr, flush=True)
            # UpdateLinks=0, ReadOnly=True. The caller supplies a private copy.
            book = excel.Workbooks.Open(str(source), 0, True)
            try:
                print("stage=excel.sheets", file=sys.stderr, flush=True)
                sheets = [sheet_evidence(sheet) for sheet in book.Worksheets]
                if target is not None:
                    print("stage=excel.save-copy", file=sys.stderr, flush=True)
                    book.SaveAs(str(target), 51)  # xlOpenXMLWorkbook
                return {"type": "excel", "workbook": source.name, "sheets": sheets}
            finally:
                book.Close(False)
        finally:
            excel.Quit()
    finally:
        pythoncom.CoUninitialize()


def main():
    action, filename, *args = sys.argv[1:]
    source = Path(filename).resolve(strict=True)
    if action == "ocr" and not args:
        result = asyncio.run(read_image(source))
    elif action == "excel" and not args:
        result = read_workbook(source)
    elif action == "legacy" and len(args) == 1:
        result = read_workbook(source, Path(args[0]).resolve())
    else:
        raise ValueError("未知的 Windows 辅助操作或参数")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
