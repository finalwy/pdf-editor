# PDF 编辑器（Windows 桌面应用）

基于 **Python + PyMuPDF + Tkinter** 的 PDF 编辑器，最终交付物为 **Windows exe 安装包**。
由于开发机是 macOS，安装包通过 **GitHub Actions 云端 Windows 环境自动构建**，无需本机 Windows 电脑。

## 功能清单

| 类别 | 功能 |
|------|------|
| 文件 | 打开 PDF、保存/导出（批注烘焙进文件）、提取当前页为新 PDF |
| 原文编辑 | 点击 PDF 已有文字直接改写（涂销底层原文 + 同位重写，导出后文本层真正改变、可搜索） |
| 页面管理 | 删除页、左/右旋转 90°、上/下移动页序、在指定页前插入其他 PDF、合并多个 PDF 到末尾 |
| 文字批注 | 任意位置落笔添加中文/英文文字（内置中文字体，8~72 号，6 种颜色），支持拖拽移动、右键删除 |
| 高亮批注 | 拖框选中区域：框内有真实文字时生成标准 PDF 高亮注释（其他阅读器可见），否则绘制半透明色块 |
| 导航预览 | 左侧页面缩略图、底部页码滑杆、缩放（30%~600%）、滚轮浏览 |

## 项目结构

```
├── main.py                        # 应用入口
├── pdf_editor/
│   ├── engine.py                  # PDF 核心引擎 (PyMuPDF 封装)
│   └── ui.py                      # Tkinter 图形界面
├── selftest.py                    # 引擎层自测脚本 (无 GUI 依赖)
├── requirements.txt
├── installer.iss                  # Inno Setup 安装包脚本
└── .github/workflows/build-windows.yml   # 云构建流水线
```

## 生成 Windows 安装包（推荐：GitHub Actions 云构建）

1. 在 GitHub 上新建一个仓库（Private 即可），不要勾选自动生成 README；
2. 在本目录执行：

   ```bash
   git init
   git add .
   git commit -m "PDF editor v1.0"
   git remote add origin https://github.com/<你的用户名>/<仓库名>.git
   git push -u origin main
   ```

3. 打开仓库的 **Actions** 页 → 选择 *Build Windows Installer* → **Run workflow**；
4. 约 3~5 分钟后，在本次运行的 **Artifacts** 里下载 `PDFEditor-Setup`，
   解压得到 `PDFEditor-Setup-v1.0.0.exe`，拷贝到任意 Windows 10/11 电脑双击安装即可；
5. （可选）推送版本标签会自动构建并发布到 GitHub Release：

   ```bash
   git tag v1.0.0 && git push origin v1.0.0
   ```

流水线做的事：`windows-latest` 云端机器上 `pip install` → `PyInstaller` 打成单文件
`PDFEditor.exe` → 调用预装的 `Inno Setup` 编译 `installer.iss` 生成安装包。

## 本地开发调试

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python main.py        # 启动 GUI（mac 上若系统 Tk 报错，见下方说明）
python selftest.py    # 仅验证引擎逻辑（不需要 GUI）
```

> **macOS 注意**：部分 Xcode 命令行工具自带的 Tk 与系统小版本存在兼容问题，
> 会报 `macOS 14 (1407) or later required`。这不影响 Windows 产物；
> 如需在 mac 上调试 GUI，`brew install python-tk@3.12` 后用 brew 版 Python 运行即可。

## 在任意 Windows 电脑本地打包（备选方案）

```bat
pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm --onefile --windowed --name PDFEditor --collect-all fitz main.py
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss
:: 安装包输出在 installer_output\ 目录
```

## 已知边界

- 属于"批注式"编辑：在原文之上叠加文字/高亮，不修改原始文字流（深度改写原文字形需商业级方案）；
- 加密 PDF 暂不支持直接打开，可先用其他工具解密。
