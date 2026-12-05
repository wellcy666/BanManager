"""
ban_manager 逻辑回归测试（不依赖 MCDR 运行时）。

运行：
    python tests/test_ban_manager.py
"""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'mock_mcdreforged'))
sys.path.insert(0, str(HERE.parent / 'src'))

from mcdreforged.api.all import CommandSource, PluginServerInterface  # noqa: E402

from ban_manager.commands import CommandHandler  # noqa: E402
from ban_manager.config import Config  # noqa: E402
from ban_manager.manager import BanManager  # noqa: E402
from ban_manager.storage import BanStorage  # noqa: E402


class BanManagerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.server = PluginServerInterface(self.data_dir)
        self.config = Config()
        # 默认关闭广播，让回执走 source.reply，便于断言；广播路径单独测
        self.config.broadcast.add = False
        self.config.broadcast.remove = False
        self.manager = BanManager(self.server, self.config)
        self.handler = CommandHandler(self.server, self.manager, self.config)
        self.console = CommandSource(level=4)

    def tearDown(self):
        self.manager.stop()
        self._tmp.cleanup()

    # ---------- 封禁 ----------

    def test_ban_with_duration(self):
        self.config.ban_cmd = True
        self.handler.cmd_add(self.console, {'player': '111', 'reason': '破坏机器 该罚 -1y1d1h1s'})

        record = self.manager.get_ban('111')
        self.assertIsNotNone(record)
        self.assertEqual(record.reason, '破坏机器 该罚')
        self.assertEqual(record.duration_text, '1y1d1h1s')
        self.assertEqual(record.duration_seconds, 31626001)
        self.assertTrue(any('ban 111 破坏机器 该罚' in c for c in self.server.executed))

        reply = self.console.replies[-1]
        self.assertIn('111', reply)
        self.assertIn('已被封禁', reply)
        self.assertIn('破坏机器 该罚', reply)
        self.assertIn('1年1天1小时1秒', reply)

    def test_ban_permanent(self):
        self.handler.cmd_add(self.console, {'player': 'Steve', 'reason': '恶意刷屏'})
        record = self.manager.get_ban('Steve')
        self.assertIsNotNone(record)
        self.assertIsNone(record.expire_at)
        self.assertIsNone(record.duration_seconds)
        self.assertIn('永久', self.console.replies[-1])

    def test_ban_without_reason(self):
        self.handler.cmd_add(self.console, {'player': 'Alex'})
        record = self.manager.get_ban('Alex')
        self.assertEqual(record.reason, self.config.reason)

    def test_ban_overwrite_existing(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': '第一次 -1d'})
        self.handler.cmd_add(self.console, {'player': '111', 'reason': '改判 -2d'})
        record = self.manager.get_ban('111')
        self.assertEqual(record.reason, '改判')
        self.assertEqual(record.duration_seconds, 2 * 86400)
        self.assertIn('已覆盖原有记录', self.console.replies[-1])
        self.assertEqual(len(self.manager.list_bans()), 1)

    def test_ban_bad_duration_is_rejected(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': '乱写 -1x'})
        self.assertIsNone(self.manager.get_ban('111'))
        self.assertIn('时长格式不正确', self.console.replies[-1])

    # ---------- 安全 ----------

    def test_invalid_player_name_blocks_command_injection(self):
        self.handler.cmd_add(self.console, {'player': '111 stop', 'reason': 'x'})
        self.assertIsNone(self.manager.get_ban('111 stop'))
        self.assertEqual(self.server.executed, [])
        self.assertIn('玩家名只能包含', self.console.replies[-1])

    def test_permission_denied(self):
        low = CommandSource(level=1)
        self.handler.cmd_add(low, {'player': '111', 'reason': 'x'})
        self.assertIsNone(self.manager.get_ban('111'))
        self.assertIn('权限不足', low.replies[-1])

    # ---------- 列表 ----------

    def test_list_shows_player_time_and_hover(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': '破坏机器 该罚 -1y1d1h1s'})
        self.console.replies.clear()
        self.handler.cmd_list(self.console, {})

        output = self.console.replies[-1]
        self.assertIn('封禁列表', output)
        self.assertIn('(1)', output)
        self.assertIn('111', output)
        self.assertIn('剩余', output)

        record = self.manager.get_ban('111')
        hover = self.manager.build_detail_hover(record).plain()
        self.assertIn('原因: 破坏机器 该罚', hover)
        self.assertIn('封禁时长: 1年1天1小时1秒', hover)
        self.assertIn('到期时间:', hover)
        self.assertIn('操作者: Console', hover)

    def test_list_empty(self):
        self.handler.cmd_list(self.console, {})
        self.assertIn('当前没有玩家被封禁', self.console.replies[-1])

    def test_list_pagination(self):
        self.config.page = 2
        for i in range(5):
            self.handler.cmd_add(self.console, {'player': f'p{i}', 'reason': 'x'})
        self.console.replies.clear()
        self.handler.cmd_list(self.console, {})
        self.assertIn('第1页/共3页', self.console.replies[-1])

        self.console.replies.clear()
        self.handler.cmd_list(self.console, {'page': 99})
        self.assertIn('第3页/共3页', self.console.replies[-1])

    # ---------- 解封 ----------

    def test_remove_ban(self):
        self.config.ban_cmd = True
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1d'})
        self.handler.cmd_remove(self.console, {'player': '111'})
        self.assertIsNone(self.manager.get_ban('111'))
        self.assertIn('pardon 111', self.server.executed)
        self.assertIn('已被解除封禁', self.console.replies[-1])

    def test_remove_unknown_player_still_pardons(self):
        self.config.ban_cmd = True
        self.handler.cmd_remove(self.console, {'player': 'Nobody'})
        self.assertIn('pardon Nobody', self.server.executed)
        self.assertIn('没有封禁记录', self.console.replies[-1])

    # ---------- 到期 ----------

    def test_expired_is_auto_unbanned(self):
        self.config.ban_cmd = True
        self.config.broadcast.remove = True
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1h'})
        record = self.manager.get_ban('111')
        record.expire_at = datetime.now() - timedelta(seconds=1)

        self.server.executed.clear()
        expired = self.manager.check_expired()

        self.assertEqual(len(expired), 1)
        self.assertIsNone(self.manager.get_ban('111'))
        self.assertIn('pardon 111', self.server.executed)
        self.assertTrue(any('自动解封' in m for m in self.server.broadcasted))

    def test_not_expired_stays(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1h'})
        self.assertEqual(self.manager.check_expired(), [])
        self.assertIsNotNone(self.manager.get_ban('111'))

    # ---------- 持久化 ----------

    def test_data_persists_across_reload(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': '破坏机器 -1d'})
        storage = BanStorage(self.data_dir)
        record = storage.get('111')
        self.assertIsNotNone(record)
        self.assertEqual(record.reason, '破坏机器')
        self.assertEqual(record.duration_text, '1d')

    def test_corrupted_file_is_backed_up(self):
        (self.data_dir / 'bans.json').write_text('{not json', encoding='utf-8')
        storage = BanStorage(self.data_dir, logger=self.server.logger)
        self.assertEqual(len(storage), 0)
        self.assertTrue((self.data_dir / 'bans.json.broken').is_file())

    # ---------- 启动补偿 ----------

    def test_ban_while_server_down_is_pending_then_applied(self):
        self.config.ban_cmd = True
        self.server._startup = False
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1d'})
        record = self.manager.get_ban('111')
        self.assertTrue(record.pending_ban)
        self.assertEqual(self.server.executed, [])

        self.server._startup = True
        self.manager.on_server_startup()
        self.assertFalse(self.manager.get_ban('111').pending_ban)
        self.assertTrue(any(c.startswith('ban 111 x') for c in self.server.executed))

    def test_pardon_queued_while_server_down(self):
        self.config.ban_cmd = True
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1d'})
        self.server._startup = False
        self.handler.cmd_remove(self.console, {'player': '111'})
        self.assertIn('111', self.manager.storage.pending_pardon)

        self.server._startup = True
        self.server.executed.clear()
        self.manager.on_server_startup()
        self.assertIn('pardon 111', self.server.executed)


    # ---------- 进服检测 ----------

    def test_join_shows_remaining_time(self):
        self.config.ban_cmd = False
        self.handler.cmd_add(self.console, {'player': '111', 'reason': '破坏机器 -1d'})
        self.server.executed.clear()
        self.server.told.clear()

        self.manager.on_player_joined('111')

        kicks = [c for c in self.server.executed if c.startswith('kick 111')]
        self.assertEqual(len(kicks), 1)
        self.assertIn('剩余', kicks[0])
        self.assertIn('破坏机器', kicks[0])
        self.assertTrue(any('你已被封禁' in msg for _, msg in self.server.told))

    def test_join_cooldown_throttles_logs(self):
        self.config.ban_cmd = False
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1d'})
        self.server.executed.clear()
        self.server.logger.lines.clear()

        self.manager.on_player_joined('111')
        self.manager.on_player_joined('111')
        self.manager.on_player_joined('111')

        kicks = [c for c in self.server.executed if c.startswith('kick 111')]
        self.assertEqual(len(kicks), 3)
        info_logs = [line for line in self.server.logger.lines if '已拦截' in line]
        self.assertEqual(len(info_logs), 1)

    def test_expired_join_is_allowed(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1h'})
        self.manager.get_ban('111').expire_at = datetime.now() - timedelta(seconds=1)
        self.server.executed.clear()

        self.manager.on_player_joined('111')

        self.assertIsNone(self.manager.get_ban('111'))
        self.assertFalse(any(c.startswith('kick') for c in self.server.executed))

    def test_ban_cmd_enabled_by_default(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x -1d'})
        bans = [c for c in self.server.executed if c.startswith('ban 111')]
        self.assertEqual(len(bans), 1)
        # reason 里带解封时间，玩家在封禁页面能看到
        self.assertIn('解封时间', bans[0])
        self.assertIn('|', bans[0])

    def test_permanent_ban_reason_says_permanent(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x'})
        bans = [c for c in self.server.executed if c.startswith('ban 111')]
        self.assertIn('永久封禁', bans[0])

    def test_broadcast_replaces_reply(self):
        """广播开启时执行者只收到一条，不再额外 reply 造成重复提示"""
        self.config.broadcast.add = True
        self.console.replies.clear()
        self.server.broadcasted.clear()

        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x'})

        self.assertEqual(self.console.replies, [])
        self.assertEqual(len(self.server.broadcasted), 1)
        self.assertIn('111', self.server.broadcasted[0])

    # ---------- 列表按钮 ----------

    def test_brief_duration_keeps_two_units(self):
        from ban_manager.duration import format_seconds_brief
        self.assertEqual(format_seconds_brief(29 * 86400 + 23 * 3600 + 59 * 60 + 59), '29天23小时')
        self.assertEqual(format_seconds_brief(366 * 86400 + 3600 + 1), '1年1天')
        self.assertEqual(format_seconds_brief(59), '59秒')
        self.assertEqual(format_seconds_brief(None), '永久')

    def test_list_columns_are_aligned(self):
        self.handler.cmd_add(self.console, {'player': 'Steve', 'reason': 'x'})
        self.handler.cmd_add(self.console, {'player': 'A', 'reason': 'y -2h'})
        self.console.replies.clear()
        self.handler.cmd_list(self.console, {})

        lines = [line for line in self.console.replies[-1].split('\n') if line.startswith('|->')]
        # 去掉行尾空格后，两行的分隔符位置应当一致
        sep_positions = [line.rstrip().index('|', 4) for line in lines]
        self.assertEqual(len(set(sep_positions)), 1)


    def test_list_unban_button_permission(self):
        self.handler.cmd_add(self.console, {'player': '111', 'reason': 'x'})

        low = CommandSource(level=0)
        self.handler.cmd_list(low, {})
        self.assertNotIn('[解封]', low.replies[-1])

        admin = CommandSource(level=3)
        self.handler.cmd_list(admin, {})
        self.assertIn('[解封]', admin.replies[-1])


if __name__ == '__main__':
    unittest.main(verbosity=2)
