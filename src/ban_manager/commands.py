"""
命令注册与处理。

!!ban add <玩家> <原因> [-时长]   封禁
!!ban <玩家> <原因> [-时长]      同上（简写）
!!ban remove <玩家>              解封
!!ban list [页码]                封禁列表（名字悬停显示详情）
!!ban help                       帮助
"""
import unicodedata

from mcdreforged.api.all import (
    CommandSource,
    GreedyText,
    Integer,
    Literal,
    PluginServerInterface,
    RAction,
    RColor,
    RText,
    RTextList,
    Text,
)

from ban_manager.config import Config
from ban_manager.duration import format_seconds, format_seconds_brief, split_trailing_duration
from ban_manager.manager import PLAYER_NAME_RE, RESERVED_WORDS, BanManager


def _display_width(text: str) -> int:
    """按 Minecraft 字体近似计算显示宽度：全角字符算 2，半角算 1"""
    return sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in text)


class CommandHandler:
    def __init__(self, server: PluginServerInterface, manager: BanManager, config: Config):
        self.server = server
        self.manager = manager
        self.config = config
        self._register()

    # ---------- 注册 ----------

    def _register(self) -> None:
        # 手工构建命令树：字面量子命令必须排在 <player> 参数之前，
        # 否则 !!ban add ... 可能被解析成"封禁名为 add 的玩家"
        add_node = (
            Literal('add')
            .then(
                Text('player')
                .runs(self.cmd_add)
                .then(GreedyText('reason').runs(self.cmd_add))
            )
        )
        remove_node = Literal('remove').then(Text('player').runs(self.cmd_remove))
        list_node = Literal('list').runs(self.cmd_list).then(Integer('page').runs(self.cmd_list))
        help_node = Literal('help').runs(self.cmd_help)

        root = (
            Literal('!!ban')
            .runs(self.cmd_help)
            .then(help_node)
            .then(list_node)
            .then(remove_node)
            .then(add_node)
            .then(
                Text('player')
                .runs(self.cmd_add)
                .then(GreedyText('reason').runs(self.cmd_add))
            )
        )
        self.server.register_command(root)

    # ---------- 命令实现 ----------

    def cmd_help(self, source: CommandSource, context: dict) -> None:
        lines = RTextList(
            RText('-------- ', color=RColor.dark_gray),
            RText('BanManager 玩家封禁管理', color=RColor.gold),
            RText(' --------\n', color=RColor.dark_gray),
        )
        entries = [
            ('!!ban add <玩家> <原因> [-时长]', '封禁玩家，省略时长则为永久'),
            ('!!ban remove <玩家>', '解除玩家封禁'),
            ('!!ban list [页码]', '查看封禁列表，悬停看详情，OP 可点 [解封]'),
            ('!!ban help', '显示本帮助'),
        ]
        for command, description in entries:
            lines.append(
                RText(command, color=RColor.green).c(RAction.suggest_command, command.split('<')[0]),
                '  ',
                RText(description, color=RColor.gray),
                '\n',
            )
        lines.append(
            RText('时长格式: ', color=RColor.dark_gray),
            RText('1y1d1h1m1s', color=RColor.aqua),
            RText('（年/天/小时/分钟/秒），省略则为永久', color=RColor.dark_gray),
            '\n',
            RText('示例: ', color=RColor.dark_gray),
            RText('!!ban add 111 破坏机器 该罚 -1y1d1h1s', color=RColor.aqua),
        )
        source.reply(lines)

    def cmd_add(self, source: CommandSource, context: dict) -> None:
        if not self._check_permission(source, self.config.perm):
            return

        player = str(context.get('player', '')).strip()
        if player.lower() in RESERVED_WORDS:
            source.reply(RText(f'用法错误: {player} 是子命令关键字，请写成 !!ban add {player} ...',
                               color=RColor.red))
            return
        if not PLAYER_NAME_RE.match(player):
            source.reply(RText('玩家名只能包含字母、数字和下划线，长度 1~16', color=RColor.red))
            return

        raw_reason = str(context.get('reason', '') or '')
        reason, duration_seconds, duration_text = split_trailing_duration(raw_reason)

        # 尾部以 '-' 开头但不是合法时长，视为时长写错，直接提示而不是当成原因
        if duration_seconds is None and raw_reason.strip():
            tail = raw_reason.strip().split()[-1]
            if tail.startswith('-') and len(tail) > 1:
                source.reply(RText('时长格式不正确，应形如 1y1d1h1s（年/天/小时/分钟/秒）',
                                   color=RColor.red))
                return

        record, existed = self.manager.add_ban(
            player=player,
            reason=reason,
            duration_seconds=duration_seconds,
            duration_text=duration_text,
            operator=self._get_operator(source),
        )

        message = self.manager.build_ban_message(record)
        if existed:
            message.append(RText('（已覆盖原有记录）', color=RColor.yellow))

        # 广播已覆盖执行者，再 reply 会让执行者收到两条相同提示
        if self.config.broadcast.add:
            self.server.broadcast(message)
        else:
            source.reply(message)
        self.server.logger.info(
            f'{record.operator} 封禁了 {record.player}，原因: {record.reason}，'
            f'时长: {duration_text or "永久"}'
        )

    def cmd_remove(self, source: CommandSource, context: dict) -> None:
        if not self._check_permission(source, self.config.perm):
            return

        player = str(context.get('player', '')).strip()
        if not PLAYER_NAME_RE.match(player):
            source.reply(RText('玩家名只能包含字母、数字和下划线，长度 1~16', color=RColor.red))
            return

        record = self.manager.remove_ban(player)
        if record is None:
            source.reply(RTextList(
                RText('[解封] ', color=RColor.gold),
                RText(player, color=RColor.green),
                RText(' 没有封禁记录，已尝试解除服务端黑名单', color=RColor.gray),
            ))
            return

        message = self.manager.build_unban_message(record)
        if self.config.broadcast.remove:
            self.server.broadcast(message)
        else:
            source.reply(message)
        self.server.logger.info(f'{self._get_operator(source)} 解除了 {record.player} 的封禁')

    def cmd_list(self, source: CommandSource, context: dict) -> None:
        if not self._check_permission(source, self.config.list_perm):
            return

        records = self.manager.list_bans()
        if not records:
            source.reply(RTextList(
                RText('------ 封禁列表 ', color=RColor.dark_gray),
                RText('(0)', color=RColor.gray),
                RText(' ------', color=RColor.dark_gray),
            ))
            source.reply(RText('当前没有玩家被封禁', color=RColor.green))
            return

        page_size = max(1, self.config.page)
        total_pages = (len(records) + page_size - 1) // page_size
        page = max(1, min(int(context.get('page', 1)), total_pages))

        start = (page - 1) * page_size
        current = records[start:start + page_size]

        result = RTextList(
            RText('------ 封禁列表 ', color=RColor.gray),
            RText(f'({len(records)})', color=RColor.gold),
            RText(' ------', color=RColor.gray), '\n',
        )
        # 权限够才显示快捷解封按钮
        show_unban = source.get_permission_level() >= self.config.perm
        name_width = max(len(r.player) for r in current)
        remain_width = max(_display_width(self._remain_text(r)[0]) for r in current)
        for record in current:
            result.append(self._format_list_entry(record, name_width, remain_width, show_unban))
        result.append(self._build_pagination(page, total_pages))
        source.reply(result)

    # ---------- 渲染 ----------

    def _format_list_entry(self, record, name_width: int, remain_width: int,
                           show_unban: bool = False) -> RTextList:
        remain_text, remain_color = self._remain_text(record)
        expired = record.is_expired()

        name = RText(record.player, color=RColor.yellow if expired else RColor.red)
        name.h(self.manager.build_detail_hover(record))
        name.c(RAction.suggest_command, f'!!ban remove {record.player}')

        # 名字列按字符数对齐（玩家名只含 ASCII），剩余列按显示宽度对齐（含中文）
        name_padding = ' ' * max(0, name_width - len(record.player))
        remain_padding = ' ' * max(0, remain_width - _display_width(remain_text))

        entry = RTextList(
            RText('|-> ', color=RColor.gray),
            name,
            name_padding,
            RText(' | ', color=RColor.gray),
            RText(record.created_at.strftime('%Y-%m-%d %H:%M'), color=RColor.white),
            RText(' | ', color=RColor.gray),
            RText(remain_text, color=remain_color),
        )
        if show_unban:
            entry.append(
                remain_padding,
                '  ',
                RText('[解封]', color=RColor.green)
                .h(f'点击解除 {record.player} 的封禁')
                .c(RAction.run_command, f'!!ban remove {record.player}'),
            )
        entry.append('\n')
        return entry

    @staticmethod
    def _remain_text(record) -> tuple:
        if record.is_permanent:
            text, color = '永久', RColor.yellow
        else:
            remain = record.remaining_seconds()
            if remain is None or remain <= 0:
                text, color = '已到期(待解除)', RColor.yellow
            else:
                text, color = f'剩余 {format_seconds_brief(remain)}', RColor.green
        if record.pending_ban:
            text = f'待生效 | {text}'
        return text, color

    def _build_pagination(self, page: int, total_pages: int) -> RTextList:
        return RTextList(
            RText('<<<', color=RColor.gray if page <= 1 else RColor.white)
            .h('上一页')
            .c(RAction.run_command, f'!!ban list {max(1, page - 1)}'),
            RText(f' 第{page}页/共{total_pages}页 ', color=RColor.gray),
            RText('>>>', color=RColor.gray if page >= total_pages else RColor.white)
            .h('下一页')
            .c(RAction.run_command, f'!!ban list {min(total_pages, page + 1)}'),
        )

    # ---------- 辅助 ----------

    def _check_permission(self, source: CommandSource, required: int) -> bool:
        if source.get_permission_level() < required:
            source.reply(RText('权限不足，无法执行该操作', color=RColor.red))
            return False
        return True

    @staticmethod
    def _get_operator(source: CommandSource) -> str:
        if getattr(source, 'is_player', False):
            return source.player
        return 'Console'
