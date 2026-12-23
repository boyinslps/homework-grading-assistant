"""Scratch 專案（.sb3）轉接器：積木轉成中文敘述、舞台與造型圖、數據。不執行程式。"""
import io
import json
import math
import re
import time
import zipfile
from pathlib import Path

from PIL import Image as PILImage, ImageDraw, ImageFont

from . import Adapter, Content, Image, LinkRule, Section
from ..common import AssessorError

MAX_ENTRIES = 2000
MAX_TOTAL = 300 * 1024 * 1024
MAX_ASSET = 30 * 1024 * 1024
MAX_PROJECT_JSON = 20 * 1024 * 1024
MAX_DEPTH = 120
MAX_COSTUMES_SHOWN = 8
MAX_CELLS = 24            # 一張總覽圖最多幾格
CHUNK = 1800              # 一段文字最多幾字
MAX_TEXT = 60_000         # 一個專案的程式敘述最多幾字（超大的改編作品不塞爆評審）
MAX_NAMES = 30            # 造型、音效名稱最多列幾個
BG = (251, 241, 222)
CELL_BG = (255, 248, 236)
INK = (30, 41, 59)

OLD_FORMAT = "這是舊版 Scratch 2 的檔案（.sb2），讀不到內容。請用 Scratch 3 開啟後另存成 .sb3 再交"
BROKEN = "Scratch 檔案打不開，可能損壞或不是 Scratch 專案"
NOT_SHARED = "專案還沒分享（或網址打錯），拿不到內容。請學生按「分享」，或下載 .sb3 檔來交"

# ---------- 積木中文 ----------
# {名稱} 對應 project.json 的 inputs／fields；用字依 scratch-l10n 的 zh-tw。
BLOCKS = {
    "motion_movesteps": "移動 {STEPS} 點",
    "motion_turnright": "右轉 ↻ {DEGREES} 度",
    "motion_turnleft": "左轉 ↺ {DEGREES} 度",
    "motion_goto": "定位到 {TO} 位置",
    "motion_gotoxy": "定位到 x:{X} y:{Y}",
    "motion_glideto": "滑行 {SECS} 秒到 {TO} 位置",
    "motion_glidesecstoxy": "滑行 {SECS} 秒到 x:{X} y:{Y}",
    "motion_pointindirection": "面朝 {DIRECTION} 度",
    "motion_pointtowards": "面朝 {TOWARDS} 向",
    "motion_changexby": "x 改變 {DX}",
    "motion_setx": "x 設為 {X}",
    "motion_changeyby": "y 改變 {DY}",
    "motion_sety": "y 設為 {Y}",
    "motion_ifonedgebounce": "碰到邊緣就反彈",
    "motion_setrotationstyle": "迴轉方式設為 {STYLE}",
    "motion_xposition": "x 座標",
    "motion_yposition": "y 座標",
    "motion_direction": "方向",
    "looks_sayforsecs": "說出 {MESSAGE} 持續 {SECS} 秒",
    "looks_say": "說出 {MESSAGE}",
    "looks_thinkforsecs": "想著 {MESSAGE} 持續 {SECS} 秒",
    "looks_think": "想著 {MESSAGE}",
    "looks_switchcostumeto": "造型換成 {COSTUME}",
    "looks_nextcostume": "造型換成下一個",
    "looks_switchbackdropto": "背景換成 {BACKDROP}",
    "looks_switchbackdroptoandwait": "背景換成 {BACKDROP} 並等待",
    "looks_nextbackdrop": "背景換成下一個",
    "looks_changesizeby": "尺寸改變 {CHANGE}",
    "looks_setsizeto": "尺寸設為 {SIZE} %",
    "looks_changeeffectby": "圖像效果 {EFFECT} 改變 {CHANGE}",
    "looks_seteffectto": "圖像效果 {EFFECT} 設為 {VALUE}",
    "looks_cleargraphiceffects": "圖像效果清除",
    "looks_show": "顯示",
    "looks_hide": "隱藏",
    "looks_gotofrontback": "圖層移到 {FRONT_BACK} 層",
    "looks_goforwardbackwardlayers": "圖層 {FORWARD_BACKWARD} 移 {NUM} 層",
    "looks_costumenumbername": "造型 {NUMBER_NAME}",
    "looks_backdropnumbername": "背景 {NUMBER_NAME}",
    "looks_size": "尺寸",
    "sound_play": "播放音效 {SOUND_MENU}",
    "sound_playuntildone": "播放音效 {SOUND_MENU} 直到結束",
    "sound_stopallsounds": "停播所有音效",
    "sound_changeeffectby": "聲音效果 {EFFECT} 改變 {VALUE}",
    "sound_seteffectto": "聲音效果 {EFFECT} 設為 {VALUE}",
    "sound_cleareffects": "聲音效果清除",
    "sound_changevolumeby": "音量改變 {VOLUME}",
    "sound_setvolumeto": "音量設為 {VOLUME}%",
    "sound_volume": "音量",
    "event_whenflagclicked": "當綠旗被點擊",
    "event_whenkeypressed": "當 {KEY_OPTION} 鍵被按下",
    "event_whenthisspriteclicked": "當角色被點擊",
    "event_whenstageclicked": "當舞台被點擊",
    "event_whenbackdropswitchesto": "當背景換成 {BACKDROP}",
    "event_whengreaterthan": "當 {WHENGREATERTHANMENU} > {VALUE}",
    "event_whenbroadcastreceived": "當收到訊息 {BROADCAST_OPTION}",
    "event_whentouchingobject": "當角色碰到 {TOUCHINGOBJECTMENU}",
    "event_broadcast": "廣播訊息 {BROADCAST_INPUT}",
    "event_broadcastandwait": "廣播訊息 {BROADCAST_INPUT} 並等待",
    "control_wait": "等待 {DURATION} 秒",
    "control_wait_until": "等待直到 {CONDITION}",
    "control_repeat": "重複 {TIMES} 次",
    "control_forever": "重複無限次",
    "control_if": "如果 {CONDITION} 那麼",
    "control_if_else": "如果 {CONDITION} 那麼",
    "control_repeat_until": "重複直到 {CONDITION}",
    "control_while": "當 {CONDITION}",
    "control_for_each": "計數 {VARIABLE} 於 {VALUE}",
    "control_stop": "停止 {STOP_OPTION}",
    "control_start_as_clone": "當分身產生",
    "control_create_clone_of": "建立 {CLONE_OPTION} 的分身",
    "control_delete_this_clone": "分身刪除",
    "control_all_at_once": "全部一起",
    "control_get_counter": "計數器",
    "control_incr_counter": "計數器累計",
    "control_clear_counter": "計數器重置",
    "sensing_touchingobject": "碰到 {TOUCHINGOBJECTMENU}？",
    "sensing_touchingcolor": "碰到顏色 {COLOR}？",
    "sensing_coloristouchingcolor": "顏色 {COLOR} 碰到顏色 {COLOR2}？",
    "sensing_distanceto": "與 {DISTANCETOMENU} 的間距",
    "sensing_askandwait": "詢問 {QUESTION} 並等待",
    "sensing_answer": "詢問的答案",
    "sensing_keypressed": "{KEY_OPTION} 鍵被按下？",
    "sensing_mousedown": "滑鼠鍵被按下？",
    "sensing_mousex": "鼠標的 x",
    "sensing_mousey": "鼠標的 y",
    "sensing_setdragmode": "拖曳方式設為 {DRAG_MODE}",
    "sensing_loudness": "聲音響度",
    "sensing_loud": "大聲？",
    "sensing_timer": "計時器",
    "sensing_resettimer": "計時器重置",
    "sensing_of": "{OBJECT} 的 {PROPERTY}",
    "sensing_current": "目前時間的 {CURRENTMENU}",
    "sensing_dayssince2000": "2000年迄今日數",
    "sensing_username": "用戶名稱",
    "sensing_userid": "用戶 ID",
    "sensing_online": "在線上？",
    "operator_add": "{NUM1} + {NUM2}",
    "operator_subtract": "{NUM1} - {NUM2}",
    "operator_multiply": "{NUM1} * {NUM2}",
    "operator_divide": "{NUM1} / {NUM2}",
    "operator_random": "隨機取數 {FROM} 到 {TO}",
    "operator_gt": "{OPERAND1} > {OPERAND2}",
    "operator_lt": "{OPERAND1} < {OPERAND2}",
    "operator_equals": "{OPERAND1} = {OPERAND2}",
    "operator_and": "{OPERAND1} 且 {OPERAND2}",
    "operator_or": "{OPERAND1} 或 {OPERAND2}",
    "operator_not": "{OPERAND} 不成立",
    "operator_join": "字串組合 {STRING1} {STRING2}",
    "operator_letter_of": "字串 {STRING} 的第 {LETTER} 字",
    "operator_length": "字串 {STRING} 的長度",
    "operator_contains": "字串 {STRING1} 包含 {STRING2}？",
    "operator_mod": "{NUM1} 除以 {NUM2} 的餘數",
    "operator_round": "四捨五入數值 {NUM}",
    "operator_mathop": "{OPERATOR} 數值 {NUM}",
    "data_setvariableto": "變數 {VARIABLE} 設為 {VALUE}",
    "data_changevariableby": "變數 {VARIABLE} 改變 {VALUE}",
    "data_showvariable": "變數 {VARIABLE} 顯示",
    "data_hidevariable": "變數 {VARIABLE} 隱藏",
    "data_addtolist": "添加 {ITEM} 到 {LIST}",
    "data_deleteoflist": "刪除 {LIST} 的第 {INDEX} 項",
    "data_deletealloflist": "刪除 {LIST} 的所有項目",
    "data_insertatlist": "插入 {ITEM} 到 {LIST} 的第 {INDEX} 項",
    "data_replaceitemoflist": "替換 {LIST} 的第 {INDEX} 項為 {ITEM}",
    "data_itemoflist": "{LIST} 的第 {INDEX} 項",
    "data_itemnumoflist": "{ITEM} 在 {LIST} 裡的項目編號",
    "data_lengthoflist": "清單 {LIST} 的長度",
    "data_listcontainsitem": "清單 {LIST} 包含 {ITEM}？",
    "data_showlist": "清單 {LIST} 顯示",
    "data_hidelist": "清單 {LIST} 隱藏",
    "pen_clear": "筆跡全部清除",
    "pen_stamp": "蓋章",
    "pen_penDown": "下筆",
    "pen_penUp": "停筆",
    "pen_setPenColorToColor": "筆跡顏色設為 {COLOR}",
    "pen_changePenColorParamBy": "筆跡 {COLOR_PARAM} 改變 {VALUE}",
    "pen_setPenColorParamTo": "筆跡 {COLOR_PARAM} 設為 {VALUE}",
    "pen_changePenSizeBy": "筆跡寬度改變 {SIZE}",
    "pen_setPenSizeTo": "筆跡寬度設為 {SIZE}",
    "pen_setPenHueToNumber": "筆跡顏色設為 {HUE}",
    "pen_changePenHueBy": "筆跡顏色改變 {HUE}",
    "pen_setPenShadeToNumber": "筆跡亮度設為 {SHADE}",
    "pen_changePenShadeBy": "筆跡亮度改變 {SHADE}",
    "music_playDrumForBeats": "演奏節拍 {DRUM} {BEATS} 拍",
    "music_midiPlayDrumForBeats": "演奏節拍 {DRUM} {BEATS} 拍",
    "music_restForBeats": "演奏休息 {BEATS} 拍",
    "music_playNoteForBeats": "演奏音階 {NOTE} {BEATS} 拍",
    "music_setInstrument": "演奏樂器設為 {INSTRUMENT}",
    "music_midiSetInstrument": "演奏樂器設為 {INSTRUMENT}",
    "music_setTempo": "演奏速度設為 {TEMPO}",
    "music_changeTempo": "演奏速度改變 {TEMPO}",
    "music_getTempo": "演奏速度",
    "videoSensing_whenMotionGreaterThan": "當視訊動作 > {REFERENCE}",
    "videoSensing_videoOn": "{SUBJECT} 的視訊 {ATTRIBUTE}",
    "videoSensing_videoToggle": "視訊設為 {VIDEO_STATE}",
    "videoSensing_setVideoTransparency": "視訊透明度設為 {TRANSPARENCY}",
    "text2speech_speakAndWait": "唸出 {WORDS}",
    "text2speech_setVoice": "語音設為 {VOICE}",
    "text2speech_setLanguage": "語言設為 {LANGUAGE}",
    "translate_getTranslate": "文字 {WORDS} 翻譯成 {LANGUAGE}",
    "translate_getViewerLanguage": "瀏覽者的語言",
    "makeymakey_whenMakeyKeyPressed": "當 {KEY} 按鈕被按下",
    "makeymakey_whenCodePressed": "當 {SEQUENCE} 按鈕被依序按下",
}

BOOLEANS = {
    "sensing_touchingobject", "sensing_touchingcolor", "sensing_coloristouchingcolor", "sensing_keypressed",
    "sensing_mousedown", "sensing_loud", "sensing_online", "operator_gt", "operator_lt", "operator_equals",
    "operator_and", "operator_or", "operator_not", "operator_contains", "data_listcontainsitem",
    "argument_reporter_boolean",
}
BOOLEAN_INPUTS = {"CONDITION", "OPERAND"}
HATS = {
    "event_whenflagclicked", "event_whenkeypressed", "event_whenthisspriteclicked", "event_whenstageclicked",
    "event_whenbackdropswitchesto", "event_whengreaterthan", "event_whenbroadcastreceived",
    "event_whentouchingobject", "control_start_as_clone", "videoSensing_whenMotionGreaterThan",
    "makeymakey_whenMakeyKeyPressed", "makeymakey_whenCodePressed",
}
LOOPS = {"control_repeat", "control_forever", "control_repeat_until", "control_while", "control_for_each"}
CONDITIONS = {"control_if", "control_if_else", "control_repeat_until", "control_wait_until", "control_while"}
CLONES = {"control_create_clone_of", "control_start_as_clone", "control_delete_this_clone"}

# 積木類別（頁面配色用），依代碼開頭分
GROUPS = {"event": "events", "motion": "motion", "looks": "looks", "sound": "sound", "control": "control",
          "sensing": "sensing", "operator": "operators", "data": "variables", "procedures": "custom",
          "argument": "custom"}


def _group(op: str) -> str:
    return GROUPS.get(str(op).split("_")[0], "other")


def _row(line: str, group: str) -> dict:
    return {"indent": (len(line) - len(line.lstrip(" "))) // 4, "group": group, "text": line.strip()}


KEYS = {"space": "空白", "left arrow": "向左", "right arrow": "向右", "up arrow": "向上", "down arrow": "向下",
        "any": "任何", "SPACE": "空白", "LEFT": "向左", "RIGHT": "向右", "UP": "向上", "DOWN": "向下"}
TARGETS = {"_mouse_": "鼠標", "_random_": "隨機", "_edge_": "邊緣", "_myself_": "自己", "_stage_": "舞台"}
EFFECTS = {"COLOR": "顏色", "FISHEYE": "魚眼", "WHIRL": "漩渦", "PIXELATE": "像素化", "MOSAIC": "馬賽克",
           "BRIGHTNESS": "亮度", "GHOST": "幻影", "PITCH": "音高", "PAN": "聲道左/右"}
PEN_PARAMS = {"color": "顏色", "saturation": "彩度", "brightness": "亮度", "transparency": "透明度"}
# 只有這些欄位的選單值要翻成中文；其他（造型名、角色名、變數名）照學生的原字
VALUE_WORDS = {
    "KEY_OPTION": KEYS, "KEY": KEYS,
    "TO": TARGETS, "TOWARDS": TARGETS, "TOUCHINGOBJECTMENU": TARGETS, "DISTANCETOMENU": TARGETS,
    "CLONE_OPTION": TARGETS, "OBJECT": TARGETS,
    "STYLE": {"left-right": "左-右", "don't rotate": "不旋轉", "all around": "不設限"},
    "EFFECT": EFFECTS,
    "FRONT_BACK": {"front": "最上", "back": "最下"},
    "FORWARD_BACKWARD": {"forward": "上", "backward": "下"},
    "NUMBER_NAME": {"number": "編號", "name": "名稱"},
    "BACKDROP": {"next backdrop": "下一個背景", "previous backdrop": "上一個背景", "random backdrop": "任一個背景"},
    "STOP_OPTION": {"all": "全部", "this script": "這個程式", "other scripts in sprite": "這個物件的其它程式",
                    "other scripts in stage": "這個物件的其它程式"},
    "DRAG_MODE": {"draggable": "可拖曳", "not draggable": "不可拖曳"},
    "PROPERTY": {"x position": "x 座標", "y position": "y 座標", "direction": "方向", "costume #": "造型編號",
                 "costume name": "造型名稱", "size": "尺寸", "volume": "音量", "backdrop #": "背景編號",
                 "backdrop name": "背景名稱"},
    "CURRENTMENU": {"YEAR": "年", "MONTH": "月", "DATE": "日", "DAYOFWEEK": "週", "HOUR": "時",
                    "MINUTE": "分", "SECOND": "秒"},
    "WHENGREATERTHANMENU": {"LOUDNESS": "聲音響度", "TIMER": "計時器"},
    "OPERATOR": {"abs": "絕對值", "floor": "無條件捨去", "ceiling": "無條件進位", "sqrt": "平方根"},
    "COLOR_PARAM": PEN_PARAMS, "colorParam": PEN_PARAMS,
    "SUBJECT": {"this sprite": "角色", "Stage": "舞台"},
    "ATTRIBUTE": {"motion": "動作", "direction": "方向"},
    "VIDEO_STATE": {"off": "關閉", "on": "開啟", "on-flipped": "翻轉"},
}


def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v)).strip()[:300]


class Target:
    """一個角色（或舞台）的積木轉譯器。"""

    def __init__(self, data: dict):
        self.name = "舞台" if data.get("isStage") else _clean(data.get("name") or "角色")
        self.data = data
        self.blocks = data.get("blocks") if isinstance(data.get("blocks"), dict) else {}
        self.used = []        # 轉譯時走到的積木 opcode
        self.variables = set()
        self.seen = set()     # 防循環
        self.groups = []      # 和敘述逐行對應的積木類別
        self.unknown = set()
        self.comments = {}
        for c in (data.get("comments") or {}).values():
            if c.get("blockId") and c.get("text"):
                self.comments[c["blockId"]] = _clean(c["text"])

    def _input(self, block, name, depth) -> str:
        raw = (block.get("inputs") or {}).get(name)
        value = raw[1] if isinstance(raw, list) and len(raw) > 1 else None
        boolean = name in BOOLEAN_INPUTS or (name.startswith("OPERAND") and block.get("opcode") in ("operator_and", "operator_or"))
        if isinstance(value, list):
            return self._primitive(value)
        if isinstance(value, str) and value in self.blocks:
            child = self.blocks[value]
            if isinstance(child, list):
                return self._primitive(child)
            fields = child.get("fields") or {}
            if child.get("shadow") and len(fields) == 1 and not child.get("inputs"):
                (key, field), = fields.items()
                word = self._word(key, field[0])
                return "[%s]" % word
            return self._reporter(value, depth + 1)
        return "<　>" if boolean else "「」"

    def _primitive(self, p) -> str:
        kind = p[0]
        if kind in (4, 5, 6, 7, 8):
            return "(%s)" % _clean(p[1])
        if kind == 9:
            return "[%s]" % _clean(p[1])
        if kind == 10:
            return "「%s」" % _clean(p[1])
        if kind == 11:
            return "[%s]" % _clean(p[1])
        if kind == 12:
            self.variables.add(_clean(p[1]))
            self.used.append("data_variable")
            return "(%s)" % _clean(p[1])
        if kind == 13:
            self.variables.add(_clean(p[1]))
            self.used.append("data_listcontents")
            return "(清單 %s)" % _clean(p[1])
        return "「%s」" % _clean(p[1] if len(p) > 1 else "")

    def _word(self, key, value) -> str:
        value = _clean(value)
        if key == "EFFECT":
            value = value.upper()
        return VALUE_WORDS.get(key, {}).get(value, value)

    def _reporter(self, block_id, depth) -> str:
        block = self.blocks[block_id]
        if depth > MAX_DEPTH or block_id in self.seen:
            return "（太深，略過）"
        self.seen.add(block_id)
        text = self._line(block, depth)
        self.seen.discard(block_id)
        op = block.get("opcode", "")
        return "<%s>" % text if op in BOOLEANS else "(%s)" % text

    def _line(self, block, depth) -> str:
        """一個積木本身的敘述（不含 C 型積木的內部）。"""
        op = str(block.get("opcode", ""))
        self.used.append(op)
        fields = block.get("fields") or {}
        mutation = block.get("mutation") or {}
        if op in ("data_variable", "data_listcontents"):
            name = _clean((fields.get("VARIABLE") or fields.get("LIST") or ["?"])[0])
            self.variables.add(name)
            return name if op == "data_variable" else "清單 " + name
        if op in ("argument_reporter_string_number", "argument_reporter_boolean"):
            return "參數 " + _clean((fields.get("VALUE") or ["?"])[0])
        if op == "procedures_definition":
            proto = self._prototype(block)
            code = _clean(proto.get("proccode", "?"))
            names = self._json_list(proto.get("argumentnames"))
            it = iter(names)
            code = re.sub(r"%[sbn]", lambda m: ("<%s>" if m.group() == "%b" else "(%s)") % _clean(next(it, "?")), code)
            warp = "（執行時不更新畫面）" if str(proto.get("warp")).lower() == "true" else ""
            return "定義 " + code + warp
        if op == "procedures_call":
            ids = iter(self._json_list(mutation.get("argumentids")))

            def arg(m):
                key = next(ids, None)
                if key is None or key not in (block.get("inputs") or {}):
                    return "<　>" if m.group() == "%b" else "「」"
                return self._input(block, key, depth)
            return "執行自訂積木 " + re.sub(r"%[sbn]", arg, _clean(mutation.get("proccode", "?")))
        template = BLOCKS.get(op)
        if template is None:
            self.unknown.add(op)
            parts = ["%s=%s" % (k, self._input(block, k, depth)) for k in (block.get("inputs") or {})
                     if not k.startswith("SUBSTACK")]
            parts += ["%s=[%s]" % (k, _clean(v[0])) for k, v in fields.items()]
            return "其他積木 %s %s" % (op, " ".join(parts)) if parts else "其他積木 " + op

        def fill(m):
            key = m.group(1)
            if key in fields:
                value = self._word(key, fields[key][0])
                if key in ("VARIABLE", "LIST"):
                    self.variables.add(value)
                return "[%s]" % value
            return self._input(block, key, depth)
        return re.sub(r"\{(\w+)\}", fill, template)

    @staticmethod
    def _json_list(v) -> list:
        try:
            out = json.loads(v) if isinstance(v, str) else v
        except ValueError:
            return []
        return out if isinstance(out, list) else []

    def _prototype(self, block) -> dict:
        raw = (block.get("inputs") or {}).get("custom_block")
        ref = raw[1] if isinstance(raw, list) and len(raw) > 1 else None
        proto = self.blocks.get(ref) if isinstance(ref, str) else None
        return (proto or {}).get("mutation") or {}

    def stack(self, block_id, indent, out, depth=0):
        """從 block_id 往下一直到沒有下一塊。"""
        pad = "    " * indent
        while isinstance(block_id, str) and block_id in self.blocks:
            block = self.blocks[block_id]
            if block_id in self.seen or depth > MAX_DEPTH or not isinstance(block, dict):
                out.append(pad + "（積木太深，後面略過）")
                self.groups.append("")
                return
            self.seen.add(block_id)
            line = self._line(block, depth)
            if block.get("opcode") in BOOLEANS:
                line = "<%s>" % line
            if block_id in self.comments:
                line += "　// 註解：" + self.comments[block_id]
            out.append(pad + line)
            self.groups.append(_group(block.get("opcode")))
            inputs = block.get("inputs") or {}
            op = block.get("opcode")
            c_block = op in LOOPS or op in ("control_if", "control_if_else", "control_all_at_once") \
                or "SUBSTACK" in inputs
            for key in ("SUBSTACK", "SUBSTACK2"):
                if key == "SUBSTACK2":
                    if op != "control_if_else" and key not in inputs:
                        continue
                    out.append(pad + "否則")
                    self.groups.append(_group(op))
                raw = inputs.get(key)
                if raw and isinstance(raw[1], str):
                    self.stack(raw[1], indent + 1, out, depth + 1)
                elif c_block:
                    out.append(pad + "    （裡面是空的）")
                    self.groups.append("")
            if c_block:
                out.append(pad + "結束")
                self.groups.append(_group(op))
            block_id = block.get("next")

    def top_blocks(self):
        tops = [(k, b) for k, b in self.blocks.items()
                if (isinstance(b, dict) and b.get("topLevel") and not b.get("shadow")) or isinstance(b, list)]

        def pos(kv):
            b = kv[1]
            x, y = (b[3], b[4]) if isinstance(b, list) and len(b) > 4 else \
                (b.get("x", 0), b.get("y", 0)) if isinstance(b, dict) else (0, 0)
            return (y or 0, x or 0)
        return sorted(tops, key=pos)

    def defined_and_called(self):
        called = {_clean((b.get("mutation") or {}).get("proccode", "")) for b in self.blocks.values()
                  if isinstance(b, dict) and b.get("opcode") == "procedures_call"}
        return called


def _is_hat(op: str) -> bool:
    return op in HATS or (op not in BLOCKS and re.search(r"_when", op, re.I) is not None)


def _scripts(t: Target):
    """回傳 [(狀態, 文字, 逐行版面, opcodes, 用到的變數)]；狀態 run | define | empty | dead。"""
    tops = t.top_blocks()
    # 自訂積木有沒有被呼叫：只算從事件出發走得到的呼叫
    defs, reachable = {}, set()
    for bid, b in tops:
        if isinstance(b, dict) and b.get("opcode") == "procedures_definition":
            defs[_clean(t._prototype(b).get("proccode", ""))] = bid

    def calls(start):
        found, todo, seen = set(), [start], set()
        while todo:
            bid = todo.pop()
            b = t.blocks.get(bid)
            if bid in seen or not isinstance(b, dict):
                continue
            seen.add(bid)
            if b.get("opcode") == "procedures_call":
                found.add(_clean((b.get("mutation") or {}).get("proccode", "")))
            if b.get("next"):
                todo.append(b["next"])
            for raw in (b.get("inputs") or {}).values():
                if isinstance(raw, list) and len(raw) > 1 and isinstance(raw[1], str):
                    todo.append(raw[1])
        return found

    todo = []
    for bid, b in tops:
        if isinstance(b, dict) and _is_hat(str(b.get("opcode"))):
            todo += calls(bid)
    while todo:
        code = todo.pop()
        if code not in reachable:
            reachable.add(code)
            if code in defs:
                todo += calls(defs[code])

    out = []
    for bid, b in tops:
        t.used, t.variables, t.seen = [], set(), set()
        lines, t.groups = [], []
        if isinstance(b, list):  # 單獨放在畫面上的變數／清單積木
            lines.append(t._primitive(b))
            t.groups.append("variables")
            state = "dead"
        else:
            op = str(b.get("opcode"))
            t.stack(bid, 0, lines)
            if _is_hat(op):
                state = "run" if b.get("next") else "empty"
            elif op == "procedures_definition":
                state = "define" if _clean(t._prototype(b).get("proccode", "")) in reachable else "dead_define"
            else:
                state = "dead"
        out.append((state, "\n".join(lines), [_row(x, g) for x, g in zip(lines, t.groups)],
                    list(t.used), set(t.variables)))
    return out


# ---------- 讀檔 ----------

class _Bad(Exception):
    pass


def _open_project(path: Path):
    if path.suffix.lower() == ".sb2":
        raise _Bad(OLD_FORMAT)
    try:
        with open(path, "rb") as f:
            if f.read(8) == b"ScratchV":
                raise _Bad("這是很舊的 Scratch 1.4 檔案，請用 Scratch 3 開啟後另存成 .sb3 再交")
        z = zipfile.ZipFile(path)
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL:
            raise _Bad("檔案解開後太大或檔案數太多，沒有讀")
        names = {i.filename: i for i in infos}
        info = names.get("project.json")
        if info is None or info.file_size > MAX_PROJECT_JSON:
            raise _Bad(BROKEN)
        data = json.loads(z.read(info).decode("utf-8-sig"))
    except _Bad:
        raise
    except Exception:  # noqa: BLE001  壞檔的例外種類很多，訊息可能含路徑
        raise _Bad(BROKEN) from None
    if isinstance(data, dict) and ("objName" in data or "children" in data):
        raise _Bad(OLD_FORMAT)
    if not isinstance(data, dict) or not isinstance(data.get("targets"), list):
        raise _Bad(BROKEN)
    return z, data


# ---------- 圖片 ----------

def _font(size):
    for name in ("msjh.ttc", "mingliu.ttc", "arial.ttf"):
        try:
            return ImageFont.truetype("C:/Windows/Fonts/" + name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _svg(data: bytes, zoom: float):
    import resvg_py
    text = data.decode("utf-8", "replace")
    # 只准內嵌資料，不讓 SVG 去讀電腦裡的檔案
    text = re.sub(r"""((?:xlink:)?href)\s*=\s*(["'])(?!data:|#).*?\2""", r"\1=\2\2", text, flags=re.S)
    text = re.sub(r"""font-family\s*=\s*(["']).*?\1""", 'font-family="Microsoft JhengHei"', text)
    size = re.search(r"<svg\b[^>]*?\swidth\s*=\s*[\"']([\d.]+)", text)
    height = re.search(r"<svg\b[^>]*?\sheight\s*=\s*[\"']([\d.]+)", text)
    if size and height:
        w, h = float(size.group(1)), float(height.group(1))
        if w <= 0 or h <= 0:
            return None
        zoom = min(zoom, 2000 / max(w, h))
    png = resvg_py.svg_to_bytes(svg_string=text, zoom=zoom, font_family="Microsoft JhengHei",
                                sans_serif_family="Microsoft JhengHei", serif_family="PMingLiU")
    # Scratch 的旋轉中心是用 SVG 座標記的，要扣掉 viewBox 的起點（跟 scratch-render 一樣）
    box = re.search(r"<svg\b[^>]*?\sviewBox\s*=\s*[\"']\s*(-?[\d.]+)[\s,]+(-?[\d.]+)", text)
    origin = (float(box.group(1)), float(box.group(2))) if box else (0.0, 0.0)
    return PILImage.open(io.BytesIO(bytes(png))).convert("RGBA"), zoom, origin


def _costume(z, costume: dict, scale: float):
    """回傳 (RGBA 圖, 旋轉中心 x, y)，單位是輸出像素；scale=1 代表舞台上 1 點 = 1 像素。"""
    name = costume.get("md5ext") or "%s.%s" % (costume.get("assetId"), costume.get("dataFormat"))
    info = z.getinfo(name)
    if info.file_size > MAX_ASSET:
        return None
    data = z.read(info)
    rx, ry = float(costume.get("rotationCenterX") or 0), float(costume.get("rotationCenterY") or 0)
    if name.lower().endswith(".svg"):
        got = _svg(data, max(scale, 0.01))
        if got is None:
            return None
        im, used, (ox, oy) = got
        return im, (rx - ox) * used, (ry - oy) * used
    im = PILImage.open(io.BytesIO(data))
    if im.width * im.height > 40_000_000:
        return None
    im = im.convert("RGBA")
    k = scale / float(costume.get("bitmapResolution") or 1)
    w, h = max(1, round(im.width * k)), max(1, round(im.height * k))
    if max(w, h) > 4000:
        return None
    return im.resize((w, h), PILImage.LANCZOS), rx * k, ry * k


def _thumb(z, costume, box):
    got = _costume(z, costume, 2)
    if got is None:     # 空白造型（寬高 0）
        return PILImage.new("RGBA", (1, 1), (0, 0, 0, 0))
    im = got[0]
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    im.thumbnail(box, PILImage.LANCZOS)
    return im


def _sheet(cells, cell_w, cell_h, cols, path):
    """cells=[(標籤, RGBA 或 None)]"""
    cols = min(cols, len(cells))
    rows = math.ceil(len(cells) / cols)
    label = 30
    sheet = PILImage.new("RGB", (cell_w * cols, (cell_h + label) * rows), BG)
    draw = ImageDraw.Draw(sheet)
    font = _font(17)
    for i, (text, im) in enumerate(cells):
        x, y = i % cols * cell_w, i // cols * (cell_h + label)
        draw.rectangle([x + 4, y + label, x + cell_w - 5, y + label + cell_h - 5], fill=CELL_BG, outline=(214, 199, 170))
        while len(text) > 1 and draw.textlength(text, font=font) > cell_w - 12:
            text = text[:-2] + "…"
        draw.text((x + 8, y + 5), text, fill=INK, font=font)
        if im is None:
            draw.text((x + 20, y + label + cell_h // 2 - 10), "（畫不出來）", fill=INK, font=font)
        else:
            sheet.paste(im, (x + (cell_w - im.width) // 2, y + label + (cell_h - 4 - im.height) // 2), im)
    sheet.save(path)


def _start_screen(z, targets, path, failed):
    k = 2
    canvas = PILImage.new("RGBA", (480 * k, 360 * k), (255, 248, 236, 255))
    ordered = sorted(targets, key=lambda t: (not t.get("isStage"), t.get("layerOrder") or 0))
    for t in ordered:
        stage = bool(t.get("isStage"))
        if not stage and t.get("visible") is False:
            continue
        costumes = t.get("costumes") or []
        if not costumes:
            continue
        try:
            costume = costumes[int(t.get("currentCostume") or 0) % len(costumes)]
            size = 100 if stage else float(t.get("size", 100))
            got = _costume(z, costume, k * size / 100)
            if got is None:
                continue
            im, rx, ry = got
            x = 0 if stage else float(t.get("x") or 0)
            y = 0 if stage else float(t.get("y") or 0)
            cx, cy = (240 + x) * k, (180 - y) * k
            direction = 90 if stage else float(t.get("direction", 90))
            style = t.get("rotationStyle", "all around")
            if not stage and style == "left-right" and direction < 0:
                im = im.transpose(PILImage.FLIP_LEFT_RIGHT)
                rx = im.width - rx
            layer = PILImage.new("RGBA", canvas.size, (0, 0, 0, 0))
            layer.paste(im, (round(cx - rx), round(cy - ry)))
            if not stage and style == "all around" and direction != 90:
                layer = layer.rotate(90 - direction, resample=PILImage.BICUBIC, center=(cx, cy))
            canvas.alpha_composite(layer)
        except Exception:  # noqa: BLE001
            failed.add("舞台" if stage else _clean(t.get("name")))
    canvas.convert("RGB").save(path)


def _few(names):
    return "、".join(names[:5]) + ("等 %d 個" % len(names) if len(names) > 5 else "")


def _images(z, data, out: Path, prefix, label_prefix, deadline, problems):
    images, failed = [], set()
    targets = [t for t in data["targets"] if isinstance(t, dict)]
    path = out / (prefix + "start.png")
    _start_screen(z, targets, path, failed)
    images.append(Image(path, label=label_prefix + "開始畫面（示意圖，程式沒有執行）"))

    cut = []

    def cells_of(t, names):
        cells = []
        costumes = t.get("costumes") or []
        for i, c in enumerate(costumes[:MAX_COSTUMES_SHOWN], 1):
            im = None
            if time.monotonic() < deadline:
                try:
                    im = _thumb(z, c, (220, 160))
                except Exception:  # noqa: BLE001
                    failed.add(names)
            cells.append(("%s %d. %s" % (names, i, _clean(c.get("name") or "")), im))
        if len(costumes) > MAX_COSTUMES_SHOWN:
            cut.append(names)
        return cells

    stage_cells, sprite_cells = [], []
    for t in targets:
        if t.get("isStage"):
            stage_cells += cells_of(t, "背景")
        else:
            sprite_cells += cells_of(t, _clean(t.get("name") or "角色"))
    for cells, label, file, cols in ((stage_cells, "舞台背景", "backdrops", 3), (sprite_cells, "角色造型", "costumes", 4)):
        pages = [cells[i:i + MAX_CELLS] for i in range(0, len(cells), MAX_CELLS)]
        if len(pages) > 3:
            problems.append("%s太多，圖上沒有全部放" % label)
        for n, page in enumerate(pages[:3], 1):
            path = out / ("%s%s%d.png" % (prefix, file, n))
            _sheet(page, 240, 180, cols, path)
            images.append(Image(path, label=label_prefix + label + ("（%d）" % n if len(pages) > 1 else "")))
    if cut:
        problems.append("造型很多的只在圖上放前 %d 個：%s" % (MAX_COSTUMES_SHOWN, _few(cut)))
    if failed:
        problems.append("有些造型圖畫不出來：" + _few(sorted(failed)))
    return images


# ---------- read ----------

STATE_TITLE = {
    "run": "程式", "define": "自訂積木", "empty": "只有事件積木，下面沒有接，不會做任何事",
    "dead": "沒有接上事件，不會執行", "dead_define": "自訂積木有定義但沒有被使用，不會執行",
}


def _read_one(path: Path, out: Path, index: int, many: bool, deadline: float):
    z, data = _open_project(path)
    with z:
        prefix = "p%d_" % index
        label = "專案%d " % index if many else ""
        sections, problems = [], []
        m = dict.fromkeys(ADAPTER_METRICS, 0)
        variables, broadcasts, events, unknown = set(), set(), set(), set()
        targets = [t for t in data["targets"] if isinstance(t, dict)]
        targets.sort(key=lambda t: (not t.get("isStage"), t.get("layerOrder") or 0))
        overview = []
        for raw in targets:
            t = Target(raw)
            stage = bool(raw.get("isStage"))
            costumes = [_clean(c.get("name")) for c in raw.get("costumes") or []]
            sounds = [_clean(s.get("name")) for s in raw.get("sounds") or []]
            local = [_clean(v[0]) for v in (raw.get("variables") or {}).values()]
            lists = [_clean(v[0]) for v in (raw.get("lists") or {}).values()]
            def listed(names):
                more = "…共 %d 個" % len(names) if len(names) > MAX_NAMES else ""
                return "、".join(names[:MAX_NAMES]) + more
            if stage:
                m["backdrops"] += len(costumes)
                info = ["舞台", "背景：" + listed(costumes)]
            else:
                m["sprites"] += 1
                m["costumes"] += len(costumes)
                info = ["角色：" + t.name,
                        "造型：" + listed(costumes),
                        "位置 x:%d y:%d　尺寸 %d%%　%s" % (round(raw.get("x") or 0), round(raw.get("y") or 0),
                                                      round(raw.get("size", 100)),
                                                      "顯示" if raw.get("visible", True) else "隱藏")]
            if sounds:
                info.append("音效：" + listed(sounds))
            if local:
                info.append(("全部角色共用的變數：" if stage else "這個角色的變數：") + "、".join(local))
            if lists:
                info.append("清單：" + "、".join(lists))
            scripts = _scripts(t)
            if not scripts:
                info.append("（沒有任何積木）")
            notes = [_clean(c.get("text")) for c in (raw.get("comments") or {}).values()
                     if not c.get("blockId") and _clean(c.get("text"))
                     and "_twconfig_" not in str(c.get("text"))]
            info += ["註解：" + n for n in notes]
            overview.append("\n".join(info))
            counter = 0
            loose = []
            def script(title, text, rows, inactive=False):
                return Section(at=label + t.name, text="【%s】\n%s" % (title, text),
                               rows=[_row("【%s】" % title, "")] + rows, inactive=inactive)

            for state, text, rows, ops, used_vars in scripts:
                ops_real = [o for o in ops if not o.startswith("argument_")]
                if state in ("run", "define"):
                    counter += 1
                    title = "%s %d" % (STATE_TITLE[state], counter)
                    m["scripts"] += state == "run"
                    m["blocks"] += len(ops_real)
                    variables |= used_vars
                    for o in ops_real:
                        m["loops"] += o in LOOPS
                        m["conditions"] += o in CONDITIONS
                        m["clones"] += o in CLONES
                        if _is_hat(o):
                            m["events"] += 1
                            events.add(o)
                    broadcasts |= set(re.findall(r"(?:廣播訊息|當收到訊息) \[(.*?)\]", text))
                    sections.append(script(title, text, rows))
                elif state == "empty":
                    sections.append(script(STATE_TITLE[state], text, rows))
                else:
                    m["unattached"] += len(ops_real)
                    loose.append(script(STATE_TITLE[state], text, rows, inactive=True))
            sections += loose
            unknown |= t.unknown
        sections.insert(0, Section(at=label + "專案內容", text="\n\n".join(overview)))
        m["variables"] = len(variables)
        m["broadcasts"] = len(broadcasts)
        m["event_kinds"] = len(events)
        m["custom_blocks"] = sum(1 for s in sections if s.text.startswith("【自訂積木"))
        for key, src in (("uses_loop", "loops"), ("uses_condition", "conditions"), ("uses_variable", "variables"),
                         ("uses_broadcast", "broadcasts"), ("uses_clone", "clones")):
            m[key] = m[src] > 0
        if unknown:
            problems.append("有看不懂的擴充積木，用原始代碼列出：" + "、".join(sorted(unknown)[:10]))
        images = _images(z, data, out, prefix, label, deadline, problems)
    return sections, images, m, problems


def _split(section):
    """太長的程式段在行與行之間切開（共用程式每段最多 2000 字，超過會被截掉）。"""
    if len(section.text) <= CHUNK:
        return [section]
    lines = section.text.split("\n")
    rows = section.rows if section.rows and len(section.rows) == len(lines) else [None] * len(lines)
    out, buf, size = [], [], 0
    for line, row in zip(lines, rows):
        if buf and size + len(line) > CHUNK:
            out.append(buf)
            buf, size = [("（接上一段）", _row("（接上一段）", ""))], 6
        buf.append((line[:CHUNK], row))
        size += len(line[:CHUNK]) + 1
    out.append(buf)
    return [Section(at=section.at, text="\n".join(x for x, _ in b), inactive=section.inactive,
                    rows=[r for _, r in b] if section.rows else None) for b in out]


def read(paths, ctx):
    out = Path(ctx.tmp)
    out.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + ctx.timeout
    paths = [Path(p) for p in paths]
    sections, images, problems, results = [], [], [], []
    many = len(paths) > 1
    for i, path in enumerate(paths, 1):
        try:
            s, im, m, p = _read_one(path, out, i, many, deadline)
        except _Bad as e:
            problems.append(str(e))
            continue
        except Exception:  # noqa: BLE001  內容怪異的專案不可讓整批當掉
            problems.append(BROKEN)
            continue
        sections += s
        images += im
        results.append(m)
        problems += p
    metrics = {}
    for key in ADAPTER_METRICS:
        if results:
            values = [r[key] for r in results]
            metrics[key] = any(values) if key.startswith("uses_") else sum(values)
    if results:
        problems.append("沒有實際執行程式，只看積木；開始畫面是依存檔時的位置拼的示意圖；音效沒有聽")
    sections = [part for s in sections for part in _split(s)]
    total = 0
    for i, section in enumerate(sections):
        total += len(section.text)
        if total > MAX_TEXT * len(results) and i:
            del sections[i:]
            problems.append("程式非常多，文字只列出前面一部分；積木數量是整個專案算的")
            break
    return Content(sections=sections, images=images, metrics=metrics, problems=list(dict.fromkeys(problems)))


# ---------- 連結 ----------

def _download(ctx, url: str, dest: Path) -> bytes:
    try:
        ctx.download(url, dest)
    except AssessorError as e:
        raise AssessorError(NOT_SHARED if re.search(r"HTTP (403|404)", str(e)) else
                            "Scratch 網站暫時連不上，稍後再試") from None
    return dest.read_bytes()


def fetch(url, ctx):
    """用 Scratch 公開介面取得已分享的專案，組成 .sb3。回傳 [檔案路徑]。"""
    m = re.search(r"scratch\.mit\.edu/projects/(\d+)", str(url))
    if not m:
        raise AssessorError("不是 Scratch 專案網址")
    pid = m.group(1)
    tmp = Path(ctx.tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        info = _download(ctx, "https://api.scratch.mit.edu/projects/" + pid, tmp / "info.json")
        token = json.loads(info)["project_token"]
    except (ValueError, KeyError, TypeError):
        raise AssessorError(NOT_SHARED) from None
    raw = _download(ctx, "https://projects.scratch.mit.edu/%s?token=%s" % (pid, token), tmp / "project.bin")
    path = tmp / ("scratch_%s.sb3" % pid)
    if raw[:2] == b"PK":            # 少數舊專案直接給壓縮檔
        path.write_bytes(raw)
        return [path]
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        names = []      # 只抓圖上畫得到的：每個角色前幾個造型，加上目前那一個
        for t in data["targets"]:
            costumes = t.get("costumes") or []
            current = [costumes[int(t.get("currentCostume") or 0) % len(costumes)]] if costumes else []
            names += [c.get("md5ext") or "%s.%s" % (c.get("assetId"), c.get("dataFormat"))
                      for c in current + costumes[:MAX_COSTUMES_SHOWN]]
        names = list(dict.fromkeys(names))
    except (ValueError, KeyError, TypeError, AttributeError):
        raise AssessorError("這個專案是舊版 Scratch 2 做的。請用 Scratch 3 開啟後再儲存一次") from None
    total = 0

    def entry(name):   # 固定時間：同一個專案重抓，檔案內容一樣，不會被當成改過
        return zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(entry("project.json"), raw)
        for name in names[:MAX_ENTRIES - 1]:
            if not re.fullmatch(r"[0-9a-f]{32}\.\w{3,4}", name) or total > MAX_TOTAL or ctx.remaining() <= 1:
                continue
            try:
                blob = _download(ctx, "https://assets.scratch.mit.edu/internalapi/asset/%s/get/" % name,
                                 tmp / "asset.bin")
            except AssessorError:
                continue
            total += len(blob)
            z.writestr(entry(name), blob)
    return [path]


ADAPTER_METRICS = {
    "sprites": "角色數", "scripts": "會執行的程式段數", "blocks": "有接上的積木數", "events": "事件積木數",
    "event_kinds": "事件種類數", "loops": "重複積木數", "conditions": "條件積木數", "variables": "程式用到的變數和清單數",
    "broadcasts": "廣播訊息數", "clones": "分身積木數", "custom_blocks": "有使用的自訂積木數",
    "unattached": "沒接上事件的積木數", "costumes": "角色造型總數", "backdrops": "舞台背景數",
    "uses_loop": "有用到重複", "uses_condition": "有用到條件", "uses_variable": "有用到變數",
    "uses_broadcast": "有用到廣播", "uses_clone": "有用到分身",
}

ADAPTER = Adapter(
    id="scratch",
    name="Scratch 專案",
    extensions=(".sb3", ".sb2"),
    links=(LinkRule(host="scratch.mit.edu", pattern=r"/projects/(\d+)"),),
    metrics=ADAPTER_METRICS,
    view="gallery",
    guide=(
        "段落：「專案內容」列出舞台、角色、造型、變數；其餘每段是某個角色的一串積木（at 是角色名）。"
        "寫法：(數字或變數)、「文字」、[選單]、<條件>，縮排代表包在重複或如果裡面，「結束」是該積木的底。"
        "標成「沒有接上事件」「不會執行」的積木不算做到功能。"
        "圖片：開始畫面是示意圖（依存檔時的角色位置拼的，看不到執行後的樣子、對話框與變數顯示框），另有背景與造型總覽。"
        "沒有實際執行程式、沒有聽聲音；程式能不能照預期跑，要看積木邏輯判斷，看不出來就答不確定。"
    ),
    read=read,
    fetch=fetch,
    hosts=("api.scratch.mit.edu", "projects.scratch.mit.edu", "assets.scratch.mit.edu"),
)
