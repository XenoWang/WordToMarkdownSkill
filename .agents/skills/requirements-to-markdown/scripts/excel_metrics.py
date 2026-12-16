"""Index named rows and their column context. Match evidence without inventing historical values."""
from collections import defaultdict
from dataclasses import dataclass
import re

from openpyxl.utils.cell import get_column_letter

from excel_history import norm, shown


LABELS = set("指标名称 指标名 指标 业务指标 数据项 口径名称 指标中文名 字段名 字段名称 字段 属性 规则名称 规则项 维度名称 参数名称 参数名 名称 项目 统计指标 metric field name".split())
VALUES = set("值 当前值 取值 取值规则 默认值 参数值 说明 定义 内容 规则 业务规则 口径 口径说明 指标定义 字段说明 value definition".split())
HEADERS = LABELS | VALUES | set(
    "模块 场景 分类 业务域 指标分类 指标口径 统计口径 计算口径 计算公式 分子 分母 过滤条件 排除条件 去重规则 去重方式 "
    "统计周期 时间窗口 时间口径 更新时间 更新频率 统计粒度 数据来源 来源表 数据类型 备注 单位 负责人 英文名 校验规则 "
    "适用范围 维度 示例 指标值 数据源 取数逻辑 序号".split())
SCENE = {"场景", "模块", "业务域", "分类", "指标分类", "维度"}
EXCLUDED = re.compile(r"不调整|不修改|未调整|无需修改|保持不变|不变|除外|不涉及|沿用原")
PLANNED = re.compile(r"暂缓|计划|拟新增|拟删除|待定|取消删除|暂不")
REFERENCE = re.compile(r"(?:参照|参考|引用|沿用|依据)\s*[《【“]?\s*$")
# These fragments alone do not identify a metric. Still allow exact field or row matches.
GENERIC_HINTS = {"首次", "发布", "业务", "指标", "说明", "口径", "数据", "记录", "调整", "修改",
                 "更新", "优化", "新增", "删除", "变更", "规则", "字段", "统计"}


@dataclass
class Record:
    sheet: str
    title: str
    label: str
    scene: str
    row: int
    label_col: int
    cells: dict
    headers: dict
    hidden: bool

    @property
    def addr(self):
        return f"{get_column_letter(self.label_col)}{self.row}"

    def context(self):
        return " / ".join(s for s in (self.title, self.scene, self.label) if s)


def build_rows(grid, ignored):
    """Walk sparse blocks. Keep row and header addresses even for side-by-side tables."""
    tables = []
    titles = {}
    for r, source in sorted(grid.rows.items()):
        row = {c: x for c, x in source.items() if (r, c) not in ignored and shown(x).strip()}
        if not row:
            continue
        values = {c: shown(x).strip() for c, x in row.items()}
        positions = sorted(values)
        # A merged parent or a standalone section heading belongs to the next header, not its body.
        if len(row) == 1 and (not tables or any(a == r and end > positions[0]
                                                 for a, _, end in grid.merges.get(positions[0], []))):
            titles[positions[0]] = next(iter(values.values()))
            tables = [t for t in tables if t[0] != positions[0]]
            continue
        cuts = [positions[0]]
        for prev, c in zip(positions, positions[1:]):
            if c > prev + 1 or (norm(values[c]) in LABELS and
                                any(norm(values[k]) in LABELS for k in range(cuts[-1], c) if k in values)):
                cuts.append(c)
        for a, stop in zip(cuts, cuts[1:] + [positions[-1] + 1]):
            cols = {c: values[c] for c in positions if a <= c < stop}
            keys = {c: norm(v) for c, v in cols.items()}
            named = [c for c, key in keys.items() if key in LABELS]
            if len(cols) < 2 or not (named or len(set(keys.values()) & HEADERS) >= 2):
                continue
            b = max(cols)
            title = titles.get(a, "")
            headers = {}
            for c, v in cols.items():
                parents = [grid.get(first, start) for start, ranges in grid.merges.items()
                           for first, last, end in ranges if last == r - 1 and start <= c <= end and start != end]
                headers[c] = {"name": v, "at": f"{get_column_letter(c)}{r}",
                              "parent": " / ".join(p for p in parents if p != title)}
            tables = [t for t in tables if t[1] < a or t[0] > b]
            tables.append((a, b, named[0] if named else a, headers, title, r))
        used = set()
        for a, b, key, headers, title, start in tables:
            if start == r:
                used.update(headers)
                continue
            cells = {c: row[c] for c in headers if c in row}
            if not cells:
                continue
            label = grid.get(r, key, merged=True)
            scene = " / ".join(grid.get(r, c, True) for c, h in headers.items()
                               if norm(h["name"]) in SCENE and c != key and grid.get(r, c, True))
            if label:
                used.update(cells)
                yield Record(grid.name, title, label, scene, r, key, cells, headers, r in grid.hidden)
        # Non-tabular lines remain searchable, but cannot identify a value column.
        for c in positions:
            if c not in used and len(norm(values[c])) >= 2:
                yield Record(grid.name, "", values[c], "", r, c, {c: row[c]}, {}, r in grid.hidden)


def role_for(text, name):
    if not name:
        return "候选"
    before, _, after = text.partition(name)
    if REFERENCE.search(before) or after.lstrip("】》” ").startswith("仅供参考"):
        return "仅引用"
    if EXCLUDED.search(text):
        return "排除"
    if PLANNED.search(text):
        return "计划或取消"
    return "日志点名"


def address(sheet, cell):
    return f"{sheet}!{cell}"


def details(record, col, role, reason):
    head = record.headers.get(col, {})
    cell = record.cells.get(col) if col is not None else None
    display = shown(cell) if cell else None
    at = cell["cell"] if cell else record.addr
    position = address(record.sheet, at)
    return {"sheet": record.sheet, "at": position, "role": role, "reason": reason,
            "context": record.context(), "hidden_row": record.hidden,
            "label_at": record.addr, "header": head.get("name"), "header_at": head.get("at"),
            "parent": head.get("parent"), "current": display,
            "raw": cell.get("raw") if cell else None, "type": cell.get("type") if cell else None,
            "formula": cell.get("formula") if cell else None,
            "has_cache": cell.get("has_cache") if cell else None,
            "level": "单元格" if cell else "行或文本"}


def grams(text):
    return {text[i:i+2] for i in range(len(text)-1)}


class MetricIndex:
    def __init__(self, grids, log_sheet, ignored):
        self.names = [n for n in grids if n != log_sheet]
        self.incomplete = any(g.state == "unread" for g in grids.values())
        self.records = []
        self.labels = defaultdict(list)
        self.headers = defaultdict(set)
        self.by_sheet = defaultdict(list)
        self.hints = defaultdict(set)
        self.blocks = defaultdict(set)
        for name, grid in grids.items():
            for row in build_rows(grid, ignored if name == log_sheet else set()):
                # Keep independent business tables on the log tab, not its free-text masthead.
                if name == log_sheet and not row.headers:
                    continue
                idx = len(self.records)
                self.records.append(row)
                self.by_sheet[name].append(idx)
                key = norm(row.label)
                if len(key) >= 2:
                    self.labels[key].append(idx)
                    for g in grams(key[:160]):
                        self.hints[g].add(idx)
                for h in row.headers.values():
                    self.headers[norm(h["name"])].add(idx)
                if row.headers:
                    self.blocks[name].add(next(iter(row.headers.values()))["at"])
        self.terms = defaultdict(set)
        for word in self.labels.keys() | self.headers.keys():
            if len(word) >= 2:
                self.terms[word[:2]].add(word)

    def match(self, text):
        # Literal sheet names are preferred over substrings of a longer named sheet.
        named = []
        rest = text
        for name in sorted(self.names, key=len, reverse=True):
            if name in rest:
                named.append(name)
                rest = rest.replace(name, " ")
        query = norm(rest)
        terms = {t for g in grams(query) for t in self.terms.get(g, ()) if t in query}
        label_terms = {t for t in terms if t in self.labels}
        label_terms = {t for t in label_terms if not any(t != u and t in u for u in label_terms)}
        candidates = {i for t in label_terms for i in self.labels[t]}
        header_terms = {t for t in terms if t in self.headers and t not in LABELS}
        header_terms = {t for t in header_terms if not any(t != u and t in u for u in header_terms)}
        matched = []
        for name in named or [None]:
            role = role_for(text, name)
            if not name and (EXCLUDED.search(text) or PLANNED.search(text)):
                role = "排除" if EXCLUDED.search(text) else "计划或取消"
            def in_scope(idx):
                return name is None or self.records[idx].sheet == name

            pool = {i for i in candidates if in_scope(i)}
            approximate = not pool
            if not pool and header_terms and not label_terms:
                pool = {i for t in header_terms for i in self.headers[t] if in_scope(i)}
            if not pool and not label_terms:
                pool = {i for g in grams(query) - GENERIC_HINTS for i in self.hints.get(g, ()) if in_scope(i)}
            specific = {i for i in pool if any(norm(k) and norm(k) in query
                        for k in (self.records[i].scene, self.records[i].title))}
            if specific:
                pool = specific
            if not pool and name:
                matched.append({"sheet": name, "role": role, "at": name, "level": "工作表",
                                "reason": "仅定位到表名", "context": "", "current": None})
            for i in sorted(pool):
                row = self.records[i]
                cols = [c for c, h in row.headers.items() if norm(h["name"]) in header_terms and c != row.label_col]
                if not cols and not header_terms:
                    value_cols = [c for c, h in row.headers.items() if norm(h["name"]) in VALUES]
                    if len(value_cols) == 1 and len(row.headers) <= 3:
                        cols = value_cols
                confirmed = (len(pool) == 1 and not approximate and bool(row.headers)
                             and (name or not self.incomplete))
                status = role
                if role in {"候选", "日志点名"}:
                    status = ("日志点名" if name else "上下文定位") if confirmed else "候选"
                reason = "部分文字或表头命中" if approximate else "行标题命中"
                if name:
                    reason = "表名明确，" + reason
                for c in cols or [None]:
                    why = reason + ("，列标题命中" if c and header_terms else "")
                    matched.append(details(row, c, status, why))
        return matched


def compare(old, current):
    """Conservative endpoint comparison. Never apportion changes to intermediate releases."""
    def grouped(index):
        result = defaultdict(list)
        for row in index.records:
            if not row.headers:
                continue
            for c, h in row.headers.items():
                if c != row.label_col:
                    key = row.sheet, row.title, row.scene, row.label, h["parent"], h["name"]
                    result[key].append((row, c))
        return result

    left, right = grouped(old), grouped(current)
    for key in sorted(left.keys() | right.keys()):
        a, b = left.get(key, []), right.get(key, [])
        if not any(c in row.cells for row, c in a + b):
            continue  # Decorative header or empty placeholder, not an observed business value.
        if len(a) != 1 or len(b) != 1:
            yield {"kind": "未对齐", "key": key,
                   "left": [address(r.sheet, f"{get_column_letter(c)}{r.row}") for r, c in a],
                   "right": [address(r.sheet, f"{get_column_letter(c)}{r.row}") for r, c in b]}
            continue
        (u, cu), (v, cv) = a[0], b[0]
        x, y = u.cells.get(cu), v.cells.get(cv)
        if x is None and y is None:
            continue
        x, y = x or {}, y or {}
        if not x or not y:
            kind = "一侧未取到值"
        elif x.get("formula") != y.get("formula"):
            kind = "公式"
        elif x.get("raw") != y.get("raw") or x.get("type") != y.get("type"):
            kind = "缓存" if "formula" in x else "内容"
        elif x.get("format") != y.get("format"):
            kind = "格式"
        elif x["cell"] != y["cell"]:
            kind = "位置"
        else:
            continue
        yield {"kind": kind, "key": key, "before": x, "after": y,
               "left": [address(u.sheet, f"{get_column_letter(cu)}{u.row}")],
               "right": [address(v.sheet, f"{get_column_letter(cv)}{v.row}")]}
