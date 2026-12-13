"""Page-local PDF extraction with independent page images for visual verification."""
import io
from collections import Counter
import re

import pdfplumber
import pypdfium2 as pdfium
from pypdf import PdfReader



def bbox(obj):
    return tuple(float(obj[k]) for k in ("x0", "top", "x1", "bottom"))


def covers(bounds, box):
    left, top, right, bottom = bounds
    x0, y0, x1, y1 = box
    return left <= (x0+x1)/2 <= right and top <= (y0+y1)/2 <= bottom


def location(number, bounds):
    return f"PDF p.{number} 区域 " + ",".join(str(round(c, 1)) for c in bounds)


def png(image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def normalized(text):
    return re.sub(r"\s+", "", text).casefold()


def destination(reader, target):
    if hasattr(target, "get_object"):
        target = target.get_object()
    if isinstance(target, str):
        entry = reader.named_destinations.get(target)
        if entry:
            page = reader.get_destination_page_number(entry)
            if page is not None and page >= 0:
                return f"#pdf-page-{page+1}"
    if isinstance(target, list) and target:
        page = reader.get_page_number(target[0].get_object())
        if page is not None and page >= 0:
            return f"#pdf-page-{page+1}"
    return ""


def read_links(cap, reader, number, page, blocks):
    annotations = reader.pages[number-1].get("/Annots", [])
    if hasattr(annotations, "get_object"):
        annotations = annotations.get_object()
    for item in annotations:
        try:
            annot = item.get_object()
            if annot.get("/Subtype") != "/Link":
                continue
            action = annot.get("/A", {})
            if hasattr(action, "get_object"):
                action = action.get_object()
            target = str(action.get("/URI") or action.get("/F") or "")
            if not target:
                target = destination(reader, annot.get("/Dest", action.get("/D")))
            x0, y0, x1, y1 = map(float, annot["/Rect"])
            rect = (x0, float(page.height) - y1, x1, float(page.height) - y0)
            candidates = [b for b in blocks if "box" in b and
                          b["box"][0] <= rect[2] and rect[0] <= b["box"][2] and
                          b["box"][1] <= rect[3] and rect[1] <= b["box"][3]]
            host = candidates[0] if candidates else blocks[0]
            host.setdefault("links", []).append({"target": target, "label": host["text"], "box": rect})
            if len(candidates) != 1 or page.rotation:
                host.setdefault("risk", []).append("PDF 链接位置")
        except Exception as error:
            cap.issue(f"PDF p.{number} 链接", error)


def numbered_matrix(page, tables):
    """Recover borderless rows when only a coloured status column has grid lines.

    A consistent ID column, aligned multi-column headings and an increasing
    sequence of IDs in the PDF text stream must all agree. The stream order
    keeps wrapped text in its row even if the ID itself is vertically centred.
    """
    if not tables or not any(len(t.rows) >= 3 and len(t.columns) <= 3 for t in tables):
        return None
    bounds = (min(t.bbox[0] for t in tables), min(t.bbox[1] for t in tables),
              max(t.bbox[2] for t in tables), max(t.bbox[3] for t in tables))
    words = [w for w in page.extract_words(use_text_flow=True, x_tolerance=1, y_tolerance=1)
             if covers(bounds, bbox(w))]
    labels = {"id", "no.", "编号", "序号", "編號", "序號", "項次"}
    marker = next((w for w in words if w["text"].casefold() in labels
                   and w["x0"] < bounds[0] + .18 * (bounds[2]-bounds[0])), None)
    if not marker:
        return None
    height = float(marker["bottom"] - marker["top"])
    anchors = [i for i, w in enumerate(words)
               if abs(w["x0"] - marker["x0"]) <= height * 1.5
               and w["top"] > marker["bottom"]
               and re.fullmatch(r"(?:[A-Za-z]+[-_]?)?\d+(?:\.\d+)*", w["text"])]
    if len(anchors) < 3 or any(words[b]["top"] <= words[a]["top"] for a, b in zip(anchors, anchors[1:])):
        return None

    # Infer column starts from the whitespace in the header band. A short
    # second line at the same horizontal location belongs to the same heading.
    head = [w for w in words[:anchors[0]] if abs(w["top"] - marker["top"]) <= height]
    # Adjacent column names may touch. The repeated vertical edges of filled
    # cells are stronger boundaries than the whitespace separating those names.
    edges = Counter(round(x, 1) for rect in page.rects if float(rect["height"]) > height
                    for x in (rect["x0"], rect["x1"]))
    separators = sorted(x for x, count in edges.items() if count >= 3 and bounds[0] < x < bounds[2])
    bands = []
    for w in sorted(head, key=lambda part: part["x0"]):
        crosses = bool(bands) and any(bands[-1][0] < edge <= w["x0"] for edge in separators)
        if not bands or crosses or w["x0"] - bands[-1][1] > height * .6:
            bands.append([w["x0"], w["x1"]])
        else:
            bands[-1][1] = max(bands[-1][1], w["x1"])
    if len(bands) < 3:
        return None

    def by_column(entries):
        columns = [[] for _ in bands]
        for word in entries:
            index = max((i for i, (start, _) in enumerate(bands) if word["x0"] + height * .4 >= start),
                        default=0)
            columns[index].append(word["text"])
        return [" ".join(c) for c in columns]

    rows = []
    for begin, end in zip(anchors, anchors[1:] + [len(words)]):
        members = words[begin:end]
        cells = by_column(members)
        if not cells[0].startswith(words[begin]["text"]):
            return None
        region = (bounds[0], min(w["top"] for w in members), bounds[2], max(w["bottom"] for w in members))
        rows.append((region, words[begin]["text"], cells))
    caption = " ".join(w["text"] for w in words[:anchors[0]] if w not in head)
    return bounds, by_column(head), rows, caption


def page_content(cap, page, number, picture, outline, previous):
    w, h = float(page.width), float(page.height)
    full = (0, 0, w, h)
    tables = page.find_tables()
    matrix = numbered_matrix(page, tables)
    regions = [matrix[0]] if matrix else [t.bbox for t in tables]
    text_page = page.filter(lambda obj: obj["object_type"] != "char"
                            or not any(covers(region, bbox(obj)) for region in regions))
    lines = text_page.extract_text_lines(return_chars=False)
    events = [(bbox(line), "line", line["text"]) for line in lines]
    if matrix:
        events.append((matrix[0], "matrix", matrix))
    else:
        events.extend((tuple(table.bbox), "table", table.extract()) for table in tables)
    raw = "".join(line["text"] for line in lines)
    scanned = (not raw.strip() and not tables) or "(cid:" in raw or "\ufffd" in raw
    boxes = {bbox(obj) for obj in page.images if obj["width"] >= 10 and obj["height"] >= 10}
    vector = len(page.curves) + len(page.lines) + len(page.rects) > 8 and not tables
    if scanned or vector:
        boxes = {full}
    events.extend((coords, "image", None) for coords in boxes)
    start = len(cap.blocks)
    page_asset = cap.asset(png(picture), ".png")
    cap.info["inventory"][f"PDF p.{number}"] = {
        "chars": len(page.chars), "tables": len(tables), "images": len(page.images),
        "size": [w, h], "render": page_asset, "outline": outline,
    }
    tail = None
    # Keep every occurrence even if the image bytes are identical. Only asset storage deduplicates.
    table_index = 0
    # A visible gutter between two populated columns is evidence of a layout
    # that needs a separate reading order and a page-image cross-check.
    gutter = w * .5
    left_lines = [x for x in lines if float(x["x1"]) < gutter]
    right_lines = [x for x in lines if float(x["x0"]) > gutter]
    columns = len(left_lines) >= 3 and len(right_lines) >= 3 and not tables
    def reading_order(event):
        bounds = event[0]
        if columns:
            if bounds[0] > gutter:
                return (2, bounds[1], bounds[0])
            if bounds[2] < gutter:
                return (1, bounds[1], bounds[0])
            if bounds[1] > h * .8:
                return (3, bounds[1], bounds[0])
        return (0, bounds[1], bounds[0])

    for bounds, kind, value in sorted(events, key=reading_order):
        at = location(number, bounds)
        if kind == "line":
            matching = [level for title, level in outline if normalized(title) == normalized(value)]
            block = cap.add(at, value, "heading" if matching else "text", box=bounds,
                            level=matching[0] if matching else 0)
            if columns:
                block["risk"] = ["PDF 多栏阅读顺序"]
            if scanned or "(cid:" in value or "\ufffd" in value or page.rotation:
                block["risk"] = ["PDF 文字层待核"]
        elif kind == "matrix":
            _, names, rows, caption = value
            group = f"PDF p.{number}/表1"
            if caption:
                cap.add(at, caption, "text", box=bounds, risk=["表题与分组"])
            cap.add(f"{at}/表1/表头", " | ".join(names), "row", cells=names, header=names,
                    row=1, group=group, box=bounds, risk=["PDF 表格结构"])
            for i, (area, code, cells) in enumerate(rows, 2):
                cap.add(location(number, area) + f"/表1/行{i}", " | ".join(cells), "row",
                        cells=cells, header=names, group=group, row=i, box=area,
                        requirement_code=code, risk=["按编号恢复的 PDF 表格行"])
        elif kind == "table" and value:
            table_index += 1
            header = [v or "" for v in value[0]]
            group = f"PDF p.{number}/表{table_index}"
            if (previous and bounds[1] < h * 0.16 and previous[0] == header
                    and sum(bool(s.strip()) for s in header) >= 2):
                group = previous[1]
            if bounds[3] > h * 0.84:
                tail = header, group
            for index, row in enumerate(value, 1):
                cells = [v if v is not None else "〔网格待核〕" for v in row]
                cap.add(f"{at}/表{table_index}/行{index}", " | ".join(cells), "row",
                        cells=cells, header=header, group=group, row=index, box=bounds,
                        risk=["PDF 表格结构"])
        elif kind == "image":
            x0, y0, x1, y1 = bounds
            box = (max(0, int(x0*picture.width/w)), max(0, int(y0*picture.height/h)),
                   min(picture.width, round(x1*picture.width/w)), min(picture.height, round(y1*picture.height/h)))
            if box[2] <= box[0] or box[3] <= box[1]:
                cap.issue(at, "图像区域超出页边界")
                continue
            data = png(picture.crop(box))
            block = cap.image(at, data, ".png")
            block["box"] = bounds
            native = Counter(normalized(l["text"]) for l in lines if covers(bounds, bbox(l)))
            if native and block["text"]:
                ocr = []
                for line in block["text"].splitlines():
                    token = normalized(line)
                    if native[token] > 0:
                        native[token] -= 1
                    else:
                        ocr.append(line)
                block["text"] = "\n".join(ocr)
                block["risk"].append("混合图文去重")
    blocks = cap.blocks[start:]
    if not blocks:
        blocks = [cap.add(at if events else f"PDF p.{number}", "空白页待核", "image",
                          assets=[page_asset], needs="visual", risk=["空白页"])]
    blocks[0].setdefault("marks", []).append(f"pdf-page-{number}")
    for block in blocks:
        block["page_image"] = page_asset
    return blocks, tail


def read_pdf(cap):
    reader = PdfReader(cap.path)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF 已加密")
    cap.info["inventory"]["pages"] = len(reader.pages)
    outline = {}

    def visit(entries, level=1):
        for item in entries:
            if isinstance(item, list):
                visit(item, level + 1)
            else:
                page = reader.get_destination_page_number(item)
                if page is not None:
                    outline.setdefault(page, []).append((item.title, level))

    try:
        visit(reader.outline)
    except Exception as error:
        cap.issue("PDF 目录", error)
    renders = pdfium.PdfDocument(str(cap.path))
    try:
        with pdfplumber.open(cap.path) as pdf:
            previous = None
            for index, page in enumerate(pdf.pages):
                try:
                    rendered = renders[index]
                    scale = min(2.5, 3500 / max(rendered.get_size()))
                    image = rendered.render(scale=scale).to_pil().convert("RGB")
                    rendered.close()
                    blocks, previous = page_content(cap, page, index + 1, image,
                                                    outline.get(index, []), previous)
                    read_links(cap, reader, index + 1, page, blocks)
                except Exception as error:
                    cap.issue(f"PDF p.{index+1}", error)
                    previous = None
                finally:
                    page.close()
    finally:
        renders.close()
