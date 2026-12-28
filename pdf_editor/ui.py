"""Tkinter 图形界面：缩略图导航、页面预览、文字/高亮批注、页面管理与导出。

交互模型:
- 左侧缩略图列表: 点击跳转页面
- 中央画布: 渲染当前页, 批注以叠加层绘制 (坐标存 PDF 点, 显示时乘缩放)
- 右侧工具面板: 选择/文字/高亮 三种工具 + 字号 + 颜色
- 结构操作 (删除/旋转/移动/插入/合并) 直接作用于引擎文档, 批注索引同步重映射
"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .engine import PdfEngine
from . import __version__

# 批注可选颜色 (RGB 0-255)
COLORS = [
    ("红", (220, 30, 30)),
    ("黄", (255, 210, 0)),
    ("绿", (0, 160, 60)),
    ("蓝", (0, 110, 230)),
    ("粉", (250, 110, 170)),
    ("黑", (20, 20, 20)),
]


def _hex(rgb):
    return "#%02x%02x%02x" % rgb


class PdfEditorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.engine = PdfEngine()
        self.page = 0                 # 当前页索引
        self.zoom = 1.5               # 屏幕像素 / PDF 点
        self.tool = tk.StringVar(value="text")
        self.color_var = tk.StringVar(value="红")
        self.size_var = tk.StringVar(value="14")
        self.annotations: dict[int, list[dict]] = {}   # 页索引 -> 批注列表
        self.edits: dict[int, list[dict]] = {}         # 页索引 -> 原文编辑列表
        self._page_img = None         # 防止 PhotoImage 被 GC
        self._thumbs: list[tuple] = []
        self._drag = None             # 选择工具拖拽状态
        self._temp_rect = None        # 高亮拖拽中的临时选区

        root.title(f"PDF 编辑器 v{__version__}")
        root.geometry("1180x760")
        root.minsize(900, 600)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_toolbar()
        self._build_body()
        self._build_statusbar()
        self._set_enabled(False)

    # ================= UI 构建 =================

    def _build_toolbar(self):
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(side="top", fill="x")
        specs = [
            ("打开 PDF", self.open_file),
            ("保存/导出", self.save_as),
            ("合并 PDF", self.merge_pdfs),
            ("插入 PDF", self.insert_pdf),
            None,
            ("删除本页", self.delete_page),
            ("左旋 90°", lambda: self.rotate(-90)),
            ("右旋 90°", lambda: self.rotate(90)),
            ("上移一页", lambda: self.move(-1)),
            ("下移一页", lambda: self.move(1)),
            ("提取当前页", self.extract_current),
            None,
            ("清除本页批注", self.clear_page_annotations),
        ]
        self.tool_buttons = []
        for spec in specs:
            if spec is None:
                ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6)
                continue
            text, cmd = spec
            b = ttk.Button(bar, text=text, command=cmd)
            b.pack(side="left", padx=2)
            if text not in ("打开 PDF", "保存/导出"):
                self.tool_buttons.append(b)

    def _build_body(self):
        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(side="top", fill="both", expand=True)

        # --- 左: 缩略图 ---
        left = ttk.Frame(body, width=170)
        body.add(left, weight=0)
        self.thumb_canvas = tk.Canvas(left, bg="#3c3f41", highlightthickness=0)
        self.thumb_canvas.pack(side="left", fill="both", expand=True)
        tsb = ttk.Scrollbar(left, orient="vertical", command=self.thumb_canvas.yview)
        tsb.pack(side="right", fill="y")
        self.thumb_canvas.configure(yscrollcommand=tsb.set)
        self.thumb_canvas.bind("<Button-1>", self._thumb_clicked)
        self.thumb_canvas.bind("<Configure>", lambda e: self._redraw_thumbs())

        # --- 中: 页面预览 ---
        center = ttk.Frame(body)
        body.add(center, weight=1)
        self.canvas = tk.Canvas(center, bg="#525659", cursor="hand2")
        self.canvas.pack(side="left", fill="both", expand=True)
        cv = tk.Scrollbar(center, orient="vertical", command=self.canvas.yview)
        cv.pack(side="right", fill="y")
        ch = ttk.Scrollbar(center, orient="horizontal", command=self.canvas.xview)
        ch.pack(side="bottom", fill="x")
        self.canvas.configure(yscrollcommand=cv.set, xscrollcommand=ch.set)
        for seq, fn in [
            ("<ButtonPress-1>", self._on_press),
            ("<B1-Motion>", self._on_drag_motion),
            ("<ButtonRelease-1>", self._on_release),
            ("<Button-3>", self._on_right_click),
            ("<MouseWheel>", self._on_mousewheel),
        ]:
            self.canvas.bind(seq, fn)
        # Windows 的滚轮事件
        self.canvas.bind("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))

        # --- 右: 工具面板 ---
        right = ttk.Frame(body, width=180, padding=10)
        body.add(right, weight=0)
        ttk.Label(right, text="编辑工具", font=("", 11, "bold")).pack(anchor="w")
        for value, label in [("select", "选择/移动"), ("text", "添加文字"), ("highlight", "高亮"),
                              ("edit", "编辑原文")]:
            ttk.Radiobutton(right, text=label, value=value, variable=self.tool,
                            command=self._update_cursor).pack(anchor="w", pady=1)
        ttk.Separator(right, orient="horizontal").pack(fill="x", pady=8)
        ttk.Label(right, text="字号").pack(anchor="w")
        self.size_spin = ttk.Spinbox(right, from_=8, to=72, width=6, textvariable=self.size_var)
        self.size_spin.pack(anchor="w")
        ttk.Label(right, text="颜色").pack(anchor="w")
        frame = ttk.Frame(right)
        frame.pack(anchor="w", pady=2)
        self._color_btns = {}
        for i, (name, rgb) in enumerate(COLORS):
            b = tk.Button(frame, width=2, bg=_hex(rgb), relief="raised", bd=2,
                          command=lambda n=name: self.color_var.set(n))
            b.grid(row=i // 3, column=i % 3, padx=3, pady=3)
            self._color_btns[name] = b
        ttk.Separator(right, orient="horizontal").pack(fill="x", pady=8)
        ttk.Label(right, text="提示:\n· 文字: 点击页面落笔\n· 高亮: 拖出选区\n· 编辑原文: 点击已有文字改写\n· 右键批注/编辑可删除",
                  foreground="#666", justify="left").pack(anchor="w")

        self._update_cursor()

    def _build_statusbar(self):
        bar = ttk.Frame(self.root, padding=(8, 4))
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="−", width=3, command=lambda: self._set_zoom(self.zoom / 1.2)).pack(side="left")
        self.zoom_label = ttk.Label(bar, text="150%", width=6, anchor="center")
        self.zoom_label.pack(side="left")
        ttk.Button(bar, text="＋", width=3, command=lambda: self._set_zoom(self.zoom * 1.2)).pack(side="left")
        self.page_scale = ttk.Scale(bar, from_=1, to=2, orient="horizontal", command=self._scale_changed)
        self.page_scale.pack(side="left", fill="x", expand=True, padx=12)
        self.status = ttk.Label(bar, text="请打开 PDF 文件", width=40, anchor="e")
        self.status.pack(side="right")

    def _set_enabled(self, on: bool):
        for b in self.tool_buttons + [self.page_scale]:
            b.state(["!disabled"] if on else ["disabled"]) if hasattr(b, "state") else None
        if not on:
            self.thumb_canvas.delete("all")
            self.canvas.delete("all")

    # ================= 文件操作 =================

    def open_file(self):
        path = filedialog.askopenfilename(title="选择 PDF 文件",
                                          filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            self.engine.open(path)
        except Exception as e:
            messagebox.showerror("打开失败", f"无法打开该 PDF:\n{e}")
            return
        self.annotations.clear()
        self.edits.clear()
        self.page = 0
        self._set_enabled(True)
        self._after_doc_changed(f"已打开: {os.path.basename(path)}")

    def save_as(self):
        if not self.engine.is_open:
            return
        default = "编辑后.pdf"
        if self.engine.source_path:
            base = os.path.splitext(os.path.basename(self.engine.source_path))[0]
            default = f"{base}_编辑.pdf"
        path = filedialog.asksaveasfilename(title="保存/导出 PDF", defaultextension=".pdf",
                                            initialfile=default, filetypes=[("PDF 文件", "*.pdf")])
        if not path:
            return
        try:
            self.engine.save_with_annotations(path, self.annotations, self.edits)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))
            return
        total = sum(len(v) for v in self.annotations.values())
        nedit = sum(len(v) for v in self.edits.values())
        self._set_status(f"已导出: {path}  (批注 {total} 处, 原文编辑 {nedit} 处)")
        messagebox.showinfo("成功", f"已保存到:\n{path}\n\n批注 {total} 处，原文编辑 {nedit} 处")

    def merge_pdfs(self):
        paths = filedialog.askopenfilenames(title="选择要合并到末尾的 PDF",
                                            filetypes=[("PDF 文件", "*.pdf")])
        if not paths:
            return
        try:
            n = self.engine.merge_pdfs(list(paths))
        except Exception as e:
            messagebox.showerror("合并失败", str(e))
            return
        self._after_doc_changed(f"已合并 {len(paths)} 个文件, 新增 {n} 页")

    def insert_pdf(self):
        path = filedialog.askopenfilename(title=f"选择要插入到第 {self.page + 1} 页之前的 PDF",
                                          filetypes=[("PDF 文件", "*.pdf")])
        if not path:
            return
        try:
            n = self.engine.insert_pdf(path, start_at=self.page)
        except Exception as e:
            messagebox.showerror("插入失败", str(e))
            return
        self._remap_annotations_insert(self.page, n)
        self._after_doc_changed(f"已在第 {self.page + 1} 页前插入 {n} 页")

    def extract_current(self):
        path = filedialog.asksaveasfilename(title="提取当前页为新的 PDF", defaultextension=".pdf",
                                            initialfile=f"第{self.page + 1}页.pdf",
                                            filetypes=[("PDF 文件", "*.pdf")])
        if not path:
            return
        try:
            self.engine.extract_pages([self.page], path)
        except Exception as e:
            messagebox.showerror("提取失败", str(e))
            return
        self._set_status(f"已提取第 {self.page + 1} 页 -> {path}")

    # ================= 页面操作 =================

    def delete_page(self):
        if self.engine.page_count <= 1:
            messagebox.showwarning("提示", "文档只剩一页, 无法删除")
            return
        if not messagebox.askyesno("确认", f"确定删除第 {self.page + 1} 页?"):
            return
        self.engine.delete_page(self.page)
        self._remap_annotations_delete(self.page)
        self.page = min(self.page, self.engine.page_count - 1)
        self._after_doc_changed(f"已删除 1 页")

    def rotate(self, degrees: int):
        self.engine.rotate_page(self.page, degrees)
        self._after_doc_changed(f"第 {self.page + 1} 页已旋转 {degrees}°")

    def move(self, delta: int):
        new = self.engine.move_page(self.page, delta)
        if new != self.page:
            self._remap_annotations_move(self.page, new)
            self.page = new
            self._after_doc_changed(f"页面已移动到第 {new + 1} 位")

    def clear_page_annotations(self):
        had = bool(self.annotations.get(self.page)) or bool(self.edits.get(self.page))
        self.annotations.pop(self.page, None)
        self.edits.pop(self.page, None)
        if had:
            self.show_page(self.page)
            self._set_status("已清除当前页批注与原文编辑")

    # ---------- 批注索引重映射 ----------

    def _remap_annotations_delete(self, deleted: int):
        def mp(src):
            out = {}
            for pi, v in src.items():
                if pi == deleted:
                    continue
                out[pi - 1 if pi > deleted else pi] = v
            return out
        self.annotations = mp(self.annotations)
        self.edits = mp(self.edits)

    def _remap_annotations_move(self, old: int, new_index: int):
        def mp(src):
            out = {}
            for pi, v in src.items():
                if pi == old:
                    out[new_index] = v
                elif old < new_index and old < pi <= new_index:
                    out[pi - 1] = v
                elif old > new_index and new_index <= pi < old:
                    out[pi + 1] = v
                else:
                    out[pi] = v
            return out
        self.annotations = mp(self.annotations)
        self.edits = mp(self.edits)

    def _remap_annotations_insert(self, at: int, count: int):
        def mp(src):
            return {pi + count if pi >= at else pi: v for pi, v in src.items()}
        self.annotations = mp(self.annotations)
        self.edits = mp(self.edits)

    # ================= 页面渲染 =================

    def _after_doc_changed(self, msg: str = ""):
        n = self.engine.page_count
        self.page_scale.configure(to=max(1, n))
        self.page_scale.set(self.page + 1)
        self._render_thumbs()
        self.show_page(self.page)
        if msg:
            self._set_status(msg)

    def show_page(self, index: int):
        if not self.engine.is_open:
            return
        self.page = max(0, min(index, self.engine.page_count - 1))
        try:
            png, w, h = self.engine.render_png(self.page, self.zoom)
        except Exception as e:
            self.canvas.delete("all")
            self._set_status(f"第 {self.page + 1} 页渲染失败: {e}")
            return
        self._page_img = tk.PhotoImage(data=png)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self._page_img)
        self.canvas.configure(scrollregion=(0, 0, w, h))
        self._draw_overlays()
        self.page_scale.set(self.page + 1)

    def _draw_overlays(self):
        self.canvas.delete("ann")
        z = self.zoom
        # 原文编辑: 白底遮盖原字 + 写新字, 模拟涂销后效果
        for ed in self.edits.get(self.page, []):
            x0, y0, x1, y1 = ed["rect"]
            self.canvas.create_rectangle(x0 * z, y0 * z, x1 * z, y1 * z,
                                         fill="white", outline="#00a040", width=1, tags="ann")
            px, py = ed["pos"]
            self.canvas.create_text(px * z, py * z, anchor="sw", text=ed["text"],
                                    fill=_hex(ed["rgb"]),
                                    font=("", max(7, int(ed["size"] * z))), tags="ann")
        for i, ann in enumerate(self.annotations.get(self.page, [])):
            if ann["type"] == "text":
                x, y = ann["pos"]
                self.canvas.create_text(
                    x * self.zoom, y * self.zoom, anchor="nw",
                    text=ann["text"], fill=_hex(ann["rgb"]),
                    font=("", max(7, int(ann["size"] * self.zoom))), tags="ann",
                )
            elif ann["type"] == "highlight":
                x0, y0, x1, y1 = ann["rect"]
                self.canvas.create_rectangle(
                    x0 * self.zoom, y0 * self.zoom, x1 * self.zoom, y1 * self.zoom,
                    fill=_hex(ann["rgb"]), stipple="gray25",
                    outline=_hex(ann["rgb"]), tags="ann",
                )

    def _set_zoom(self, zoom: float):
        self.zoom = max(0.3, min(6.0, zoom))
        self.zoom_label.config(text=f"{int(self.zoom * 100)}%")
        if self.engine.is_open:
            self.show_page(self.page)

    def _scale_changed(self, value):
        if not self.engine.is_open:
            return
        idx = int(round(float(value))) - 1
        if idx != self.page:
            self.show_page(idx)

    # ================= 缩略图 =================

    def _render_thumbs(self):
        # 记录旧滚动位置, 重建后恢复
        self._thumb_imgs = []
        self.thumb_canvas.delete("all")
        if not self.engine.is_open:
            return
        width = 120
        y = 8
        for i in range(self.engine.page_count):
            try:
                pw, ph = self.engine.page_size(i)
                tzoom = width / pw
                png, w, h = self.engine.render_png(i, tzoom)
                img = tk.PhotoImage(data=png)
                self._thumb_imgs.append(img)
                self.thumb_canvas.create_image(10, y, anchor="nw", image=img)
                self.thumb_canvas.create_text(
                    10, y + 10, anchor="nw", text=f" {i + 1} ",
                    fill="white", font=("", 9, "bold"))
                self.thumb_canvas.create_rectangle(
                    8, y - 2, 8 + w + 4, y + h + 4,
                    outline="#0078d4" if i == self.page else "#666", width=2,
                    tags=f"thumbbox_{i}")
                self._thumbs.append((i, y - 2, y + h + 4))
                y += h + 22
            except Exception:
                y += 40  # 单页缩略图失败不阻断
        self.thumb_canvas.configure(scrollregion=(0, 0, 150, y))

    def _redraw_thumbs(self):
        if self.engine.is_open:
            self._render_thumbs()

    def _thumb_clicked(self, event):
        if not self.engine.is_open:
            return
        x = self.thumb_canvas.canvasx(event.x)
        y = self.thumb_canvas.canvasy(event.y)
        for i, y0, y1 in self._thumbs:
            if y0 <= y <= y1 and 6 <= x <= 150:
                self.show_page(i)
                break

    # ================= 批注交互 =================

    def _update_cursor(self):
        self.canvas.configure(cursor={
            "select": "fleur", "text": "xterm", "highlight": "crosshair",
            "edit": "xterm",
        }.get(self.tool.get(), "arrow"))

    def _pdf_point(self, event) -> tuple[float, float]:
        return self.canvas.canvasx(event.x) / self.zoom, self.canvas.canvasy(event.y) / self.zoom

    def _on_press(self, event):
        if not self.engine.is_open:
            return
        x, y = self._pdf_point(event)
        tool = self.tool.get()
        if tool == "text":
            # 延迟到按钮事件完全结束后再弹模态框, 避免与 Tk 自动 grab 冲突
            self.root.after_idle(lambda: self._prompt_text(x, y))
        elif tool == "edit":
            info = self.engine.find_line_at(self.page, x, y)
            if info is None:
                self._set_status("点击处没有可编辑的文字(可能是扫描图片)")
                return
            self.root.after_idle(lambda: self._prompt_edit(info))
        elif tool == "highlight":
            px, py = x * self.zoom, y * self.zoom
            self._temp_rect = self.canvas.create_rectangle(
                px, py, px, py, outline="#ffcc00", dash=(4, 2), tags="temp")
        elif tool == "select":
            idx = self._hit_annotation(x, y)
            if idx is not None:
                ann = self.annotations[self.page][idx]
                self._drag = (idx, x, y)

    def _on_drag_motion(self, event):
        if not self.engine.is_open:
            return
        if self.tool.get() == "highlight" and self._temp_rect:
            px, py = self.canvas.coords(self._temp_rect)[:2]
            self.canvas.coords(self._temp_rect, px, py,
                               self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))
        elif self.tool.get() == "select" and self._drag:
            idx, lastx, lasty = self._drag
            x, y = self._pdf_point(event)
            dx, dy = x - lastx, y - lasty
            ann = self.annotations[self.page][idx]
            if ann["type"] == "text":
                ann["pos"] = (ann["pos"][0] + dx, ann["pos"][1] + dy)
            else:
                x0, y0, x1, y1 = ann["rect"]
                ann["rect"] = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
            self._drag = (idx, x, y)
            self._draw_overlays()

    def _on_release(self, event):
        if not self.engine.is_open:
            return
        if self.tool.get() == "highlight" and self._temp_rect:
            cx0, cy0, cx1, cy1 = self.canvas.coords(self._temp_rect)
            self.canvas.delete(self._temp_rect)
            self._temp_rect = None
            if abs(cx1 - cx0) < 6 or abs(cy1 - cy0) < 6:
                return  # 太小的误触
            z = self.zoom
            rect = (min(cx0, cx1) / z, min(cy0, cy1) / z,
                    max(cx0, cx1) / z, max(cy0, cy1) / z)
            self._add_annotation({"type": "highlight", "rect": rect,
                                  "rgb": dict(COLORS)[self.color_var.get()]})
        self._drag = None

    def _on_right_click(self, event):
        """右键删除命中的批注/原文编辑。"""
        if not self.engine.is_open:
            return
        x, y = self._pdf_point(event)
        # 编辑工具: 优先撤销命中的原文编辑
        if self.tool.get() == "edit":
            idx = self._hit_edit(x, y)
            if idx is not None:
                self.edits[self.page].pop(idx)
                if not self.edits[self.page]:
                    del self.edits[self.page]
                self.show_page(self.page)
                self._set_status("已撤销 1 处原文编辑")
            return
        idx = self._hit_annotation(x, y)
        if idx is None:
            # 文字工具下右键空白 = 落笔添加文字
            if self.tool.get() == "text":
                self._prompt_text(x, y)
            return
        anns = self.annotations[self.page]
        anns.pop(idx)
        if not anns:
            del self.annotations[self.page]
        self._draw_overlays()
        self._set_status("已删除 1 处批注 (右键)")

    def _on_mousewheel(self, event):
        # mac/Windows 通用: 事件 delta
        step = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(step, "units")

    def _prompt_text(self, x: float, y: float):
        text = _TextInputDialog(self.root).result
        if not text:
            return
        try:
            size = float(self.size_var.get() or 14)
        except ValueError:
            size = 14.0
        self._add_annotation({"type": "text", "pos": (x, y), "text": text,
                              "size": size, "rgb": dict(COLORS)[self.color_var.get()]})

    def _prompt_edit(self, info: dict):
        """弹出预填原文的编辑框, 确认后记录一次原文编辑。"""
        dlg = _TextInputDialog(self.root, initial=info["text"], title="编辑原文")
        if dlg.result is None or dlg.result == info["text"]:
            return
        op = {"rect": info["rect"], "pos": info["pos"], "text": dlg.result,
              "size": info["size"], "rgb": info["rgb"]}
        self.edits.setdefault(self.page, []).append(op)
        self.show_page(self.page)
        self._set_status(f"已编辑 1 处原文 (第 {self.page + 1} 页)")

    def _add_annotation(self, ann: dict):
        self.annotations.setdefault(self.page, []).append(ann)
        self._draw_overlays()
        self._set_status(f"第 {self.page + 1} 页批注数: {len(self.annotations[self.page])}")

    def _hit_annotation(self, x: float, y: float):
        """返回命中批注的索引 (从上往下), 未命中返回 None。"""
        anns = self.annotations.get(self.page, [])
        for i in range(len(anns) - 1, -1, -1):
            ann = anns[i]
            if ann["type"] == "text":
                bx0, by0, bx1, by1 = self._text_bbox(ann)
                if bx0 <= x <= bx1 and by0 <= y <= by1:
                    return i
            else:
                x0, y0, x1, y1 = ann["rect"]
                if x0 <= x <= x1 and y0 <= y <= y1:
                    return i
        return None

    def _hit_edit(self, x: float, y: float):
        """返回命中原文编辑的索引, 未命中返回 None。"""
        lst = self.edits.get(self.page, [])
        for i in range(len(lst) - 1, -1, -1):
            x0, y0, x1, y1 = lst[i]["rect"]
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    @staticmethod
    def _text_bbox(ann: dict) -> tuple:
        x, y = ann["pos"]
        size = ann["size"]
        lines = ann["text"].split("\n")
        w = max((len(line) * size for line in lines), default=size)
        h = len(lines) * size * 1.35
        return x - 2, y - 2, x + w + 2, y + h + 2

    # ================= 其他 =================

    def _set_status(self, msg: str):
        self.status.config(text=msg)

    def _on_close(self):
        self.engine.close()
        self.root.destroy()


class _TextInputDialog(tk.Toplevel):
    """多行文字输入弹窗, 确认后通过 .result 返回文本。"""

    def __init__(self, master, initial="", title="输入批注文字"):
        super().__init__(master)
        self.title(title)
        self.geometry("360x180")
        self.resizable(False, False)
        self.result = None
        self.transient(master)
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        self.txt = tk.Text(frm, height=5, wrap="word")
        self.txt.pack(fill="both", expand=True)
        if initial:
            self.txt.insert("1.0", initial)
        btns = ttk.Frame(frm)
        btns.pack(side="bottom", pady=8)
        ttk.Button(btns, text="确定", command=self._ok).pack(side="left", padx=6)
        ttk.Button(btns, text="取消", command=self._cancel).pack(side="left")
        self.bind("<Escape>", lambda e: self._cancel())
        # 标准模态顺序: 先等待窗口可见, 再抓取 grab, 最后阻塞等待关闭
        self.wait_visibility()
        self.grab_set()
        self.txt.focus_set()
        self.wait_window()

    def _ok(self):
        value = self.txt.get("1.0", "end").strip()
        if value:
            self.result = value
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()
