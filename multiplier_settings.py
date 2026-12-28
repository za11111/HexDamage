from __future__ import annotations

import json
import os
import tempfile
import unicodedata
from collections.abc import Mapping
from pathlib import Path

from damage_data import parse_damage, parse_multiplier


DEFAULT_BOMB_THRESHOLD = 50_000


def parse_bomb_threshold(value) -> int:
    try:
        threshold = parse_damage(value)
    except ValueError:
        threshold = None
    if threshold is None:
        raise ValueError("炸弹伤害差应为非负数，例如 50000、5w 或 5万")
    return threshold


def normalize_rules(mapping) -> dict[str, str]:
    """Validate a name-to-multiplier table without changing its input."""
    if not isinstance(mapping, Mapping):
        raise ValueError("队员倍率设置必须是名字与倍率的对应表")
    normalized = {}
    seen = set()
    for raw_name, raw_multiplier in mapping.items():
        if not isinstance(raw_name, str):
            raise ValueError("队员名字必须是文字")
        if any(unicodedata.category(char) in ("Cc", "Cf", "Cs") for char in raw_name):
            raise ValueError("队员名字不能包含换行或控制字符")
        name = raw_name.strip()
        if not name:
            raise ValueError("队员名字不能为空")
        folded = name.casefold()
        if folded in seen:
            raise ValueError(f"队员名字重复：{name}")
        if raw_multiplier is None or not str(raw_multiplier).strip():
            raise ValueError(f"请填写 {name} 的基础倍率")
        try:
            factor = parse_multiplier(raw_multiplier)
        except ValueError as exc:
            raise ValueError(f"{name} 的基础倍率无效：{exc}") from None
        number = format(factor, "f")
        whole, _, fraction = number.partition(".")
        normalized[name] = whole + "." + fraction.rstrip("0").ljust(2, "0")
        seen.add(folded)
    return normalized


def lookup_multiplier(name: str, rules) -> str:
    folded = str(name).strip().casefold()
    return next((value for player, value in rules.items() if player.casefold() == folded), "1.00")


class MultiplierSettings:
    def __init__(self, path):
        self.path = Path(path)
        self.rules = {}
        self.bomb_threshold = DEFAULT_BOMB_THRESHOLD

    def load(self) -> dict[str, str]:
        try:
            raw = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            self.rules = {}
            self.bomb_threshold = DEFAULT_BOMB_THRESHOLD
            return {}
        except UnicodeError:
            raise ValueError("倍率设置文件无法按 UTF-8 读取") from None
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            raise ValueError("倍率设置文件不是有效的 JSON") from None
        if (not isinstance(data, dict) or type(data.get("version")) is not int
                or data["version"] != 1 or "player_multipliers" not in data):
            raise ValueError("倍率设置文件格式不正确或版本不支持")
        rules = normalize_rules(data["player_multipliers"])
        self.bomb_threshold = parse_bomb_threshold(data.get("bomb_threshold", DEFAULT_BOMB_THRESHOLD))
        self.rules = rules
        return dict(rules)

    def save(self, rules, bomb_threshold=None) -> dict[str, str]:
        normalized = normalize_rules(rules)
        threshold = self.bomb_threshold if bomb_threshold is None else parse_bomb_threshold(bomb_threshold)
        content = json.dumps({"version": 1, "player_multipliers": normalized, "bomb_threshold": threshold},
                             ensure_ascii=False, indent=2) + "\n"
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                             dir=self.path.parent, prefix=self.path.name + ".",
                                             suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.rules = normalized
        self.bomb_threshold = threshold
        return dict(normalized)
