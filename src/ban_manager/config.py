from dataclasses import dataclass, field

from mcdreforged.api.all import Serializable


@dataclass
class Broadcast(Serializable):
    # 封禁时是否全服播报
    add: bool = True
    # 解封时是否全服播报
    remove: bool = True


@dataclass
class Config(Serializable):
    # 封禁 / 解封所需权限等级（3 = OP）
    perm: int = 3
    # 查看封禁列表所需权限等级（0 = 所有人）
    list_perm: int = 0
    # 列表每页条数
    page: int = 10
    # 未填写原因时的默认原因
    reason: str = '未填写原因'
    # 播报开关
    broadcast: Broadcast = field(default_factory=Broadcast)
    # 后台兜底检查间隔（秒）。进服时会即时检查，这里只负责"没人进服时"的到期解封
    interval: float = 60.0
    # 是否调用服务端原版 ban / pardon
    # true（默认）：写入服务端黑名单，玩家连接被拒，进不了世界、不加载区块；
    #               ban 的 reason 会显示在玩家被拒连接的界面上
    # false：不写黑名单，玩家能进服，由插件踢出并提示动态剩余时间
    ban_cmd: bool = True

    def validate(self) -> None:
        if not 0 <= self.perm <= 4:
            raise ValueError('perm 必须在 0~4 之间')
        if not 0 <= self.list_perm <= 4:
            raise ValueError('list_perm 必须在 0~4 之间')
        if self.page <= 0:
            raise ValueError('page 必须大于 0')
        if self.interval <= 0:
            raise ValueError('interval 必须大于 0')
