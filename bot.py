from __future__ import annotations
import json
import sys
import time
import threading
import random
import logging
import math
import re
import os
import base64
import platform
import subprocess
import uuid
import hashlib
import string
from collections import defaultdict, deque
from datetime import datetime
from urllib.parse import urlparse, parse_qs
from typing import Any, Dict, Tuple, Optional, List, Union
from dataclasses import dataclass, asdict, field
from concurrent.futures import ThreadPoolExecutor

import pytz
import requests
import websocket
import asyncio

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
    ConversationHandler,
)
from telegram.constants import ParseMode

# ==================== CONFIGURATION ====================
BOT_TOKEN = "8519750558:AAGgc7SjAUBllUmdcu21X2B6Z_w0Mujbl2c"
ADMIN_USERNAMES = ["Djtconmessi"]
MAX_ACCOUNTS_PER_USER = 50

DEFAULT_API_TOKEN = "68d94654927c8a187639b3a8"
MAGIC_SEED = 987654321

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.FileHandler("bot_escape_multi.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger(__name__)

# Shared thread pool for blocking HTTP operations (balance fetch) so the
# asyncio event loop is never blocked by synchronous requests.
_BLOCKING_POOL: ThreadPoolExecutor = ThreadPoolExecutor(
    max_workers=32, thread_name_prefix="bot-blocking"
)

# ==================== PERSISTENT STORAGE ====================
DATA_DIR = "bot_data"
ACCOUNTS_FILE = os.path.join(DATA_DIR, "accounts.json")
CONFIGS_FILE = os.path.join(DATA_DIR, "configs.json")

if not os.path.exists(DATA_DIR):
    os.makedirs(DATA_DIR)


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Lỗi lưu {path}: {e}")


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Lỗi đọc {path}: {e}")
        return default


# ==================== ACCOUNT MANAGEMENT ====================

@dataclass
class AccountConfig:
    idx: int
    user_id: int
    secret_key: str
    nickname: str = ""
    owner_telegram_id: int = 0

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


class AccountManager:
    accounts: Dict[int, AccountConfig] = {}
    next_id: int = 1
    _lock = threading.Lock()

    @classmethod
    def load(cls):
        data = load_json(ACCOUNTS_FILE, {"next_id": 1, "accounts": {}})
        cls.next_id = data.get("next_id", 1)
        cls.accounts = {}
        for k, v in data.get("accounts", {}).items():
            cls.accounts[int(k)] = AccountConfig.from_dict(v)

    @classmethod
    def save(cls):
        data = {
            "next_id": cls.next_id,
            "accounts": {str(k): v.to_dict() for k, v in cls.accounts.items()},
        }
        save_json(ACCOUNTS_FILE, data)

    @classmethod
    def add_account(cls, owner_id: int, user_id: int, secret_key: str, nickname: str = "") -> int:
        with cls._lock:
            idx = cls.next_id
            cls.accounts[idx] = AccountConfig(
                idx=idx,
                user_id=user_id,
                secret_key=secret_key,
                nickname=nickname,
                owner_telegram_id=owner_id,
            )
            cls.next_id += 1
            cls.save()
            return idx

    @classmethod
    def remove_account(cls, idx: int) -> bool:
        with cls._lock:
            if idx in cls.accounts:
                del cls.accounts[idx]
                cls.save()
                return True
            return False

    @classmethod
    def get_account(cls, idx: int) -> Optional[AccountConfig]:
        return cls.accounts.get(idx)

    @classmethod
    def get_user_accounts(cls, telegram_id: int) -> List[AccountConfig]:
        return [acc for acc in cls.accounts.values() if acc.owner_telegram_id == telegram_id]

    @classmethod
    def count_user_accounts(cls, telegram_id: int) -> int:
        return len(cls.get_user_accounts(telegram_id))


AccountManager.load()

# ==================== GAME CONFIG ====================


class GameConfig:
    def __init__(self):
        self.auto_bet_enabled = True
        self.base_bet = 1.0
        self.multiplier = 2.0
        self.run_mode = "AUTO"
        self.pause_after_losses = 0
        self.bet_rounds_before_skip = 0
        self.profit_target = None
        self.stop_loss_target = None
        self.user_id = None
        self.secret_key = None
        self.strategy = "MARTINGALE"
        self.max_bet_allowed = float("inf")
        self.max_players_allowed = 9999
        self.avoid_last_kill = True
        self.max_recent_kills = 3
        self.min_survive_rate = 0.5

    def to_dict(self):
        return {k: v for k, v in self.__dict__.items()}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]):
        config = cls()
        for key, value in data.items():
            if hasattr(config, key):
                setattr(config, key, value)
        return config


_user_global_configs: Dict[int, GameConfig] = {}
_user_individual_configs: Dict[int, Dict[int, GameConfig]] = {}
_configs_lock = threading.Lock()


def load_configs():
    global _user_global_configs, _user_individual_configs
    data = load_json(CONFIGS_FILE, {"global": {}, "individual": {}})
    _user_global_configs = {}
    _user_individual_configs = {}
    for k, v in data.get("global", {}).items():
        _user_global_configs[int(k)] = GameConfig.from_dict(v)
    for uid, accs in data.get("individual", {}).items():
        _user_individual_configs[int(uid)] = {}
        for aidx, cfg in accs.items():
            _user_individual_configs[int(uid)][int(aidx)] = GameConfig.from_dict(cfg)


def save_configs():
    data = {
        "global": {str(k): v.to_dict() for k, v in _user_global_configs.items()},
        "individual": {
            str(uid): {str(aidx): cfg.to_dict() for aidx, cfg in accs.items()}
            for uid, accs in _user_individual_configs.items()
        },
    }
    save_json(CONFIGS_FILE, data)


def get_user_config(telegram_id: int, account_idx: int) -> Optional[GameConfig]:
    with _configs_lock:
        if telegram_id in _user_global_configs:
            cfg = GameConfig.from_dict(_user_global_configs[telegram_id].to_dict())
            acc = AccountManager.get_account(account_idx)
            if acc:
                cfg.user_id = acc.user_id
                cfg.secret_key = acc.secret_key
            return cfg
        user_cfgs = _user_individual_configs.get(telegram_id, {})
        if account_idx in user_cfgs:
            cfg = GameConfig.from_dict(user_cfgs[account_idx].to_dict())
            acc = AccountManager.get_account(account_idx)
            if acc:
                cfg.user_id = acc.user_id
                cfg.secret_key = acc.secret_key
            return cfg
        return None


def set_global_config(telegram_id: int, config: GameConfig):
    with _configs_lock:
        _user_global_configs[telegram_id] = config
        if telegram_id in _user_individual_configs:
            del _user_individual_configs[telegram_id]
        save_configs()


def set_individual_config(telegram_id: int, account_idx: int, config: GameConfig):
    with _configs_lock:
        if telegram_id in _user_global_configs:
            del _user_global_configs[telegram_id]
        if telegram_id not in _user_individual_configs:
            _user_individual_configs[telegram_id] = {}
        _user_individual_configs[telegram_id][account_idx] = config
        save_configs()


def has_any_config(telegram_id: int) -> bool:
    with _configs_lock:
        return telegram_id in _user_global_configs or telegram_id in _user_individual_configs


load_configs()

# ==================== TELEGRAM QUEUE (async, no blocking) ====================

# A purely-async message queue so that handlers never block the event loop.
# The previous implementation used queue.Queue() with a busy-wait sleep which
# could starve the event loop under load and cause the bot to "freeze".


class TelegramQueue:
    def __init__(self):
        self._queue: "asyncio.Queue" = asyncio.Queue()
        self._running = False
        self._task: Optional[asyncio.Task] = None

    def edit_or_send(
        self,
        chat_id: int,
        text: str,
        message_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ):
        """Enqueue a message. Non-blocking, safe to call from sync threads."""
        try:
            self._queue.put_nowait(
                {
                    "action": "edit_or_send",
                    "chat_id": chat_id,
                    "text": text,
                    "message_id": message_id,
                    "user_id": user_id,
                }
            )
        except Exception as e:
            logger.error(f"Queue put error: {e}")

    async def send_and_get_id(self, chat_id: int, text: str) -> Optional[int]:
        """Send a message and return its message_id. Awaitable, non-blocking."""
        future: "asyncio.Future" = asyncio.get_event_loop().create_future()
        await self._queue.put(
            {"action": "send_wait", "chat_id": chat_id, "text": text, "future": future}
        )
        try:
            return await asyncio.wait_for(future, timeout=10)
        except asyncio.TimeoutError:
            return None

    async def run(self, bot):
        self._running = True
        while self._running:
            try:
                item = await asyncio.wait_for(self._queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue

            try:
                if item["action"] == "send_wait":
                    try:
                        msg = await bot.send_message(
                            chat_id=item["chat_id"],
                            text=item["text"],
                            parse_mode=ParseMode.HTML,
                            disable_web_page_preview=True,
                        )
                        if not item["future"].done():
                            item["future"].set_result(msg.message_id)
                    except Exception as e:
                        if not item["future"].done():
                            item["future"].set_exception(e)

                elif item["action"] == "edit_or_send":
                    mid = item.get("message_id")
                    try:
                        if mid:
                            await bot.edit_message_text(
                                chat_id=item["chat_id"],
                                message_id=mid,
                                text=item["text"],
                                parse_mode=ParseMode.HTML,
                                disable_web_page_preview=True,
                            )
                        else:
                            raise Exception("No message_id")
                    except Exception as e:
                        err = str(e).lower()
                        if "message is not modified" in err:
                            pass
                        elif "message to edit not found" in err or "no message_id" in err:
                            msg = await bot.send_message(
                                chat_id=item["chat_id"],
                                text=item["text"],
                                parse_mode=ParseMode.HTML,
                                disable_web_page_preview=True,
                            )
                            if item.get("user_id"):
                                user_display_message[item["user_id"]] = msg.message_id
                        else:
                            logger.error(f"Queue edit error: {e}")
            except Exception as e:
                logger.error(f"Queue processing error: {e}")

            # Yield to the event loop so other handlers/coroutines get CPU.
            await asyncio.sleep(0)


# ==================== GAME ENGINE ====================


class GameStateB5:
    def __init__(self, account_idx: int, config: GameConfig):
        self.account_idx = account_idx
        self.config = config
        self.running = False
        self.stop_flag = False

        self.USER_ID = config.user_id
        self.SECRET_KEY = config.secret_key

        self.BET_API_URL = "https://api.escapemaster.net/escape_game/bet"
        self.WS_URL = "wss://api.escapemaster.net/escape_master/ws"
        self.WALLET_API_URL = "https://wallet.3games.io/api/wallet/user_asset"

        self.HTTP = requests.Session()
        try:
            from requests.adapters import HTTPAdapter
            from urllib3.util.retry import Retry

            adapter = HTTPAdapter(
                pool_connections=20,
                pool_maxsize=50,
                max_retries=Retry(total=3, backoff_factor=0.2, status_forcelist=(500, 502, 503, 504)),
            )
            self.HTTP.mount("https://", adapter)
            self.HTTP.mount("http://", adapter)
        except Exception:
            pass

        self.ROOM_NAMES = {
            1: "📦 Nhà kho",
            2: "🩹 Phòng họp",
            3: "👔 Phòng giám đốc",
            4: "💬 Phòng trò chuyện",
            5: "🎥 Phòng giám sát",
            6: "🏢 Văn phòng",
            7: "💰 Phòng tài vụ",
            8: "👥 Phòng nhân sự",
        }
        self.ROOM_ORDER = [1, 2, 3, 4, 5, 6, 7, 8]

        self.issue_id: Optional[int] = None
        self.issue_start_ts: Optional[float] = None
        self.count_down: Optional[int] = None
        self.killed_room: Optional[int] = None
        self.round_index: int = 0

        self.room_state: Dict[int, Dict[str, Any]] = {r: {"players": 0, "bet": 0} for r in self.ROOM_ORDER}
        self.room_stats: Dict[int, Dict[str, Any]] = {
            r: {
                "kills": 0,
                "survives": 0,
                "last_kill_round": None,
                "last_players": 0,
                "last_bet": 0,
            }
            for r in self.ROOM_ORDER
        }

        self.predicted_room: Optional[int] = None
        self.last_killed_room: Optional[int] = None
        self.prediction_locked: bool = False
        self.last_algo_used: Optional[str] = None

        self.current_build: Optional[float] = None
        self.current_usdt: Optional[float] = None
        self.current_world: Optional[float] = None
        self.last_balance_ts: Optional[float] = None
        self.last_balance_val: Optional[float] = None
        self.starting_balance: Optional[float] = None
        self.cumulative_profit: float = 0.0

        self.win_streak: int = 0
        self.lose_streak: int = 0
        self.max_win_streak: int = 0
        self.max_lose_streak: int = 0
        self.total_wins: int = 0
        self.total_losses: int = 0
        self.total_bet_amount: float = 0.0
        self.total_win_amount: float = 0.0
        self.total_loss_amount: float = 0.0

        self.current_bet: Optional[float] = None
        self.current_bet_room: Optional[int] = None
        self.bet_history: deque = deque(maxlen=500)
        self.bet_sent_for_issue: set = set()

        self._rounds_placed_since_skip: int = 0
        self.skip_next_round_flag: bool = False
        self._skip_rounds_remaining: int = 0

        self.ui_state: str = "IDLE"
        self.analysis_start_ts: Optional[float] = None
        self.analysis_blur: bool = False

        self._ws: Dict[str, Any] = {"ws": None}
        self.last_msg_ts: float = time.time()
        self.last_balance_fetch_ts: float = 0.0
        self.BALANCE_POLL_INTERVAL: float = 3.0

        self._num_re = re.compile(r"-?\d+[\d,]*\.?\d*")

        self.tz = pytz.timezone("Asia/Ho_Chi_Minh")

        self.SELECTION_CONFIG = {
            "max_bet_allowed": float("inf"),
            "max_players_allowed": 9999,
            "avoid_last_kill": True,
            "max_recent_kills": 3,
            "min_survive_rate": 0.5,
            "bet_management_strategy": "MARTINGALE",
        }

        self._spinner = ["🟡", "🟠", "🔴", "🟣", "🔵", "🟢"]

        self.ws_connected = False
        self.ws_reconnect_attempts = 0
        self.max_reconnect_attempts = 10

        # Runtime start time for display.
        self.game_start_ts: Optional[float] = None
        self.last_round_time: Optional[str] = None

    def _parse_number(self, x: Any) -> Optional[float]:
        if x is None:
            return None
        if isinstance(x, (int, float)):
            return float(x)
        s = str(x)
        m = self._num_re.search(s)
        if not m:
            return None
        token = m.group(0).replace(",", "")
        try:
            return float(token)
        except Exception:
            return None

    def _parse_balance_from_json(self, j: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        if not isinstance(j, dict):
            return None, None, None

        build = None
        world = None
        usdt = None

        data = j.get("data") if isinstance(j.get("data"), dict) else j

        if isinstance(data, dict):
            cwallet = data.get("cwallet") if isinstance(data.get("cwallet"), dict) else None
            if cwallet:
                for key in ("ctoken_contribute", "ctoken", "build", "balance", "amount"):
                    if key in cwallet and build is None:
                        build = self._parse_number(cwallet.get(key))
            for k in ("build", "ctoken", "ctoken_contribute"):
                if build is None and k in data:
                    build = self._parse_number(data.get(k))
            for k in ("usdt", "kusdt", "usdt_balance"):
                if usdt is None and k in data:
                    usdt = self._parse_number(data.get(k))
            for k in ("world", "xworld"):
                if world is None and k in data:
                    world = self._parse_number(data.get(k))

        found = []

        def walk(o: Any, path=""):
            if isinstance(o, dict):
                for kk, vv in o.items():
                    nk = (path + "." + str(kk)).strip(".")
                    if isinstance(vv, (dict, list)):
                        walk(vv, nk)
                    else:
                        n = self._parse_number(vv)
                        if n is not None:
                            found.append((nk.lower(), n))
            elif isinstance(o, list):
                for idx, it in enumerate(o):
                    walk(it, f"{path}[{idx}]")

        walk(j)

        for k, n in found:
            if build is None and any(x in k for x in ("ctoken", "build", "contribute", "balance")):
                build = n
            if usdt is None and "usdt" in k:
                usdt = n
            if world is None and any(x in k for x in ("world", "xworld")):
                world = n

        return build, world, usdt

    def balance_headers_for(self, uid: Optional[int] = None, secret: Optional[str] = None) -> Dict[str, str]:
        h = {
            "accept": "*/*",
            "accept-language": "vi,en;q=0.9",
            "cache-control": "no-cache",
            "country-code": "vn",
            "origin": "https://xworld.info",
            "pragma": "no-cache",
            "referer": "https://xworld.info/",
            "user-agent": (
                "Mozilla/5.0 (Linux; Android 6.0; Nexus 5) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36"
            ),
            "user-login": "login_v2",
            "xb-language": "vi-VN",
        }
        if uid is not None:
            h["user-id"] = str(uid)
        if secret:
            h["user-secret-key"] = str(secret)
        return h

    def fetch_balances_3games(self, retries: int = 2, timeout: int = 10) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        payload = {"user_id": int(self.USER_ID) if self.USER_ID is not None else None, "source": "home"}

        attempt = 0
        while attempt <= retries:
            attempt += 1
            try:
                r = self.HTTP.post(
                    self.WALLET_API_URL,
                    json=payload,
                    headers=self.balance_headers_for(self.USER_ID, self.SECRET_KEY),
                    timeout=timeout,
                )

                if r.status_code != 200:
                    logger.warning(f"[Acc {self.account_idx}] Wallet API error: {r.status_code}")
                    if attempt <= retries:
                        time.sleep(min(0.8 * attempt, 2))
                        continue
                    return self.current_build, self.current_world, self.current_usdt

                j = r.json()
                build, world, usdt = self._parse_balance_from_json(j)

                if build is not None:
                    if self.last_balance_val is None:
                        self.starting_balance = build
                        self.last_balance_val = build
                    else:
                        delta = float(build) - float(self.last_balance_val)
                        if abs(delta) > 0.000001:
                            self.cumulative_profit += delta
                            self.last_balance_val = build
                    self.current_build = build

                if usdt is not None:
                    self.current_usdt = usdt
                if world is not None:
                    self.current_world = world

                self.last_balance_ts = time.time()
                return self.current_build, self.current_world, self.current_usdt

            except requests.exceptions.Timeout:
                logger.warning(f"[Acc {self.account_idx}] Wallet timeout attempt {attempt}")
                if attempt <= retries:
                    time.sleep(min(1.0 * attempt, 3))
                continue
            except requests.exceptions.ConnectionError:
                logger.warning(f"[Acc {self.account_idx}] Wallet connection error attempt {attempt}")
                if attempt <= retries:
                    time.sleep(min(1.0 * attempt, 3))
                continue
            except Exception as e:
                logger.error(f"[Acc {self.account_idx}] Wallet error attempt {attempt}: {e}")
                if attempt <= retries:
                    time.sleep(min(0.8 * attempt, 2))
                    continue

        logger.error(f"[Acc {self.account_idx}] Cannot fetch balance after {retries} retries")
        return self.current_build, self.current_world, self.current_usdt

    def api_headers(self) -> Dict[str, str]:
        return {
            "content-type": "application/json",
            "user-agent": "Mozilla/5.0",
            "user-id": str(self.USER_ID) if self.USER_ID else "",
            "user-secret-key": self.SECRET_KEY if self.SECRET_KEY else "",
        }

    def place_bet_http(self, issue: int, room_id: int, amount: float) -> dict:
        payload = {
            "asset_type": "BUILD",
            "user_id": self.USER_ID,
            "room_id": int(room_id),
            "bet_amount": float(amount),
        }
        try:
            r = self.HTTP.post(self.BET_API_URL, headers=self.api_headers(), json=payload, timeout=6)
            try:
                return r.json()
            except Exception:
                return {"raw": r.text, "http_status": r.status_code}
        except Exception as e:
            return {"error": str(e)}

    def record_bet(self, issue: int, room_id: int, amount: float, resp: dict, algo_used: Optional[str] = None) -> dict:
        now = datetime.now(self.tz).strftime("%H:%M:%S")
        rec = {
            "issue": issue,
            "room": room_id,
            "amount": float(amount),
            "time": now,
            "resp": resp,
            "result": "Đang",
            "algo": algo_used,
            "delta": 0.0,
            "win_streak": self.win_streak,
            "lose_streak": self.lose_streak,
        }
        self.bet_history.append(rec)
        return rec

    def place_bet_async(self, issue: int, room_id: int, amount: float, algo_used: Optional[str] = None) -> None:
        def worker():
            logger.info(
                f"[Acc {self.account_idx}] Đặt {amount:,.4f} BUILD -> PHÒNG_{room_id} (v{issue}) — {algo_used}"
            )
            time.sleep(random.uniform(0.02, 0.25))
            res = self.place_bet_http(self.issue_id, room_id, amount)
            rec = self.record_bet(self.issue_id, room_id, amount, res, algo_used=algo_used)
            self.current_bet_room = room_id

            if isinstance(res, dict) and (
                res.get("msg") == "ok"
                or res.get("code") == 0
                or res.get("status") in ("ok", 1)
                or "success" in str(res).lower()
            ):
                self.bet_sent_for_issue.add(self.issue_id)
                logger.info(
                    f"[Acc {self.account_idx}] ✅ Đặt thành công {amount:,.4f} BUILD vào PHÒNG_{room_id} (v{self.issue_id})."
                )
            else:
                logger.error(f"[Acc {self.account_idx}] ❌ Đặt lỗi v{self.issue_id}: {res}")

        threading.Thread(target=worker, daemon=True).start()

    def safe_send_enter_game(self, ws: Optional[websocket.WebSocketApp]) -> None:
        if not ws:
            return
        try:
            payload = {
                "msg_type": "handle_enter_game",
                "asset_type": "BUILD",
                "user_id": self.USER_ID,
                "user_secret_key": self.SECRET_KEY,
            }
            ws.send(json.dumps(payload))
            logger.info(f"[Acc {self.account_idx}] ✅ Sent handle_enter_game")
        except Exception as e:
            logger.error(f"[Acc {self.account_idx}] safe_send_enter_game err: {e}")

    def _extract_issue_id(self, d: Dict[str, Any]) -> Optional[int]:
        if not isinstance(d, dict):
            return None
        possible = []
        for key in ("issue_id", "issueId", "issue", "id"):
            v = d.get(key)
            if v is not None:
                possible.append(v)
        if isinstance(d.get("data"), dict):
            for key in ("issue_id", "issueId", "issue", "id"):
                v = d["data"].get(key)
                if v is not None:
                    possible.append(v)
        for p in possible:
            try:
                return int(p)
            except Exception:
                try:
                    return int(str(p))
                except Exception:
                    continue
        return None

    def on_open(self, ws: websocket.WebSocketApp) -> None:
        self._ws["ws"] = ws
        self.ws_connected = True
        self.ws_reconnect_attempts = 0
        self.last_msg_ts = time.time()
        logger.info(f"[Acc {self.account_idx}] ✅ WebSocket connected!")
        self.safe_send_enter_game(ws)

    def _background_fetch_balance_after_result(self) -> None:
        try:
            self.fetch_balances_3games()
        except Exception:
            pass

    def _mark_bet_result_from_issue(self, res_issue: Optional[int], krid: int) -> None:
        if res_issue is None:
            return

        rec = None
        for b in reversed(list(self.bet_history)):
            if b.get("issue") == res_issue:
                rec = b
                break

        if rec is None:
            return

        try:
            placed_room = int(rec.get("room"))
            placed_amount = float(rec.get("amount"))
            is_win = placed_room != int(krid)

            delta = 0.0
            if is_win:
                rec["result"] = "Thắng"
                delta = placed_amount
                self.total_wins += 1
                self.total_win_amount += placed_amount

                if self.SELECTION_CONFIG.get("bet_management_strategy") == "MARTINGALE":
                    self.current_bet = self.config.base_bet

                self.win_streak += 1
                self.lose_streak = 0
                if self.win_streak > self.max_win_streak:
                    self.max_win_streak = self.win_streak

            else:
                rec["result"] = "Thua"
                delta = -placed_amount
                self.total_losses += 1
                self.total_loss_amount += placed_amount

                if self.SELECTION_CONFIG.get("bet_management_strategy") == "MARTINGALE":
                    try:
                        self.current_bet = placed_amount * float(self.config.multiplier)
                    except Exception:
                        self.current_bet = self.config.base_bet
                else:
                    self.current_bet = self.config.base_bet

                self.lose_streak += 1
                self.win_streak = 0
                if self.lose_streak > self.max_lose_streak:
                    self.max_lose_streak = self.lose_streak

                if self.config.pause_after_losses > 0:
                    self._skip_rounds_remaining = self.config.pause_after_losses

            rec["delta"] = delta
            self.total_bet_amount += placed_amount
            self.last_round_time = datetime.now(self.tz).strftime("%H:%M:%S")

        except Exception as e:
            logger.error(f"[Acc {self.account_idx}] _mark_bet_result_from_issue err: {e}")

    def on_message(self, ws: websocket.WebSocketApp, message: Union[str, bytes]) -> None:
        self.last_msg_ts = time.time()
        try:
            if isinstance(message, bytes):
                try:
                    message = message.decode("utf-8", errors="replace")
                except Exception:
                    message = str(message)

            data = None
            try:
                data = json.loads(message)
            except Exception:
                try:
                    data = json.loads(message.replace("'", '"'))
                except Exception:
                    return

            if isinstance(data, dict) and isinstance(data.get("data"), str):
                try:
                    inner = json.loads(data.get("data"))
                    merged = dict(data)
                    merged.update(inner)
                    data = merged
                except Exception:
                    pass

            msg_type = data.get("msg_type") or data.get("type") or ""
            msg_type = str(msg_type)
            new_issue = self._extract_issue_id(data)

            if msg_type == "notify_issue_stat" or "issue_stat" in msg_type:
                rooms = data.get("rooms") or []
                if not rooms and isinstance(data.get("data"), dict):
                    rooms = data["data"].get("rooms", [])

                for rm in rooms or []:
                    try:
                        rid = int(rm.get("room_id") or rm.get("roomId") or rm.get("id"))
                    except Exception:
                        continue
                    players = int(rm.get("user_cnt") or rm.get("userCount") or 0) or 0
                    bet = float(rm.get("total_bet_amount") or rm.get("totalBet") or rm.get("bet") or 0) or 0

                    self.room_state[rid] = {"players": players, "bet": bet}
                    self.room_stats[rid]["last_players"] = players
                    self.room_stats[rid]["last_bet"] = bet

                if new_issue is not None and new_issue != self.issue_id:
                    logger.info(f"[Acc {self.account_idx}] New issue: {self.issue_id} -> {new_issue}")
                    self.issue_id = new_issue
                    self.issue_start_ts = time.time()
                    self.killed_room = None
                    self.prediction_locked = False
                    self.predicted_room = None

                    if self.ui_state == "RESULT":
                        self.round_index += 1

                    self.ui_state = "ANALYZING"
                    self.analysis_start_ts = time.time()

            elif msg_type == "notify_count_down" or "count_down" in msg_type:
                count_down_val = data.get("count_down") or data.get("countDown") or data.get("count") or self.count_down
                try:
                    count_val = int(count_down_val)
                    self.count_down = count_val
                except Exception:
                    count_val = None

                if count_val is not None:
                    try:
                        if count_val <= 10 and not self.prediction_locked:
                            self.analysis_blur = False
                            self.lock_prediction_if_needed()
                        elif count_val <= 45:
                            self.ui_state = "ANALYZING"
                            self.analysis_start_ts = time.time()
                            self.analysis_blur = True
                    except Exception as e:
                        logger.error(f"[Acc {self.account_idx}] Countdown logic error: {e}")

            elif msg_type == "notify_result" or "result" in msg_type:
                kr = data.get("killed_room") if data.get("killed_room") is not None else data.get("killed_room_id")
                if kr is None and isinstance(data.get("data"), dict):
                    kr = data["data"].get("killed_room") or data["data"].get("killed_room_id")

                if kr is not None:
                    try:
                        krid = int(kr)
                    except Exception:
                        krid = kr
                    self.killed_room = krid
                    self.last_killed_room = krid

                    for rid in self.ROOM_ORDER:
                        if rid == krid:
                            self.room_stats[rid]["kills"] += 1
                            self.room_stats[rid]["last_kill_round"] = self.round_index
                        else:
                            self.room_stats[rid]["survives"] += 1

                    res_issue = new_issue if new_issue is not None else self.issue_id
                    self._mark_bet_result_from_issue(res_issue, krid)

                    threading.Thread(target=self._background_fetch_balance_after_result, daemon=True).start()

                self.ui_state = "RESULT"

                def send_enter_game_after_result():
                    time.sleep(1)
                    self.safe_send_enter_game(self._ws.get("ws"))

                threading.Thread(target=send_enter_game_after_result, daemon=True).start()

                def _check_stop_conditions():
                    try:
                        if (
                            self.config.profit_target is not None
                            and isinstance(self.current_build, (int, float))
                            and self.current_build >= self.config.profit_target
                        ):
                            logger.info(f"[Acc {self.account_idx}] Target profit reached. Stopping.")
                            self.stop_flag = True
                        if (
                            self.config.stop_loss_target is not None
                            and isinstance(self.current_build, (int, float))
                            and self.current_build <= self.config.stop_loss_target
                        ):
                            logger.info(f"[Acc {self.account_idx}] Stop loss triggered. Stopping.")
                            self.stop_flag = True
                    except Exception as e:
                        logger.error(f"[Acc {self.account_idx}] Stop check error: {e}")

                threading.Timer(1.2, _check_stop_conditions).start()

        except Exception as e:
            logger.error(f"[Acc {self.account_idx}] on_message err: {e}")

    def on_close(self, ws: websocket.WebSocketApp, code: int, reason: str) -> None:
        self.ws_connected = False
        self._ws["ws"] = None
        logger.warning(f"[Acc {self.account_idx}] WS closed: code={code} reason={reason}")

    def on_error(self, ws: websocket.WebSocketApp, err: Union[Exception, str]) -> None:
        self.ws_connected = False
        logger.error(f"[Acc {self.account_idx}] WS error: {err}")

    def start_ws(self) -> None:
        """Run the WebSocket with aggressive auto-reconnect.

        The previous implementation only incremented ws_reconnect_attempts when
        run_forever() threw, but a normal close returns normally — so the
        counter never advanced and the watchdog in monitor_loop took 30s to
        kick in. We now:
          • treat every close/error as a reconnect event,
          • reconnect immediately (no long sleep) with capped backoff,
          • run the heartbeat inside this loop so disconnects are detected
            within a few seconds instead of 15-30s.
        """
        backoff = 0.5

        while not self.stop_flag:
            # Reset per-connection state.
            self.ws_connected = False
            self._ws["ws"] = None
            self.last_msg_ts = time.time()

            try:
                logger.info(f"[Acc {self.account_idx}] Connecting WS...")
                ws_app = websocket.WebSocketApp(
                    self.WS_URL,
                    on_open=self.on_open,
                    on_message=self.on_message,
                    on_close=self.on_close,
                    on_error=self.on_error,
                )
                self._ws["ws"] = ws_app
                # sslopt to suppress occasional SSL handshake hiccups on
                # long-lived connections.
                ws_app.run_forever(
                    ping_interval=5,
                    ping_timeout=4,
                    sslopt={"cert_reqs": 0},
                )
            except Exception as e:
                logger.error(f"[Acc {self.account_idx}] start_ws exception: {e}")

            if self.stop_flag:
                break

            # run_forever returns on close/error — reconnect immediately with
            # a short, capped backoff (NOT a long exponential that freezes).
            wait = min(backoff, 5.0)
            logger.info(f"[Acc {self.account_idx}] Reconnect WS in {wait:.1f}s")
            time.sleep(wait)
            backoff = min(backoff * 1.4 + 0.3, 5.0)

    def monitor_loop(self) -> None:
        """Watchdog: keep the WS alive and poll balance periodically.

        Runs alongside start_ws in its own thread. If no message has been
        received for 12s we force a reconnect by closing the socket (start_ws
        will then reconnect immediately). Balance is polled every few seconds
        so the UI reflects live state every 1s.
        """
        while not self.stop_flag:
            now = time.time()

            # Poll balance regularly for live UI updates.
            if now - self.last_balance_fetch_ts >= self.BALANCE_POLL_INTERVAL:
                self.last_balance_fetch_ts = now
                try:
                    self.fetch_balances_3games()
                except Exception as e:
                    logger.error(f"[Acc {self.account_idx}] monitor fetch err: {e}")

            # Heartbeat: if no WS message for 12s, re-enter the game; if still
            # silent after 18s, force-close the socket so start_ws reconnects.
            if now - self.last_msg_ts > 18:
                logger.warning(f"[Acc {self.account_idx}] No WS traffic for 18s — forcing reconnect.")
                try:
                    wsobj = self._ws.get("ws")
                    if wsobj:
                        wsobj.close()
                except Exception:
                    pass
                self._ws["ws"] = None
                self.ws_connected = False
                self.last_msg_ts = now  # reset so we don't hammer reconnects
            elif now - self.last_msg_ts > 12:
                try:
                    self.safe_send_enter_game(self._ws.get("ws"))
                except Exception as e:
                    logger.error(f"[Acc {self.account_idx}] monitor send err: {e}")

            time.sleep(1)

    def _room_features(self, rid: int) -> Dict[str, float]:
        st = self.room_state.get(rid, {})
        stats = self.room_stats.get(rid, {})

        players = float(st.get("players", 0))
        bet = float(st.get("bet", 0))
        bet_per_player = (bet / players) if players > 0 else bet

        kill_count = float(stats.get("kills", 0))
        survive_count = float(stats.get("survives", 0))

        total_rounds = kill_count + survive_count
        kill_rate = (kill_count + 1.0) / (total_rounds + 2.0) if total_rounds > 0 else 0.5
        survive_score = 1.0 - kill_rate

        recent_history = list(self.bet_history)
        recent_pen = 0.0
        for i, rec in enumerate(reversed(recent_history)):
            if rec.get("room") == rid and rec.get("result") == "Thua":
                recent_pen += 0.15 * (1.0 / (i + 1))

        last_pen = 0.0
        if self.last_killed_room == rid and self.SELECTION_CONFIG.get("avoid_last_kill", True):
            last_pen = 0.45

        players_norm = min(1.0, players / 70.0)
        bet_norm = 1.0 / (1.0 + bet / 3000.0)
        bpp_norm = 1.0 / (1.0 + bet_per_player / 1500.0)

        total_rounds_stats = sum(r["kills"] + r["survives"] for r in self.room_stats.values())
        safety_score = 0.5
        if total_rounds_stats > 0:
            safety_score = 1.0 - (kill_count / total_rounds_stats)

        return {
            "players": players,
            "players_norm": players_norm,
            "bet": bet,
            "bet_norm": bet_norm,
            "bet_per_player": bet_per_player,
            "bpp_norm": bpp_norm,
            "kill_rate": kill_rate,
            "survive_score": survive_score,
            "recent_pen": recent_pen,
            "last_pen": last_pen,
            "safety_score": safety_score,
        }

    def choose_room_vip100(self) -> Tuple[int, str]:
        filtered_cand = []

        for r in self.ROOM_ORDER:
            f = self._room_features(r)

            if self.SELECTION_CONFIG.get("avoid_last_kill", True) and self.last_killed_room == r:
                continue
            if f["survive_score"] < self.SELECTION_CONFIG.get("min_survive_rate", 0.5):
                continue
            if f["players"] > 100 or f["bet"] > 50000:
                continue
            if f["players"] < 3 or f["bet"] < 500:
                continue
            if f["safety_score"] < 0.7:
                continue

            filtered_cand.append(r)

        if not filtered_cand:
            fallback_scores = {r: self._room_features(r)["kill_rate"] for r in self.ROOM_ORDER}
            best_room = min(fallback_scores.items(), key=lambda x: x[1])[0]
            return best_room, "GODMODE_FALLBACK"

        seed = 1234567
        rng = random.Random(seed)
        formulas = []
        for i in range(100):
            w_players = rng.uniform(0.15, 0.85)
            w_bet = rng.uniform(0.05, 0.7)
            w_bpp = rng.uniform(0.03, 0.65)
            w_survive = rng.uniform(0.03, 0.45)
            w_recent = rng.uniform(0.03, 0.35)
            w_last = rng.uniform(0.05, 0.7)
            noise_scale = rng.uniform(0.0, 0.08)
            formulas.append((w_players, w_bet, w_bpp, w_survive, w_recent, w_last, noise_scale))

        agg_scores = {r: 0.0 for r in filtered_cand}

        for idx, wset in enumerate(formulas):
            for r in filtered_cand:
                f = self._room_features(r)
                score = 0.0
                score += wset[0] * f["players_norm"]
                score += wset[1] * f["bet_norm"]
                score += wset[2] * f["bpp_norm"]
                score += wset[3] * f["survive_score"]
                score += wset[3] * f["safety_score"]
                score -= wset[4] * f["recent_pen"]
                score -= wset[5] * f["last_pen"]

                noise = (math.sin((idx + 1) * (r + 1) * 12.9898) * 43758.5453) % 1.0
                noise = (noise - 0.5) * (wset[6] * 2.0)
                score += noise
                agg_scores[r] += score

        for r in agg_scores:
            agg_scores[r] /= len(formulas)

        ranked = sorted(agg_scores.items(), key=lambda kv: (-kv[1], kv[0]))
        best_room = ranked[0][0]
        return best_room, "GODMODE"

    def lock_prediction_if_needed(self, force: bool = False) -> None:
        if self.stop_flag:
            return
        if self.prediction_locked and not force:
            return
        if self.issue_id is None:
            return

        self.prediction_locked = True
        self.ui_state = "PREDICTED"

        chosen, algo_used = self.choose_room_vip100()
        self.predicted_room = chosen
        self.last_algo_used = algo_used

        if self._skip_rounds_remaining > 0:
            self._skip_rounds_remaining -= 1
            return

        if self.config.run_mode == "AUTO" and not self.skip_next_round_flag:

            if not self.config.auto_bet_enabled:
                self.record_bet(self.issue_id, self.predicted_room, 0.0, {"msg": "simulation"}, algo_used=algo_used)
                return

            bld, _, _ = self.fetch_balances_3games()
            if bld is None:
                self.prediction_locked = False
                return

            if self.current_bet is None:
                self.current_bet = self.config.base_bet

            if self.SELECTION_CONFIG.get("bet_management_strategy") == "ANTI-MARTINGALE":
                if self.win_streak > 0:
                    self.current_bet = self.config.base_bet + (self.config.base_bet * 0.1 * self.win_streak)
                else:
                    self.current_bet = self.config.base_bet

            if self.current_bet < self.config.base_bet:
                self.current_bet = self.config.base_bet

            amt = float(self.current_bet)

            if amt <= 0 or (bld and amt > bld):
                self.prediction_locked = False
                return

            self.place_bet_async(self.issue_id, self.predicted_room, amt, algo_used=algo_used)
            self._rounds_placed_since_skip += 1

            if self.config.bet_rounds_before_skip > 0 and self._rounds_placed_since_skip >= self.config.bet_rounds_before_skip:
                self.skip_next_round_flag = True
                self._rounds_placed_since_skip = 0

        elif self.skip_next_round_flag:
            self.skip_next_round_flag = False

    def start_game(self) -> None:
        self.running = True
        self.stop_flag = False
        self.game_start_ts = time.time()
        self.fetch_balances_3games()

        self.ws_thread = threading.Thread(target=self.start_ws, daemon=True)
        self.monitor_thread = threading.Thread(target=self.monitor_loop, daemon=True)

        self.ws_thread.start()
        self.monitor_thread.start()

        logger.info(f"[Acc {self.account_idx}] Game started")

    def stop_game(self) -> None:
        self.stop_flag = True
        self.running = False
        try:
            wsobj = self._ws.get("ws")
            if wsobj:
                wsobj.close()
        except Exception:
            pass
        logger.info(f"[Acc {self.account_idx}] Game stopped")

    def runtime_str(self) -> str:
        if not self.game_start_ts:
            return "0s"
        elapsed = int(time.time() - self.game_start_ts)
        h, rem = divmod(elapsed, 3600)
        m, s = divmod(rem, 60)
        if h > 0:
            return f"{h}h{m:02d}m{s:02d}s"
        if m > 0:
            return f"{m}m{s:02d}s"
        return f"{s}s"


# ==================== GAME MANAGER ====================


class GameManager:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(GameManager, cls).__new__(cls)
                cls._instance._initialize()
            return cls._instance

    def _initialize(self):
        self.active_games: Dict[int, GameStateB5] = {}

    def start_game_for_account(self, account_idx: int, config: GameConfig) -> Optional[GameStateB5]:
        with self._lock:
            if account_idx in self.active_games:
                self.stop_game_for_account(account_idx)

            game_state = GameStateB5(account_idx, config)
            self.active_games[account_idx] = game_state

            def run_game():
                game_state.start_game()

            game_thread = threading.Thread(target=run_game, daemon=True)
            game_thread.start()
            return game_state

    def stop_game_for_account(self, account_idx: int) -> bool:
        with self._lock:
            if account_idx in self.active_games:
                game_state = self.active_games[account_idx]
                game_state.stop_game()
                del self.active_games[account_idx]
                return True
            return False

    def get_game_state(self, account_idx: int) -> Optional[GameStateB5]:
        return self.active_games.get(account_idx)

    def is_account_playing(self, account_idx: int) -> bool:
        game = self.active_games.get(account_idx)
        return game is not None and game.running and not game.stop_flag


# ==================== UI UPDATER ====================

user_chat_ids: Dict[int, int] = {}
user_display_message: Dict[int, int] = {}
user_accounts_map: Dict[int, List[int]] = {}


def _fmt_money(v: Optional[float]) -> str:
    if v is None:
        return "N/A"
    return f"{v:,.2f}"


def build_multi_status_text(telegram_user_id: int) -> str:
    acc_indices = user_accounts_map.get(telegram_user_id, [])
    if not acc_indices:
        return "❌ Bạn chưa có tài khoản nào. Gửi /start để thêm."

    running_count = sum(1 for idx in acc_indices if GameManager().is_account_playing(idx))
    now_str = datetime.now(pytz.timezone("Asia/Ho_Chi_Minh")).strftime("%H:%M:%S")

    lines = [
        f"👑 <b>ESCAPE VIP — {running_count}/{len(acc_indices)} TK ĐANG CHẠY</b>",
        f"🕐 Cập nhật: <code>{now_str}</code>\n",
    ]

    for idx in acc_indices:
        acc = AccountManager.get_account(idx)
        game = GameManager().get_game_state(idx)
        if not acc:
            continue
        name = acc.nickname or f"TK-{idx}"

        if game and game.running:
            profit = game.cumulative_profit
            p_icon = "🟢" if profit >= 0 else "🔴"
            bal = _fmt_money(game.current_build)
            start_bal = _fmt_money(game.starting_balance)
            pred = game.ROOM_NAMES.get(game.predicted_room, "?") if game.predicted_room else "—"
            last = game.ROOM_NAMES.get(game.last_killed_room, "?") if game.last_killed_room else "—"
            ws_icon = "🟢" if game.ws_connected else "🔴"
            cd = f"{game.count_down}s" if game.count_down is not None else "—"
            algo = game.last_algo_used or "GODMODE"
            runtime = game.runtime_str()
            total_rounds = game.total_wins + game.total_losses

            lines.append(f"━━━━━━━━━━━━━━━━━━")
            lines.append(f"🏷 <b>{name}</b> (TK-{idx})")
            lines.append(f"🌐 WS: {ws_icon} | ⏳ Đếm ngược: {cd} | ⏱ Chạy: {runtime}")
            lines.append(f"💰 Số dư: <b>{bal}</b> BUILD (ban đầu: {start_bal})")
            lines.append(f"📈 Lãi/Lỗ: {p_icon}<b>{profit:+,.2f}</b> BUILD")
            lines.append(f"🎯 Đặt: {pred} | 💀 Chết: {last}")
            lines.append(
                f"🎲 Ván: {game.round_index} | W{game.win_streak}/L{game.lose_streak} | "
                f"Thắng {game.total_wins}/Thua {game.total_losses}"
            )
            lines.append(
                f"💵 Tổng cược: {_fmt_money(game.total_bet_amount)} | "
                f"Thu {_fmt_money(game.total_win_amount)} / Mất {_fmt_money(game.total_loss_amount)}"
            )
            lines.append(f"🧠 Logic: <code>{algo}</code> | ⚙️ {game.config.strategy} x{game.config.multiplier}")

            # Recent rounds (last 5)
            recent = [r for r in game.bet_history if r.get("result") in ("Thắng", "Thua")][-5:]
            if recent:
                round_strs = []
                for r in recent:
                    icon = "✅" if r["result"] == "Thắng" else "❌"
                    room = game.ROOM_NAMES.get(r["room"], f"P{r['room']}")
                    amt = _fmt_money(r["amount"])
                    delta = f"{r['delta']:+,.2f}"
                    round_strs.append(f"{icon}{room} {amt}({delta})")
                lines.append("📋 Gần đây: " + " | ".join(round_strs))
        else:
            lines.append(f"━━━━━━━━━━━━━━━━━━")
            lines.append(f"🏷 <b>{name}</b> (TK-{idx}) | ⚪ Dừng")

    lines.append("\n━━━━━━━━━━━━━━━━━━")
    lines.append("🧠 <b>LOGIC GODMODE CHIẾN THẦN:</b>")
    lines.append("• Phân tích 8 phòng: số người, tiền cược, tỉ lệ sống/chết")
    lines.append("• Loại phòng vừa bị chết + phòng nguy hiểm (tỉ lệ chết cao)")
    lines.append("• Chọn phòng an toàn nhất theo 100 công thức trọng số + nhiễu")
    lines.append("• Chiến lược: MARTINGALE (thua x2) / ANTI-MARTINGALE (thắng +10%)")
    lines.append("• Tự chốt lời / cắt lỗ theo cấu hình")
    lines.append("\n<code>/stop_game</code> dừng tất cả | <code>/status</code> xem chi tiết")
    return "\n".join(lines)


class UserInterfaceUpdater:
    def __init__(self, queue: TelegramQueue):
        self.queue = queue
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def _loop(self):
        # Update every 1 second so the status reflects live countdown/balance.
        # We rely on Telegram's "message is not modified" handling to skip
        # redundant edits and avoid rate-limiting.
        next_tick = time.time()
        while self._running:
            try:
                for user_id in list(user_accounts_map.keys()):
                    acc_indices = user_accounts_map.get(user_id, [])
                    if not any(GameManager().is_account_playing(idx) for idx in acc_indices):
                        continue

                    chat_id = user_chat_ids.get(user_id)
                    if not chat_id:
                        continue

                    text = build_multi_status_text(user_id)
                    msg_id = user_display_message.get(user_id)
                    self.queue.edit_or_send(chat_id, text, msg_id, user_id)
            except Exception as e:
                logger.error(f"UI Updater error: {e}")

            # Sleep until the next 1-second boundary (drift-corrected).
            next_tick += 1.0
            sleep_for = next_tick - time.time()
            if sleep_for > 0:
                time.sleep(sleep_for)
            else:
                next_tick = time.time()


# ==================== TELEGRAM HANDLERS ====================

(
    CFG_AUTO_BET,
    CFG_BASE_BET,
    CFG_STRATEGY,
    CFG_MULTIPLIER,
    CFG_SKIP,
    CFG_PAUSE,
    CFG_PROFIT,
    CFG_STOP_LOSS,
) = range(8)


def main_menu_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("➕ Thêm tài khoản", callback_data="menu:add"),
                InlineKeyboardButton("📋 Danh sách TK", callback_data="menu:list"),
            ],
            [
                InlineKeyboardButton("⚙️ Cấu hình", callback_data="menu:config"),
                InlineKeyboardButton("🚀 Chạy game", callback_data="menu:run"),
            ],
            [
                InlineKeyboardButton("🛑 Dừng game", callback_data="menu:stop"),
                InlineKeyboardButton("📊 Trạng thái", callback_data="menu:status"),
            ],
            [
                InlineKeyboardButton("❌ Xóa tài khoản", callback_data="menu:delete"),
                InlineKeyboardButton("❓ Trợ giúp", callback_data="menu:help"),
            ],
        ]
    )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    user_chat_ids[user.id] = update.effective_chat.id

    accs = AccountManager.get_user_accounts(user.id)
    user_accounts_map[user.id] = [acc.idx for acc in accs]

    text = (
        f"🤖 <b>ESCAPE VIP PROMAX — MULTI ACCOUNT</b>\n\n"
        f"👤 <b>User:</b> {user.username or user.first_name}\n"
        f"🆔 <b>ID:</b> <code>{user.id}</code>\n"
        f"📊 <b>Số TK:</b> {len(accs)}/{MAX_ACCOUNTS_PER_USER}\n\n"
        f"📌 <b>Tính năng:</b>\n"
        f"• Quản lý tới {MAX_ACCOUNTS_PER_USER} tài khoản\n"
        f"• Cấu hình CHUNG hoặc RIÊNG từng acc\n"
        f"• Thuật toán GODMODE CHIẾN THẦN\n"
        f"• Tự động đặt cược & chốt lời/cắt lỗ\n\n"
        f"Chọn chức năng bên dưới:"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id
    user_chat_ids[user_id] = update.effective_chat.id

    # Ensure user's accounts are loaded into the in-memory map.
    if user_id not in user_accounts_map:
        accs = AccountManager.get_user_accounts(user_id)
        user_accounts_map[user_id] = [acc.idx for acc in accs]

    if data == "menu:add":
        context.user_data["awaiting_link"] = True
        await query.edit_message_text(
            "➕ <b>THÊM TÀI KHOẢN</b>\n\n"
            "Gửi link trò chơi chứa <code>userId</code> và <code>secretKey</code>:\n\n"
            "📋 <b>Ví dụ:</b> <code>https://xworld.info/?userId=123&amp;secretKey=abc</code>\n\n"
            "<i>Gửi /cancel để hủy</i>",
            parse_mode=ParseMode.HTML,
        )

    elif data == "menu:list":
        accs = AccountManager.get_user_accounts(user_id)
        if not accs:
            await query.edit_message_text(
                "📋 <b>Danh sách tài khoản</b>\n\n"
                "Bạn chưa có tài khoản nào.\n"
                "Nhấn ➕ Thêm tài khoản để bắt đầu.",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return
        lines = ["📋 <b>DANH SÁCH TÀI KHOẢN</b>\n"]
        for acc in accs:
            lines.append(f"<b>TK-{acc.idx}</b>: {acc.nickname or 'Chưa đặt tên'}")
            lines.append(f"   👤 Game ID: <code>{acc.user_id}</code>")
            lines.append(f"   🔑 Key: <code>{acc.secret_key[:10]}***</code>\n")
        await query.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())

    elif data == "menu:config":
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🛠 Cấu hình CHUNG (tất cả)", callback_data="cfg:global")],
                [InlineKeyboardButton("🛠 Cấu hình RIÊNG (từng TK)", callback_data="cfg:ind")],
                [InlineKeyboardButton("🔙 Quay lại", callback_data="menu:back")],
            ]
        )
        await query.edit_message_text(
            "⚙️ <b>CẤU HÌNH GAME</b>\n\n"
            "Chọn chế độ cấu hình:\n\n"
            "<b>CHUNG:</b> 1 cấu hình áp dụng cho TẤT CẢ tài khoản\n"
            "<b>RIÊNG:</b> Tự setting từng tài khoản\n\n"
            "<i>Lưu ý: Nếu có cấu hình chung, bot sẽ ưu tiên dùng chung.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )

    elif data == "menu:run":
        accs = AccountManager.get_user_accounts(user_id)
        if not accs:
            await query.edit_message_text(
                "❌ Bạn chưa có tài khoản nào!\n"
                "Nhấn ➕ Thêm tài khoản trước.",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return
        if not has_any_config(user_id):
            await query.edit_message_text(
                "❌ Bạn chưa cấu hình game!\n"
                "Nhấn ⚙️ Cấu hình để thiết lập trước khi chạy.",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return

        buttons = [[InlineKeyboardButton("🚀 CHẠY TẤT CẢ", callback_data="run:all")]]
        for acc in accs:
            status = "🟢" if GameManager().is_account_playing(acc.idx) else "⚪"
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"{status} TK-{acc.idx}: {acc.nickname or 'Acc'}",
                        callback_data=f"run:{acc.idx}",
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("🔙 Quay lại", callback_data="menu:back")])

        await query.edit_message_text(
            "🚀 <b>CHẠY GAME</b>\n\n" "Chọn tài khoản để chạy:",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    elif data == "menu:stop":
        accs = AccountManager.get_user_accounts(user_id)
        if not accs:
            await query.edit_message_text(
                "❌ Không có tài khoản nào.",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return
        buttons = [[InlineKeyboardButton("🛑 DỪNG TẤT CẢ", callback_data="stop:all")]]
        for acc in accs:
            if GameManager().is_account_playing(acc.idx):
                buttons.append(
                    [
                        InlineKeyboardButton(
                            f"🛑 TK-{acc.idx}: {acc.nickname or 'Acc'}",
                            callback_data=f"stop:{acc.idx}",
                        )
                    ]
                )
        if len(buttons) == 1:
            await query.edit_message_text(
                "ℹ️ Không có tài khoản nào đang chạy.",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return
        buttons.append([InlineKeyboardButton("🔙 Quay lại", callback_data="menu:back")])
        await query.edit_message_text(
            "🛑 <b>DỪNG GAME</b>\n\nChọn tài khoản:",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    elif data == "menu:status":
        text = build_multi_status_text(user_id)
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())

    elif data == "menu:delete":
        accs = AccountManager.get_user_accounts(user_id)
        if not accs:
            await query.edit_message_text(
                "❌ Không có tài khoản nào để xóa.",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return
        buttons = []
        for acc in accs:
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"❌ Xóa TK-{acc.idx}: {acc.nickname or 'Acc'}",
                        callback_data=f"del:{acc.idx}",
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("🔙 Quay lại", callback_data="menu:back")])
        await query.edit_message_text(
            "❌ <b>XÓA TÀI KHOẢN</b>\n\n"
            "⚠️ <b>Cảnh báo:</b> Hành động này không thể hoàn tác!\n"
            "Chọn tài khoản để xóa:",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    elif data == "menu:help":
        await query.edit_message_text(
            "🤖 <b>HƯỚNG DẪN SỬ DỤNG</b>\n\n"
            "📋 <b>Các lệnh:</b>\n"
            "/start - Menu chính\n"
            "/stop_game - Dừng tất cả game\n"
            "/status - Xem trạng thái\n"
            "/help - Hiển thị hướng dẫn\n\n"
            "🛠 <b>Cấu hình CHUNG vs RIÊNG:</b>\n"
            "• <b>CHUNG:</b> 1 setting cho tất cả account\n"
            "• <b>RIÊNG:</b> Mỗi account có setting riêng\n\n"
            "⚙️ <b>Tham số:</b>\n"
            "• Auto-bet: Tự động đặt cược\n"
            "• Số BUILD/ván: Tiền cược cơ bản\n"
            "• Chiến lược: MARTINGALE / ANTI-MARTINGALE\n"
            "• Hệ số nhân: Nhân tiền khi thua\n"
            "• Chống soi: Nghỉ sau N ván\n"
            "• Nghỉ sau thua: Tạm dừng sau chuỗi thua\n"
            "• Chốt lời / Cắt lỗ: Tự động dừng\n\n"
            "⚠️ <b>Lưu ý:</b>\n"
            "• Tối đa 50 tài khoản\n"
            "• Mỗi acc chạy WebSocket riêng\n"
            "• Bot tự cập nhật mỗi 1 giây\n"
            "• Dùng /stop_game để dừng tất cả\n"
            "• /checkuser (admin) — xem danh sách user\n\n"
            "👑 <b>Thuật toán:</b> GODMODE CHIẾN THẦN",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )

    elif data == "menu:back":
        accs = AccountManager.get_user_accounts(user_id)
        text = (
            f"🤖 <b>ESCAPE VIP PROMAX — MULTI ACCOUNT</b>\n\n"
            f"📊 <b>Số TK:</b> {len(accs)}/{MAX_ACCOUNTS_PER_USER}\n\n"
            f"Chọn chức năng bên dưới:"
        )
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())

    elif data.startswith("run:"):
        await handle_run_callback(update, context)

    elif data.startswith("stop:"):
        await handle_stop_callback(update, context)

    elif data.startswith("del:"):
        await handle_delete_callback(update, context)

    elif data.startswith("cfg:"):
        await handle_config_callback(update, context)

    elif data.startswith("cfgacc:"):
        await handle_config_account_callback(update, context)


async def handle_run_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id

    if data == "run:all":
        accs = AccountManager.get_user_accounts(user_id)
        if not accs:
            await query.edit_message_text(
                "❌ Không có tài khoản nào.", parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard()
            )
            return

        started = 0
        for acc in accs:
            if GameManager().is_account_playing(acc.idx):
                continue
            config = get_user_config(user_id, acc.idx)
            if config:
                GameManager().start_game_for_account(acc.idx, config)
                started += 1

        if started > 0:
            # Create a display message via the async queue (non-blocking).
            msg_id = await telegram_queue.send_and_get_id(
                update.effective_chat.id,
                f"🔄 Đang khởi động {started} tài khoản...",
            )
            if msg_id:
                user_display_message[user_id] = msg_id

            # Show the detailed multi-account status immediately.
            await asyncio.sleep(2)
            status_text = build_multi_status_text(user_id)
            chat_id = update.effective_chat.id
            mid = user_display_message.get(user_id)
            telegram_queue.edit_or_send(chat_id, status_text, mid, user_id)

            await query.edit_message_text(
                f"✅ <b>Đã khởi động {started} tài khoản!</b>\n"
                f"Bot sẽ tự động cập nhật trạng thái mỗi 5 giây.",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
        else:
            await query.edit_message_text(
                "⚠️ Không có tài khoản nào được khởi động (có thể đã chạy hoặc chưa cấu hình).",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
    else:
        idx = int(data.split(":")[1])
        if GameManager().is_account_playing(idx):
            await query.edit_message_text(
                "⚠️ Tài khoản này đang chạy!",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return
        config = get_user_config(user_id, idx)
        if not config:
            await query.edit_message_text(
                "❌ Không tìm thấy cấu hình!", parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard()
            )
            return
        GameManager().start_game_for_account(idx, config)

        if user_id not in user_display_message:
            msg_id = await telegram_queue.send_and_get_id(
                update.effective_chat.id,
                "🔄 Đang khởi động...",
            )
            if msg_id:
                user_display_message[user_id] = msg_id

        await query.edit_message_text(
            f"✅ <b>Đã khởi động TK-{idx}!</b>\n"
            f"Bot sẽ tự động cập nhật trạng thái.",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )


async def handle_stop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id

    if data == "stop:all":
        accs = AccountManager.get_user_accounts(user_id)
        stopped = 0
        for acc in accs:
            if GameManager().is_account_playing(acc.idx):
                GameManager().stop_game_for_account(acc.idx)
                stopped += 1
        await query.edit_message_text(
            f"🛑 <b>Đã dừng {stopped} tài khoản!</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )
    else:
        idx = int(data.split(":")[1])
        GameManager().stop_game_for_account(idx)
        await query.edit_message_text(
            f"🛑 <b>Đã dừng TK-{idx}!</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )


async def handle_delete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id
    idx = int(data.split(":")[1])

    GameManager().stop_game_for_account(idx)

    acc = AccountManager.get_account(idx)
    name = acc.nickname if acc else f"TK-{idx}"

    if AccountManager.remove_account(idx):
        if user_id in user_accounts_map and idx in user_accounts_map[user_id]:
            user_accounts_map[user_id].remove(idx)
        if user_id in _user_individual_configs and idx in _user_individual_configs[user_id]:
            del _user_individual_configs[user_id][idx]
            save_configs()

        await query.edit_message_text(
            f"✅ <b>Đã xóa {name} (TK-{idx})!</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )
    else:
        await query.edit_message_text(
            "❌ Không thể xóa tài khoản.",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )


async def handle_config_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id

    if data == "cfg:global":
        context.user_data["cfg_mode"] = "global"
        context.user_data["temp_config"] = GameConfig()

        keyboard = [
            [InlineKeyboardButton("✅ Bật Auto-bet", callback_data="autobet:on")],
            [InlineKeyboardButton("❌ Tắt Auto-bet", callback_data="autobet:off")],
        ]
        await query.edit_message_text(
            "🛠 <b>CẤU HÌNH CHUNG</b>\n\n" "Bước 1/8: Auto-bet (tự động đặt cược):",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return CFG_AUTO_BET

    elif data == "cfg:ind":
        accs = AccountManager.get_user_accounts(user_id)
        if not accs:
            await query.edit_message_text(
                "❌ Bạn chưa có tài khoản nào!",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu_keyboard(),
            )
            return ConversationHandler.END

        buttons = []
        for acc in accs:
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"TK-{acc.idx}: {acc.nickname or 'Acc'}",
                        callback_data=f"cfgacc:{acc.idx}",
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("🔙 Quay lại", callback_data="menu:back")])
        await query.edit_message_text(
            "🛠 <b>CẤU HÌNH RIÊNG</b>\n\n" "Chọn tài khoản để cấu hình:",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return ConversationHandler.END

    return ConversationHandler.END


async def handle_config_account_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    idx = int(data.split(":")[1])

    context.user_data["cfg_mode"] = "individual"
    context.user_data["cfg_account"] = idx
    context.user_data["temp_config"] = GameConfig()

    acc = AccountManager.get_account(idx)
    name = acc.nickname if acc else f"TK-{idx}"

    keyboard = [
        [InlineKeyboardButton("✅ Bật Auto-bet", callback_data="autobet:on")],
        [InlineKeyboardButton("❌ Tắt Auto-bet", callback_data="autobet:off")],
    ]
    await query.edit_message_text(
        f"🛠 <b>CẤU HÌNH RIÊNG — {name}</b>\n\n" f"Bước 1/8: Auto-bet:",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return CFG_AUTO_BET


# ==================== CONVERSATION HANDLERS ====================


async def config_auto_bet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == "autobet:on":
        context.user_data["temp_config"].auto_bet_enabled = True
        status = "✅ BẬT"
    else:
        context.user_data["temp_config"].auto_bet_enabled = False
        status = "❌ TẮT"

    await query.edit_message_text(
        f"✅ <b>Auto-bet:</b> {status}\n\n" f"Bước 2/8: Nhập số BUILD đặt mỗi ván (ví dụ: 1.0):",
        parse_mode=ParseMode.HTML,
    )
    return CFG_BASE_BET


async def config_base_bet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    try:
        base_bet = float(text)
        if base_bet <= 0:
            raise ValueError("Số BUILD phải lớn hơn 0")

        context.user_data["temp_config"].base_bet = base_bet

        keyboard = [
            [InlineKeyboardButton("📈 MARTINGALE", callback_data="strategy:martingale")],
            [InlineKeyboardButton("📉 ANTI-MARTINGALE", callback_data="strategy:anti")],
        ]
        await update.message.reply_text(
            f"✅ <b>Số BUILD mỗi ván:</b> {base_bet}\n\n"
            f"Bước 3/8: Chọn chiến lược cược:",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return CFG_STRATEGY
    except ValueError as e:
        await update.message.reply_text(
            f"❌ <b>Giá trị không hợp lệ!</b>\nLỗi: {str(e)}\n\n"
            f"Vui lòng nhập lại số BUILD (ví dụ: 1.0):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_BASE_BET


async def config_strategy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == "strategy:martingale":
        context.user_data["temp_config"].strategy = "MARTINGALE"
        name = "📈 MARTINGALE"
    else:
        context.user_data["temp_config"].strategy = "ANTI-MARTINGALE"
        name = "📉 ANTI-MARTINGALE"

    await query.edit_message_text(
        f"✅ <b>Chiến lược:</b> {name}\n\n" f"Bước 4/8: Nhập hệ số nhân (ví dụ: 2.0):",
        parse_mode=ParseMode.HTML,
    )
    return CFG_MULTIPLIER


async def config_multiplier(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    try:
        multiplier = float(text)
        if multiplier <= 1.0:
            raise ValueError("Hệ số nhân phải lớn hơn 1")

        context.user_data["temp_config"].multiplier = multiplier

        await update.message.reply_text(
            f"✅ <b>Hệ số nhân:</b> {multiplier}\n\n"
            f"Bước 5/8: Chống soi (0=tắt, ví dụ: 5 — sau 5 ván sẽ nghỉ 1 ván):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_SKIP
    except ValueError as e:
        await update.message.reply_text(
            f"❌ <b>Giá trị không hợp lệ!</b>\nLỗi: {str(e)}\n\n"
            f"Vui lòng nhập lại hệ số nhân (ví dụ: 2.0):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_MULTIPLIER


async def config_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    try:
        skip_rounds = int(text)
        if skip_rounds < 0:
            raise ValueError("Số ván không được âm")

        context.user_data["temp_config"].bet_rounds_before_skip = skip_rounds

        await update.message.reply_text(
            f"✅ <b>Chống soi:</b> {skip_rounds if skip_rounds > 0 else 'Tắt'}\n\n"
            f"Bước 6/8: Nghỉ sau thua (0=tắt, ví dụ: 3 — sau 3 lần thua liên tiếp sẽ nghỉ):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_PAUSE
    except ValueError as e:
        await update.message.reply_text(
            f"❌ <b>Giá trị không hợp lệ!</b>\nLỗi: {str(e)}\n\n"
            f"Vui lòng nhập lại số ván (ví dụ: 5):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_SKIP


async def config_pause(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    try:
        pause_losses = int(text)
        if pause_losses < 0:
            raise ValueError("Số lần thua không được âm")

        context.user_data["temp_config"].pause_after_losses = pause_losses

        await update.message.reply_text(
            f"✅ <b>Nghỉ sau thua:</b> {pause_losses if pause_losses > 0 else 'Tắt'}\n\n"
            f"Bước 7/8: Chốt lời (BUILD, nhập 0 hoặc để trống để bỏ qua):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_PROFIT
    except ValueError as e:
        await update.message.reply_text(
            f"❌ <b>Giá trị không hợp lệ!</b>\nLỗi: {str(e)}\n\n"
            f"Vui lòng nhập lại số lần thua (ví dụ: 3):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_PAUSE


async def config_profit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    try:
        if text and float(text) != 0:
            profit_target = float(text)
            if profit_target <= 0:
                raise ValueError("Mục tiêu lời phải lớn hơn 0")
            context.user_data["temp_config"].profit_target = profit_target
            msg = f"✅ <b>Chốt lời:</b> {profit_target} BUILD\n\n"
        else:
            context.user_data["temp_config"].profit_target = None
            msg = "✅ <b>Chốt lời:</b> Không\n\n"

        await update.message.reply_text(
            msg + "Bước 8/8: Cắt lỗ (BUILD, nhập 0 hoặc để trống để bỏ qua):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_STOP_LOSS
    except ValueError as e:
        await update.message.reply_text(
            f"❌ <b>Giá trị không hợp lệ!</b>\nLỗi: {str(e)}\n\n"
            f"Vui lòng nhập lại mục tiêu lời (ví dụ: 100):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_PROFIT


async def config_stop_loss(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    user_id = update.effective_user.id

    try:
        if text and float(text) != 0:
            stop_loss = float(text)
            if stop_loss <= 0:
                raise ValueError("Mục tiêu lỗ phải lớn hơn 0")
            context.user_data["temp_config"].stop_loss_target = stop_loss
            msg = f"✅ <b>Cắt lỗ:</b> {stop_loss} BUILD\n\n"
        else:
            context.user_data["temp_config"].stop_loss_target = None
            msg = "✅ <b>Cắt lỗ:</b> Không\n\n"

        config = context.user_data["temp_config"]
        mode = context.user_data.get("cfg_mode", "global")

        if mode == "global":
            set_global_config(user_id, config)
            summary = (
                f"🎉 <b>CẤU HÌNH CHUNG HOÀN TẤT!</b>\n\n"
                f"✅ Auto-bet: {'ON' if config.auto_bet_enabled else 'OFF'}\n"
                f"✅ Số BUILD/ván: {config.base_bet}\n"
                f"✅ Chiến lược: {config.strategy}\n"
                f"✅ Hệ số nhân: {config.multiplier}\n"
                f"✅ Chống soi: {config.bet_rounds_before_skip if config.bet_rounds_before_skip > 0 else 'Tắt'}\n"
                f"✅ Nghỉ sau thua: {config.pause_after_losses if config.pause_after_losses > 0 else 'Tắt'}\n"
                f"✅ Chốt lời: {config.profit_target if config.profit_target else 'Không'}\n"
                f"✅ Cắt lỗ: {config.stop_loss_target if config.stop_loss_target else 'Không'}\n\n"
                f"<b>Áp dụng cho TẤT CẢ tài khoản!</b>"
            )
        else:
            acc_idx = context.user_data["cfg_account"]
            set_individual_config(user_id, acc_idx, config)
            acc = AccountManager.get_account(acc_idx)
            name = acc.nickname if acc else f"TK-{acc_idx}"
            summary = (
                f"🎉 <b>CẤU HÌNH RIÊNG HOÀN TẤT!</b>\n\n"
                f"<b>Tài khoản:</b> {name} (TK-{acc_idx})\n\n"
                f"✅ Auto-bet: {'ON' if config.auto_bet_enabled else 'OFF'}\n"
                f"✅ Số BUILD/ván: {config.base_bet}\n"
                f"✅ Chiến lược: {config.strategy}\n"
                f"✅ Hệ số nhân: {config.multiplier}\n"
                f"✅ Chống soi: {config.bet_rounds_before_skip if config.bet_rounds_before_skip > 0 else 'Tắt'}\n"
                f"✅ Nghỉ sau thua: {config.pause_after_losses if config.pause_after_losses > 0 else 'Tắt'}\n"
                f"✅ Chốt lời: {config.profit_target if config.profit_target else 'Không'}\n"
                f"✅ Cắt lỗ: {config.stop_loss_target if config.stop_loss_target else 'Không'}"
            )

        await update.message.reply_text(summary, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())
        return ConversationHandler.END

    except ValueError as e:
        await update.message.reply_text(
            f"❌ <b>Giá trị không hợp lệ!</b>\nLỗi: {str(e)}\n\n"
            f"Vui lòng nhập lại mục tiêu lỗ (ví dụ: 50):",
            parse_mode=ParseMode.HTML,
        )
        return CFG_STOP_LOSS


async def cancel_config(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "❌ <b>Đã hủy cấu hình.</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(),
    )
    return ConversationHandler.END


# ==================== TEXT MESSAGE HANDLER ====================


async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    text = update.message.text.strip()

    # Handle awaiting link for add account
    if context.user_data.get("awaiting_link"):
        try:
            parsed = urlparse(text)
            params = parse_qs(parsed.query)

            temp_uid = params.get("userId", [None])[0] or params.get("uid", [None])[0]
            temp_secret = params.get("secretKey", [None])[0] or params.get("secret", [None])[0]

            if not temp_uid or not temp_secret:
                await update.message.reply_text(
                    "❌ <b>Link không hợp lệ!</b>\n"
                    "Không tìm thấy userId hoặc secretKey.\n"
                    "Vui lòng gửi lại link đúng định dạng.",
                    parse_mode=ParseMode.HTML,
                )
                return

            if AccountManager.count_user_accounts(user_id) >= MAX_ACCOUNTS_PER_USER:
                await update.message.reply_text(
                    f"❌ <b>Đã đạt giới hạn {MAX_ACCOUNTS_PER_USER} tài khoản!</b>\n"
                    f"Vui lòng xóa tài khoản cũ trước khi thêm mới.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=main_menu_keyboard(),
                )
                del context.user_data["awaiting_link"]
                return

            context.user_data["pending_uid"] = int(temp_uid)
            context.user_data["pending_secret"] = temp_secret
            del context.user_data["awaiting_link"]
            context.user_data["awaiting_nickname"] = True

            await update.message.reply_text(
                f"✅ <b>Đã đọc thông tin tài khoản!</b>\n"
                f"👤 <b>User ID:</b> <code>{temp_uid}</code>\n"
                f"🔑 <b>Secret Key:</b> <code>{temp_secret[:10]}***</code>\n\n"
                f"Nhập tên hiển thị (nickname) cho tài khoản này\n"
                f"(hoặc gửi /skip để bỏ qua):",
                parse_mode=ParseMode.HTML,
            )
            return
        except Exception as e:
            await update.message.reply_text(
                f"❌ <b>Lỗi xử lý link:</b> {str(e)}\n" f"Vui lòng thử lại.",
                parse_mode=ParseMode.HTML,
            )
            return

    # Handle awaiting nickname
    if context.user_data.get("awaiting_nickname"):
        nickname = text if text != "/skip" else ""
        uid = context.user_data.pop("pending_uid")
        secret = context.user_data.pop("pending_secret")
        del context.user_data["awaiting_nickname"]

        idx = AccountManager.add_account(user_id, uid, secret, nickname)
        if user_id not in user_accounts_map:
            user_accounts_map[user_id] = []
        user_accounts_map[user_id].append(idx)

        await update.message.reply_text(
            f"✅ <b>Đã thêm tài khoản thành công!</b>\n\n"
            f"🆔 <b>TK-{idx}</b>\n"
            f"👤 <b>Game ID:</b> <code>{uid}</code>\n"
            f"🏷 <b>Tên:</b> {nickname or 'Chưa đặt tên'}\n\n"
            f"Tiếp theo: ⚙️ Cấu hình → 🚀 Chạy game",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )
        return

    # Default: show menu
    await update.message.reply_text(
        "🤖 <b>ESCAPE VIP PROMAX</b>\n\n" "Gửi /start để mở menu chính.",
        parse_mode=ParseMode.HTML,
    )


# ==================== COMMANDS ====================


async def stop_game_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    accs = AccountManager.get_user_accounts(user_id)
    stopped = 0
    for acc in accs:
        if GameManager().is_account_playing(acc.idx):
            GameManager().stop_game_for_account(acc.idx)
            stopped += 1

    if stopped > 0:
        await update.message.reply_text(
            f"🛑 <b>Đã dừng {stopped} tài khoản!</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )
    else:
        await update.message.reply_text(
            "ℹ️ <b>Không có tài khoản nào đang chạy.</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    text = build_multi_status_text(user_id)
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "🤖 <b>HƯỚNG DẪN SỬ DỤNG</b>\n\n"
        "📋 <b>Các lệnh:</b>\n"
        "/start - Menu chính\n"
        "/stop_game - Dừng tất cả game\n"
        "/status - Xem trạng thái\n"
        "/help - Hiển thị hướng dẫn\n\n"
        "🛠 <b>Cấu hình CHUNG vs RIÊNG:</b>\n"
        "• <b>CHUNG:</b> 1 setting cho tất cả account\n"
        "• <b>RIÊNG:</b> Mỗi account có setting riêng\n\n"
        "⚙️ <b>Tham số:</b>\n"
        "• Auto-bet: Tự động đặt cược\n"
        "• Số BUILD/ván: Tiền cược cơ bản\n"
        "• Chiến lược: MARTINGALE / ANTI-MARTINGALE\n"
        "• Hệ số nhân: Nhân tiền khi thua\n"
        "• Chống soi: Nghỉ sau N ván\n"
        "• Nghỉ sau thua: Tạm dừng sau chuỗi thua\n"
        "• Chốt lời / Cắt lỗ: Tự động dừng\n\n"
        "⚠️ <b>Lưu ý:</b>\n"
        "• Tối đa 50 tài khoản\n"
        "• Mỗi acc chạy WebSocket riêng\n"
        "• Bot tự cập nhật mỗi 1 giây\n"
        "• Dùng /stop_game để dừng tất cả\n\n"
        "👑 <b>Thuật toán:</b> GODMODE CHIẾN THẦN",
        parse_mode=ParseMode.HTML,
    )


async def checkuser_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin-only command to list all registered users and their IDs."""
    user = update.effective_user
    username = user.username or user.first_name or ""

    is_admin = (
        username in ADMIN_USERNAMES
        or str(user.id) in [str(a) for a in ADMIN_USERNAMES]
    )
    if not is_admin:
        await update.message.reply_text(
            "🚫 <b>Bạn không có quyền admin!</b>\n"
            "Lệnh <code>/checkuser</code> chỉ dành cho admin.",
            parse_mode=ParseMode.HTML,
        )
        return

    # Aggregate all unique owners from AccountManager.
    owner_ids: Dict[int, Dict[str, Any]] = {}
    for acc in AccountManager.accounts.values():
        oid = acc.owner_telegram_id
        if oid not in owner_ids:
            owner_ids[oid] = {"account_count": 0, "nicknames": [], "running": 0}
        owner_ids[oid]["account_count"] += 1
        owner_ids[oid]["nicknames"].append(acc.nickname or f"TK-{acc.idx}")
        if GameManager().is_account_playing(acc.idx):
            owner_ids[oid]["running"] += 1

    total_accounts = sum(v["account_count"] for v in owner_ids.values())
    total_running = sum(v["running"] for v in owner_ids.values())

    now_str = datetime.now(pytz.timezone("Asia/Ho_Chi_Minh")).strftime("%H:%M:%S %d/%m/%Y")

    lines = [
        f"👑 <b>ADMIN — CHECK USER</b>\n",
        f"🕐 <b>Thời gian:</b> <code>{now_str}</code>\n",
        f"👥 <b>Tổng số người dùng:</b> <b>{len(owner_ids)}</b>",
        f"📊 <b>Tổng số tài khoản:</b> <b>{total_accounts}</b>",
        f"🚀 <b>Đang chạy:</b> <b>{total_running}</b>\n",
        f"━━━━━━━━━━━━━━━━━━",
    ]

    for oid, info in sorted(owner_ids.items(), key=lambda kv: -kv[1]["account_count"]):
        nicks = ", ".join(info["nicknames"][:5])
        if len(info["nicknames"]) > 5:
            nicks += f" ... (+{len(info['nicknames']) - 5})"
        run_icon = "🟢" if info["running"] > 0 else "⚪"
        lines.append(
            f"{run_icon} <b>User ID:</b> <code>{oid}</code> — "
            f"{info['account_count']} TK ({info['running']} chạy)\n"
            f"   🏷 {nicks}"
        )

    lines.append(f"\n━━━━━━━━━━━━━━━━━━")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ==================== MAIN ====================

telegram_queue = TelegramQueue()
ui_updater = None


async def post_init(app: Application) -> None:
    global ui_updater
    asyncio.create_task(telegram_queue.run(app.bot))
    ui_updater = UserInterfaceUpdater(telegram_queue)
    logger.info("Bot initialized. Queue and UI updater started.")


def main() -> None:
    if BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        print("❌ Vui lòng thay BOT_TOKEN bằng token thực của bạn!")
        return

    application = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    # Conversation handler for configuration. Entry points are restricted to
    # the config-start callbacks so that run:all / stop:all / menu:* etc. are
    # NEVER swallowed by the conversation handler and always reach menu_callback
    # in group 1 below.
    conv_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(handle_config_callback, pattern="^cfg:global$"),
            CallbackQueryHandler(handle_config_account_callback, pattern="^cfgacc:\\d+$"),
        ],
        states={
            CFG_AUTO_BET: [CallbackQueryHandler(config_auto_bet, pattern="^autobet:")],
            CFG_BASE_BET: [MessageHandler(filters.TEXT & ~filters.COMMAND, config_base_bet)],
            CFG_STRATEGY: [CallbackQueryHandler(config_strategy, pattern="^strategy:")],
            CFG_MULTIPLIER: [MessageHandler(filters.TEXT & ~filters.COMMAND, config_multiplier)],
            CFG_SKIP: [MessageHandler(filters.TEXT & ~filters.COMMAND, config_skip)],
            CFG_PAUSE: [MessageHandler(filters.TEXT & ~filters.COMMAND, config_pause)],
            CFG_PROFIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, config_profit)],
            CFG_STOP_LOSS: [MessageHandler(filters.TEXT & ~filters.COMMAND, config_stop_loss)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_config),
        ],
        allow_reentry=True,
    )

    # Add conversation handler in group 0 so it handles the config flow.
    application.add_handler(conv_handler, group=0)

    # Add the broad menu/callback handler in group 1 (runs after group 0).
    # It handles everything EXCEPT cfg:global/cfgacc so the conversation flow
    # is not disturbed. This ensures "Chạy tất cả" (run:all) and other buttons
    # always work even while a configuration conversation is active.
    application.add_handler(
        CallbackQueryHandler(
            menu_callback,
            pattern="^(menu|run|stop|del):",
        ),
        group=1,
    )

    # Commands
    application.add_handler(CommandHandler("start", start_command), group=1)
    application.add_handler(CommandHandler("stop_game", stop_game_command), group=1)
    application.add_handler(CommandHandler("status", status_command), group=1)
    application.add_handler(CommandHandler("help", help_command), group=1)
    application.add_handler(CommandHandler("checkuser", checkuser_command), group=1)

    # Text handler for account addition and general messages — group 1 so it
    # does not interfere with the config conversation in group 0.
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message), group=1
    )

    print("🤖 Bot Escape VIP Multi Account đang khởi động...")
    print(f"📂 Thư mục dữ liệu: {DATA_DIR}")
    print(f"👑 Danh sách admin: {ADMIN_USERNAMES}")
    print(f"🔢 Tối đa {MAX_ACCOUNTS_PER_USER} tài khoản/user")
    print(f"🛠 Chế độ: Cấu hình CHUNG hoặc RIÊNG")
    print("🚀 Bot sẵn sàng hoạt động!")

    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
