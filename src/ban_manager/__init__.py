from typing import Optional

from mcdreforged.api.all import PluginServerInterface

from ban_manager.commands import CommandHandler
from ban_manager.config import Config
from ban_manager.manager import BanManager

manager: Optional[BanManager] = None
handler: Optional[CommandHandler] = None


def on_load(server: PluginServerInterface, old):
    global manager, handler

    config = server.load_config_simple('config.json', target_class=Config)
    config.validate()

    manager = BanManager(server, config)
    manager.start()
    handler = CommandHandler(server, manager, config)

    server.register_help_message('!!ban', '玩家封禁管理（限时封禁 / 自动解封 / 封禁列表）')
    server.logger.info(f'BanManager 已加载，当前封禁记录 {len(manager.list_bans())} 条')


def on_unload(server: PluginServerInterface):
    global manager, handler
    if manager is not None:
        manager.stop()
    manager = None
    handler = None


def on_server_startup(server: PluginServerInterface):
    if manager is not None:
        manager.on_server_startup()


def on_player_joined(server: PluginServerInterface, player: str, info):
    if manager is not None:
        manager.on_player_joined(player)
