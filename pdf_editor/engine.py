"""PDF 核心引擎：封装 PyMuPDF, 负责文档打开、页面操作、批注渲染与导出。

设计要点:
- self.doc 始终保持"干净" (不含未导出的批注), 批注以数据结构保存在内存中,
  导出时复制到临时文档再烘焙, 保证预览/坐标一致性。
- 所有坐标一律使用 PDF 页面坐标系 (points), 由 UI 层负责与屏幕像素换算。
"""
from __future__ import annotations

import fitz  # PyMuPDF


class PdfEngine:
    def __init__(self):
        self.doc: fitz.Document | None = None
        self.source_path: str | None = None

    # ---------- 文档生命周期 ----------

    def open(self, path: str):
        self.close()
        self.doc = fitz.open(path)
        self.source_path = path

    def close(self):
        if self.doc is not None:
            self.doc.close()
        self.doc = None
        self.source_path = None

    @property
    def is_open(self) -> bool:
        return self.doc is not None

    @property
    def page_count(self) -> int:
        return self.doc.page_count if self.doc else 0

    def page_size(self, index: int) -> tuple[float, float]:
        """返回页面的原始宽高 (PDF 坐标, 已含旋转)。"""
        rect = self.doc[index].rect
        return rect.width, rect.height

    # ---------- 渲染 ----------

    def render_png(self, index: int, zoom: float) -> tuple[bytes, int, int]:
        """把指定页渲染为 PNG 字节流, 返回 (png_bytes, 像素宽, 像素高)。"""
        page = self.doc[index]
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), annots=False)
        return pix.tobytes("png"), pix.width, pix.height

    # ---------- 原文定位 (内容编辑) ----------

    def find_line_at(self, index: int, pdf_x: float, pdf_y: float):
        """返回点击处命中的文本行信息, 未命中返回 None。

        返回 dict: {'text','rect'(涂销区),'pos'(新文字基线),'size','rgb'}
        """
        page = self.doc[index]
        d = page.get_text("dict")
        best = None
        for block in d.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                x0, y0, x1, y1 = line["bbox"]
                if not (x0 - 2 <= pdf_x <= x1 + 2 and y0 - 2 <= pdf_y <= y1 + 2):
                    continue
                spans = line.get("spans", [])
                text = "".join(s.get("text", "") for s in spans)
                if not text.strip() or not spans:
                    continue
                # 取字号最大、字符最多的 span 作为主样式
                dom = max(spans, key=lambda s: (s.get("size", 0), len(s.get("text", ""))))
                color_int = dom.get("color", 0)
                rgb = ((color_int >> 16) & 255, (color_int >> 8) & 255, color_int & 255)
                # 新文字基线: 行左端 x, 各 span 基线 y 的最大值
                origin_x = min(s["origin"][0] for s in spans)
                origin_y = max(s["origin"][1] for s in spans)
                size = dom.get("size", 12)
                best = {
                    "text": text,
                    "rect": (x0 - 1, y0 - 1, x1 + 1, y1 + 1),
                    "pos": (origin_x, origin_y),
                    "size": round(size, 1),
                    "rgb": rgb,
                }
                return best
        return None

    # ---------- 页面操作 ----------

    def delete_page(self, index: int):
        self.doc.delete_page(index)

    def rotate_page(self, index: int, degrees: int):
        page = self.doc[index]
        page.set_rotation((page.rotation + degrees) % 360)

    def move_page(self, index: int, delta: int) -> int:
        """把第 index 页前移/后移 delta, 返回移动后的新索引。"""
        target = max(0, min(self.page_count - 1, index + delta))
        if target == index:
            return index
        order = list(range(self.page_count))
        order.insert(target, order.pop(index))
        self.doc.select(order)
        return target

    def insert_pdf(self, path: str, start_at: int = -1) -> int:
        """在 start_at 位置插入另一个 PDF 的全部页面, 返回插入的页数。"""
        other = fitz.open(path)
        count = other.page_count
        try:
            self.doc.insert_pdf(other, start_at=start_at)
        finally:
            other.close()
        return count

    def merge_pdfs(self, paths: list[str]) -> int:
        """把多个 PDF 追加到文档末尾, 返回新增页数。"""
        total = 0
        for p in paths:
            total += self.insert_pdf(p, start_at=-1)
        return total

    def extract_pages(self, indices: list[int], out_path: str):
        """把指定页面提取导出为一个新 PDF。"""
        out = fitz.open()
        try:
            for i in sorted(indices):
                out.insert_pdf(self.doc, from_page=i, to_page=i)
            out.save(out_path)
        finally:
            out.close()

    # ---------- 批注烘焙与导出 ----------

    def save_with_annotations(self, out_path: str, annotations: dict[int, list[dict]],
                              edits: dict[int, list[dict]] | None = None):
        """把内存批注与原文编辑渲染进文档副本并导出到 out_path。

        annotations: {页索引: [批注dict, ...]}
        批注dict 结构见 ui.py:
          text     : {'type':'text', 'pos':(x,y), 'text':str, 'size':float, 'rgb':(r,g,b)}
          highlight: {'type':'highlight', 'rect':(x0,y0,x1,y1), 'rgb':(r,g,b)}
          image    : {'type':'image', 'pos':(x,y), 'width':float, 'data':png_bytes}
        edits: {页索引: [{'rect','pos','text','size','rgb'}, ...]} —— 涂销原文后同位重写
        """
        edits = edits or {}
        tmp = fitz.open()
        try:
            tmp.insert_pdf(self.doc)
            # 阶段 1: 对原文编辑区域施加涂销 (真正删除底层文字)
            for page_index, ops in edits.items():
                if not (0 <= page_index < tmp.page_count):
                    continue
                page = tmp[page_index]
                for op in ops:
                    page.add_redact_annot(fitz.Rect(*op["rect"]))
                page.apply_redactions(
                    images=getattr(fitz, "PDF_REDACT_IMAGE_NONE", 0),
                    graphics=getattr(fitz, "PDF_REDACT_LINE_ART_NONE", 0),
                )
            # 阶段 2: 在原基线位置写回新文字
            for page_index, ops in edits.items():
                if not (0 <= page_index < tmp.page_count):
                    continue
                page = tmp[page_index]
                for op in ops:
                    self._insert_line(page, op)
            # 阶段 3: 叠加普通批注
            for page_index, ann_list in annotations.items():
                if not (0 <= page_index < tmp.page_count):
                    continue
                page = tmp[page_index]
                for ann in ann_list:
                    self._apply_annotation(page, ann)
            tmp.save(out_path, garbage=3, deflate=True)
        finally:
            tmp.close()

    @staticmethod
    def _insert_line(page: "fitz.Page", op: dict):
        """在基线 pos 处写入一行新文字, 沿用原字号与颜色。"""
        size = float(op.get("size", 12)) or 12
        rgb = tuple(c / 255.0 for c in op.get("rgb", (0, 0, 0)))
        text = str(op.get("text", ""))
        if not text:
            return
        # 含非 ASCII 用内置中文字体, 否则用 Helvetica 以保留西文度量
        fontname = "helv" if all(ord(c) < 128 for c in text) else "china-s"
        x, y = op["pos"]
        page.insert_text(fitz.Point(x, y), text, fontname=fontname,
                         fontsize=size, color=rgb)

    @staticmethod
    def _apply_annotation(page: "fitz.Page", ann: dict):
        kind = ann.get("type")
        if kind == "text":
            x, y = ann["pos"]
            size = float(ann.get("size", 12))
            rgb = tuple(c / 255.0 for c in ann.get("rgb", (255, 0, 0)))
            line_height = size * 1.35
            for i, line in enumerate(str(ann.get("text", "")).split("\n")):
                if not line:
                    continue
                # 用内置中文字体 china-s, 无需外部字体文件
                page.insert_text(
                    fitz.Point(x, y + size + i * line_height),
                    line,
                    fontname="china-s",
                    fontsize=size,
                    color=rgb,
                )
        elif kind == "highlight":
            rect = fitz.Rect(*ann["rect"])
            rgb = tuple(c / 255.0 for c in ann.get("rgb", (255, 230, 0)))
            # 优先高亮矩形范围内的真实文字; 无文字则画半透明色块
            word_rects = [
                fitz.Rect(w[:4])
                for w in page.get_text("words")
                if fitz.Rect(w[:4]).intersects(rect)
            ]
            if word_rects:
                annot = page.add_highlight_annot(word_rects)
                annot.set_colors(stroke=rgb)
                annot.update()
            else:
                page.draw_rect(
                    rect, color=None, fill=rgb, fill_opacity=0.35, overlay=True
                )
        elif kind == "image":
            page.insert_image(
                fitz.Rect(
                    ann["pos"][0],
                    ann["pos"][1],
                    ann["pos"][0] + ann["width"],
                    ann["pos"][1] + ann.get("height", ann["width"]),
                ),
                stream=ann["data"],
            )
