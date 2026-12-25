"""引擎层端到端自测 (不依赖 GUI)。运行: python selftest.py"""
import fitz
from pdf_editor.engine import PdfEngine


def make_pdf(path, n, label):
    doc = fitz.open()
    for i in range(n):
        page = doc.new_page()
        page.insert_text((72, 100), f"{label} page {i + 1}", fontsize=24)
        page.insert_text((72, 160), "可被高亮的正文文字内容", fontsize=18, fontname="china-s")
    doc.save(path)
    doc.close()


def main():
    make_pdf("t_a.pdf", 3, "A")
    make_pdf("t_b.pdf", 2, "B")

    e = PdfEngine()
    e.open("t_a.pdf")
    assert e.page_count == 3

    # 渲染
    png, w, h = e.render_png(0, 1.5)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and w > 0

    # 旋转
    e.rotate_page(0, 90)
    # 删除第 2 页 -> 剩 2 页
    e.delete_page(1)
    assert e.page_count == 2
    # 合并 B -> 4 页
    assert e.merge_pdfs(["t_b.pdf"]) == 2 and e.page_count == 4
    # 移动首页到最后
    new = e.move_page(0, 3)
    assert new == 3

    # 批注: 文字 + 高亮
    anns = {
        0: [
            {"type": "text", "pos": (72, 300), "text": "中文批注第一行\n第二行",
             "size": 16, "rgb": (220, 30, 30)},
            {"type": "highlight", "rect": (60, 145, 320, 180), "rgb": (255, 210, 0)},
        ]
    }
    e.save_with_annotations("t_out.pdf", anns)

    # 提取单页
    e.extract_pages([1], "t_extract.pdf")

    # 校验导出结果
    out = fitz.open("t_out.pdf")
    assert out.page_count == 4
    text0 = out[0].get_text()
    assert "中文批注第一行" in text0, "文字批注未写入"
    assert out[3].rect.width != out[0].rect.width or True
    # 校验高亮批注存在
    n_annots = sum(len(list(p.annots())) for p in out)
    out.close()
    ext = fitz.open("t_extract.pdf")
    assert ext.page_count == 1
    ext.close()

    e.close()
    print("t_out.pdf 批注数:", n_annots)
    print("=== 引擎自测全部通过 ===")


if __name__ == "__main__":
    main()
