"""Iterative DjVu Lisp S-expression parser for outlines (bookmarks) and hidden text."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence, Tuple, Union

from .models import BookmarkNode, PageTextData, TextLine, TextSpan


@dataclass
class Symbol:
    name: str


SExpr = Union[Symbol, str, int, List["SExpr"]]


def _decode_djvu_escaped_string(raw: str) -> str:
    """
    Decode DjVu double-quoted string contents, supporting both direct UTF-8 characters
    (when invoked with `djvused -u`) and octal byte escapes (e.g. `\\303\\251`) or C escapes.
    """
    out_chunks: List[str] = []
    byte_buf = bytearray()

    def flush_bytes() -> None:
        if byte_buf:
            out_chunks.append(byte_buf.decode("utf-8", errors="replace"))
            byte_buf.clear()

    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch != "\\":
            flush_bytes()
            out_chunks.append(ch)
            i += 1
            continue

        i += 1
        if i >= n:
            flush_bytes()
            out_chunks.append("\\")
            break

        esc = raw[i]
        if "0" <= esc <= "7":
            oct_digits = esc
            i += 1
            for _ in range(2):
                if i < n and "0" <= raw[i] <= "7":
                    oct_digits += raw[i]
                    i += 1
                else:
                    break
            byte_buf.append(int(oct_digits, 8) & 0xFF)
            continue

        flush_bytes()
        i += 1
        mapping = {
            "n": "\n",
            "r": "\r",
            "t": "\t",
            "b": "\b",
            "f": "\f",
            "v": "\v",
            "a": "\a",
            "\\": "\\",
            '"': '"',
        }
        out_chunks.append(mapping.get(esc, esc))

    flush_bytes()
    return "".join(out_chunks)


def parse_sexpr_all(text: str) -> List[SExpr]:
    """Parse zero or more S-expressions from text using an iterative stack (no recursion limit)."""
    text = text.lstrip("\ufeff")
    results: List[SExpr] = []
    stack: List[List[SExpr]] = []

    i = 0
    n = len(text)

    def emit(token: SExpr) -> None:
        if stack:
            stack[-1].append(token)
        else:
            results.append(token)

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == ";":
            # Lisp line comment outside strings
            nl = text.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "(":
            stack.append([])
            i += 1
            continue
        if ch == ")":
            if stack:
                completed = stack.pop()
                emit(completed)
            i += 1
            continue
        if ch == '"':
            i += 1
            start = i
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    break
                i += 1
            raw_str = text[start:i]
            if i < n and text[i] == '"':
                i += 1
            emit(_decode_djvu_escaped_string(raw_str))
            continue

        # Symbol or integer atom
        start = i
        while i < n and (not text[i].isspace()) and text[i] not in '()"':
            i += 1
        atom = text[start:i]
        if atom.lstrip("-").isdigit():
            try:
                emit(int(atom))
                continue
            except ValueError:
                pass
        emit(Symbol(atom))

    # Close any truncated trailing lists gracefully
    while stack:
        completed = stack.pop()
        emit(completed)

    return results


def resolve_bookmark_target(
    raw_target: str,
    page_count: int,
    component_to_page: Dict[str, int] | None = None,
) -> int:
    """Resolve a DjVu bookmark target ('#12', '#p0012.djvu', etc.) to a 1-based page number."""
    target = (raw_target or "").strip()
    if not target:
        return 0

    clean = target[1:].strip() if target.startswith("#") else target
    if not clean:
        return 0

    if clean.isdigit():
        p = int(clean)
        if page_count > 0:
            return max(1, min(page_count, p))
        return max(1, p)

    if component_to_page:
        for candidate in (clean, clean.lower(), PathLikeName(clean)):
            if candidate in component_to_page:
                p = component_to_page[candidate]
                return max(1, min(page_count, p)) if page_count > 0 else max(1, p)

    return 0


def PathLikeName(raw: str) -> str:
    return raw.replace("\\", "/").rsplit("/", 1)[-1].lower()


def parse_djvu_outline(
    outline_sexpr_text: str,
    page_count: int,
    component_to_page: Dict[str, int] | None = None,
) -> List[BookmarkNode]:
    """Parse `djvused -u -e print-outline` output into a tree of BookmarkNode items."""
    exprs = parse_sexpr_all(outline_sexpr_text)
    if not exprs:
        return []

    comp_map: Dict[str, int] = {}
    if component_to_page:
        for k, v in component_to_page.items():
            comp_map[k] = v
            comp_map[k.lower()] = v

    def parse_entry(item: SExpr) -> BookmarkNode | None:
        if not isinstance(item, list) or len(item) < 2:
            return None
        title_raw = item[0]
        target_raw = item[1]
        if not isinstance(title_raw, str):
            return None
        title = " ".join(title_raw.replace("\r", " ").replace("\n", " ").split()).strip()
        if not title:
            title = "(Untitled)"
        raw_target = target_raw if isinstance(target_raw, str) else ""
        page = resolve_bookmark_target(raw_target, page_count, comp_map)

        children: List[BookmarkNode] = []
        for sub in item[2:]:
            child_node = parse_entry(sub)
            if child_node is not None:
                children.append(child_node)

        if page <= 0:
            # Inherit first valid descendant page or default to page 1
            for ch in children:
                if ch.page > 0:
                    page = ch.page
                    break
            if page <= 0:
                page = 1

        return BookmarkNode(
            title=title,
            page=page,
            raw_target=raw_target,
            children=children,
        )

    roots: List[BookmarkNode] = []
    for expr in exprs:
        if isinstance(expr, list) and expr:
            head = expr[0]
            if isinstance(head, Symbol) and head.name.lower() == "bookmarks":
                for child in expr[1:]:
                    parsed = parse_entry(child)
                    if parsed is not None:
                        roots.append(parsed)
    return roots


def bookmarks_to_pymupdf_toc(
    bookmarks: Sequence[BookmarkNode],
    page_count: int,
) -> List[List[Any]]:
    """
    Flatten BookmarkNode hierarchy into PyMuPDF `set_toc` format `[[lvl, title, page], ...]`,
    guaranteeing PyMuPDF's level invariants (`first lvl == 1` and `lvl <= prev_lvl + 1`).
    """
    raw_rows: List[Tuple[int, str, int]] = []

    def walk(nodes: Sequence[BookmarkNode], depth: int) -> None:
        for node in nodes:
            target_page = max(1, min(page_count, node.page if node.page > 0 else 1))
            clean_title = node.title.strip() or "(Untitled)"
            raw_rows.append((depth, clean_title, target_page))
            if node.children:
                walk(node.children, depth + 1)

    walk(bookmarks, 1)
    if not raw_rows:
        return []

    normalized: List[List[Any]] = []
    prev_lvl = 0
    for lvl, title, page in raw_rows:
        if not normalized:
            eff_lvl = 1
        else:
            eff_lvl = max(1, min(lvl, prev_lvl + 1))
        normalized.append([eff_lvl, title, page])
        prev_lvl = eff_lvl

    return normalized


def _cluster_spans_into_lines(word_spans: Sequence[TextSpan]) -> List[TextLine]:
    """
    Group ordered word spans into horizontal TextLine runs, splitting only when vertical
    overlap breaks or X jumps backward (e.g. wrapped lines inside a para/region zone).
    """
    lines: List[TextLine] = []
    cur_words: List[TextSpan] = []

    def flush_cur() -> None:
        if not cur_words:
            return
        lines.append(
            TextLine(
                xmin=min(w.xmin for w in cur_words),
                ymin=min(w.ymin for w in cur_words),
                xmax=max(w.xmax for w in cur_words),
                ymax=max(w.ymax for w in cur_words),
                words=list(cur_words),
            )
        )
        cur_words.clear()

    for sp in word_spans:
        if not cur_words:
            cur_words.append(sp)
            continue

        prev = cur_words[-1]
        prev_h = max(1, prev.ymax - prev.ymin)
        cur_h = max(1, sp.ymax - sp.ymin)
        overlap_y = min(prev.ymax, sp.ymax) - max(prev.ymin, sp.ymin)
        same_band = overlap_y >= -0.15 * min(prev_h, cur_h) and abs(
            0.5 * (prev.ymin + prev.ymax) - 0.5 * (sp.ymin + sp.ymax)
        ) <= 0.75 * max(prev_h, cur_h)
        not_wrapped_back = sp.xmin >= prev.xmin - max(16, prev_h // 2)

        if same_band and not_wrapped_back:
            cur_words.append(sp)
        else:
            flush_cur()
            cur_words.append(sp)

    flush_cur()
    return lines


def parse_djvu_page_text(
    page_sexpr: SExpr,
    page_number: int = 1,
    fallback_width: int = 0,
    fallback_height: int = 0,
) -> PageTextData:
    """
    Extract positioned TextLine runs, word TextSpan items, and readable plain text from a
    single DjVu `(page ...)` S-expression produced by `djvused -u -e print-txt`.
    """
    if not isinstance(page_sexpr, list) or len(page_sexpr) < 6:
        return PageTextData(page_number, fallback_width, fallback_height)

    head = page_sexpr[0]
    if not isinstance(head, Symbol) or head.name.lower() != "page":
        return PageTextData(page_number, fallback_width, fallback_height)

    try:
        px0, py0, px1, py1 = int(page_sexpr[1]), int(page_sexpr[2]), int(page_sexpr[3]), int(page_sexpr[4])
    except (TypeError, ValueError):
        px0, py0, px1, py1 = 0, 0, fallback_width, fallback_height

    djvu_w = fallback_width if fallback_width > 0 else max(px1, px1 - px0)
    djvu_h = fallback_height if fallback_height > 0 else max(py1, py1 - py0)

    spans: List[TextSpan] = []
    text_lines: List[TextLine] = []
    plain_lines: List[str] = []

    def collect_leaf_text(node: SExpr) -> str:
        if isinstance(node, str):
            return node
        if isinstance(node, list) and len(node) >= 6 and isinstance(node[0], Symbol):
            ztype = node[0].name.lower()
            parts = [collect_leaf_text(sub) for sub in node[5:]]
            sep = "" if ztype == "word" else " "
            return sep.join(p for p in parts if p)
        return ""

    def visit_zone(node: SExpr, inside_line: bool = False) -> None:
        if not isinstance(node, list) or len(node) < 6 or not isinstance(node[0], Symbol):
            return
        ztype = node[0].name.lower()
        try:
            xmin, ymin, xmax, ymax = int(node[1]), int(node[2]), int(node[3]), int(node[4])
        except (TypeError, ValueError):
            return

        payload = node[5:]
        child_lists = [c for c in payload if isinstance(c, list)]
        str_leaves = [c for c in payload if isinstance(c, str)]

        if ztype == "word":
            # Collapse char children inside a word so whole-word PDF search works cleanly
            word_text = collect_leaf_text(node).strip()
            if word_text and xmax > xmin and ymax > ymin:
                spans.append(TextSpan(xmin, ymin, xmax, ymax, word_text))
            return

        if ztype == "line":
            if child_lists:
                before = len(spans)
                for ch in child_lists:
                    visit_zone(ch, inside_line=True)
                added = spans[before:]
                if added:
                    # Keep words grouped in this line, splitting only on anomalous X wrap-backs
                    sub_lines = _cluster_spans_into_lines(added)
                    if len(sub_lines) == 1:
                        text_lines.append(
                            TextLine(
                                xmin=min(xmin, sub_lines[0].xmin),
                                ymin=min(ymin, sub_lines[0].ymin),
                                xmax=max(xmax, sub_lines[0].xmax),
                                ymax=max(ymax, sub_lines[0].ymax),
                                words=sub_lines[0].words,
                            )
                        )
                    else:
                        text_lines.extend(sub_lines)
                    plain_lines.append(" ".join(s.text for s in added))
            elif str_leaves:
                txt = " ".join(s.strip() for s in str_leaves if s.strip())
                if txt:
                    plain_lines.append(txt)
                    if xmax > xmin and ymax > ymin:
                        sp = TextSpan(xmin, ymin, xmax, ymax, txt)
                        spans.append(sp)
                        text_lines.append(TextLine(xmin, ymin, xmax, ymax, words=[sp]))
            return

        if child_lists:
            # Check if this container directly holds `word` children without `line` wrappers
            direct_words = [
                ch for ch in child_lists
                if isinstance(ch, list) and ch and isinstance(ch[0], Symbol) and ch[0].name.lower() == "word"
            ]
            if direct_words and len(direct_words) == len(child_lists) and not inside_line:
                before = len(spans)
                for ch in child_lists:
                    visit_zone(ch, inside_line=True)
                added = spans[before:]
                if added:
                    clustered = _cluster_spans_into_lines(added)
                    text_lines.extend(clustered)
                    for cl in clustered:
                        plain_lines.append(" ".join(w.text for w in cl.words))
            else:
                for ch in child_lists:
                    visit_zone(ch, inside_line=inside_line)
            if ztype in ("para", "region", "column") and plain_lines and plain_lines[-1] != "":
                plain_lines.append("")
        elif str_leaves:
            full_str = "\n".join(s for s in str_leaves if s.strip())
            if not full_str.strip():
                return
            lines = [ln.strip() for ln in full_str.splitlines() if ln.strip()]
            plain_lines.extend(lines)
            if xmax > xmin and ymax > ymin and lines:
                total_h = ymax - ymin
                step = total_h / len(lines)
                for idx, ln_txt in enumerate(lines):
                    ly_max = int(round(ymax - idx * step))
                    ly_min = int(round(ymax - (idx + 1) * step))
                    if ly_max > ly_min:
                        sp = TextSpan(xmin, ly_min, xmax, ly_max, ln_txt)
                        spans.append(sp)
                        text_lines.append(TextLine(xmin, ly_min, xmax, ly_max, words=[sp]))

    visit_zone(page_sexpr)

    # Fallback if spans were populated without text_lines
    if spans and not text_lines:
        text_lines = _cluster_spans_into_lines(spans)

    while plain_lines and plain_lines[-1] == "":
        plain_lines.pop()

    plain_text = "\n".join(plain_lines)
    return PageTextData(
        page_number=page_number,
        djvu_width=djvu_w,
        djvu_height=djvu_h,
        spans=spans,
        lines=text_lines,
        plain_text=plain_text,
    )
