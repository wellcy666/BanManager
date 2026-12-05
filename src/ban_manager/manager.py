"""
封禁业务核心：记录增删、进服拦截、到期自动解封、重启补偿。

解封时机有三条路径，互为兜底：
1. 玩家进服时即时检测（能立刻告诉玩家还剩多久）
2. 后台线程按"最近到期时间"动态唤醒（没人进服时也能准时解封）
3. 服务端启动时全量对齐（覆盖关机期间到期的记录）
"""
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from mcdreforged.api.all import PluginServerInterface, RColor, RText, RTextList

from ban_manager.config import Config
from ban_manager.duration import format_duration_text, format_seconds
from ban_manager.storage import BanRecord, BanStorage

# Java 版玩家名规则，同时用于阻断命令注入（空格、引号、换行等一律不允许）
PLAYER_NAME_RE = re.compile(r'^[A-Za-z0-9_]{1,16}$')
# 子命令关键字，避免 !!ban list 被当作封禁名为 list 的玩家
RESERVED_WORDS = {'add', 'remove', 'list', 'help'}
# 原因最大长度，防止刷屏
MAX_REASON_LENGTH = 200
# 同一玩家重复进服的检测冷却（秒），防止疯狂重连刷日志
JOIN_COOLDOWN = 5.0
# 进服缓存保留时长（秒），超过后清理，避免长期占用内存
JOIN_CACHE_TTL = 3600.0


def sanitize_text(text: str) -> str:
    """清理会破坏服务端命令解析的字符"""
    cleaned = re.sub(r'[\r\n\t"]', ' ', text or '')
    return re.sub(r'\s{2,}', ' ', cleaned).strip()


class BanManager:
    def __init__(self, server: PluginServerInterface, config: Config):
        self.server = server
        self.config = config
        self.storage = BanStorage(server.get_data_folder(), logger=server.logger)
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # 进服检测限流：玩家小写名 -> 上次检测时间（monotonic）
        self._join_seen: Dict[str, float] = {}
        # 进服踢出原因缓存，限流期间直接复用，避免重复计算
        self._join_kick_cache: Dict[str, str] = {}

    # ---------- 生命周期 ----------

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._check_loop,
            name='BanManager-expire-checker',
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._thread = None

    # ---------- 查询 ----------

    def get_ban(self, player: str) -> Optional[BanRecord]:
        with self._lock:
            return self.storage.get(player)

    def list_bans(self) -> List[BanRecord]:
        with self._lock:
            records = self.storage.all()
        return sorted(records, key=lambda r: r.created_at, reverse=True)

    # ---------- 封禁 ----------

    def add_ban(
        self,
        player: str,
        reason: str,
        duration_seconds: Optional[int],
        duration_text: Optional[str],
        operator: str,
    ) -> Tuple[BanRecord, bool]:
        """新增或覆盖封禁记录，返回 (记录, 是否为覆盖已有记录)"""
        reason = sanitize_text(reason)[:MAX_REASON_LENGTH]
        if not reason:
            reason = self.config.reason

        now = datetime.now()
        expire_at = now + timedelta(seconds=duration_seconds) if duration_seconds else None
        record = BanRecord(
            player=player,
            reason=reason,
            operator=operator,
            created_at=now,
            duration_seconds=duration_seconds,
            duration_text=duration_text,
            expire_at=expire_at,
        )

        with self._lock:
            existed = self.storage.get(player) is not None
            self.storage.put(record)

        self._apply_server_ban(record)
        self._save()
        return record, existed

    def remove_ban(self, player: str) -> Optional[BanRecord]:
        """删除记录并解封，返回被删除的记录（不存在则返回 None）"""
        with self._lock:
            record = self.storage.remove(player)

        target = record.player if record is not None else player
        self._apply_server_pardon(target)
        self._forget_join_cache(player)
        self._save()
        return record

    # ---------- 服务端命令 ----------

    def _build_ban_command(self, record: BanRecord) -> str:
        """
        原版 ban 的 reason 会原样显示在玩家被拒绝连接的界面上，
        所以把原因和解封时间一起写进去，玩家在封禁页面就能看到。
        用绝对时间而非剩余时间，避免长时间封禁后提示过期。
        """
        reason = sanitize_text(record.reason)
        if record.expire_at is None:
            suffix = '永久封禁'
        else:
            suffix = f'解封时间 {record.expire_at.strftime("%Y-%m-%d %H:%M")}'
        return sanitize_text(f'ban {record.player} {reason} | {suffix}')

    def _apply_server_ban(self, record: BanRecord) -> None:
        if not self.config.ban_cmd:
            return
        if not self.server.is_server_startup():
            # 服务端未就绪，记下标记，等 on_server_startup 补发
            record.pending_ban = True
            return
        record.pending_ban = False
        self.server.execute(self._build_ban_command(record))

    def _apply_server_pardon(self, player: str) -> None:
        if not self.config.ban_cmd:
            return
        if not self.server.is_server_startup():
            with self._lock:
                self.storage.add_pending_pardon(player)
            return
        self.server.execute(f'pardon {player}')

    # ---------- 到期检查 ----------

    def _check_loop(self) -> None:
        while True:
            if self._stop_event.wait(self._next_wait()):
                return
            try:
                self.check_expired()
                self._cleanup_join_cache()
            except Exception:
                self.server.logger.exception('检查过期封禁时发生异常')

    def _next_wait(self) -> float:
        """
        距离最近一条记录的到期时间；没有记录时按 interval 兜底。
        这样 5 秒到期就 5 秒后醒来，而不是固定轮询。
        """
        base = self.config.interval
        with self._lock:
            now = datetime.now()
            soonest: Optional[float] = None
            for record in self.storage.bans.values():
                if record.expire_at is None:
                    continue
                delta = (record.expire_at - now).total_seconds()
                if delta <= 0:
                    return 1.0
                if soonest is None or delta < soonest:
                    soonest = delta
        if soonest is None:
            return base
        return max(1.0, min(base, soonest))

    def check_expired(self) -> List[BanRecord]:
        """解封所有已到期记录，返回本次解封的记录"""
        if not self.server.is_server_startup():
            return []

        now = datetime.now()
        with self._lock:
            expired = [r for r in self.storage.bans.values() if r.is_expired(now)]

        for record in expired:
            with self._lock:
                current = self.storage.get(record.player)
                if current is None or not current.is_expired(now):
                    # 期间被管理员改写或已删除，跳过
                    continue
                self.storage.remove(record.player)
            self._apply_server_pardon(record.player)
            self._forget_join_cache(record.player)
            self.server.logger.info(f'玩家 {record.player} 封禁到期，已自动解封')
            if self.config.broadcast.remove:
                self.server.broadcast(self.build_unban_message(record, auto=True))

        if expired:
            self._save()
        return expired

    # ---------- 服务端启动补偿 ----------

    def on_server_startup(self) -> None:
        now = datetime.now()
        with self._lock:
            pardons = self.storage.take_pending_pardon()
            # 关机期间到期的记录：直接清理，启动后统一 pardon
            for record in list(self.storage.bans.values()):
                if record.is_expired(now):
                    self.storage.remove(record.player)
                    if record.player not in pardons:
                        pardons.append(record.player)
            pending_bans = [r for r in self.storage.bans.values() if r.pending_ban]
            for record in pending_bans:
                record.pending_ban = False

        for player in pardons:
            self.server.execute(f'pardon {player}')
        for record in pending_bans:
            self.server.execute(self._build_ban_command(record))

        if pardons or pending_bans:
            self._save()
            self.server.logger.info(
                f'启动补偿完成：解封 {len(pardons)} 人，补发封禁 {len(pending_bans)} 人'
            )

    # ---------- 进服拦截 ----------

    def on_player_joined(self, player: str) -> None:
        """玩家进服时即时检测：已到期就放行，封禁中则告知剩余时间后踢出"""
        record = self.get_ban(player)
        if record is None:
            return

        if record.is_expired():
            self.remove_ban(player)
            self.server.logger.info(f'玩家 {player} 封禁已到期，进服时已自动解封')
            return

        key = player.lower()
        now = time.monotonic()
        last = self._join_seen.get(key, 0.0)
        self._join_seen[key] = now

        # 冷却期内重复进服：直接复用上次的拦截命令，不重复计算和写日志
        if now - last < JOIN_COOLDOWN:
            cached = self._join_kick_cache.get(key)
            if cached is not None:
                self.server.execute(cached)
                return

        if self.config.ban_cmd:
            # 黑名单被外部清空时补刀；ban 命令本身会踢出玩家
            command = self._build_ban_command(record)
            self._join_kick_cache[key] = command
            self.server.execute(command)
        else:
            kick_reason = self._build_kick_reason(record)
            self._join_kick_cache[key] = f'kick {player} {kick_reason}'
            self.server.tell(player, self._build_join_notice(record))
            self.server.execute(f'kick {player} {kick_reason}')

        remain = record.remaining_seconds()
        remain_label = '永久' if remain is None else format_seconds(remain)
        self.server.logger.info(f'已拦截封禁期玩家 {player} 进服，剩余 {remain_label}')

    def _build_kick_reason(self, record: BanRecord) -> str:
        remain = record.remaining_seconds()
        remain_label = '永久封禁' if remain is None else f'剩余 {format_seconds(remain)}'
        reason = sanitize_text(record.reason)
        return sanitize_text(f'[封禁中] 原因: {reason} | {remain_label}')

    def _build_join_notice(self, record: BanRecord) -> RTextList:
        notice = RTextList(
            RText('你已被封禁', color=RColor.red), '\n',
            RText('原因: ', color=RColor.gray), RText(record.reason, color=RColor.white), '\n',
        )
        if record.expire_at is None:
            notice.append(RText('时长: ', color=RColor.gray), RText('永久', color=RColor.yellow))
        else:
            notice.append(
                RText('剩余: ', color=RColor.gray),
                RText(format_seconds(record.remaining_seconds()), color=RColor.yellow), '\n',
                RText('到期: ', color=RColor.gray),
                RText(record.expire_at.strftime('%Y-%m-%d %H:%M'), color=RColor.white),
            )
        return notice

    def _forget_join_cache(self, player: str) -> None:
        key = player.lower()
        self._join_seen.pop(key, None)
        self._join_kick_cache.pop(key, None)

    def _cleanup_join_cache(self) -> None:
        now = time.monotonic()
        stale = [k for k, t in self._join_seen.items() if now - t > JOIN_CACHE_TTL]
        for key in stale:
            self._join_seen.pop(key, None)
            self._join_kick_cache.pop(key, None)

    # ---------- 消息构建 ----------

    def build_ban_message(self, record: BanRecord) -> RTextList:
        duration_label = self._duration_label(record)
        message = RTextList(
            RText('[封禁] ', color=RColor.gold),
            RText(record.player, color=RColor.red),
            RText(' 已被封禁', color=RColor.gray),
            RText(' | 原因: ', color=RColor.dark_gray),
            RText(record.reason, color=RColor.white),
            RText(' | 封禁时间: ', color=RColor.dark_gray),
            RText(duration_label, color=RColor.yellow),
        )
        message.h(self.build_detail_hover(record))
        return message

    def build_unban_message(self, record: BanRecord, auto: bool = False) -> RTextList:
        prefix = '已自动解封' if auto else '已被解除封禁'
        return RTextList(
            RText('[解封] ', color=RColor.gold),
            RText(record.player, color=RColor.green),
            RText(f' {prefix}', color=RColor.gray),
            RText(' | 原因: ', color=RColor.dark_gray),
            RText(record.reason, color=RColor.white),
        )

    def build_detail_hover(self, record: BanRecord) -> RTextList:
        hover = RTextList(
            RText(record.player, color=RColor.gold), '\n',
            RText('原因: ', color=RColor.gray), RText(record.reason, color=RColor.white), '\n',
            RText('操作者: ', color=RColor.gray), RText(record.operator, color=RColor.white), '\n',
            RText('封禁时间: ', color=RColor.gray),
            RText(record.created_at.strftime('%Y-%m-%d %H:%M:%S'), color=RColor.white), '\n',
            RText('封禁时长: ', color=RColor.gray),
            RText(self._duration_label(record), color=RColor.white),
        )
        if record.expire_at is not None:
            hover.append('\n', RText('到期时间: ', color=RColor.gray),
                         RText(record.expire_at.strftime('%Y-%m-%d %H:%M:%S'), color=RColor.white))
            remain = record.remaining_seconds()
            if remain is not None:
                remain_label = '已到期' if remain <= 0 else format_seconds(remain)
                hover.append('\n', RText('剩余时间: ', color=RColor.gray),
                             RText(remain_label, color=RColor.white))
        else:
            hover.append('\n', RText('到期时间: ', color=RColor.gray), RText('永久', color=RColor.white))
        if record.pending_ban:
            hover.append('\n', RText('状态: 待服务端启动后生效', color=RColor.yellow))
        return hover

    # ---------- 内部 ----------

    @staticmethod
    def _duration_label(record: BanRecord) -> str:
        """优先展示用户输入的原始时长（400d 就显示 400天），旧数据回退到秒数换算"""
        if record.duration_text:
            return format_duration_text(record.duration_text)
        if record.duration_seconds:
            return format_seconds(record.duration_seconds)
        return '永久'

    def _save(self) -> None:
        with self._lock:
            try:
                self.storage.save()
            except Exception:
                self.server.logger.exception('封禁数据保存失败')
