"""
测试用 MCDR API 桩件。

只实现 ban_manager 实际用到的接口，用于在没有 MCDR 运行时的环境里做逻辑回归。
不可用于生产环境。
"""
from pathlib import Path


class RColor:
    black = 'black'
    dark_blue = 'dark_blue'
    dark_green = 'dark_green'
    dark_aqua = 'dark_aqua'
    dark_red = 'dark_red'
    dark_purple = 'dark_purple'
    gold = 'gold'
    gray = 'gray'
    dark_gray = 'dark_gray'
    blue = 'blue'
    green = 'green'
    aqua = 'aqua'
    red = 'red'
    light_purple = 'light_purple'
    yellow = 'yellow'
    white = 'white'


class RAction:
    run_command = 'run_command'
    suggest_command = 'suggest_command'
    open_url = 'open_url'
    copy_to_clipboard = 'copy_to_clipboard'


class RTextBase:
    def __init__(self):
        self.color = None
        self.hover = None
        self.click = None

    def h(self, hover):
        self.hover = hover
        return self

    def c(self, action, value):
        self.click = (action, value)
        return self

    def plain(self) -> str:
        return ''

    def __str__(self) -> str:
        return self.plain()


class RText(RTextBase):
    def __init__(self, text='', color=None):
        super().__init__()
        self.text = str(text)
        self.color = color

    def plain(self) -> str:
        return self.text


class RTextList(RTextBase):
    def __init__(self, *items):
        super().__init__()
        self.items = []
        self.append(*items)

    def append(self, *items):
        self.items.extend(items)
        return self

    def plain(self) -> str:
        parts = []
        for item in self.items:
            parts.append(item.plain() if isinstance(item, RTextBase) else str(item))
        return ''.join(parts)


class Serializable:
    pass


class CommandSource:
    def __init__(self, level: int = 4, player: str = None):
        self._level = level
        self.player = player
        self.is_player = player is not None
        self.replies = []

    def get_permission_level(self) -> int:
        return self._level

    def reply(self, msg):
        self.replies.append(str(msg))


class _Logger:
    def __init__(self):
        self.lines = []

    def _log(self, level, msg):
        self.lines.append(f'[{level}] {msg}')

    def debug(self, msg, *args, **kwargs):
        self._log('DEBUG', msg)

    def info(self, msg, *args, **kwargs):
        self._log('INFO', msg)

    def warning(self, msg, *args, **kwargs):
        self._log('WARNING', msg)

    def error(self, msg, *args, **kwargs):
        self._log('ERROR', msg)

    def exception(self, msg, *args, **kwargs):
        self._log('EXCEPTION', msg)


class PluginServerInterface:
    def __init__(self, data_folder, startup: bool = True):
        self._data_folder = Path(data_folder)
        self._startup = startup
        self.executed = []
        self.broadcasted = []
        self.told = []
        self.logger = _Logger()
        self.command_root = None
        self.help_messages = []

    def get_data_folder(self):
        return self._data_folder

    def is_server_startup(self) -> bool:
        return self._startup

    def is_server_running(self) -> bool:
        return self._startup

    def execute(self, command: str):
        self.executed.append(command)

    def broadcast(self, msg):
        self.broadcasted.append(str(msg))

    def tell(self, player, msg):
        self.told.append((player, str(msg)))

    def register_command(self, root):
        self.command_root = root

    def register_help_message(self, prefix, message):
        self.help_messages.append((prefix, message))

    def load_config_simple(self, file_name, target_class=None):
        return target_class() if target_class is not None else {}

    def save_config_simple(self, config):
        pass


class CommandNode:
    def __init__(self, name=''):
        self.name = name
        self.children = []
        self.callback = None

    def runs(self, func):
        self.callback = func
        return self

    def then(self, node):
        self.children.append(node)
        return self


class Literal(CommandNode):
    def __init__(self, literal):
        super().__init__(literal)
        self.literal = literal


class ArgumentNode(CommandNode):
    """与真实 MCDR 一致：参数节点以参数名构造，类型由子类决定"""

    def __init__(self, name=''):
        super().__init__(name)


class Text(ArgumentNode):
    pass


class GreedyText(ArgumentNode):
    pass


class Integer(ArgumentNode):
    pass
