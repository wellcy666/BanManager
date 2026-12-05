"""
时长解析与格式化。

支持的写法：1y1d1h1m1s（年/天/小时/分钟/秒，大小写不敏感，顺序随意，可只写其中几段）。
年按 365 天计算，天按 86400 秒计算，保证 parse -> format 可逆。
"""
import re
from typing import Optional, Tuple

UNIT_SECONDS = {
    'y': 365 * 86400,
    'd': 86400,
    'h': 3600,
    'm': 60,
    's': 1,
}

UNIT_LABELS = {
    'y': '年',
    'd': '天',
    'h': '小时',
    'm': '分钟',
    's': '秒',
}

# 完整的时长串，例如 1y1d1h1s
_DURATION_RE = re.compile(r'^(?:\d+[ydhms])+$')
# 拆分每一段，例如 [('1','y'), ('1','d')]
_PART_RE = re.compile(r'(\d+)([ydhms])')
# 从"原因文本"尾部提取 -1y1d1h1s 形式的时长标记
_TRAILING_RE = re.compile(r'(?:^|\s)-((?:\d+[ydhms])+)$', re.IGNORECASE)

# 上限 100 年，避免 timedelta 溢出和误输入（如 9999y）
MAX_DURATION_SECONDS = 100 * 365 * 86400


def parse_duration(text: str) -> Optional[int]:
    """把 '1y1d1h1s' 解析成秒数，非法或超限返回 None"""
    if not text:
        return None
    text = text.strip().lower()
    if not _DURATION_RE.fullmatch(text):
        return None
    total = 0
    for value, unit in _PART_RE.findall(text):
        total += int(value) * UNIT_SECONDS[unit]
    if total <= 0 or total > MAX_DURATION_SECONDS:
        return None
    return total


def split_trailing_duration(text: str) -> Tuple[str, Optional[int], Optional[str]]:
    """
    从 '破坏机器 该罚 -1y1d1h1s' 中拆出 (原因, 秒数, 原始时长串)。
    没有尾部时长标记时返回 (原文, None, None)。
    只有时长标记时（'-1y'）返回 ('', 秒数, '1y')。
    """
    text = (text or '').strip()
    match = _TRAILING_RE.search(text)
    if match is not None:
        seconds = parse_duration(match.group(1))
        if seconds is not None:
            reason = text[:match.start()].strip()
            return reason, seconds, match.group(1).lower()
    return text, None, None


def format_duration_text(text: Optional[str]) -> str:
    """把 '1y1d1h1s' 转成 '1年1天1小时1秒'，空值表示永久"""
    if not text:
        return '永久'
    parts = _PART_RE.findall(text.lower())
    if not parts:
        return '永久'
    return ''.join(f'{int(value)}{UNIT_LABELS[unit]}' for value, unit in parts)


def format_seconds(seconds: Optional[int]) -> str:
    """把秒数转成人类可读文本，例如 31626001 -> 1年1天1小时1秒"""
    if seconds is None:
        return '永久'
    seconds = int(seconds)
    if seconds <= 0:
        return '0秒'

    chunks = []
    years, seconds = divmod(seconds, UNIT_SECONDS['y'])
    days, seconds = divmod(seconds, UNIT_SECONDS['d'])
    hours, seconds = divmod(seconds, UNIT_SECONDS['h'])
    minutes, seconds = divmod(seconds, UNIT_SECONDS['m'])
    if years:
        chunks.append(f'{years}年')
    if days:
        chunks.append(f'{days}天')
    if hours:
        chunks.append(f'{hours}小时')
    if minutes:
        chunks.append(f'{minutes}分钟')
    if seconds:
        chunks.append(f'{seconds}秒')
    return ''.join(chunks)


def format_seconds_brief(seconds: Optional[int]) -> str:
    """
    列表用的精简格式，最多显示两个单位，避免过长的剩余时间撑宽表格。
    例如 29天23小时59分钟59秒 -> 29天23小时
    """
    if seconds is None:
        return '永久'
    seconds = int(seconds)
    if seconds <= 0:
        return '0秒'

    years, seconds = divmod(seconds, UNIT_SECONDS['y'])
    days, seconds = divmod(seconds, UNIT_SECONDS['d'])
    hours, seconds = divmod(seconds, UNIT_SECONDS['h'])
    minutes, seconds = divmod(seconds, UNIT_SECONDS['m'])

    parts = []
    for value, unit in ((years, 'y'), (days, 'd'), (hours, 'h'), (minutes, 'm'), (seconds, 's')):
        if value:
            parts.append(f'{value}{UNIT_LABELS[unit]}')
            if len(parts) == 2:
                break
    return ''.join(parts)
