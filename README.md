# 翻译工具 TranslationTool

一个黑白配色的 macOS 中英双语翻译悬浮窗小工具，支持单词词典查询、句子翻译，以及生词本（词 / 短语 / 例句）存储。

## 功能

- 中英互译：单个英文单词走词典（音标 + 词性 + 多义），整句 / 短语走翻译
- 悬浮窗：可拖拽到任意位置、一键置顶、一键隐藏，菜单栏地球图标随时唤回
- 贴边悬浮：点「贴边」或把面板拖到屏幕边缘、超过一半移出屏幕时自动吸附为边缘悬浮图标；鼠标移到图标上会浮现完整面板，点击图标可固定为面板
- 粘贴、复制、交换、加入生词本
- 截图 OCR 翻译：有屏幕录制权限时点「截图」直接框选；未授权时按 ⌘⇧⌃4 用系统截图到剪贴板后再点「截图」，由系统自带 Vision OCR 识别中英文并自动翻译
- 生词本：CSV 格式，三列 `生词,释义,例句`，自动去重
- 键盘快捷键：⌘C / ⌘V / ⌘X / ⌘A / ⌘Z / ⇧⌘Z，⌘E 打开长文编辑浮窗，⌘Q 退出
- 长文浮窗：原文可编辑、译文可滚动查看，支持快捷键修改
- 设置面板：可接入 OpenAI 兼容的大模型 API（OpenAI、DeepSeek、Kimi、智谱、通义等），用自己的 Key 做句子翻译
- 内置使用说明：点标题栏「?」查看使用方法、接口设置、API 接入说明

## 生词本

生词本保存在 `~/生词本.csv`（个人目录下，避免 macOS 文稿目录隐私限制），可用 Excel 直接打开。格式：

| 生词 | 释义 | 例句 |
| --- | --- | --- |
| run | n. 跑，奔跑；v. 经营 | |

## 翻译来源

- 句子 / 短语：AI 翻译（配置后优先）→ 有道翻译 / 谷歌翻译 / 搜狗翻译 / MyMemory（并发竞争，谁先成功用谁）
- 单词词典：有道词典（首选）→ Free Dictionary API

## AI 翻译设置

点主窗口标题栏的「设置」（或按 ⌘,）打开设置面板，可配置：

- **API 地址（Base URL）**：OpenAI 兼容接口地址，例如 `https://api.openai.com/v1`、`https://api.deepseek.com/v1`
- **API Key**：你的密钥
- **模型名称**：例如 `gpt-4o-mini`、`deepseek-chat`、`moonshot-v1-8k`

勾选「使用 AI 翻译」并保存后，句子翻译会优先走你配置的大模型；若配置的接口失败，会自动回退到免费接口。

配置保存在本地 `~/.translator_config.json`（不会上传到仓库，请勿自行提交）。

## 系统要求

- macOS 11 或更高
- Apple 芯片（M1 / M2 / M3 / M4）

## 从源码构建

依赖 Python 3 + PyObjC（含 Vision OCR），打包为独立 App 使用 PyInstaller：

```bash
pip install pyobjc-framework-Cocoa pyobjc-framework-Vision pyinstaller
python3 -m PyInstaller --windowed --name Translator --icon icon.icns --hidden-import Vision --hidden-import Quartz --hidden-import CoreML translator.py
# 生成 dist/Translator.app
```

也可用 `make_zip.py` 把 App 打包为可分享的 zip（保留中文文件名与符号链接）。

## 说明

免费公开翻译接口已逐渐失效 / 限流，建议在设置中接入自己的 AI API Key 以获得稳定可靠的句子翻译；单词词典仍走免费接口。
