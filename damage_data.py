from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import shutil
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Optional


GROUP_NAMES = ("第 1 组", "第 2 组", "第 3 组")
MAYHEM_QUEUE_ID = 2400
_DAMAGE = r"(?:[0-9]{1,3}(?:[,，][0-9]{3})+|[0-9]+)(?:\.[0-9]+)?\s*[万wWkK]?"


def ordered_groups(count: int = 5) -> list[int]:
    if count != 5:
        raise ValueError("按位置分组需要完整的 5 位队员")
    return [0, 0, 1, 2, 2]


def group_bonuses(groups) -> list[int]:
    groups = list(groups)
    return [2 if groups.count(group) == 1 else 1 for group in groups]


def riot_name(identity: dict, fallback: str = "") -> str:
    """Prefer a full Riot ID; legacy names remain usable when tags are absent."""
    riot_id = identity.get("riotId")
    if isinstance(riot_id, str) and "#" in riot_id and riot_id.strip():
        return riot_id.strip()
    for name_field, tag_field in (("gameName", "tagLine"), ("riotIdGameName", "riotIdTagLine")):
        name, tag = identity.get(name_field), identity.get(tag_field)
        if name and tag:
            return str(name).strip() + "#" + str(tag).strip()
    return str(identity.get("gameName") or identity.get("riotIdGameName")
               or (riot_id if isinstance(riot_id, str) else "")
               or identity.get("summonerName") or identity.get("displayName") or fallback).strip()


def parse_damage(value) -> Optional[int]:
    """Blank means unavailable; invalid input must not become measured zero."""
    raw = str(value).strip() if value is not None else ""
    if not raw:
        return None
    if not re.fullmatch(_DAMAGE, raw):
        raise ValueError("伤害须为非负数，例如 12,345、1.2万、12.3k")
    match = re.fullmatch(r"(.+?)\s*([万wWkK]?)", raw)
    number = Decimal(match[1].replace(",", "").replace("，", ""))
    unit = match[2].lower()
    number *= 10000 if unit in ("万", "w") else 1000 if unit == "k" else 1
    if number > 10**12:
        raise ValueError("伤害数值过大，请检查输入")
    return int(number.to_integral_value(rounding=ROUND_HALF_UP))


def parse_multiplier(value) -> Decimal:
    """Parse a per-player damage multiplier; blank input defaults to 1.00x."""
    raw = str(value).strip() if value is not None else ""
    if not raw:
        return Decimal("1.00")
    is_percent = raw.endswith("%")
    number = raw[:-1] if raw[-1:] in ("%", "x", "X", "×") else raw
    # Percent input gains two decimal places after division. Both forms must
    # remain parseable when settings save their canonical fixed decimal value.
    places = 4 if is_percent else 6
    if not re.fullmatch(rf"(?:\d+(?:\.\d{{1,{places}}})?|\.\d{{1,{places}}})", number):
        raise ValueError("倍率须为非负数，例如 1.00、1.2x 或 120%")
    try:
        factor = Decimal(number)
        if is_percent:
            factor /= 100
    except InvalidOperation:
        raise ValueError("倍率格式无效") from None
    if factor > 100:
        raise ValueError("倍率不能超过 100.00x（10000%）")
    return factor


def apply_multiplier(damage: Optional[int], multiplier) -> Optional[int]:
    if damage is None:
        return None
    factor = multiplier if isinstance(multiplier, Decimal) else parse_multiplier(multiplier)
    adjusted = Decimal(damage) * factor
    return int(adjusted.to_integral_value(rounding=ROUND_HALF_UP))


def parse_paste(raw: str):
    result, invalid = [], []
    seen_names = set()
    for index, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        # A whitespace-delimited ending lets the damage parser validate grouped
        # digits as a whole (e.g. 18,560), instead of misreading 1,23 as 23.
        match = re.fullmatch(r"(.+?)\s+(" + _DAMAGE + r")\s*", line.strip())
        if not match:
            invalid.append(index)
            continue
        name = match[1].strip().rstrip(",，;；:：\t ")
        try:
            damage = parse_damage(match[2])
        except ValueError:
            invalid.append(index)
            continue
        if not name or name in seen_names:
            invalid.append(index)
        else:
            seen_names.add(name)
            result.append((name, damage))
    return result, invalid


@dataclass
class Player:
    key: str
    name: str
    champion: str = ""
    damage: Optional[int] = None
    slot: Optional[int] = None


@dataclass
class MatchData:
    players: list[Player]
    source: str
    match_id: str = ""
    started: str = ""
    queue_id: str = ""
    phase: str = ""


def balanced_groups(amounts):
    """Greedy allocation to the lowest total; this is a heuristic."""
    totals, counts = [0] * len(GROUP_NAMES), [0] * len(GROUP_NAMES)
    groups = [0] * len(amounts)
    if any(amount is None for amount in amounts):
        raise ValueError("请先填齐所有队员的伤害，再均衡分组")
    for index in sorted(range(len(amounts)), key=lambda i: -amounts[i]):
        group = min(range(len(GROUP_NAMES)), key=lambda g: (totals[g], counts[g], g))
        groups[index] = group
        totals[group] += amounts[index]
        counts[group] += 1
    return groups


def local_get(port: int, path: str, token: str = ""):
    # Self-signed certificate is accepted only at this fixed loopback address.
    if not 1 <= int(port) <= 65535 or not path.startswith("/"):
        raise ValueError("本机接口地址无效")
    headers = {"User-Agent": "HexDamage/1.0"}
    if token:
        headers["Authorization"] = "Basic " + base64.b64encode(("riot:" + token).encode()).decode()
    request = urllib.request.Request(f"https://127.0.0.1:{port}{path}", headers=headers)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl._create_unverified_context()),
        NoRedirect(),
    )
    try:
        with opener.open(request, timeout=4) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"本机客户端接口返回 HTTP {exc.code}，请确认已登录并完成对局") from None
    except (OSError, ValueError):
        raise RuntimeError("无法读取本机客户端，请确认客户端正在运行、已经登录，再重试") from None


def local_post(port: int, path: str, token: str, payload):
    """POST JSON only to the authenticated local client loopback API."""
    if not 1 <= int(port) <= 65535 or not path.startswith("/"):
        raise ValueError("本机客户端接口地址无效")
    headers = {"User-Agent": "HexDamage/1.0", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Basic " + base64.b64encode(("riot:" + token).encode()).decode()
    request = urllib.request.Request(
        f"https://127.0.0.1:{port}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl._create_unverified_context()),
        NoRedirect(),
    )
    try:
        with opener.open(request, timeout=4) as response:
            raw = response.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"组队大厅聊天发送失败（HTTP {exc.code}）") from None
    except (OSError, ValueError):
        raise RuntimeError("无法向本机客户端发送组队大厅消息") from None


def lobby_conversation_id(lobby, conversations):
    """Resolve the current premade chat, never a post-game, draft or direct message."""
    if not isinstance(lobby, dict) or not lobby or not isinstance(conversations, list):
        return None

    def room_ids(record, *keys):
        values = [record.get(key) for key in keys]
        muc = record.get("mucJwtDto")
        if isinstance(muc, dict):
            values.append(muc.get("channelClaim"))
        return {value.strip().split("@", 1)[0].casefold() for value in values
                if isinstance(value, str) and value.strip() and not value.startswith("@")}

    rooms = room_ids(lobby, "multiUserChatId")
    party = str(lobby.get("partyId") or "").strip().casefold()
    matches, by_party, typed = set(), set(), set()
    for item in conversations:
        if not isinstance(item, dict):
            continue
        target = item.get("id") or item.get("pid")
        if not isinstance(target, str) or not target.strip():
            continue
        kind = str(item.get("type") or "").casefold()
        if kind in ("postgame", "championselect", "champselect", "chat", "private", "direct", "whisper"):
            continue
        ids = room_ids(item, "id", "pid")
        if rooms & ids:
            matches.add(target)
        elif kind in ("party", "lobby", "premade"):
            if party and party in ids:
                by_party.add(target)
            typed.add(target)
    # If the lobby supplied a room ID, never guess a different room by type.
    candidates = matches if rooms else (by_party or typed)
    return next(iter(candidates)) if len(candidates) == 1 else None


def _live_key(item):
    return riot_name(item)


def live_team(payload, active) -> MatchData:
    if not isinstance(payload, list) or not isinstance(active, dict):
        raise ValueError("游戏名单格式不正确")
    active_key = _live_key(active)
    own = next((p for p in payload if active_key and _live_key(p) == active_key), None)
    if own is None or not own.get("team"):
        raise ValueError("无法确认你的队伍，已保留原表格；请改用结算伤害读取")
    players = []
    for player in payload:
        if player.get("team") == own["team"]:
            players.append(Player(_live_key(player), _live_key(player) or "未知队员", str(player.get("championName", ""))))
    return MatchData(players, "对局名单（含本人）；实时接口不提供伤害，伤害待录入")


def fetch_live() -> MatchData:
    try:
        payload = local_get(2999, "/liveclientdata/allplayers")
        active = local_get(2999, "/liveclientdata/activeplayer")
    except RuntimeError:
        raise RuntimeError("此按钮只在英雄联盟已载入实时对局后可用。若目前在大厅，请点击“读取最近一局伤害”") from None
    return live_team(payload, active)


def find_lcu_lockfile() -> Optional[Path]:
    # Query executable paths only; never print or persist command-line credentials.
    if os.name == "nt":
        try:
            powershell = shutil.which("powershell.exe")
            system_root = Path(os.environ.get("SystemRoot", "C:/Windows"))
            candidates = [
                Path(powershell) if powershell else None,
                system_root / "System32/WindowsPowerShell/v1.0/powershell.exe",
                system_root / "Sysnative/WindowsPowerShell/v1.0/powershell.exe",
            ]
            powershell_path = next((str(p) for p in candidates if p and p.is_file()), None)
            command = "$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe' OR Name='LeagueClient.exe'\" | Select-Object -ExpandProperty ExecutablePath"
            if powershell_path:
                result = subprocess.run(
                    [powershell_path, "-NoProfile", "-NonInteractive", "-Command", command],
                    capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
                )
                output = result.stdout.decode("utf-8-sig", errors="replace")
                for line in output.splitlines():
                    executable = Path(line.strip())
                    directory = executable.parent
                    for _ in range(4):
                        candidate = directory / "lockfile"
                        if candidate.is_file():
                            return candidate
                        parent = directory.parent
                        if parent == directory:
                            break
                        directory = parent
        except (OSError, subprocess.TimeoutExpired):
            pass
    for drive in ("C:", "D:", "E:", "F:"):
        for folder in (
            "Riot Games/League of Legends",
            "英雄联盟",
            "腾讯游戏/英雄联盟",
            "WeGameApps/英雄联盟",
            "WeGameApps/英雄联盟/LeagueClient",
            "Program Files/Riot Games/League of Legends",
        ):
            candidate = find_lockfile_near(Path(drive + "/") / folder)
            if candidate:
                return candidate
    return None


def find_lockfile_near(directory) -> Optional[Path]:
    """Resolve the common Riot and WeGame layouts from a selected folder."""
    base = Path(directory)
    if base.is_file() and base.name.lower() == "lockfile":
        return base
    candidates = (base / "lockfile", base / "LeagueClient" / "lockfile")
    return next((candidate for candidate in candidates if candidate.is_file()), None)


@dataclass(repr=False)
class LcuClient:
    port: int
    token: str = field(repr=False)
    _summoners: dict = field(default_factory=dict, init=False, repr=False)
    _champion_names: dict = field(default_factory=dict, init=False, repr=False)

    @classmethod
    def connect(cls, lockfile=None):
        process_client = find_running_lcu_client()
        if process_client is not None:
            return process_client
        path = Path(lockfile) if lockfile else find_lcu_lockfile()
        if path is None:
            raise RuntimeError("未找到客户端连接信息。请打开并登录英雄联盟客户端后重试")
        try:
            raw = path.read_text(encoding="utf-8-sig").strip()
            parts = raw.split(":") if raw else []
            if len(parts) != 5 or parts[4].lower() != "https" or not parts[3]:
                raise ValueError()
            port = int(parts[2])
            if not 1 <= port <= 65535:
                raise ValueError()
            return cls(port, parts[3])
        except (OSError, ValueError):
            raise RuntimeError("客户端的 lockfile 为空或格式无效，且未能从运行进程读取接口参数。请退出后重新打开并登录游戏客户端，再重试") from None

    def get(self, path):
        return local_get(self.port, path, self.token)

    def send_lobby_message(self, message: str) -> bool:
        if not str(message).strip():
            raise ValueError("组队大厅消息不能为空")
        try:
            lobby = self.get("/lol-lobby/v2/lobby")
            conversations = self.get("/lol-chat/v1/conversations")
        except RuntimeError:
            # The lobby may be temporarily unavailable while leaving the results page.
            return False
        conversation_id = lobby_conversation_id(lobby, conversations)
        if not conversation_id:
            return False
        path = "/lol-chat/v1/conversations/" + urllib.parse.quote(conversation_id, safe="") + "/messages"
        local_post(self.port, path, self.token, {"body": str(message), "type": "chat"})
        return True

    def champ_select(self) -> MatchData:
        """Read the five visible client slots without querying concealed identities."""
        session = self.get("/lol-champ-select/v1/session")
        team = session.get("myTeam") if isinstance(session, dict) else None
        if not isinstance(team, list) or len(team) != 5 or not all(isinstance(item, dict) for item in team):
            raise ValueError("选英雄名单尚未齐全，等待 5 位队员进入")
        try:
            slots = [int(item["cellId"]) for item in team]
        except (KeyError, TypeError, ValueError):
            raise ValueError("选英雄名单缺少有效的队员位置") from None
        if len(set(slots)) != 5 or any(slot < 0 for slot in slots):
            raise ValueError("选英雄名单位置重复或无效，稍后将自动重试")
        ordered = sorted(zip(slots, team), key=lambda pair: pair[0])
        if not self._champion_names and any(item.get("championId") for _, item in ordered):
            try:
                champions = self.get("/lol-game-data/assets/v1/champion-summary.json")
                names = {str(item["id"]): str(item["name"]) for item in champions if item.get("name")}
                if names:
                    self._champion_names = names
            except (RuntimeError, KeyError, TypeError, ValueError):
                pass
        players = []
        for position, (slot, item) in enumerate(ordered, 1):
            identity = dict(item)
            visibility = str(item.get("identityVisibility") or item.get("nameVisibilityType") or "").casefold()
            hidden = bool(visibility and visibility not in ("visible", "shown", "public")) or item.get("isAnonymous") is True
            puuid = str(item.get("puuid") or "")
            summoner_id = str(item.get("summonerId") or "")
            has_puuid = bool(puuid and puuid != "0" and puuid.strip("0-") != "")
            has_id = summoner_id.isdecimal() and int(summoner_id) > 0
            lookup_key = puuid if has_puuid else summoner_id if has_id else ""
            if not hidden and lookup_key and "#" not in riot_name(identity):
                resolved = self._summoners.get(lookup_key)
                if resolved is None:
                    path = ("/lol-summoner/v1/summoners/" + summoner_id if has_id else
                            "/lol-summoner/v2/summoners/puuid/" + urllib.parse.quote(puuid, safe=""))
                    try:
                        resolved = self.get(path)
                    except (RuntimeError, ValueError):
                        resolved = None
                    if isinstance(resolved, dict) and "#" in riot_name(resolved):
                        self._summoners[lookup_key] = resolved
                if isinstance(resolved, dict):
                    identity.update({key: value for key, value in resolved.items() if value not in (None, "", 0, "0")})
            name = riot_name(identity, "第 " + str(position) + " 位队员")
            resolved_puuid = str(identity.get("puuid") or "")
            resolved_id = str(identity.get("summonerId") or "")
            key = (resolved_puuid if resolved_puuid and resolved_puuid.strip("0-") else
                   resolved_id if resolved_id.isdecimal() and int(resolved_id) > 0 else
                   name if "#" in name else "champ-slot-" + str(slot))
            champion_id = str(item.get("championId") or "0")
            champion = (self._champion_names.get(champion_id) or item.get("championName") or
                        ("英雄 ID " + champion_id if champion_id != "0" else "待选英雄"))
            players.append(Player(key, name, str(champion), None, slot))
        if len({player.key for player in players}) != 5:
            raise ValueError("选英雄名单身份重复，稍后将自动重试")
        game_id = str(session.get("gameId") or "")
        if not game_id.isdecimal() or int(game_id) <= 0:
            game_id = ""
        return MatchData(players, "选英雄名单（按客户端位置）", match_id=game_id, phase="ChampSelect")

    def recent_damage(self) -> MatchData:
        current = self.get("/lol-summoner/v1/current-summoner")
        puuid = current.get("puuid")
        if not puuid:
            raise ValueError("客户端尚未登录，请登录后重试")
        history = self.get("/lol-match-history/v1/products/lol/" + urllib.parse.quote(puuid, safe="") + "/matches?begIndex=0&endIndex=19")
        games = (history.get("games") or {}).get("games") or []
        if not games:
            raise ValueError("客户端没有返回最近对局，结算数据可能尚未同步，请稍后重试")
        game = next((item for item in games if str(item.get("queueId", "")) == str(MAYHEM_QUEUE_ID)), None)
        if game is None:
            raise ValueError(f"最近 20 场未找到海克斯大乱斗（模式 ID {MAYHEM_QUEUE_ID}），已避免误读其他模式。若刚打完请稍后重试")
        if game.get("gameId"):
            game = self.get("/lol-match-history/v1/games/" + str(game["gameId"]))
        data = match_team(game, current)
        try:
            champions = self.get("/lol-game-data/assets/v1/champion-summary.json")
            names = {str(c["id"]): str(c["name"]) for c in champions}
            for player in data.players:
                if player.champion.startswith("英雄 ID "):
                    player.champion = names.get(player.champion[6:], player.champion)
        except (RuntimeError, KeyError, TypeError, ValueError):
            pass
        return data


def _read_windows_command_line(pid: int) -> Optional[str]:
    """Read a process command line in memory without shell-printing its token."""
    if os.name != "nt":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    class UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        required = wintypes.ULONG(0)
        # ProcessCommandLineInformation (60) returns UNICODE_STRING followed
        # by its characters. The first call asks Windows for the buffer size.
        ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(required))
        size = max(required.value, 4096)
        buffer = ctypes.create_string_buffer(size + 1024)
        status = ntdll.NtQueryInformationProcess(handle, 60, buffer, len(buffer), ctypes.byref(required))
        if status < 0:
            return None
        command = ctypes.cast(buffer, ctypes.POINTER(UnicodeString)).contents
        if not command.Buffer or not command.Length:
            return None
        return ctypes.wstring_at(command.Buffer, command.Length // ctypes.sizeof(ctypes.c_wchar))
    except (OSError, ValueError):
        return None
    finally:
        kernel32.CloseHandle(handle)


def _client_from_command_line(command_line: str) -> Optional[LcuClient]:
    # Some WeGame launchers concatenate quoted arguments; tolerate quote
    # boundaries while excluding quotes from the captured credential.
    port_match = re.search(r"--app-port=(\d+)", command_line)
    token_match = re.search(r"--remoting-auth-token=([^\s\"']+)", command_line)
    if not port_match or not token_match:
        return None
    try:
        port = int(port_match.group(1))
        token = token_match.group(1)
        if not 1 <= port <= 65535 or len(token) > 512:
            return None
        return LcuClient(port, token)
    except (TypeError, ValueError):
        return None


def find_running_lcu_client() -> Optional[LcuClient]:
    """Use the logged-in UX process when a WeGame lockfile is empty."""
    if os.name != "nt":
        return None
    powershell = shutil.which("powershell.exe")
    if not powershell:
        root = Path(os.environ.get("SystemRoot", "C:/Windows"))
        powershell = next((str(p) for p in (root / "System32/WindowsPowerShell/v1.0/powershell.exe", root / "Sysnative/WindowsPowerShell/v1.0/powershell.exe") if p.is_file()), None)
    if not powershell:
        return None
    command = "Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe' OR Name='LeagueClient.exe'\" | Select-Object -ExpandProperty ProcessId"
    try:
        result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", command], capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
        pids = [int(value) for value in result.stdout.decode("ascii", errors="ignore").split() if value.isdecimal()]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    # LeagueClientUx.exe carries --app-port and the auth token in WeGame installs.
    for pid in pids:
        client = _client_from_command_line(_read_windows_command_line(pid) or "")
        if client is not None:
            return client
    return None


def match_team(game, current) -> MatchData:
    identities = {str(item.get("participantId")): item.get("player", {}) for item in game.get("participantIdentities", [])}
    own_ids = set()
    for participant_id, identity in identities.items():
        for field_name in ("puuid", "summonerId", "accountId"):
            value = current.get(field_name)
            if value not in (None, "", 0, "0") and str(identity.get(field_name)) == str(value):
                own_ids.add(participant_id)
                break
    participants = game.get("participants") or []
    own = next((p for p in participants if str(p.get("participantId")) in own_ids), None)
    if own is None or not own.get("teamId"):
        raise ValueError("无法在最近一局中确认你的队伍，已保留原表格")
    players = []
    for participant in participants:
        if participant.get("teamId") != own["teamId"]:
            continue
        participant_id = str(participant.get("participantId"))
        identity = identities.get(participant_id, {})
        name = riot_name(identity, "队员 " + participant_id)
        stats = participant.get("stats") or {}
        damage = parse_damage(stats.get("totalDamageDealtToChampions"))
        champion = participant.get("championName") or ("英雄 ID " + str(participant.get("championId", "?")))
        key = str(identity.get("puuid") or identity.get("summonerId") or name)
        players.append(Player(key, str(name), str(champion), damage))
    if not players or all(p.damage is None for p in players):
        raise ValueError("最近一局未提供对英雄伤害，请等待结算同步，或手动粘贴伤害")
    return MatchData(players, "LCU 最近一局海克斯大乱斗 · 对英雄伤害（含本人）", str(game.get("gameId", "")), str(game.get("gameCreationDate") or game.get("gameCreation") or ""), str(game.get("queueId", "")))
