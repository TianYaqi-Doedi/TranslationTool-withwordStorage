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
import sys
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

NOTEBOOK_PATH = os.path.expanduser("~/Documents/生词本.csv")
NOTEBOOK_HEADER = ["生词", "释义", "例句"]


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


def doTranslate(text, sl, tl):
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

        NSApp.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        self.buildMainMenu()
        self.buildStatusItem()
        self.buildWindow()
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
            self.window.orderOut_(None)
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

        title = NSTextField.alloc().initWithFrame_(NSMakeRect(12, 8, 120, 16))
        title.setStringValue_("中英翻译")
        title.setEditable_(False)
        title.setSelectable_(False)
        title.setBordered_(False)
        title.setDrawsBackground_(False)
        title.setTextColor_(NSColor.whiteColor())
        title.setFont_(NSFont.boldSystemFontOfSize_(12))
        bar.addSubview_(title)

        self.expandButton = self.barButton("展开", NSMakeRect(146, 4, 56, 24), "toggleExpandedWindow:")
        self.pinButton = self.barButton("● 置顶", NSMakeRect(210, 4, 66, 24), "pinTapped:")
        self.hideButton = self.barButton("—", NSMakeRect(286, 4, 24, 24), "hideTapped:")
        self.closeButton = self.barButton("×", NSMakeRect(312, 4, 24, 24), "quitTapped:")
        bar.addSubview_(self.expandButton)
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
            "翻译", NSMakeRect(10, 188, 74, 30), "translateTapped:"
        )
        self.copyButton = self.outlineButton(
            "复制", NSMakeRect(92, 188, 74, 30), "copyTapped:"
        )
        self.swapButton = self.outlineButton(
            "交换", NSMakeRect(174, 188, 74, 30), "swapTapped:"
        )
        self.notebookButton = self.outlineButton(
            "生词本", NSMakeRect(256, 188, 74, 30), "addToNotebook:"
        )
        root.addSubview_(self.translateButton)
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
        self.window.setLevel_(NSFloatingWindowLevel if self.pinned else NSNormalWindowLevel)
        self.setBarTitle(self.pinButton, "● 置顶" if self.pinned else "○ 置顶", 11)

    def hideTapped_(self, sender):
        self.window.orderOut_(None)

    def quitTapped_(self, sender):
        NSApp.terminate_(None)

    def directionTapped_(self, sender):
        self.direction = "en2zh" if self.direction == "zh2en" else "zh2en"
        self.setBarTitle(
            self.directionButton,
            "中 → 英" if self.direction == "zh2en" else "英 → 中",
            12,
        )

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
        self.translateDeadline = time.time() + 25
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

    # ---- 显示/隐藏 ----

    @objc.python_method
    def showWindow(self):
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
