"""PDF 编辑器 —— Windows 桌面应用入口。

开发调试可直接在 mac/Windows 上运行: python main.py
Windows exe 安装包由 GitHub Actions 云构建生成, 见 README.md
"""
import tkinter as tk

from pdf_editor.ui import PdfEditorApp


def main():
    root = tk.Tk()
    PdfEditorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
