"""
封禁记录的持久化。

数据结构（bans.json）：
{
  "version": 1,
  "bans": {
    "111": {
      "player": "111",
      "reason": "破坏机器 该罚",
      "operator": "Console",
      "created_at": "2026-12-05T20:14:23",
      "duration_seconds": 31626001,
      "duration_text": "1y1d1h1s",
      "expire_at": "2027-12-06T21:15:24",
      "pending_ban": false
    }
  },
  "pending_pardon": ["222"]
}
"""
import json
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

DATA_VERSION = 1


@dataclass
class BanRecord:
    player: str
    reason: str
    operator: str
    created_at: datetime
    duration_seconds: Optional[int]
    duration_text: Optional[str]
    expire_at: Optional[datetime]
    pending_ban: bool = False

    @property
    def is_permanent(self) -> bool:
        return self.expire_at is None

    def is_expired(self, now: Optional[datetime] = None) -> bool:
        if self.expire_at is None:
            return False
        return (now or datetime.now()) >= self.expire_at

    def remaining_seconds(self, now: Optional[datetime] = None) -> Optional[int]:
        """剩余秒数，永久返回 None，已过期返回 0"""
        if self.expire_at is None:
            return None
        return max(0, int((self.expire_at - (now or datetime.now())).total_seconds()))

    def to_dict(self) -> dict:
        return {
            'player': self.player,
            'reason': self.reason,
            'operator': self.operator,
            'created_at': self.created_at.isoformat(timespec='seconds'),
            'duration_seconds': self.duration_seconds,
            'duration_text': self.duration_text,
            'expire_at': self.expire_at.isoformat(timespec='seconds') if self.expire_at else None,
            'pending_ban': self.pending_ban,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Optional['BanRecord']:
        try:
            expire_raw = data.get('expire_at')
            duration_raw = data.get('duration_seconds')
            return cls(
                player=str(data['player']),
                reason=str(data.get('reason') or ''),
                operator=str(data.get('operator') or 'Unknown'),
                created_at=datetime.fromisoformat(str(data['created_at'])),
                duration_seconds=int(duration_raw) if duration_raw is not None else None,
                duration_text=data.get('duration_text') or None,
                expire_at=datetime.fromisoformat(str(expire_raw)) if expire_raw else None,
                pending_ban=bool(data.get('pending_ban', False)),
            )
        except Exception:
            return None


class BanStorage:
    """封禁数据存储，所有 key 统一使用玩家名小写，避免大小写导致的重复记录"""

    def __init__(self, data_folder: Path, logger=None):
        self.file = Path(data_folder) / 'bans.json'
        self.logger = logger
        self.bans: Dict[str, BanRecord] = {}
        self.pending_pardon: List[str] = []
        self.load()

    # ---------- 查询 ----------

    def get(self, player: str) -> Optional[BanRecord]:
        return self.bans.get(player.lower())

    def all(self) -> List[BanRecord]:
        return list(self.bans.values())

    def __len__(self) -> int:
        return len(self.bans)

    # ---------- 修改 ----------

    def put(self, record: BanRecord) -> None:
        self.bans[record.player.lower()] = record

    def remove(self, player: str) -> Optional[BanRecord]:
        return self.bans.pop(player.lower(), None)

    def add_pending_pardon(self, player: str) -> None:
        if player.lower() not in {p.lower() for p in self.pending_pardon}:
            self.pending_pardon.append(player)

    def take_pending_pardon(self) -> List[str]:
        result = list(self.pending_pardon)
        self.pending_pardon.clear()
        return result

    # ---------- 读写 ----------

    def load(self) -> None:
        if not self.file.is_file():
            return
        try:
            raw = json.loads(self.file.read_text(encoding='utf-8'))
        except Exception as e:
            backup = self.file.with_name('bans.json.broken')
            try:
                shutil.copyfile(self.file, backup)
            except Exception:
                pass
            if self.logger:
                self.logger.error(f'封禁数据读取失败，已备份到 {backup.name}: {e}')
            return

        if not isinstance(raw, dict):
            if self.logger:
                self.logger.error('封禁数据格式异常（顶层不是对象），已忽略')
            return

        bans_raw = raw.get('bans') or {}
        if isinstance(bans_raw, dict):
            for key, item in bans_raw.items():
                if not isinstance(item, dict):
                    continue
                record = BanRecord.from_dict(item)
                if record is None:
                    if self.logger:
                        self.logger.warning(f'跳过一条无法解析的封禁记录: {key}')
                    continue
                self.bans[record.player.lower()] = record

        pardon_raw = raw.get('pending_pardon') or []
        if isinstance(pardon_raw, list):
            self.pending_pardon = [str(p) for p in pardon_raw if str(p).strip()]

    def save(self) -> None:
        payload = {
            'version': DATA_VERSION,
            'bans': {key: record.to_dict() for key, record in self.bans.items()},
            'pending_pardon': list(self.pending_pardon),
        }
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name('bans.json.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, self.file)
