# 翻译工具 TranslationTool

一个黑白配色的 macOS 中英双语翻译悬浮窗小工具，支持单词词典查询、句子翻译，以及生词本（词 / 短语 / 例句）存储。

## 功能

- 中英互译：单个英文单词走词典（音标 + 词性 + 多义），整句 / 短语走翻译
- 悬浮窗：可拖拽到任意位置、一键置顶、一键隐藏，菜单栏地球图标随时唤回
- 粘贴、复制、交换、加入生词本
- 生词本：CSV 格式，三列 `生词,释义,例句`，自动去重
- 键盘快捷键：⌘C / ⌘V / ⌘X / ⌘A / ⌘Z / ⇧⌘Z，⌘E 打开长文编辑浮窗，⌘Q 退出
- 长文浮窗：原文可编辑、译文可滚动查看，支持快捷键修改

## 生词本

生词本保存在 `~/Documents/生词本.csv`，可用 Excel 直接打开。格式：

| 生词 | 释义 | 例句 |
| --- | --- | --- |
| run | n. 跑，奔跑；v. 经营 | |

## 翻译来源

- 句子 / 短语：有道翻译（首选）→ 谷歌翻译 → 搜狗翻译 → MyMemory
- 单词词典：有道词典（首选）→ Free Dictionary API

## 系统要求

- macOS 11 或更高
- Apple 芯片（M1 / M2 / M3 / M4）

## 从源码构建

依赖 Python 3 + PyObjC，打包为独立 App 使用 PyInstaller：

```bash
pip install pyobjc-framework-Cocoa pyinstaller
python3 -m PyInstaller --windowed --name Translator --icon icon.icns translator.py
# 生成 dist/Translator.app
```

也可用 `make_zip.py` 把 App 打包为可分享的 zip（保留中文文件名与符号链接）。

## 说明

翻译接口均为免费公开接口，无需 API 密钥。
