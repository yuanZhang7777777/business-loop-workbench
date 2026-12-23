"""纯标准库中文姓名拼音首字母提取器（D0-01 初始密码单点实现 · 零第三方强依赖）。

覆盖策略（按优先级）：
1. 姓氏多音字表（仅作用于姓名首字，如 曾->z、单->s、解->x、查->z、仇->q、区->o、朴->p、缪->m、乐->y、翟->z 等）；
2. 常用人名二级/扩展汉字首字母表（覆盖 GB2312 二级与常见现代姓名用字）；
3. GB2312 一级汉字（3,755 个按拼音严格排序的常用汉字，标准库编码零依赖二分查找）；
4. 可选 pypinyin 极生僻字兜底（如运行环境已安装 pypinyin 则用于命中生僻 CJK 字符；未安装时静默忽略，绝不报错）。
"""
from __future__ import annotations

import re

_TRAILING_SUFFIX_RE = re.compile(r"(?:\s*[（(\[【][^()（）\[\]【】]*[)）\]】])+$")

# GB2312 一级汉字（0xB0A1 ~ 0xD7F9）拼音首字母严格分界表
_GB2312_L1_BOUNDS: tuple[tuple[int, str], ...] = (
    (0xB0A1, "a"),
    (0xB0C5, "b"),
    (0xB2C1, "c"),
    (0xB4EE, "d"),
    (0xB6EA, "e"),
    (0xB7A2, "f"),
    (0xB8C1, "g"),
    (0xB9FE, "h"),
    (0xBBF7, "j"),
    (0xBFA6, "k"),
    (0xC0AC, "l"),
    (0xC2E8, "m"),
    (0xC4C3, "n"),
    (0xC5B6, "o"),
    (0xC5BE, "p"),
    (0xC6DA, "q"),
    (0xC8BB, "r"),
    (0xC8F6, "s"),
    (0xCBFA, "t"),
    (0xCDDA, "w"),
    (0xCEF4, "x"),
    (0xD1B9, "y"),
    (0xD4D1, "z"),
)

# 百家姓常见多音姓氏首字母（仅在姓名第 1 个汉字位置优先匹配）
_SURNAME_POLYPHONE_INITIALS: dict[str, str] = {
    "曾": "z",
    "单": "s",
    "解": "x",
    "查": "z",
    "仇": "q",
    "区": "o",
    "朴": "p",
    "繁": "p",
    "缪": "m",
    "冼": "x",
    "乐": "y",
    "翟": "z",
    "盖": "g",
    "褚": "c",
    "阚": "k",
    "乜": "n",
    "宁": "n",
    "柏": "b",
    "种": "c",
    "重": "c",
    "尉": "y",
    "任": "r",
    "沈": "s",
    "折": "s",
    "秘": "b",
    "员": "y",
    "纪": "j",
    "覃": "q",
    "逄": "p",
    "燕": "y",
    "贾": "j",
    "过": "g",
    "华": "h",
    "万": "w",
    "长": "c",
    "舍": "s",
}

# 常用人名 GB2312 二级 / 扩展汉字首字母补充表（纯通用字典，不含任何真实员工姓名）
_COMMON_EXTRA_HANZI_INITIALS: dict[str, str] = {
    "婷": "t",
    "钰": "y",
    "闫": "y",
    "釯": "m",
    "琪": "q",
    "煜": "y",
    "喆": "z",
    "璇": "x",
    "璐": "l",
    "瑾": "j",
    "轩": "x",
    "昊": "h",
    "睿": "r",
    "晟": "s",
    "淼": "m",
    "祎": "y",
    "妍": "y",
    "婧": "j",
    "茜": "q",
    "沐": "m",
    "宸": "c",
    "萱": "x",
    "梓": "z",
    "皓": "h",
    "翊": "y",
    "恺": "k",
    "峻": "j",
    "岚": "l",
    "麟": "l",
    "麒": "q",
    "骁": "x",
    "骏": "j",
    "鸿": "h",
    "鑫": "x",
    "钊": "z",
    "钧": "j",
    "臻": "z",
    "炜": "w",
    "烨": "y",
    "炫": "x",
    "玮": "w",
    "瑛": "y",
    "瑜": "y",
    "瑶": "y",
    "琳": "l",
    "琛": "c",
    "珺": "j",
    "琰": "y",
    "琦": "q",
    "琨": "k",
    "旻": "m",
    "昕": "x",
    "昱": "y",
    "晔": "y",
    "暄": "x",
    "曦": "x",
    "泓": "h",
    "涵": "h",
    "溪": "x",
    "澜": "l",
    "潇": "x",
    "瀚": "h",
    "汐": "x",
    "沁": "q",
    "沛": "p",
    "洛": "l",
    "浚": "j",
    "滢": "y",
    "霏": "f",
    "雯": "w",
    "霖": "l",
    "霆": "t",
    "隽": "j",
    "骞": "q",
    "骥": "j",
    "鲲": "k",
    "韬": "t",
    "韵": "y",
    "馨": "x",
    "颖": "y",
    "颐": "y",
    "窦": "d",
    "滕": "t",
    "荀": "x",
    "鄢": "y",
    "蔺": "l",
    "闵": "m",
    "闾": "l",
    "阙": "q",
    "岑": "c",
    "嵇": "j",
    "邢": "x",
    "裴": "p",
    "甄": "z",
    "芮": "r",
    "羿": "y",
    "靳": "j",
    "邴": "b",
    "隗": "w",
    "宓": "m",
    "郗": "x",
    "栾": "l",
    "钭": "t",
    "郜": "g",
    "蓟": "j",
    "邰": "t",
    "鄂": "e",
    "莘": "s",
    "郦": "l",
    "郤": "x",
    "璩": "q",
    "濮": "p",
    "扈": "h",
    "郏": "j",
    "晏": "y",
    "瞿": "q",
    "茹": "r",
    "宦": "h",
    "庾": "y",
    "暨": "j",
    "殳": "s",
    "夔": "k",
    "厍": "s",
    "晁": "c",
    "訾": "z",
    "蒯": "k",
    "竺": "z",
    "逯": "l",
    "泓": "h",
    "懿": "y",
    "煦": "x",
    "熠": "y",
    "熤": "y",
    "玥": "y",
    "琪": "q",
    "琦": "q",
    "璇": "x",
    "恬": "t",
    "芸": "y",
    "茗": "m",
    "菁": "j",
    "菡": "h",
    "薇": "w",
    "蕊": "r",
    "蕾": "l",
    "弈": "y",
    "弘": "h",
    "彦": "y",
    "彬": "b",
    "彰": "z",
    "恒": "h",
    "恺": "k",
    "悦": "y",
    "斐": "f",
    "昊": "h",
    "旸": "y",
    "晔": "y",
    "晖": "h",
    "晟": "s",
    "皓": "h",
    "睿": "r",
    "祺": "q",
    "祥": "x",
    "禹": "y",
    "程": "c",
    "笠": "l",
    "笙": "s",
    "策": "c",
    "粤": "y",
    "航": "h",
    "艺": "y",
    "芃": "p",
    "芮": "r",
    "芷": "z",
    "若": "r",
    "茵": "y",
    "茹": "r",
    "茗": "m",
    "莹": "y",
    "菲": "f",
    "萌": "m",
    "蓓": "b",
    "蔓": "m",
    "轩": "x",
    "逸": "y",
    "铭": "m",
    "锐": "r",
    "锦": "j",
    "键": "j",
    "镇": "z",
    "霄": "x",
    "霖": "l",
    "韵": "y",
    "颢": "h",
    "风": "f",
    "驰": "c",
    "骏": "j",
    "鸣": "m",
    "鹏": "p",
    "鸿": "h",
    "麒": "q",
    "麟": "l",
    "默": "m",
    "黛": "d",
    "鼎": "d",
    "齐": "q",
    "龙": "l",
}


def _gb2312_l1_initial(ch: str) -> str | None:
    try:
        raw = ch.encode("gb2312")
    except UnicodeEncodeError:
        return None
    if len(raw) != 2:
        return None
    code = (raw[0] << 8) | raw[1]
    if code < 0xB0A1 or code > 0xD7F9:
        return None
    letter = "a"
    for bound, init in _GB2312_L1_BOUNDS:
        if code >= bound:
            letter = init
        else:
            break
    return letter


def _optional_pypinyin_initial(ch: str) -> str | None:
    try:
        from pypinyin import Style, lazy_pinyin  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        parts = lazy_pinyin(ch, style=Style.FIRST_LETTER)
        if parts and parts[0]:
            first = parts[0][0].lower()
            if "a" <= first <= "z":
                return first
    except Exception:
        return None
    return None


def char_pinyin_initial(ch: str, *, is_surname: bool = False) -> str:
    """将单个汉字或 ASCII 字母转为小写拼音首字母；非字母/未识别符号返回空串。"""
    if not ch:
        return ""
    if ch.isascii() and ch.isalpha():
        return ch.lower()
    if is_surname and ch in _SURNAME_POLYPHONE_INITIALS:
        return _SURNAME_POLYPHONE_INITIALS[ch]
    if ch in _COMMON_EXTRA_HANZI_INITIALS:
        return _COMMON_EXTRA_HANZI_INITIALS[ch]
    l1 = _gb2312_l1_initial(ch)
    if l1 is not None:
        return l1
    if "\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf":
        opt = _optional_pypinyin_initial(ch)
        if opt is not None:
            return opt
    return ""


def name_to_pinyin_initials(display_name: str, *, max_len: int = 16) -> str:
    """提取员工姓名的小写拼音首字母串（自动去除尾部平台括号后缀）。"""
    clean = _TRAILING_SUFFIX_RE.sub("", (display_name or "").strip()).strip()
    letters: list[str] = []
    seen_hanzi = False
    for ch in clean:
        is_hanzi = ("\u4e00" <= ch <= "\u9fff") or ("\u3400" <= ch <= "\u4dbf")
        init = char_pinyin_initial(ch, is_surname=(is_hanzi and not seen_hanzi))
        if is_hanzi:
            seen_hanzi = True
        if init:
            letters.append(init)
            if len(letters) >= max_len:
                break
    return "".join(letters)
