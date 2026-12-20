#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中英双语翻译小工具

一个黑白配色、可拖动、可置顶、可隐藏的 macOS 悬浮窗。
使用 PyObjC 调用原生 AppKit 界面，菜单栏显示地球图标，点击即可显示/隐藏窗口。
"""

import concurrent.futures
import csv
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

import objc

from AppKit import (
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSAttributedString,
    NSBackingStoreBuffered,
    NSButton,
    NSButtonTypeMomentaryChange,
    NSColor,
    NSEvent,
    NSEventMaskLeftMouseDown,
    NSFloatingWindowLevel,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSImage,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSNormalWindowLevel,
    NSObject,
    NSPasteboard,
    NSPasteboardTypeString,
    NSScrollView,
    NSScreen,
    NSSecureTextField,
    NSStatusBar,
    NSSquareStatusItemLength,
    NSTextField,
    NSTextView,
    NSTimer,
    NSView,
    NSWindow,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowStyleMaskBorderless,
)
from Foundation import NSSize

SELFTEST = "--selftest" in sys.argv

W, H = 340, 236

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

NOTEBOOK_PATH = os.path.expanduser("~/生词本.csv")
NOTEBOOK_HEADER = ["生词", "释义", "例句"]

CONFIG_PATH = os.path.expanduser("~/.translator_config.json")

HELP_TEXT = """翻译工具 · 使用说明

【使用方法】
· 在输入框输入文字，按回车或点「翻译」即可翻译
· 点「中 → 英」可切换为「英 → 中」
· 「粘贴」把剪贴板内容填入输入框
· 「截图」自动 OCR 识别中英文并翻译（有屏幕录制权限时直接框选）
· 「复制」复制译文，「交换」把译文放回输入框并切换方向
· 顶部黑色标题栏可拖动窗口到屏幕任意位置
· 「● 置顶」切换是否始终浮在最上层
· 「贴边」把面板收起为屏幕边缘的悬浮图标；把面板拖到屏幕边缘、超过一半移出屏幕时也会自动贴边
· 贴边后，鼠标移到边缘「译」图标上会浮现完整面板；点击图标可固定为面板
· 面板状态下再次拖到屏幕边缘超过一半，会重新变回贴边悬浮
· 「—」隐藏窗口，点菜单栏地球图标唤回；「×」退出

【接口设置】
· 点标题栏「设置」（或按 ⌘,）打开设置面板
· 勾选「使用 AI 翻译」，填写 API 地址、API Key、模型名称
· 点「测试」验证连接，点「保存」生效
· 配置保存在本地 ~/.translator_config.json，不会上传到公开仓库

【API 接入】
本工具支持所有 OpenAI 兼容接口，常见示例：
· OpenAI：https://api.openai.com/v1（模型 gpt-4o-mini）
· DeepSeek：https://api.deepseek.com/v1（模型 deepseek-chat）
· Kimi（月之暗面）：https://api.moonshot.cn/v1（模型 moonshot-v1-8k）
· 智谱 GLM：https://open.bigmodel.cn/api/paas/v4（模型 glm-4-flash）
· 通义千问：https://dashscope.aliyuncs.com/compatible-mode/v1
获取密钥：到对应平台注册账号，在 API Keys 页面创建密钥后填入。

【其他使用方式】
· 截图 OCR：若未获得屏幕录制权限，按 ⌘⇧⌃4 用系统截图到剪贴板，再点「截图」即可识别
· 键盘快捷键：⌘C 复制、⌘V 粘贴、⌘X 剪切、⌘A 全选、⌘Z 撤销、⇧⌘Z 重做
· ⌘E 打开长文编辑浮窗（长文本可滚动查看与编辑）
· 生词本：查词后点「生词本」加入，保存在 ~/生词本.csv（个人目录下）
· 单词词典：英→中方向输入单个英文单词，显示音标、词性、多义
· 源码与构建：github.com/TianYaqi-Doedi/TranslationTool-withwordStorage
"""


class DraggableView(NSView):
    """支持背景拖动、坐标从顶部开始的视图。"""

    def mouseDownCanMoveWindow(self):
        return True

    def isFlipped(self):
        return True


class FloatingWindow(NSWindow):
    """无边框窗口默认无法成为键盘焦点，这里显式开启，否则无法输入。"""

    def canBecomeKeyWindow(self):
        return True

    def canBecomeMainWindow(self):
        return True


class DockTabButton(NSButton):
    """贴边悬浮时的小图标按钮，保证应用未激活时第一次点击也能触发。"""

    def acceptsFirstMouse_(self, event):
        return True


DOCK_TAB_THICK = 28
DOCK_TAB_LONG = 56
DOCK_GAP = 8


def edgeForFrameRects(centerX, centerY, visRects):
    """center 越出最近屏幕边缘（即窗口超过一半移出屏幕）时返回 (edge, index)。"""
    bestIndex = None
    bestDist = None
    for i, (minx, miny, maxx, maxy) in enumerate(visRects):
        dx = max(minx - centerX, 0.0, centerX - maxx)
        dy = max(miny - centerY, 0.0, centerY - maxy)
        dist = dx * dx + dy * dy
        if bestDist is None or dist < bestDist:
            bestDist = dist
            bestIndex = i
    if bestIndex is None:
        return None
    minx, miny, maxx, maxy = visRects[bestIndex]
    overs = (
        ("left", minx - centerX),
        ("right", centerX - maxx),
        ("bottom", miny - centerY),
        ("top", centerY - maxy),
    )
    edge, val = max(overs, key=lambda pair: pair[1])
    if val > 0.0:
        return edge, bestIndex
    return None


def youdaoTranslate(text, sl, tl):
    query = urllib.parse.quote(text)
    url = f"https://fanyi.youdao.com/translate?doctype=json&type=AUTO&i={query}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("errorCode") != 0:
        raise RuntimeError(f"youdao errorCode={data.get('errorCode')}")
    result = data.get("translateResult")
    if not result or not result[0]:
        raise RuntimeError("youdao empty result")
    return "".join(seg.get("tgt", "") for seg in result[0] if isinstance(seg, dict))


def googleTranslate(text, sl, tl):
    query = urllib.parse.quote(text)
    url = (
        "https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl={sl}&tl={tl}&dt=t&q={query}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return "".join(block[0] for block in data[0] if block and block[0])


def sogouTranslate(text, sl, tl):
    toCode = "en" if tl == "en" else "zh-CHS"
    data = urllib.parse.urlencode(
        {"from": "auto", "to": toCode, "text": text}
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://fanyi.sogou.com/api/transpc/text/result",
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    result = payload.get("data", {}).get("translate", {}).get("dit", "")
    if not result:
        raise RuntimeError("sogou empty result")
    return result


def myMemoryTranslate(text, sl, tl):
    query = urllib.parse.quote(text)
    url = f"https://api.mymemory.translated.net/get?q={query}&langpair={sl}|{tl}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    result = data.get("responseData", {}).get("translatedText", "")
    if not result:
        raise RuntimeError("empty result")
    return result


POS_MAP = {
    "noun": "n.",
    "verb": "v.",
    "adjective": "adj.",
    "adverb": "adv.",
    "pronoun": "pron.",
    "preposition": "prep.",
    "conjunction": "conj.",
    "interjection": "int.",
    "exclamation": "int.",
    "determiner": "det.",
    "numeral": "num.",
    "auxiliary verb": "aux.",
    "modal verb": "modal",
}


def isSingleEnglishWord(text):
    return bool(re.fullmatch(r"[A-Za-z]+(?:['-][A-Za-z]+)*", text))


def youdaoDictStructured(word):
    url = "https://dict.youdao.com/jsonapi?q=" + urllib.parse.quote(word)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Referer": "https://dict.youdao.com/"},
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    ec = data.get("ec") or {}
    wordInfo = ec.get("word") or [{}]
    info = wordInfo[0] if wordInfo else {}
    phonetic = info.get("usphone") or info.get("phone") or ""
    senses = []
    for trs in info.get("trs") or []:
        for tr in trs.get("tr") or []:
            li = (tr.get("l") or {}).get("i") or []
            for item in li:
                if isinstance(item, str) and item.strip():
                    senses.append(item.strip())
    if not senses:
        return None
    return {"phonetic": phonetic, "senses": senses, "example": ""}


def freeDictionaryStructured(word):
    url = "https://api.dictionaryapi.dev/api/v2/entries/en/" + urllib.parse.quote(word)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, list) or not data:
        return None
    entry = data[0]
    phonetic = entry.get("phonetic") or ""
    for p in entry.get("phonetics") or []:
        if isinstance(p, dict) and p.get("text"):
            phonetic = p["text"]
            break
    senses = []
    example = ""
    for meaning in entry.get("meanings") or []:
        pos = meaning.get("partOfSpeech") or ""
        posShort = POS_MAP.get(pos.lower(), pos)
        defs = []
        for d in meaning.get("definitions") or []:
            if d.get("definition"):
                defs.append(d["definition"])
            if not example and isinstance(d.get("example"), str) and d["example"].strip():
                example = d["example"].strip()
            if len(defs) >= 3:
                break
        if not defs:
            continue
        prefix = (posShort + "  ") if posShort else ""
        senses.append(prefix + "；".join(defs))
    if not senses:
        return None
    return {"phonetic": phonetic, "senses": senses, "example": example}


def firstSuccess(functions, *args, timeout=12):
    """并发调用多个翻译源，返回第一个非空结果；全部失败返回 None。"""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(functions))
    futures = [pool.submit(fn, *args) for fn in functions]
    try:
        for fut in concurrent.futures.as_completed(futures, timeout=timeout):
            try:
                result = fut.result()
            except Exception:
                continue
            if result:
                return result
        return None
    except TimeoutError:
        return None
    finally:
        for f in futures:
            f.cancel()
        pool.shutdown(wait=False)


def lookUpEnglishWordStructured(word):
    result = firstSuccess((youdaoDictStructured, freeDictionaryStructured), word, timeout=12)
    if result:
        result["word"] = word
        return result
    return None


def formatWordResult(word, data):
    head = word + (("  /" + data.get("phonetic", "") + "/") if data.get("phonetic") else "")
    return head + "\n" + "\n".join(data.get("senses") or [])


def translateAndClassify(text, sl, tl):
    """返回 (显示文本, 词条数据 dict)"""
    if tl == "zh-CN" and isSingleEnglishWord(text):
        data = lookUpEnglishWordStructured(text)
        if data:
            return formatWordResult(text, data), data
    translated = doTranslate(text, sl, tl)
    return translated, {"word": text, "senses": [translated], "example": ""}


def appendToNotebook(word, definition, example="", path=NOTEBOOK_PATH):
    existed = os.path.exists(path)
    if existed:
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader, None)
                for row in reader:
                    if row and row[0].strip() == word:
                        return f"⚠ 该条目已在生词本中：{word}"
        except Exception:
            pass
    try:
        with open(path, "a", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            if not existed:
                writer.writerow(NOTEBOOK_HEADER)
            writer.writerow([word, definition, example])
        return f"✓ 已加入生词本：{word}"
    except Exception as exc:
        return f"⚠ 写入生词本失败：{exc}"


def loadConfig():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def saveConfig(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def getAIConfig():
    cfg = loadConfig()
    if cfg.get("enabled") and cfg.get("api_key") and cfg.get("base_url"):
        return cfg
    return None


def aiTranslate(text, sl, tl, cfg):
    """调用 OpenAI 兼容的 chat/completions 接口做翻译。"""
    base = (cfg.get("base_url") or "").rstrip("/")
    url = base + "/chat/completions"
    target = "英语" if tl == "en" else "中文"
    system = (
        f"你是一名专业翻译。请把用户提供的文本翻译成{target}，"
        "只输出译文本身，不要任何解释、注释、引号或额外内容。"
    )
    payload = {
        "model": cfg.get("model") or "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": text},
        ],
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + (cfg.get("api_key") or ""),
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
    content = (content or "").strip()
    if not content:
        raise RuntimeError("ai empty result")
    return content


def ocrImage(path):
    """用 macOS Vision 识别图片中的中英文文字。"""
    from Foundation import NSURL
    import Vision

    url = NSURL.fileURLWithPath_(path)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(["zh-Hans", "en-US"])
    request.setUsesLanguageCorrection_(True)
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
    ok, err = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"OCR 失败：{err}")
    lines = []
    for obs in request.results() or []:
        candidates = obs.topCandidates_(1)
        if candidates and len(candidates) > 0:
            lines.append(str(candidates[0].string()))
    return "\n".join(lines).strip()


def detectDirection(text):
    """根据识别文字中中英文字符数量，判断翻译方向。"""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk >= latin and cjk > 0:
        return "zh2en"
    return "en2zh"


def screenCaptureAllowed():
    try:
        import Quartz

        fn = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
        if fn is not None:
            return bool(fn())
    except Exception:
        pass
    return True


def clipboardImageData():
    """读取剪贴板里的截图图片，返回 (NSData, 扩展名) 或 None。"""
    try:
        pb = NSPasteboard.generalPasteboard()
        if pb is None:
            return None
        for typ, ext in (("public.png", "png"), ("public.tiff", "tiff")):
            data = pb.dataForType_(typ)
            if data is not None:
                return data, ext
    except Exception:
        pass
    return None


def doTranslate(text, sl, tl):
    ai_cfg = getAIConfig()
    if ai_cfg:
        try:
            result = aiTranslate(text, sl, tl, ai_cfg)
            if result:
                return result
        except Exception:
            pass
    result = firstSuccess(
        (youdaoTranslate, googleTranslate, sogouTranslate, myMemoryTranslate),
        text,
        sl,
        tl,
        timeout=12,
    )
    if result is None:
        raise RuntimeError("translation failed: all providers failed or timed out")
    return result


class TranslatorApp(NSObject):

    # ---- 生命周期 ----

    def applicationDidFinishLaunching_(self, notification):
        self.pinned = True
        self.direction = "zh2en"
        self.queue = queue.Queue()
        self.translating = False
        self.translateSeq = 0
        self.translateDeadline = 0.0
        self.currentWord = None
        self.currentDefinition = None
        self.currentExample = ""
        self.expandedWindow = None
        self.expandedInputView = None
        self.expandedOutputView = None
        self.settingsWindow = None
        self.helpWindow = None
        self.screenshotting = False
        self.screenshotQueue = queue.Queue()
        self.dockWindow = None
        self.dockTabButton = None
        self.dockState = "normal"
        self.dockEdge = None
        self.dockAnchor = 0.0
        self.dockVisibleFrame = None
        self.dockFrame = None
        self.dockHoverArmed = False
        self.dockHoverDeadline = 0.0
        self.lastWindowOrigin = None
        self.dockDragActive = False
        self.eventMonitor = None

        NSApp.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        self.buildMainMenu()
        self.buildStatusItem()
        self.buildWindow()
        self.installLocalMouseMonitor()
        self.pollTimer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self, "pollQueue:", None, True
        )
        if SELFTEST:
            self.window.makeKeyAndOrderFront_(None)
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                0.9, self, "selftestDone:", None, False
            )
        else:
            self.showWindow()

    def applicationShouldTerminateAfterLastWindowClosed_(self, sender):
        return False

    def selftestDone_(self, timer):
        NSApp.stop_(None)

    # ---- 菜单栏图标 ----

    @objc.python_method
    def buildStatusItem(self):
        self.statusItem = NSStatusBar.systemStatusBar().statusItemWithLength_(
            NSSquareStatusItemLength
        )
        button = self.statusItem.button()
        image = NSImage.imageWithSystemSymbolName_accessibilityDescription_("globe", "翻译")
        if image is not None:
            image.setTemplate_(True)
            button.setImage_(image)
        else:
            button.setTitle_("译")
        button.setTarget_(self)
        button.setAction_("statusClicked:")

    @objc.python_method
    def buildMainMenu(self):
        mainMenu = NSMenu.alloc().init()

        appItem = NSMenuItem.alloc().init()
        mainMenu.addItem_(appItem)
        appMenu = NSMenu.alloc().initWithTitle_("翻译工具")

        quitItem = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "退出翻译工具", "terminate:", "q"
        )
        quitItem.setTarget_(NSApp)
        appMenu.addItem_(quitItem)

        settingsItem = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "设置…", "settingsTapped:", ","
        )
        settingsItem.setTarget_(self)
        appMenu.addItem_(settingsItem)

        helpItem = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "使用说明…", "helpTapped:", "?"
        )
        helpItem.setTarget_(self)
        appMenu.addItem_(helpItem)

        expandItem = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "展开长文编辑", "toggleExpandedWindow:", "e"
        )
        expandItem.setTarget_(self)
        appMenu.addItem_(expandItem)
        appItem.setSubmenu_(appMenu)

        editItem = NSMenuItem.alloc().init()
        mainMenu.addItem_(editItem)
        editMenu = NSMenu.alloc().initWithTitle_("编辑")
        for title, action, key in (
            ("撤销", "undo:", "z"),
            ("重做", "redo:", "Z"),
            ("剪切", "cut:", "x"),
            ("复制", "copy:", "c"),
            ("粘贴", "paste:", "v"),
            ("全选", "selectAll:", "a"),
        ):
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            item.setTarget_(None)
            editMenu.addItem_(item)
        editItem.setSubmenu_(editMenu)

        NSApp.setMainMenu_(mainMenu)

    def statusClicked_(self, sender):
        if self.window.isVisible():
            if self.dockWindow is not None:
                self.dockWindow.orderOut_(None)
            self.window.orderOut_(None)
            self.dockState = "normal"
            self.dockHoverDeadline = 0.0
            self.dockHoverArmed = False
        elif self.dockState == "docked":
            self.activateDockPanel()
        else:
            self.showWindow()

    # ---- 窗口 ----

    @objc.python_method
    def buildWindow(self):
        rect = ((0, 0), (W, H))
        self.window = FloatingWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False
        )
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setOpaque_(False)
        self.window.setHasShadow_(True)
        self.window.setLevel_(NSFloatingWindowLevel)
        self.window.setMovableByWindowBackground_(True)
        self.window.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        self.window.setReleasedWhenClosed_(False)
        self.window.setTitle_("中英翻译")

        root = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
        root.setWantsLayer_(True)
        root.layer().setBackgroundColor_(NSColor.whiteColor().CGColor())
        root.layer().setCornerRadius_(12.0)
        root.layer().setMasksToBounds_(True)
        root.layer().setBorderWidth_(1.0)
        root.layer().setBorderColor_(NSColor.blackColor().CGColor())
        self.window.setContentView_(root)

        self.buildTitleBar(root)
        self.buildBody(root)
        self.positionWindow()
        f = self.window.frame()
        self.lastWindowOrigin = (f.origin.x, f.origin.y)

    @objc.python_method
    def positionWindow(self):
        screen = self.window.screen()
        if screen is None:
            return
        frame = screen.visibleFrame()
        x = frame.origin.x + frame.size.width - W - 28
        y = frame.origin.y + frame.size.height - H - 90
        self.window.setFrameOrigin_((x, y))

    @objc.python_method
    def buildTitleBar(self, root):
        bar = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, W, 32))
        bar.setWantsLayer_(True)
        bar.layer().setBackgroundColor_(NSColor.blackColor().CGColor())
        root.addSubview_(bar)

        title = NSTextField.alloc().initWithFrame_(NSMakeRect(10, 8, 54, 16))
        title.setStringValue_("中英翻译")
        title.setEditable_(False)
        title.setSelectable_(False)
        title.setBordered_(False)
        title.setDrawsBackground_(False)
        title.setTextColor_(NSColor.whiteColor())
        title.setFont_(NSFont.boldSystemFontOfSize_(11))
        bar.addSubview_(title)

        self.helpButton = self.barButton("?", NSMakeRect(64, 4, 24, 24), "helpTapped:")
        self.settingsButton = self.barButton("设置", NSMakeRect(90, 4, 38, 24), "settingsTapped:")
        self.expandButton = self.barButton("展开", NSMakeRect(130, 4, 38, 24), "toggleExpandedWindow:")
        self.dockButton = self.barButton("贴边", NSMakeRect(170, 4, 38, 24), "dockTapped:")
        self.pinButton = self.barButton("● 置顶", NSMakeRect(212, 4, 56, 24), "pinTapped:")
        self.hideButton = self.barButton("—", NSMakeRect(274, 4, 24, 24), "hideTapped:")
        self.closeButton = self.barButton("×", NSMakeRect(304, 4, 24, 24), "quitTapped:")
        bar.addSubview_(self.helpButton)
        bar.addSubview_(self.settingsButton)
        bar.addSubview_(self.expandButton)
        bar.addSubview_(self.dockButton)
        bar.addSubview_(self.pinButton)
        bar.addSubview_(self.hideButton)
        bar.addSubview_(self.closeButton)

    @objc.python_method
    def buildBody(self, root):
        self.directionButton = self.filledButton(
            "中 → 英", NSMakeRect(10, 42, W - 20, 28), "directionTapped:"
        )
        root.addSubview_(self.directionButton)

        inputBox = NSView.alloc().initWithFrame_(NSMakeRect(10, 78, W - 20, 30))
        inputBox.setWantsLayer_(True)
        inputBox.layer().setBorderWidth_(1.0)
        inputBox.layer().setBorderColor_(NSColor.blackColor().CGColor())
        inputBox.layer().setCornerRadius_(6.0)
        root.addSubview_(inputBox)

        self.inputField = NSTextField.alloc().initWithFrame_(NSMakeRect(8, 7, 250, 16))
        self.inputField.setBordered_(False)
        self.inputField.setBezeled_(False)
        self.inputField.setDrawsBackground_(False)
        self.inputField.setFocusRingType_(1)  # NSFocusRingTypeNone
        self.inputField.setFont_(NSFont.systemFontOfSize_(13))
        self.inputField.setTextColor_(NSColor.blackColor())
        self.inputField.setPlaceholderString_("输入文字，回车翻译")
        self.inputField.setDelegate_(self)
        inputBox.addSubview_(self.inputField)

        self.pasteButton = self.filledButton(
            "粘贴", NSMakeRect(264, 4, 48, 22), "pasteTapped:"
        )
        inputBox.addSubview_(self.pasteButton)

        outputBox = NSView.alloc().initWithFrame_(NSMakeRect(10, 116, W - 20, 64))
        outputBox.setWantsLayer_(True)
        outputBox.layer().setBorderWidth_(1.0)
        outputBox.layer().setBorderColor_(NSColor.blackColor().CGColor())
        outputBox.layer().setCornerRadius_(6.0)
        root.addSubview_(outputBox)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(1, 1, W - 22, 62))
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)
        scroll.setDrawsBackground_(True)
        scroll.setBackgroundColor_(NSColor.whiteColor())
        scroll.setBorderType_(0)  # NSNoBorder
        outputBox.addSubview_(scroll)

        self.outputView = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, W - 22, 62))
        self.outputView.setEditable_(False)
        self.outputView.setSelectable_(True)
        self.outputView.setRichText_(False)
        self.outputView.setFont_(NSFont.systemFontOfSize_(13))
        self.outputView.setTextColor_(NSColor.blackColor())
        self.outputView.setBackgroundColor_(NSColor.whiteColor())
        self.outputView.setTextContainerInset_(NSSize(6, 5))
        self.outputView.setHorizontallyResizable_(False)
        self.outputView.setVerticallyResizable_(True)
        self.outputView.setMinSize_(NSSize(0, 0))
        self.outputView.setMaxSize_(NSSize(10 ** 9, 10 ** 9))
        self.outputView.setAutoresizingMask_(2)  # NSViewWidthSizable
        tc = self.outputView.textContainer()
        tc.setWidthTracksTextView_(True)
        tc.setContainerSize_(NSSize(0, 10 ** 9))
        scroll.setDocumentView_(self.outputView)

        self.translateButton = self.filledButton(
            "翻译", NSMakeRect(11, 188, 58, 30), "translateTapped:"
        )
        self.screenshotButton = self.outlineButton(
            "截图", NSMakeRect(76, 188, 58, 30), "screenshotTapped:"
        )
        self.copyButton = self.outlineButton(
            "复制", NSMakeRect(141, 188, 58, 30), "copyTapped:"
        )
        self.swapButton = self.outlineButton(
            "交换", NSMakeRect(206, 188, 58, 30), "swapTapped:"
        )
        self.notebookButton = self.outlineButton(
            "生词本", NSMakeRect(271, 188, 58, 30), "addToNotebook:"
        )
        root.addSubview_(self.translateButton)
        root.addSubview_(self.screenshotButton)
        root.addSubview_(self.copyButton)
        root.addSubview_(self.swapButton)
        root.addSubview_(self.notebookButton)

    # ---- 按钮样式 ----

    @objc.python_method
    def styleButton(self, button, title, fontSize, fg, bg, border):
        button.setBordered_(False)
        button.setButtonType_(NSButtonTypeMomentaryChange)
        button.setWantsLayer_(True)
        if bg is not None:
            button.layer().setBackgroundColor_(bg.CGColor())
            button.layer().setCornerRadius_(6.0)
        if border:
            button.layer().setBorderWidth_(1.0)
            button.layer().setBorderColor_(NSColor.blackColor().CGColor())
        attrs = {
            NSForegroundColorAttributeName: fg,
            NSFontAttributeName: NSFont.systemFontOfSize_(fontSize),
        }
        button.setAttributedTitle_(
            NSAttributedString.alloc().initWithString_attributes_(title, attrs)
        )
        return button

    @objc.python_method
    def barButton(self, title, frame, action):
        button = NSButton.alloc().initWithFrame_(frame)
        self.styleButton(button, title, 11, NSColor.whiteColor(), None, False)
        button.setTarget_(self)
        button.setAction_(action)
        return button

    @objc.python_method
    def filledButton(self, title, frame, action):
        button = NSButton.alloc().initWithFrame_(frame)
        self.styleButton(button, title, 12, NSColor.whiteColor(), NSColor.blackColor(), False)
        button.setTarget_(self)
        button.setAction_(action)
        return button

    @objc.python_method
    def outlineButton(self, title, frame, action):
        button = NSButton.alloc().initWithFrame_(frame)
        self.styleButton(button, title, 12, NSColor.blackColor(), NSColor.whiteColor(), True)
        button.setTarget_(self)
        button.setAction_(action)
        return button

    # ---- 交互 ----

    def control_textView_doCommandBySelector_(self, control, textView, commandSelector):
        if commandSelector == "insertNewline:":
            self.translateNow()
            return True
        return False

    def pinTapped_(self, sender):
        self.pinned = not self.pinned
        self.applyPinLevel()
        self.setBarTitle(self.pinButton, "● 置顶" if self.pinned else "○ 置顶", 11)

    def hideTapped_(self, sender):
        if self.dockWindow is not None:
            self.dockWindow.orderOut_(None)
        self.window.orderOut_(None)
        self.dockState = "normal"
        self.dockHoverDeadline = 0.0
        self.dockHoverArmed = False

    def quitTapped_(self, sender):
        NSApp.terminate_(None)

    @objc.python_method
    def setDirection(self, direction):
        self.direction = direction
        self.setBarTitle(
            self.directionButton,
            "中 → 英" if direction == "zh2en" else "英 → 中",
            12,
        )

    def directionTapped_(self, sender):
        self.setDirection("en2zh" if self.direction == "zh2en" else "zh2en")

    def copyTapped_(self, sender):
        text = self.outputView.string().strip()
        if not text:
            return
        pasteboard = NSPasteboard.generalPasteboard()
        pasteboard.clearContents()
        pasteboard.setString_forType_(text, NSPasteboardTypeString)

    def pasteTapped_(self, sender):
        text = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
        if text:
            self.inputField.setStringValue_(text)
        self.window.makeFirstResponder_(self.inputField)

    def swapTapped_(self, sender):
        result = self.outputView.string().strip()
        if result:
            self.inputField.setStringValue_(result)
        self.directionTapped_(None)

    def addToNotebook_(self, sender):
        if not self.currentWord or not self.currentDefinition:
            self.outputView.setString_("⚠ 请先翻译内容，再加入生词本")
            return
        message = appendToNotebook(
            self.currentWord, self.currentDefinition, self.currentExample or ""
        )
        self.outputView.setString_(message)

    # ---- 贴边悬浮 ----

    @objc.python_method
    def applyPinLevel(self):
        if self.dockState == "hover":
            self.window.setLevel_(NSFloatingWindowLevel)
        else:
            self.window.setLevel_(NSFloatingWindowLevel if self.pinned else NSNormalWindowLevel)

    @objc.python_method
    def installLocalMouseMonitor(self):
        try:
            self.eventMonitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                NSEventMaskLeftMouseDown, self.localMouseDownHandler
            )
        except Exception:
            self.eventMonitor = None

    @objc.python_method
    def localMouseDownHandler(self, event):
        try:
            if self.dockState == "hover" and event.window() is self.window:
                self.activateDockPanel()
        except Exception:
            pass
        return event

    @objc.python_method
    def edgeForFrame(self, frame):
        screens = NSScreen.screens() or []
        vises = []
        rects = []
        for screen in screens:
            try:
                vis = screen.visibleFrame()
            except Exception:
                continue
            minx = vis.origin.x
            miny = vis.origin.y
            maxx = minx + vis.size.width
            maxy = miny + vis.size.height
            rects.append((minx, miny, maxx, maxy))
            vises.append(vis)
        if not rects:
            return None
        cx = frame.origin.x + frame.size.width / 2.0
        cy = frame.origin.y + frame.size.height / 2.0
        result = edgeForFrameRects(cx, cy, rects)
        if result is None:
            return None
        edge, index = result
        return edge, vises[index]

    @objc.python_method
    def nearestEdgeForFrame(self, frame, vis):
        minx = vis.origin.x
        miny = vis.origin.y
        maxx = minx + vis.size.width
        maxy = miny + vis.size.height
        cx = frame.origin.x + frame.size.width / 2.0
        cy = frame.origin.y + frame.size.height / 2.0
        dists = (
            ("left", abs(cx - minx)),
            ("right", abs(maxx - cx)),
            ("bottom", abs(cy - miny)),
            ("top", abs(maxy - cy)),
        )
        return min(dists, key=lambda pair: pair[1])[0]

    @objc.python_method
    def ensureDockWindow(self):
        if self.dockWindow is not None:
            return
        win = FloatingWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (DOCK_TAB_THICK, DOCK_TAB_LONG)),
            NSWindowStyleMaskBorderless,
            NSBackingStoreBuffered,
            False,
        )
        win.setBackgroundColor_(NSColor.clearColor())
        win.setOpaque_(False)
        win.setHasShadow_(True)
        win.setLevel_(NSFloatingWindowLevel)
        win.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        win.setReleasedWhenClosed_(False)
        win.setTitle_("翻译工具")
        button = DockTabButton.alloc().initWithFrame_(
            NSMakeRect(0, 0, DOCK_TAB_THICK, DOCK_TAB_LONG)
        )
        button.setBordered_(False)
        button.setButtonType_(NSButtonTypeMomentaryChange)
        button.setWantsLayer_(True)
        button.layer().setBackgroundColor_(NSColor.blackColor().CGColor())
        button.layer().setCornerRadius_(10.0)
        button.layer().setBorderWidth_(1.0)
        button.layer().setBorderColor_(NSColor.whiteColor().CGColor())
        attrs = {
            NSForegroundColorAttributeName: NSColor.whiteColor(),
            NSFontAttributeName: NSFont.boldSystemFontOfSize_(14),
        }
        button.setAttributedTitle_(
            NSAttributedString.alloc().initWithString_attributes_("译", attrs)
        )
        button.setTarget_(self)
        button.setAction_("dockTabClicked:")
        win.setContentView_(button)
        self.dockWindow = win
        self.dockTabButton = button

    @objc.python_method
    def positionDockTab(self):
        if self.dockWindow is None or self.dockVisibleFrame is None:
            return
        vis = self.dockVisibleFrame
        minx = vis.origin.x
        miny = vis.origin.y
        maxx = minx + vis.size.width
        maxy = miny + vis.size.height
        if self.dockEdge in ("left", "right"):
            w, h = DOCK_TAB_THICK, DOCK_TAB_LONG
        else:
            w, h = DOCK_TAB_LONG, DOCK_TAB_THICK
        if self.dockEdge == "left":
            x = minx + 2.0
            y = self.dockAnchor - h / 2.0
        elif self.dockEdge == "right":
            x = maxx - w - 2.0
            y = self.dockAnchor - h / 2.0
        elif self.dockEdge == "bottom":
            x = self.dockAnchor - w / 2.0
            y = miny + 2.0
        else:
            x = self.dockAnchor - w / 2.0
            y = maxy - h - 2.0
        x = max(minx + 4.0, min(maxx - w - 4.0, x))
        y = max(miny + 4.0, min(maxy - h - 4.0, y))
        self.dockWindow.setFrame_display_(NSMakeRect(x, y, w, h), True)
        if self.dockTabButton is not None:
            self.dockTabButton.setFrame_(NSMakeRect(0, 0, w, h))
        self.dockFrame = (x, y, w, h)

    @objc.python_method
    def dockPanelOrigin(self):
        vis = self.dockVisibleFrame
        if vis is None:
            return (0.0, 0.0)
        minx = vis.origin.x
        miny = vis.origin.y
        maxx = minx + vis.size.width
        maxy = miny + vis.size.height
        if self.dockEdge == "left":
            x = minx + DOCK_TAB_THICK + DOCK_GAP
            y = self.dockAnchor - H / 2.0
        elif self.dockEdge == "right":
            x = maxx - DOCK_TAB_THICK - DOCK_GAP - W
            y = self.dockAnchor - H / 2.0
        elif self.dockEdge == "bottom":
            x = self.dockAnchor - W / 2.0
            y = miny + DOCK_TAB_THICK + DOCK_GAP
        else:
            x = self.dockAnchor - W / 2.0
            y = maxy - DOCK_TAB_THICK - DOCK_GAP - H
        x = max(minx + 2.0, min(maxx - W - 2.0, x))
        y = max(miny + 2.0, min(maxy - H - 2.0, y))
        return (x, y)

    @objc.python_method
    def dockPanelAtEdge(self, edge, frame, visFrame):
        self.ensureDockWindow()
        self.dockEdge = edge
        self.dockVisibleFrame = visFrame
        cx = frame.origin.x + frame.size.width / 2.0
        cy = frame.origin.y + frame.size.height / 2.0
        self.dockAnchor = cy if edge in ("left", "right") else cx
        self.positionDockTab()
        self.dockWindow.orderFrontRegardless()
        for w in (self.expandedWindow, self.settingsWindow, self.helpWindow):
            if w is not None:
                w.orderOut_(None)
        self.window.orderOut_(None)
        self.window.setLevel_(NSFloatingWindowLevel if self.pinned else NSNormalWindowLevel)
        self.dockState = "docked"
        self.dockHoverArmed = False
        self.dockHoverDeadline = 0.0
        self.dockDragActive = False
        self.lastWindowOrigin = None

    def dockTapped_(self, sender):
        if self.dockState == "hover":
            self.collapseDockPreview()
            return
        if self.dockState != "normal" or not self.window.isVisible():
            return
        frame = self.window.frame()
        screen = self.window.screen() or NSScreen.mainScreen()
        if screen is None:
            return
        vis = screen.visibleFrame()
        edge = self.nearestEdgeForFrame(frame, vis)
        self.dockPanelAtEdge(edge, frame, vis)

    @objc.python_method
    def showDockPreview(self, activate=False):
        if self.dockState != "docked":
            return
        origin = self.dockPanelOrigin()
        self.window.setFrameOrigin_(origin)
        self.lastWindowOrigin = (origin[0], origin[1])
        self.window.setLevel_(NSFloatingWindowLevel)
        self.dockState = "hover"
        self.dockHoverDeadline = 0.0
        if activate:
            NSApp.activateIgnoringOtherApps_(True)
            self.window.makeKeyAndOrderFront_(None)
            self.window.makeFirstResponder_(self.inputField)
        else:
            self.window.orderFrontRegardless()

    @objc.python_method
    def collapseDockPreview(self):
        if self.dockState != "hover":
            return
        self.window.orderOut_(None)
        self.applyPinLevel()
        self.dockState = "docked"
        self.dockHoverDeadline = 0.0
        self.dockHoverArmed = False
        self.lastWindowOrigin = None
        if self.dockWindow is not None:
            self.dockWindow.orderFrontRegardless()

    @objc.python_method
    def activateDockPanel(self):
        if self.dockState == "docked":
            self.showDockPreview(activate=False)
        if self.dockState != "hover":
            return
        self.dockState = "normal"
        if self.dockWindow is not None:
            self.dockWindow.orderOut_(None)
        self.applyPinLevel()
        frame = self.window.frame()
        self.lastWindowOrigin = (frame.origin.x, frame.origin.y)
        NSApp.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        self.window.makeFirstResponder_(self.inputField)

    def dockTabClicked_(self, sender):
        self.activateDockPanel()

    @objc.python_method
    def checkDockDrag(self):
        if self.dockState != "normal" or not self.window.isVisible() or self.screenshotting:
            return
        frame = self.window.frame()
        ox = frame.origin.x
        oy = frame.origin.y
        if self.lastWindowOrigin is None:
            self.lastWindowOrigin = (ox, oy)
            return
        moved = (
            abs(ox - self.lastWindowOrigin[0]) > 0.5
            or abs(oy - self.lastWindowOrigin[1]) > 0.5
        )
        pressed = bool(NSEvent.pressedMouseButtons() & 1)
        if moved:
            self.lastWindowOrigin = (ox, oy)
            if pressed:
                self.dockDragActive = True
                return
            self.dockDragActive = False
            info = self.edgeForFrame(frame)
            if info is not None:
                edge, vis = info
                self.dockPanelAtEdge(edge, frame, vis)
            return
        if self.dockDragActive and not pressed:
            self.dockDragActive = False
            info = self.edgeForFrame(frame)
            if info is not None:
                edge, vis = info
                self.dockPanelAtEdge(edge, frame, vis)

    @objc.python_method
    def checkDockHover(self):
        if self.dockWindow is None or self.dockState not in ("docked", "hover"):
            return
        try:
            point = NSEvent.mouseLocation()
        except Exception:
            return

        def inside(rect):
            return (
                rect.origin.x <= point.x <= rect.origin.x + rect.size.width
                and rect.origin.y <= point.y <= rect.origin.y + rect.size.height
            )

        inTab = inside(self.dockWindow.frame())
        if self.dockState == "docked":
            if not inTab:
                self.dockHoverArmed = True
            elif self.dockHoverArmed:
                self.showDockPreview(activate=False)
            return
        inPanel = self.window.isVisible() and inside(self.window.frame())
        if inTab or inPanel:
            self.dockHoverDeadline = 0.0
            return
        now = time.time()
        if self.dockHoverDeadline == 0.0:
            self.dockHoverDeadline = now + 0.35
        elif now >= self.dockHoverDeadline:
            self.collapseDockPreview()

    # ---- 截图 OCR ----

    def screenshotTapped_(self, sender):
        if self.screenshotting:
            return
        if self.dockState == "hover":
            self.activateDockPanel()
        useDirect = screenCaptureAllowed()
        clip = None
        if not useDirect:
            clip = clipboardImageData()
            if clip is None:
                self.setOutputText(
                    "⚠ 未获得屏幕录制权限。请按 ⌘⇧⌃4 用系统截图到剪贴板，再点「截图」识别。"
                )
                return
        self.screenshotting = True
        if hasattr(self, "screenshotButton") and self.screenshotButton is not None:
            self.screenshotButton.setEnabled_(False)
        if useDirect:
            for w in (self.expandedWindow, self.settingsWindow, self.helpWindow):
                if w is not None:
                    w.orderOut_(None)
            self.window.orderOut_(None)
        else:
            self.setOutputText("识别中…")
        threading.Thread(
            target=self.screenshotWorker, args=(useDirect, clip), daemon=True
        ).start()

    @objc.python_method
    def screenshotWorker(self, useDirect=True, clip=None):
        tmpdir = None
        path = None
        try:
            tmpdir = tempfile.mkdtemp(prefix="translator_shot_")
            if useDirect:
                time.sleep(0.25)
                path = os.path.join(tmpdir, "shot.png")
                proc = subprocess.run(
                    ["/usr/sbin/screencapture", "-i", "-x", "-t", "png", path],
                    capture_output=True,
                )
                if proc.returncode != 0 or not os.path.exists(path) or os.path.getsize(path) == 0:
                    self.screenshotQueue.put(("cancel", None))
                    return
            else:
                data, ext = clip
                path = os.path.join(tmpdir, "clip." + ext)
                if not data.writeToFile_atomically_(path, True):
                    raise RuntimeError("无法读取剪贴板图片")
            text = ocrImage(path)
            if not text:
                self.screenshotQueue.put(("empty", None))
            else:
                self.screenshotQueue.put(("ok", text))
        except Exception as exc:
            self.screenshotQueue.put(("error", str(exc)))
        finally:
            try:
                if path and os.path.exists(path):
                    os.remove(path)
                if tmpdir and os.path.isdir(tmpdir):
                    os.rmdir(tmpdir)
            except Exception:
                pass

    @objc.python_method
    def handleScreenshotResult(self, status, payload):
        self.screenshotting = False
        if hasattr(self, "screenshotButton") and self.screenshotButton is not None:
            self.screenshotButton.setEnabled_(True)
        if status == "ok":
            self.showWindow()
            self.setDirection(detectDirection(payload))
            text = " ".join(str(payload).split())
            self.inputField.setStringValue_(text)
            self.translateNow()
        elif status == "cancel":
            self.showWindow()
        elif status == "empty":
            self.showWindow()
            self.setOutputText("⚠ 未识别到文字")
        elif status == "noperm":
            self.showWindow()
            self.setOutputText(
                "⚠ 未获得屏幕录制权限。请按 ⌘⇧⌃4 用系统截图到剪贴板，再点「截图」识别。"
            )
        else:
            self.showWindow()
            self.setOutputText("⚠ 截图失败：" + str(payload))

    # ---- 翻译 ----

    def translateTapped_(self, sender):
        self.translateNow()

    @objc.python_method
    def translateNow(self):
        if self.translating:
            return
        text = self.inputField.stringValue().strip()
        if not text:
            return
        sl, tl = ("zh-CN", "en") if self.direction == "zh2en" else ("en", "zh-CN")
        self.translateSeq += 1
        seq = self.translateSeq
        self.translateDeadline = time.time() + 40
        self.setTranslating(True)
        self.setOutputText("翻译中…")
        threading.Thread(target=self.worker, args=(seq, text, sl, tl), daemon=True).start()

    @objc.python_method
    def worker(self, seq, text, sl, tl):
        try:
            display, wordData = translateAndClassify(text, sl, tl)
            self.queue.put((seq, "ok", display, wordData))
        except Exception as exc:  # noqa: BLE001
            self.queue.put((seq, "err", str(exc), None))

    def pollQueue_(self, timer):
        try:
            while True:
                seq, status, payload, wordData = self.queue.get_nowait()
                if seq != self.translateSeq:
                    continue
                if status == "ok":
                    self.setOutputText(payload)
                    self.setCurrentWord(wordData)
                else:
                    self.setOutputText("⚠ 翻译失败，请检查网络后重试")
                    self.setCurrentWord(None)
                self.setTranslating(False)
        except queue.Empty:
            pass
        if self.translating and time.time() > self.translateDeadline:
            self.setOutputText("⚠ 翻译超时，请检查网络后重试")
            self.setCurrentWord(None)
            self.setTranslating(False)
        try:
            while True:
                shotStatus, shotPayload = self.screenshotQueue.get_nowait()
                self.handleScreenshotResult(shotStatus, shotPayload)
        except queue.Empty:
            pass
        try:
            self.checkDockDrag()
        except Exception:
            pass
        try:
            self.checkDockHover()
        except Exception:
            pass

    @objc.python_method
    def setTranslating(self, translating):
        self.translating = translating
        self.setBarTitle(self.translateButton, "翻译中…" if translating else "翻译", 12)
        self.translateButton.setEnabled_(not translating)

    @objc.python_method
    def setCurrentWord(self, wordData):
        if wordData:
            self.currentWord = wordData.get("word")
            self.currentDefinition = "；".join(wordData.get("senses") or [])
            self.currentExample = wordData.get("example") or ""
        else:
            self.currentWord = None
            self.currentDefinition = None
            self.currentExample = ""

    @objc.python_method
    def setOutputText(self, text):
        self.outputView.setString_(text)
        if self.expandedWindow is not None and self.expandedOutputView is not None:
            self.expandedOutputView.setString_(text)

    @objc.python_method
    def setBarTitle(self, button, title, fontSize):
        attrs = {
            NSForegroundColorAttributeName: NSColor.whiteColor(),
            NSFontAttributeName: NSFont.systemFontOfSize_(fontSize),
        }
        button.setAttributedTitle_(
            NSAttributedString.alloc().initWithString_attributes_(title, attrs)
        )

    # ---- 长文浮窗 ----

    @objc.python_method
    def makeExpandedTextView(self, root, x, y, w, h, editable):
        box = NSView.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
        box.setWantsLayer_(True)
        box.layer().setBorderWidth_(1.0)
        box.layer().setBorderColor_(NSColor.blackColor().CGColor())
        box.layer().setCornerRadius_(6.0)
        root.addSubview_(box)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(1, 1, w - 2, h - 2))
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)
        scroll.setDrawsBackground_(True)
        scroll.setBackgroundColor_(NSColor.whiteColor())
        scroll.setBorderType_(0)
        box.addSubview_(scroll)

        textView = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, w - 2, h - 2))
        textView.setEditable_(editable)
        textView.setSelectable_(True)
        textView.setRichText_(False)
        textView.setFont_(NSFont.systemFontOfSize_(13))
        textView.setTextColor_(NSColor.blackColor())
        textView.setBackgroundColor_(NSColor.whiteColor())
        textView.setTextContainerInset_(NSSize(6, 5))
        textView.setHorizontallyResizable_(False)
        textView.setVerticallyResizable_(True)
        textView.setMinSize_(NSSize(0, 0))
        textView.setMaxSize_(NSSize(10 ** 9, 10 ** 9))
        textView.setAutoresizingMask_(2)
        tc = textView.textContainer()
        tc.setWidthTracksTextView_(True)
        tc.setContainerSize_(NSSize(0, 10 ** 9))
        scroll.setDocumentView_(textView)
        return textView

    @objc.python_method
    def expandedLabel(self, text, frame):
        label = NSTextField.alloc().initWithFrame_(frame)
        label.setStringValue_(text)
        label.setEditable_(False)
        label.setSelectable_(False)
        label.setBordered_(False)
        label.setDrawsBackground_(False)
        label.setTextColor_(NSColor.blackColor())
        label.setFont_(NSFont.systemFontOfSize_(12))
        return label

    @objc.python_method
    def buildExpandedWindow(self):
        w, h = 440, 340
        win = FloatingWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (w, h)), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False
        )
        win.setBackgroundColor_(NSColor.clearColor())
        win.setOpaque_(False)
        win.setHasShadow_(True)
        win.setLevel_(NSFloatingWindowLevel)
        win.setMovableByWindowBackground_(True)
        win.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        win.setReleasedWhenClosed_(False)
        win.setTitle_("长文编辑")

        root = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        root.setWantsLayer_(True)
        root.layer().setBackgroundColor_(NSColor.whiteColor().CGColor())
        root.layer().setCornerRadius_(12.0)
        root.layer().setMasksToBounds_(True)
        root.layer().setBorderWidth_(1.0)
        root.layer().setBorderColor_(NSColor.blackColor().CGColor())
        win.setContentView_(root)

        bar = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, w, 32))
        bar.setWantsLayer_(True)
        bar.layer().setBackgroundColor_(NSColor.blackColor().CGColor())
        root.addSubview_(bar)

        title = NSTextField.alloc().initWithFrame_(NSMakeRect(12, 8, 220, 16))
        title.setStringValue_("长文编辑")
        title.setEditable_(False)
        title.setSelectable_(False)
        title.setBordered_(False)
        title.setDrawsBackground_(False)
        title.setTextColor_(NSColor.whiteColor())
        title.setFont_(NSFont.boldSystemFontOfSize_(12))
        bar.addSubview_(title)

        closeButton = self.barButton("×", NSMakeRect(w - 28, 4, 24, 24), "expandCloseTapped:")
        bar.addSubview_(closeButton)

        root.addSubview_(self.expandedLabel("原文（可编辑）", NSMakeRect(12, 40, 220, 16)))
        self.expandedInputView = self.makeExpandedTextView(root, 10, 60, w - 20, 96, True)

        root.addSubview_(self.expandedLabel("译文（可滚动查看）", NSMakeRect(12, 164, 220, 16)))
        self.expandedOutputView = self.makeExpandedTextView(root, 10, 184, w - 20, 96, False)

        self.expandTranslateButton = self.filledButton(
            "翻译", NSMakeRect(10, 288, 140, 30), "expandTranslateTapped:"
        )
        self.expandConfirmButton = self.outlineButton(
            "确定并返回", NSMakeRect(158, 288, 140, 30), "expandConfirmTapped:"
        )
        root.addSubview_(self.expandTranslateButton)
        root.addSubview_(self.expandConfirmButton)

        self.expandedWindow = win

    @objc.python_method
    def refreshExpandedWindow(self):
        if self.expandedWindow is None:
            return
        self.expandedInputView.setString_(self.inputField.stringValue())
        self.expandedOutputView.setString_(self.outputView.string())

    def toggleExpandedWindow_(self, sender):
        if self.expandedWindow is None:
            self.buildExpandedWindow()
        if self.expandedWindow.isVisible():
            self.expandedWindow.orderOut_(None)
        else:
            self.refreshExpandedWindow()
            NSApp.activateIgnoringOtherApps_(True)
            self.expandedWindow.makeKeyAndOrderFront_(None)

    def expandTranslateTapped_(self, sender):
        text = self.expandedInputView.string().strip()
        if not text:
            return
        self.inputField.setStringValue_(text)
        self.translateNow()

    def expandConfirmTapped_(self, sender):
        if self.expandedInputView is not None:
            self.inputField.setStringValue_(self.expandedInputView.string().strip())
        if self.expandedWindow is not None:
            self.expandedWindow.orderOut_(None)
        self.window.makeFirstResponder_(self.inputField)

    def expandCloseTapped_(self, sender):
        if self.expandedWindow is not None:
            self.expandedWindow.orderOut_(None)

    # ---- 设置 ----

    @objc.python_method
    def makeSettingField(self, root, x, y, w, h, secure=False):
        box = NSView.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
        box.setWantsLayer_(True)
        box.layer().setBorderWidth_(1.0)
        box.layer().setBorderColor_(NSColor.blackColor().CGColor())
        box.layer().setCornerRadius_(6.0)
        root.addSubview_(box)
        cls = NSSecureTextField if secure else NSTextField
        field = cls.alloc().initWithFrame_(NSMakeRect(8, 5, w - 16, h - 10))
        field.setBordered_(False)
        field.setBezeled_(False)
        field.setDrawsBackground_(False)
        field.setFocusRingType_(1)
        field.setFont_(NSFont.systemFontOfSize_(12))
        field.setTextColor_(NSColor.blackColor())
        box.addSubview_(field)
        return field

    @objc.python_method
    def buildSettingsWindow(self):
        w, h = 360, 282
        win = FloatingWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (w, h)), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False
        )
        win.setBackgroundColor_(NSColor.clearColor())
        win.setOpaque_(False)
        win.setHasShadow_(True)
        win.setLevel_(NSFloatingWindowLevel)
        win.setMovableByWindowBackground_(True)
        win.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        win.setReleasedWhenClosed_(False)
        win.setTitle_("设置")

        root = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        root.setWantsLayer_(True)
        root.layer().setBackgroundColor_(NSColor.whiteColor().CGColor())
        root.layer().setCornerRadius_(12.0)
        root.layer().setMasksToBounds_(True)
        root.layer().setBorderWidth_(1.0)
        root.layer().setBorderColor_(NSColor.blackColor().CGColor())
        win.setContentView_(root)

        bar = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, w, 32))
        bar.setWantsLayer_(True)
        bar.layer().setBackgroundColor_(NSColor.blackColor().CGColor())
        root.addSubview_(bar)

        title = NSTextField.alloc().initWithFrame_(NSMakeRect(12, 8, 220, 16))
        title.setStringValue_("翻译设置")
        title.setEditable_(False)
        title.setSelectable_(False)
        title.setBordered_(False)
        title.setDrawsBackground_(False)
        title.setTextColor_(NSColor.whiteColor())
        title.setFont_(NSFont.boldSystemFontOfSize_(12))
        bar.addSubview_(title)

        closeButton = self.barButton("×", NSMakeRect(w - 28, 4, 24, 24), "settingsCloseTapped:")
        bar.addSubview_(closeButton)

        self.aiEnabledCheckbox = NSButton.alloc().initWithFrame_(NSMakeRect(12, 40, 336, 24))
        self.aiEnabledCheckbox.setButtonType_(3)  # NSButtonTypeSwitch
        self.aiEnabledCheckbox.setTitle_("使用 AI 翻译（优先，失败自动回退免费接口）")
        self.aiEnabledCheckbox.setFont_(NSFont.systemFontOfSize_(12))
        root.addSubview_(self.aiEnabledCheckbox)

        root.addSubview_(self.expandedLabel("API 地址（Base URL）", NSMakeRect(12, 72, 336, 16)))
        self.baseUrlField = self.makeSettingField(root, 12, 90, 336, 26, secure=False)
        self.baseUrlField.setPlaceholderString_("https://api.openai.com/v1")

        root.addSubview_(self.expandedLabel("API Key", NSMakeRect(12, 124, 336, 16)))
        self.apiKeyField = self.makeSettingField(root, 12, 142, 336, 26, secure=True)
        self.apiKeyField.setPlaceholderString_("sk-...")

        root.addSubview_(self.expandedLabel("模型名称", NSMakeRect(12, 176, 336, 16)))
        self.modelField = self.makeSettingField(root, 12, 194, 336, 26, secure=False)
        self.modelField.setPlaceholderString_("gpt-4o-mini / deepseek-chat / moonshot-v1-8k")

        self.settingsStatusLabel = self.expandedLabel("", NSMakeRect(12, 226, 336, 16))
        root.addSubview_(self.settingsStatusLabel)

        self.settingsTestButton = self.outlineButton(
            "测试", NSMakeRect(12, 246, 84, 28), "settingsTestTapped:"
        )
        self.settingsSaveButton = self.filledButton(
            "保存", NSMakeRect(104, 246, 84, 28), "settingsSaveTapped:"
        )
        self.settingsCancelButton = self.outlineButton(
            "取消", NSMakeRect(196, 246, 84, 28), "settingsCancelTapped:"
        )
        root.addSubview_(self.settingsTestButton)
        root.addSubview_(self.settingsSaveButton)
        root.addSubview_(self.settingsCancelButton)

        self.settingsWindow = win

    @objc.python_method
    def refreshSettingsWindow(self):
        cfg = loadConfig()
        self.aiEnabledCheckbox.setState_(1 if cfg.get("enabled") else 0)
        self.baseUrlField.setStringValue_(cfg.get("base_url") or "")
        self.apiKeyField.setStringValue_(cfg.get("api_key") or "")
        self.modelField.setStringValue_(cfg.get("model") or "")
        self.settingsStatusLabel.setStringValue_("")

    def settingsTapped_(self, sender):
        if self.settingsWindow is None:
            self.buildSettingsWindow()
        if self.settingsWindow.isVisible():
            self.settingsWindow.orderOut_(None)
        else:
            self.refreshSettingsWindow()
            NSApp.activateIgnoringOtherApps_(True)
            self.settingsWindow.makeKeyAndOrderFront_(None)

    def settingsCloseTapped_(self, sender):
        if self.settingsWindow is not None:
            self.settingsWindow.orderOut_(None)

    def settingsCancelTapped_(self, sender):
        self.settingsCloseTapped_(None)

    def settingsSaveTapped_(self, sender):
        cfg = loadConfig()
        cfg["enabled"] = bool(self.aiEnabledCheckbox.state())
        cfg["base_url"] = (self.baseUrlField.stringValue() or "").strip()
        cfg["api_key"] = (self.apiKeyField.stringValue() or "").strip()
        cfg["model"] = (self.modelField.stringValue() or "").strip()
        if saveConfig(cfg):
            self.settingsStatusLabel.setStringValue_("✓ 已保存")
            self.settingsCloseTapped_(None)
        else:
            self.settingsStatusLabel.setStringValue_("⚠ 保存失败，请检查目录权限")

    def settingsTestTapped_(self, sender):
        base = (self.baseUrlField.stringValue() or "").strip()
        key = (self.apiKeyField.stringValue() or "").strip()
        model = (self.modelField.stringValue() or "").strip() or "gpt-4o-mini"
        if not base or not key:
            self.settingsStatusLabel.setStringValue_("⚠ 请先填写 API 地址和 Key")
            return
        self.settingsStatusLabel.setStringValue_("测试中…")
        cfg = {"base_url": base, "api_key": key, "model": model}
        threading.Thread(target=self.settingsTestWorker, args=(cfg,), daemon=True).start()

    @objc.python_method
    def settingsTestWorker(self, cfg):
        try:
            result = aiTranslate("你好", "zh-CN", "en", cfg)
            message = "✓ 连接成功，示例译文：" + result
        except Exception as exc:
            message = "⚠ 连接失败：" + str(exc)
        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "settingsTestDone:", message, False
        )

    def settingsTestDone_(self, message):
        self.settingsStatusLabel.setStringValue_(message)

    # ---- 使用说明 ----

    @objc.python_method
    def buildHelpWindow(self):
        w, h = 460, 440
        win = FloatingWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (w, h)), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False
        )
        win.setBackgroundColor_(NSColor.clearColor())
        win.setOpaque_(False)
        win.setHasShadow_(True)
        win.setLevel_(NSFloatingWindowLevel)
        win.setMovableByWindowBackground_(True)
        win.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        win.setReleasedWhenClosed_(False)
        win.setTitle_("使用说明")

        root = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        root.setWantsLayer_(True)
        root.layer().setBackgroundColor_(NSColor.whiteColor().CGColor())
        root.layer().setCornerRadius_(12.0)
        root.layer().setMasksToBounds_(True)
        root.layer().setBorderWidth_(1.0)
        root.layer().setBorderColor_(NSColor.blackColor().CGColor())
        win.setContentView_(root)

        bar = DraggableView.alloc().initWithFrame_(NSMakeRect(0, 0, w, 32))
        bar.setWantsLayer_(True)
        bar.layer().setBackgroundColor_(NSColor.blackColor().CGColor())
        root.addSubview_(bar)

        title = NSTextField.alloc().initWithFrame_(NSMakeRect(12, 8, 220, 16))
        title.setStringValue_("使用说明")
        title.setEditable_(False)
        title.setSelectable_(False)
        title.setBordered_(False)
        title.setDrawsBackground_(False)
        title.setTextColor_(NSColor.whiteColor())
        title.setFont_(NSFont.boldSystemFontOfSize_(12))
        bar.addSubview_(title)

        closeButton = self.barButton("×", NSMakeRect(w - 28, 4, 24, 24), "helpCloseTapped:")
        bar.addSubview_(closeButton)

        self.helpTextView = self.makeExpandedTextView(root, 10, 42, w - 20, h - 52, False)
        self.helpTextView.setString_(HELP_TEXT)

        self.helpWindow = win

    def helpTapped_(self, sender):
        if self.helpWindow is None:
            self.buildHelpWindow()
        if self.helpWindow.isVisible():
            self.helpWindow.orderOut_(None)
        else:
            NSApp.activateIgnoringOtherApps_(True)
            self.helpWindow.makeKeyAndOrderFront_(None)

    def helpCloseTapped_(self, sender):
        if self.helpWindow is not None:
            self.helpWindow.orderOut_(None)

    # ---- 显示/隐藏 ----

    @objc.python_method
    def showWindow(self):
        if self.dockState == "docked":
            self.activateDockPanel()
            return
        self.dockState = "normal"
        if self.dockWindow is not None:
            self.dockWindow.orderOut_(None)
        self.applyPinLevel()
        frame = self.window.frame()
        self.lastWindowOrigin = (frame.origin.x, frame.origin.y)
        NSApp.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        self.window.makeFirstResponder_(self.inputField)


def main():
    app = NSApplication.sharedApplication()
    delegate = TranslatorApp.alloc().init()
    app.setDelegate_(delegate)
    app.run()


if __name__ == "__main__":
    main()
