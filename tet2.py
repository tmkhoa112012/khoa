from __future__ import annotations
import json
import sys
import time
import threading
import random
import logging
import re
import copy
import itertools
from collections import defaultdict, deque
from datetime import datetime
from urllib.parse import urlparse, parse_qs
from typing import Any, Dict, Tuple, Optional, List
from pathlib import Path

import pytz
import requests
import websocket
from rich.console import Console, Group
from rich.table import Table
from rich.panel import Panel
from rich.live import Live
from rich.align import Align
from rich.rule import Rule
from rich.text import Text
from rich import box

# ═══════════════════════════════════════════════════════════════
#  RAINBOW CONSOLE — chớp 7 màu theo thời gian
# ═══════════════════════════════════════════════════════════════
RAINBOW_COLORS = itertools.cycle([
    "bold bright_red",
    "bold bright_yellow",
    "bold bright_green",
    "bold bright_cyan",
    "bold bright_blue",
    "bold bright_magenta",
    "bold white",
])
_rainbow_color: str = "bold bright_red"
_rainbow_lock = threading.Lock()

def _rainbow_spinner():
    """Cập nhật màu cầu vồng mỗi 0.3 giây."""
    global _rainbow_color
    while True:
        with _rainbow_lock:
            _rainbow_color = next(RAINBOW_COLORS)
        time.sleep(0.3)

threading.Thread(target=_rainbow_spinner, daemon=True).start()

console = Console()

# ═══════════════════════════════════════════════════════════════
#  BANNER
# ═══════════════════════════════════════════════════════════════
def print_banner():
    with _rainbow_lock:
        c = _rainbow_color
    console.print(Rule(f"[{c}] 👑 CHỈ TA MỚI ĐƯỢC NGỒI LÊN NGAI VÀNG CỦA ĐẠNG CHÍ TÔN 👑 [/]"))
    console.print(Panel.fit(
        "[bold magenta]██▗   ██▗██▗   ██▗ █████▗     ████████▗██▗  ██▗ ██████▗  █████▗ ████████▗\n"
        "[bold magenta]██▖   ██▖██▖   ██▖██▔═██▗    ╚═██▔═▗██▖  ██▖██▔══██▗██▔═██▗╚═██▔══▗\n"
        "[bold cyan]██▖   ██▖██▖   ██▖███████▗       ██▖   ███████▗██▖   ██▖██████▗   ██▖   \n"
        "[bold cyan]╚██▗ ██▔▗██▖   ██▖██▔═██▖       ██▖   ██▔═██▖██▖   ██▖██▔═██▖   ██▖   \n"
        "[bold yellow] ╚████▔ ╚█████▔██▖  ██▖       ██▖   ██▖  ██▖╚█████▔██▖  ██▖   ██▖   \n"
        "[bold yellow]  ╚══╝   ╚═══╝ ╚╝  ╚╝       ╚╝   ╚╝  ╚╝ ╚═══╝ ╚╝  ╚╝   ╚╝   \n"
        "[bold green]        🏆 MULTI-THREAD EDITION — ĐA LUỒNG VIP 🏆",
        border_style="bright_magenta", padding=(0, 2)
    ))
    console.print(Rule("[bold cyan]════════════════════════════════════════════════════════════════[/]"))

print_banner()

# ═══════════════════════════════════════════════════════════════
#  CONSTANTS
# ═══════════════════════════════════════════════════════════════
tz = pytz.timezone("Asia/Ho_Chi_Minh")

BET_API_URL    = "https://api.escapemaster.net/escape_game/bet"
WS_URL         = "wss://api.escapemaster.net/escape_master/ws"
WALLET_API_URL = "https://wallet.3games.io/api/wallet/user_asset"

ROOM_NAMES = {
    1: "📦 Nhà kho", 2: "🪑 Phòng họp", 3: "👔 Phòng giám đốc", 4: "💬 Phòng trò chuyện",
    5: "🎥 Phòng giám sát", 6: "🏢 Văn phòng", 7: "💰 Phòng tài vụ", 8: "👥 Phòng nhân sự"
}
ROOM_ORDER = [1, 2, 3, 4, 5, 6, 7, 8]

LINKS_FILE = "tool_vth_by_tranminhkhoa_account.txt"

# ═══════════════════════════════════════════════════════════════
#  GLOBAL BALANCE DISPLAY (TỔNG SỐ DƯ)
# ═══════════════════════════════════════════════════════════════
_global_balance_display: Dict[int, float] = {}   # {user_id: balance_float}
_global_balance_lock = threading.Lock()

def update_global_balance(user_id: int, build: Optional[float]):
    """Cập nhật số dư dạng float để tính tổng."""
    if build is None:
        return
    with _global_balance_lock:
        _global_balance_display[user_id] = float(build)

def get_balance_display_line() -> str:
    """Trả về chuỗi hiển thị tổng tất cả số dư của các tài khoản."""
    with _global_balance_lock:
        if not _global_balance_display:
            return "[dim]Chưa có dữ liệu số dư...[/]"
        total_balance = sum(_global_balance_display.values())
        return f"{total_balance:,.3f} BUILD"

# ═══════════════════════════════════════════════════════════════
#  HELPERS
# ═══════════════════════════════════════════════════════════════
def _parse_number(x: Any) -> Optional[float]:
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x)
    m = re.search(r"-?\d[\d,]*\.?\d*", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except Exception:
        return None

def human_ts() -> str:
    return datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S")

def safe_input(prompt: str, default=None, cast=None):
    try:
        s = input(prompt).strip()
    except EOFError:
        return default
    if s == "":
        return default
    if cast:
        try:
            return cast(s)
        except Exception:
            return default
    return s

# ═══════════════════════════════════════════════════════════════
#  HISTORY MANAGER – lưu/đọc lịch sử ván chơi
# ═══════════════════════════════════════════════════════════════
class HistoryManager:
    @staticmethod
    def _get_history_file(user_id: int) -> Path:
        return Path(f"history_{user_id}.json")

    @staticmethod
    def load_history(user_id: int) -> List[dict]:
        """Trả về danh sách các ván đã lưu của user_id."""
        file = HistoryManager._get_history_file(user_id)
        if not file.exists():
            return []
        try:
            with open(file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data.get('history', [])
        except Exception:
            return []

    @staticmethod
    def save_entry(user_id: int, entry: dict):
        """Ghi thêm một bản ghi ván vào file lịch sử."""
        file = HistoryManager._get_history_file(user_id)
        try:
            if file.exists():
                with open(file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            else:
                data = {"user_id": user_id, "history": []}
            data["history"].append(entry)
            with open(file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            pass

    @staticmethod
    def clear_history(user_id: int):
        """Xóa toàn bộ lịch sử của user_id."""
        file = HistoryManager._get_history_file(user_id)
        if file.exists():
            file.unlink()

# ═══════════════════════════════════════════════════════════════
#  LINK MANAGEMENT
# ═══════════════════════════════════════════════════════════════
def load_links() -> List[str]:
    try:
        p = Path(LINKS_FILE)
        if not p.exists():
            return []
        return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    except Exception:
        return []

def save_links(links: List[str]) -> bool:
    try:
        Path(LINKS_FILE).write_text("\n".join(links), encoding="utf-8")
        return True
    except Exception as e:
        console.print(f"[red]Lỗi lưu link: {e}[/]")
        return False

def add_link(link: str) -> bool:
    links = load_links()
    if link not in links:
        links.append(link)
    return save_links(links)

def delete_link(index: int) -> bool:
    links = load_links()
    if 0 <= index < len(links):
        links.pop(index)
        return save_links(links)
    return False

def parse_user_from_link(link: str) -> Tuple[Optional[int], Optional[str]]:
    try:
        parsed = urlparse(link)
        params = parse_qs(parsed.query)
        uid = int(params.get('userId', [None])[0]) if params.get('userId') else None
        secret = params.get('secretKey', [None])[0]
        return uid, secret
    except Exception:
        return None, None

# ═══════════════════════════════════════════════════════════════
#  PER-ACCOUNT STATE CLASS
# ═══════════════════════════════════════════════════════════════
class AccountState:
    """Toàn bộ trạng thái độc lập cho 1 tài khoản."""

    def __init__(self, user_id: int, secret_key: str, label: str = ""):
        self.user_id    = user_id
        self.secret_key = secret_key
        self.label      = label or f"acc{user_id}"

        # Logger riêng
        self.logger = logging.getLogger(f"acc_{user_id}")
        self.logger.setLevel(logging.INFO)
        h = logging.FileHandler(f"log_acc_{user_id}.log", encoding="utf-8")
        self.logger.addHandler(h)

        # HTTP session riêng
        self.http = requests.Session()

        # Game state
        self.issue_id: Optional[int]   = None
        self.count_down: Optional[int] = None
        self.killed_room: Optional[int]= None
        self.round_index: int          = 0

        self.room_state: Dict = {r: {"players": 0, "bet": 0} for r in ROOM_ORDER}
        self.room_stats: Dict = {r: {"kills": 0, "survives": 0, "last_kill_round": None,
                                     "last_players": 0, "last_bet": 0, "killer_count": 0,
                                     "win_rate": 0.0, "build": 0} for r in ROOM_ORDER}

        self.predicted_room: Optional[int]  = None
        self.last_killed_room: Optional[int]= None
        self.prediction_locked: bool        = False

        # Balance
        self.current_build: Optional[float] = None
        self.current_usdt: Optional[float]  = None
        self.current_world: Optional[float] = None
        self.last_balance_val: Optional[float] = None
        self.starting_balance: Optional[float] = None
        self.cumulative_profit: float = 0.0

        # Streaks
        self.win_streak:      int = 0
        self.lose_streak:     int = 0
        self.max_win_streak:  int = 0
        self.max_lose_streak: int = 0

        # Settings
        self.base_bet:    float = 1.0
        self.multiplier:  float = 2.0
        self.current_bet: Optional[float] = None
        self.run_mode:    str  = "AUTO"

        self.rest_after_rounds:    int = 0
        self.rest_duration_rounds: int = 1
        self._rounds_played_count: int = 0
        self._resting_rounds_left: int = 0

        self.bet_history: list         = []
        self.bet_sent_for_issue: set   = set()
        self._bet_stats: list          = []

        self.pause_after_losses:      int  = 0
        self._skip_rounds_remaining:  int  = 0
        self._skip_active_issue: Optional[int] = None

        self.profit_target:           Optional[float] = None
        self.stop_when_profit_reached: bool           = False
        self.stop_loss_target:        Optional[float] = None
        self.stop_when_loss_reached:  bool            = False
        self.stop_flag:               bool            = False

        self.win_to_safe:       int   = 5
        self.safe_build_amount: float = 100.0
        self.in_safe_mode:      bool  = False

        self.ui_state:        str   = "IDLE"
        self.analysis_start_ts: Optional[float] = None
        self.network_online:  bool  = True
        self.last_msg_ts:     float = time.time()
        self.last_balance_fetch_ts: float = time.time()

        self.settings: Dict = {
            "mode": "TI_PHU",
            "ma_dao_min": None, "ma_dao_max": None, "ma_dao_random": True,
            "ma_than_min": None, "ma_than_max": None, "ma_than_random": True, "ma_than_choice": "1"
        }

        # Hoa Thần
        self.hoa_than_observe_count: int = 0
        self.hoa_than_observed:      int = 0
        self.hoa_than_observing:     bool= False
        self.hoa_than_room_kills:  Dict  = {r: 0 for r in ROOM_ORDER}
        self.hoa_than_room_rounds: Dict  = {r: 0 for r in ROOM_ORDER}

        self._ws: Dict = {"ws": None}

        # ── Bot Gấp Thếp (Martingale Auto) ──
        self.bet_type: str = "custom"  
        self.martingale_min_lose: int = 5       
        self.martingale_he_so: float = 2.0      
        self.martingale_base_bet: Optional[float] = None  
        self.martingale_initial_balance: Optional[float] = None  
        self.martingale_profit_target: Optional[float] = None   
        self.martingale_current_lose_streak: int = 0  

        # Lịch sử
        self.history: List[dict] = []
        self.history_file = Path(f"history_{self.user_id}.json")

    def log(self, msg: str):
        try:
            self.logger.info(msg)
        except Exception:
            pass

    # ── History ─────────────────────────────────────────────
    def load_history_and_update_stats(self, clear_first: bool = False):
        """Tải lịch sử từ file, cập nhật room_stats, và điều chỉnh trạng thái Hóa Thần."""
        if clear_first:
            HistoryManager.clear_history(self.user_id)
            self.history = []
            self.hoa_than_observed = 0
            self.hoa_than_observing = True
            # Reset stats
            for rid in ROOM_ORDER:
                self.room_stats[rid] = {"kills": 0, "survives": 0, "last_kill_round": None,
                                        "last_players": 0, "last_bet": 0, "killer_count": 0,
                                        "win_rate": 0.0, "build": 0}
            return

        # Load từ file
        self.history = HistoryManager.load_history(self.user_id)
        if not self.history:
            self.hoa_than_observed = 0
            self.hoa_than_observing = True
            return

        # Cập nhật số ván đã quan sát
        self.hoa_than_observed = len(self.history)
        if self.hoa_than_observed >= self.hoa_than_observe_count:
            self.hoa_than_observing = False
        else:
            self.hoa_than_observing = True

        # Có thể cập nhật room_stats từ history nếu cần (tùy chọn)
        # Ở đây tạm thời chỉ set số ván đã quan sát

    def save_history_entry(self, issue_id: int, room_id: int, bet_amount: float, result: str):
        entry = {
            "issue_id": issue_id,
            "room_id": room_id,
            "bet_amount": bet_amount,
            "result": result,
            "timestamp": human_ts(),
            "mode": self.settings.get("mode", "?")
        }
        self.history.append(entry)
        HistoryManager.save_entry(self.user_id, entry)

    # ── Balance ──────────────────────────────────────────────
    def _parse_balance_from_json(self, j: Dict) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        if not isinstance(j, dict):
            return None, None, None
        build = world = usdt = None
        data = j.get("data") if isinstance(j.get("data"), dict) else j
        if isinstance(data, dict):
            cwallet = data.get("cwallet") if isinstance(data.get("cwallet"), dict) else None
            if cwallet:
                for key in ("ctoken_contribute", "ctoken", "build", "balance", "amount"):
                    if key in cwallet and build is None:
                        build = _parse_number(cwallet.get(key))
            for k in ("build", "ctoken", "ctoken_contribute"):
                if build is None and k in data:
                    build = _parse_number(data.get(k))
            for k in ("usdt", "kusdt", "usdt_balance"):
                if usdt is None and k in data:
                    usdt = _parse_number(data.get(k))
            for k in ("world", "xworld"):
                if world is None and k in data:
                    world = _parse_number(data.get(k))
        found = []
        def walk(o, path=""):
            if isinstance(o, dict):
                for kk, vv in o.items():
                    nk = (path + "." + str(kk)).strip(".")
                    if isinstance(vv, (dict, list)):
                        walk(vv, nk)
                    else:
                        n = _parse_number(vv)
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

    def _balance_headers(self):
        return {
            "accept": "*/*", "accept-language": "vi,en;q=0.9",
            "cache-control": "no-cache", "country-code": "vn",
            "origin": "https://xworld.info", "pragma": "no-cache",
            "referer": "https://xworld.info/", "user-agent": "Mozilla/5.0",
            "user-login": "login_v2", "xb-language": "vi-VN",
            "user-id": str(self.user_id), "user-secret-key": str(self.secret_key),
        }

    def fetch_balances(self, retries=2, timeout=6):
        payload = {"user_id": self.user_id, "source": "home"}
        for attempt in range(1, retries + 2):
            try:
                r = self.http.post(WALLET_API_URL, json=payload,
                                   headers=self._balance_headers(), timeout=timeout)
                r.raise_for_status()
                j = r.json()
                build, world, usdt = self._parse_balance_from_json(j)
                if build is not None:
                    if self.last_balance_val is None:
                        self.starting_balance = build
                        self.last_balance_val = build
                        # Khởi tạo martingale nếu là bot gấp thếp
                        if self.bet_type == "martingale_auto" and self.martingale_initial_balance is None:
                            self.martingale_initial_balance = build
                            self.martingale_base_bet = round(build / (self.martingale_he_so ** (self.martingale_min_lose + 1)), 2)
                            self.martingale_profit_target = build * 1.5
                            self.current_bet = self.martingale_base_bet
                            self.base_bet = self.martingale_base_bet
                            self.log(f"MARTINGALE AUTO init: balance={build}, base_bet={self.martingale_base_bet:.6f}, profit_target={self.martingale_profit_target:.3f}")
                    else:
                        delta = float(build) - float(self.last_balance_val)
                        if abs(delta) > 0:
                            self.cumulative_profit += delta
                            self.last_balance_val = build
                    self.current_build = build
                    update_global_balance(self.user_id, build)
                if usdt  is not None: self.current_usdt  = usdt
                if world is not None: self.current_world = world
                return self.current_build, self.current_world, self.current_usdt
            except Exception as e:
                self.log(f"wallet fetch attempt {attempt} error: {e}")
                time.sleep(min(0.6 * attempt, 2))
        return self.current_build, self.current_world, self.current_usdt

    # ── Logic ───────────────────────────────────────────────
    def build_room_info(self):
        info = []
        for r in ROOM_ORDER:
            st    = self.room_state.get(r, {})
            stats = self.room_stats.get(r, {})
            info.append({
                "id": r,
                "people": int(st.get("players", 0) or 0),
                "build": int(stats.get("last_bet", 0) or 0),
                "win_rate": float(stats.get("win_rate", 0) or 0.0),
                "killer_count": int(stats.get("kills", 0) or 0)
            })
        return info

    def select_room(self):
        mode = (self.settings.get("mode") or "").upper()
        info = self.build_room_info()
        if mode == "TI_PHU":
            s = sorted(info, key=lambda x: x.get("people", 0))
            return s[0]["id"] if s else None
        elif mode == "MA_DAO":
            return random.choice(ROOM_ORDER)
        elif mode == "HOA_THAN":
            enriched = [{**r, "win_rate": self.room_stats.get(r["id"], {}).get("win_rate", 0.0)} for r in info]
            ws = sorted(enriched, key=lambda x: x.get("win_rate", 0), reverse=True)
            return ws[0]["id"] if ws else None
        elif mode == "THANG_DIEN":
            return self.last_killed_room
        elif mode == "MA_THAN":
            ch = self.settings.get("ma_than_choice", "1")
            if ch == "1":
                sb = sorted(info, key=lambda x: x.get("build", 0))
                return random.choice([sb[3]["id"], sb[4]["id"]]) if len(sb) >= 5 else sb[0]["id"]
            elif ch == "2":
                sp = sorted(info, key=lambda x: x.get("people", 0))
                mn = sp[0].get("people", 0)
                cands = [r for r in info if r.get("people", 0) in (mn + 1, mn + 2)]
                return random.choice(cands)["id"] if cands else sp[0]["id"]
            else:
                sk = sorted(info, key=lambda x: x.get("killer_count", 0))
                return sk[0]["id"]
        return random.choice(ROOM_ORDER)

    # ── Bet ─────────────────────────────────────────────────
    def _api_headers(self):
        return {
            "content-type": "application/json", "user-agent": "Mozilla/5.0",
            "user-id": str(self.user_id), "user-secret-key": self.secret_key
        }

    def place_bet_http(self, issue: int, room_id: int, amount: float) -> dict:
        payload = {"asset_type": "BUILD", "user_id": self.user_id,
                   "room_id": int(room_id), "bet_amount": float(amount)}
        try:
            r = self.http.post(BET_API_URL, headers=self._api_headers(), json=payload, timeout=6)
            try:
                return r.json()
            except Exception:
                return {"raw": r.text, "http_status": r.status_code}
        except Exception as e:
            return {"error": str(e)}

    def record_bet(self, issue, room_id, amount, resp, algo_used=None) -> dict:
        now = datetime.now(tz).strftime("%H:%M:%S")
        rec = {
            "issue": issue, "room": room_id, "amount": float(amount), "time": now,
            "resp": resp, "result": "Đang", "algo": algo_used or self.settings.get("mode"),
            "delta": 0.0, "win": None, "win_streak": self.win_streak, "lose_streak": self.lose_streak
        }
        self.bet_history.append(rec)
        self._bet_stats.append({
            "issue": issue, "room": room_id, "amount": float(amount),
            "result": "Đang", "win": None, "delta": 0.0,
            "algo": algo_used or self.settings.get("mode"), "time": now,
        })
        return rec

    def place_bet_async(self, issue, room_id, amount, algo_used=None):
        def worker():
            time.sleep(random.uniform(0.02, 0.25))
            res = self.place_bet_http(issue, room_id, amount)
            self.record_bet(issue, room_id, amount, res, algo_used=algo_used)
            if isinstance(res, dict) and (res.get("msg") == "ok" or
                                          res.get("code") == 0 or
                                          res.get("status") in ("ok", 1)):
                self.bet_sent_for_issue.add(issue)
            self.log(f"Bet issue={issue} room={room_id} amt={amount} resp={res}")
        threading.Thread(target=worker, daemon=True).start()

    # ── Lock & Auto-bet ─────────────────────────────────────
    def lock_prediction_if_needed(self):
        if self.stop_flag or (self.prediction_locked):
            return
        if self.issue_id is None:
            return

        if self._resting_rounds_left > 0:
            self._resting_rounds_left -= 1
            self.prediction_locked = True
            self.ui_state = "ANALYZING"
            return

        if self._skip_rounds_remaining > 0:
            self._skip_rounds_remaining -= 1
            self._skip_active_issue = self.issue_id
            self.prediction_locked = True
            self.ui_state = "ANALYZING"
            return

        if self.settings.get("mode") == "HOA_THAN" and self.hoa_than_observing:
            self.prediction_locked = True
            self.ui_state = "ANALYZING"
            return

        chosen = None
        try:
            chosen = self.select_room()
        except Exception as e:
            self.log(f"select_room error: {e}")

        if chosen is None:
            self.prediction_locked = False
            return

        self.predicted_room    = chosen
        self.prediction_locked = True
        self.ui_state          = "PREDICTED"

        if self.run_mode == "AUTO":
            bld, _, _ = self.fetch_balances()
            if bld is None:
                self.prediction_locked = False
                return

            if self.bet_type == "martingale_auto":
                amt = self.current_bet if self.current_bet is not None else self.base_bet
                if amt > bld or bld <= 0:
                    self.log(f"MARTINGALE STOP LOSS: bet={amt} > balance={bld}. DỪNG!")
                    self.stop_flag = True
                    self.prediction_locked = False
                    try:
                        wsobj = self._ws.get("ws")
                        if wsobj: wsobj.close()
                    except Exception: pass
                    return
                if self.martingale_profit_target is not None and bld >= self.martingale_profit_target:
                    self.log(f"MARTINGALE PROFIT TARGET: balance={bld} >= target={self.martingale_profit_target}. DỪNG!")
                    self.stop_flag = True
                    self.prediction_locked = False
                    try:
                        wsobj = self._ws.get("ws")
                        if wsobj: wsobj.close()
                    except Exception: pass
                    return
            else:
                if self.settings.get("mode") == "MA_DAO":
                    try:
                        amt = float(random.randint(1, max(1, int(bld))))
                    except Exception:
                        amt = float(self.base_bet)
                else:
                    if self.current_bet is None:
                        self.current_bet = self.base_bet
                    amt = float(self.current_bet)

            if self.bet_type == "martingale_auto":
                amt = self.current_bet if self.current_bet is not None else self.base_bet

            if amt <= 0:
                self.prediction_locked = False
                return

            self.place_bet_async(self.issue_id, chosen, amt, algo_used=self.settings.get("mode"))
            self._rounds_played_count += 1
            if self.rest_after_rounds > 0 and self._rounds_played_count >= self.rest_after_rounds:
                self._rounds_played_count = 0
                self._resting_rounds_left = self.rest_duration_rounds

    def mark_bet_result(self, res_issue, krid):
        if res_issue is None or res_issue not in self.bet_sent_for_issue:
            return
        rec = next((b for b in reversed(self.bet_history) if b.get("issue") == res_issue), None)
        if rec is None or rec.get("settled"):
            return
        try:
            placed_room = int(rec.get("room"))
            if placed_room != int(krid):
                # THẮNG
                rec["result"] = "Thắng"; rec["win"] = True
                rec["delta"]  = float(rec.get("amount", 0))
                self.win_streak += 1; self.lose_streak = 0
                if self.win_streak > self.max_win_streak:
                    self.max_win_streak = self.win_streak

                if self.bet_type == "martingale_auto":
                    self.martingale_current_lose_streak = 0
                    if self.martingale_base_bet is not None:
                        self.current_bet = self.martingale_base_bet
                    self.log(f"MARTINGALE WIN: trả về cược gốc bet={self.current_bet}")
                else:
                    if self.in_safe_mode:
                        self.current_bet = float(self.safe_build_amount)
                    else:
                        self.current_bet = float(self.base_bet)
                        if self.win_to_safe > 0 and self.win_streak >= self.win_to_safe:
                            self.in_safe_mode = True
                            self.current_bet  = float(self.safe_build_amount)
            else:
                # THUA
                rec["result"] = "Thua"; rec["win"] = False
                rec["delta"]  = -float(rec.get("amount", 0))
                self.lose_streak += 1
                if self.lose_streak > self.max_lose_streak:
                    self.max_lose_streak = self.lose_streak

                if self.bet_type == "martingale_auto":
                    self.martingale_current_lose_streak += 1
                    self.current_bet = round(self.current_bet * self.martingale_he_so, 2)
                    self.log(f"MARTINGALE LOSE: streak={self.martingale_current_lose_streak}, new bet={self.current_bet}")
                    if self.current_build is not None and self.current_bet > self.current_build:
                        self.log(f"MARTINGALE: bet={self.current_bet} > balance={self.current_build}. SẼ DỪNG LỖ ở ván sau!")
                else:
                    if self.in_safe_mode:
                        self.in_safe_mode = False; self.win_streak = 0
                        self.current_bet  = float(self.base_bet)
                    else:
                        self.win_streak  = 0
                        if self.current_bet is None:
                            self.current_bet = float(self.base_bet)
                        self.current_bet = float(self.current_bet * float(self.multiplier))
                    if self.pause_after_losses > 0:
                        self._skip_rounds_remaining = self.pause_after_losses

            rec["settled"] = True
            # Lưu lịch sử
            if rec.get("result") in ("Thắng", "Thua"):
                self.save_history_entry(res_issue, placed_room, rec["amount"], rec["result"])

            for s in reversed(self._bet_stats):
                if s.get("issue") == res_issue:
                    s["result"] = rec["result"]; s["win"] = rec["win"]; s["delta"] = rec["delta"]
                    break
        except Exception as e:
            self.log(f"mark_bet_result err: {e}")
        finally:
            self.bet_sent_for_issue.discard(res_issue)

    # ── WebSocket ───────────────────────────────────────────
    def _send_enter_game(self, ws):
        if not ws:
            return
        try:
            payload = {
                "msg_type": "handle_enter_game", "asset_type": "BUILD",
                "user_id": self.user_id, "user_secret_key": self.secret_key
            }
            ws.send(json.dumps(payload))
        except Exception as e:
            self.log(f"send_enter_game err: {e}")

    def _extract_issue_id(self, d: dict) -> Optional[int]:
        if not isinstance(d, dict):
            return None
        for key in ("issue_id", "issueId", "issue", "id"):
            v = d.get(key)
            if v is not None:
                try: return int(v)
                except Exception: pass
        if isinstance(d.get("data"), dict):
            for key in ("issue_id", "issueId", "issue", "id"):
                v = d["data"].get(key)
                if v is not None:
                    try: return int(v)
                    except Exception: pass
        return None

    def on_open(self, ws):
        self.network_online = True
        self.last_msg_ts    = time.time()
        self._send_enter_game(ws)

    def on_message(self, ws, message):
        self.last_msg_ts = time.time()
        try:
            if isinstance(message, bytes):
                message = message.decode("utf-8", errors="replace")
            try:
                data = json.loads(message)
            except Exception:
                try:
                    data = json.loads(message.replace("'", '"'))
                except Exception:
                    return
            if isinstance(data, dict) and isinstance(data.get("data"), str):
                try:
                    inner  = json.loads(data.get("data"))
                    merged = dict(data); merged.update(inner); data = merged
                except Exception:
                    pass

            msg_type  = str(data.get("msg_type") or data.get("type") or "")
            new_issue = self._extract_issue_id(data)

            if msg_type == "notify_issue_stat" or "issue_stat" in msg_type:
                rooms = data.get("rooms") or []
                if not rooms and isinstance(data.get("data"), dict):
                    rooms = data["data"].get("rooms", [])
                for rm in (rooms or []):
                    try:
                        rid = int(rm.get("room_id") or rm.get("roomId") or rm.get("id"))
                    except Exception:
                        continue
                    players = int(rm.get("user_cnt") or rm.get("userCount") or 0) or 0
                    bet     = int(rm.get("total_bet_amount") or rm.get("totalBet") or rm.get("bet") or 0) or 0
                    self.room_state[rid] = {"players": players, "bet": bet}
                    self.room_stats[rid]["last_players"] = players
                    self.room_stats[rid]["last_bet"]     = bet
                if new_issue is not None and new_issue != self.issue_id:
                    self.issue_id         = new_issue
                    self.round_index     += 1
                    self.killed_room      = None
                    self.prediction_locked = False
                    self.predicted_room   = None
                    self.ui_state         = "ANALYZING"
                    self.analysis_start_ts = time.time()

            elif msg_type == "notify_count_down" or "count_down" in msg_type:
                self.count_down = data.get("count_down") or data.get("countDown") or data.get("count") or self.count_down
                try:
                    cd = int(self.count_down)
                    if cd >= 45:
                        self.ui_state = "ANALYZING"
                    if 40 <= cd <= 50:
                        try: self.predicted_room = self.select_room()
                        except Exception: pass
                    if cd <= 35 and not self.prediction_locked:
                        self.lock_prediction_if_needed()
                except Exception:
                    pass

            elif msg_type == "notify_result" or "result" in msg_type:
                kr = data.get("killed_room") if data.get("killed_room") is not None else data.get("killed_room_id")
                if kr is None and isinstance(data.get("data"), dict):
                    kr = data["data"].get("killed_room") or data["data"].get("killed_room_id")
                if kr is not None:
                    try: krid = int(kr)
                    except Exception: krid = kr
                    self.killed_room      = krid
                    self.last_killed_room = krid
                    for rid in ROOM_ORDER:
                        if rid == krid:
                            self.room_stats[rid]["kills"] += 1
                            self.room_stats[rid]["last_kill_round"] = self.round_index
                        else:
                            self.room_stats[rid]["survives"] += 1
                    for rid in ROOM_ORDER:
                        k = self.room_stats[rid]["kills"]; s = self.room_stats[rid]["survives"]
                        total = k + s
                        if total > 0:
                            self.room_stats[rid]["win_rate"] = s / total

                    if self.hoa_than_observing and self.settings.get("mode") == "HOA_THAN":
                        self.hoa_than_room_kills[krid] = self.hoa_than_room_kills.get(krid, 0) + 1
                        for rid in ROOM_ORDER:
                            self.hoa_than_room_rounds[rid] = self.hoa_than_room_rounds.get(rid, 0) + 1
                        self.hoa_than_observed += 1
                        if self.hoa_than_observed >= self.hoa_than_observe_count:
                            self.hoa_than_observing = False

                    res_issue = new_issue if new_issue is not None else self.issue_id
                    self.mark_bet_result(res_issue, krid)
                    threading.Thread(target=self.fetch_balances, daemon=True).start()

                self.ui_state = "RESULT"

                def _check_stop():
                    if self.bet_type == "martingale_auto":
                        if (self.martingale_profit_target is not None
                                and isinstance(self.current_build, (int, float))
                                and self.current_build >= self.martingale_profit_target):
                            self.stop_flag = True
                            self.log(f"MARTINGALE CHỐT LÃI: balance={self.current_build} >= target={self.martingale_profit_target}")
                            try:
                                wsobj = self._ws.get("ws")
                                if wsobj: wsobj.close()
                            except Exception: pass
                        if (isinstance(self.current_build, (int, float))
                                and isinstance(self.current_bet, (int, float))
                                and self.current_bet > self.current_build):
                            self.stop_flag = True
                            self.log(f"MARTINGALE DỪNG LỖ: bet={self.current_bet} > balance={self.current_build}")
                    else:
                        if (self.stop_when_profit_reached and self.profit_target is not None
                                and isinstance(self.current_build, (int, float))
                                and self.current_build >= self.profit_target):
                            self.stop_flag = True
                            try:
                                wsobj = self._ws.get("ws")
                                if wsobj: wsobj.close()
                            except Exception: pass
                        if (self.stop_when_loss_reached and self.stop_loss_target is not None
                                and isinstance(self.current_build, (int, float))
                                and self.current_build <= self.stop_loss_target):
                            self.stop_flag = True
                threading.Timer(1.2, _check_stop).start()

        except Exception as e:
            self.log(f"on_message err: {e}")

    def on_close(self, ws, code, reason):
        self.log(f"WS closed: {code} {reason}")

    def on_error(self, ws, err):
        self.network_online = False
        self.ui_state       = "OFFLINE"
        self.log(f"WS error: {err}")

    def start_ws_thread(self):
        def _run():
            backoff = 0.6
            while not self.stop_flag:
                try:
                    ws_app = websocket.WebSocketApp(
                        WS_URL,
                        on_open    = lambda ws: self.on_open(ws),
                        on_message = lambda ws, msg: self.on_message(ws, msg),
                        on_close   = lambda ws, c, r: self.on_close(ws, c, r),
                        on_error   = lambda ws, e: self.on_error(ws, e),
                    )
                    self._ws["ws"] = ws_app
                    ws_app.run_forever(ping_interval=12, ping_timeout=6)
                except Exception as e:
                    self.network_online = False
                    self.ui_state       = "OFFLINE"
                    self.log(f"start_ws exception: {e}")
                t = min(backoff + random.random() * 0.5, 30)
                time.sleep(t)
                backoff = min(backoff * 1.5, 30)
        threading.Thread(target=_run, daemon=True).start()

    def start_monitor_thread(self):
        def _run():
            while not self.stop_flag:
                try:
                    now = time.time()
                    if now - self.last_balance_fetch_ts >= 5.0:
                        self.last_balance_fetch_ts = now
                        try: self.fetch_balances()
                        except Exception: pass
                    if now - self.last_msg_ts > 10:
                        try: self._send_enter_game(self._ws.get("ws"))
                        except Exception: pass
                    if now - self.last_msg_ts > 35:
                        try:
                            wsobj = self._ws.get("ws")
                            if wsobj: wsobj.close()
                        except Exception: pass
                    time.sleep(1.0)
                except Exception as e:
                    self.log(f"monitor_loop err: {e}")
                    time.sleep(2.0)
        threading.Thread(target=_run, daemon=True).start()

    def start(self):
        self.current_bet = float(self.base_bet)
        self.start_ws_thread()
        self.start_monitor_thread()

# ═══════════════════════════════════════════════════════════════
#  UI BUILDER (cho mỗi acc)
# ═══════════════════════════════════════════════════════════════
def _spinner_char():
    return ["🌊","🔥","🌈","🌌","🌝","🚀","🌏","🤖"][int(time.time()*4)%8]

def build_acc_panel(acc: AccountState) -> Panel:
    """Tạo panel UI tóm tắt cho 1 tài khoản."""
    with _rainbow_lock:
        rc = _rainbow_color

    b  = f"{acc.current_build:,.3f}" if isinstance(acc.current_build, (int, float)) else "-"
    pnl_val = acc.cumulative_profit
    pnl_str = f"{pnl_val:+,.3f}"
    pnl_style = "bright_green bold" if pnl_val > 0 else ("bright_red bold" if pnl_val < 0 else "yellow")

    mode   = acc.settings.get("mode", "?")
    status_icon = "🟢" if acc.network_online else "🔴"

    bet_type_label = "🤖 Gấp Thếp" if acc.bet_type == "martingale_auto" else "✏️ Tự Chỉnh"

    bal_line = f"[bold bright_yellow]acc{acc.user_id}:{b}[/]"

    lines = [
        f"[{rc}]▶ {acc.label}[/{rc}]  {status_icon}",
        f"💰 BUILD: {bal_line}",
        f"📈 PnL:   [{pnl_style}]{pnl_str}[/{pnl_style}]",
        f"🎯 Logic: [bold]{mode}[/]  |  Cược: [bold cyan]{bet_type_label}[/]  |  Phiên: [dim]{acc.issue_id or '-'}[/]",
        f"🏆 W-streak: [bright_green]{acc.win_streak}[/]  💔 L-streak: [bright_red]{acc.lose_streak}[/]",
    ]

    if acc.bet_type == "martingale_auto":
        bet_info = f"💵 Bet: [bold yellow]{acc.current_bet:,.4f}[/]" if acc.current_bet else "💵 Bet: -"
        lines.append(bet_info)
        if acc.martingale_profit_target is not None:
            target_info = f"🎯 Chốt lãi: [bold green]{acc.martingale_profit_target:,.3f}[/]  |  Tay thua: [bold red]{acc.martingale_current_lose_streak}/{acc.martingale_min_lose}[/]"
            lines.append(target_info)

    state = acc.ui_state
    if state == "RESULT":
        last_rec = acc.bet_history[-1] if acc.bet_history else None
        last_res = last_rec.get("result") if last_rec else None
        if last_res == "Thắng":
            lines.append("[bold bright_green]🎉 THẮNG![/]")
        elif last_res == "Thua":
            lines.append("[bold bright_red]💔 THUA![/]")
        killed = ROOM_NAMES.get(acc.killed_room, "-") if acc.killed_room else "-"
        lines.append(f"💀 Phòng chết: [bold]{killed}[/]")
    elif state == "PREDICTED":
        room = ROOM_NAMES.get(acc.predicted_room, f"P{acc.predicted_room}") if acc.predicted_room else "-"
        lines.append(f"[bold bright_green]🎯 ĐÃ CHỌN: {room}  💰 {acc.current_bet} BUILD[/]")
    elif state == "ANALYZING":
        lines.append(f"[bold bright_cyan]🔍 Đang phân tích... {_spinner_char()}[/]")
    elif state == "OFFLINE":
        lines.append("[bold red blink]📡 OFFLINE[/]")
    else:
        lines.append("[dim]⏳ Chờ ván mới...[/]")

    last3 = list(acc.bet_history)[-3:]
    hist_parts = []
    for bh in reversed(last3):
        r = str(bh.get("result", "-"))
        icon = "✅" if r == "Thắng" else ("❌" if r == "Thua" else "⏳")
        hist_parts.append(f"{icon}{bh.get('amount','?')}")
    if hist_parts:
        lines.append("  ".join(hist_parts))

    border_c = "bright_red" if not acc.network_online else ("bright_green" if state == "RESULT" else "bright_cyan")
    return Panel(Text.from_markup("\n".join(lines)), border_style=border_c, padding=(0, 1))

def build_global_panel(accounts: List[AccountState]) -> Panel:
    """Panel tổng hợp tổng số dư"""
    with _rainbow_lock:
        rc = _rainbow_color

    bal_line = get_balance_display_line()
    total_pnl = sum(a.cumulative_profit for a in accounts)
    pnl_style = "bright_green bold" if total_pnl > 0 else ("bright_red bold" if total_pnl < 0 else "yellow")

    lines = [
        f"[{rc}]💎 TỔNG HỢP {len(accounts)} TÀI KHOẢN — {datetime.now(tz).strftime('%H:%M:%S')} {_spinner_char()}[/{rc}]",
        f"[bold]📊 Tổng Số Dư:[/] [bold bright_yellow]{bal_line}[/]",
        f"[bold]💵 Tổng Lãi:[/] [{pnl_style}]{total_pnl:+,.3f} BUILD[/{pnl_style}]",
    ]

    total_win  = sum(sum(1 for b in a._bet_stats if b.get("win") is True)  for a in accounts)
    total_lose = sum(sum(1 for b in a._bet_stats if b.get("win") is False) for a in accounts)
    total_bet  = total_win + total_lose
    wr = (total_win / total_bet * 100) if total_bet > 0 else 0
    lines.append(f"🎲 Tổng ván: {total_bet}  W:[bright_green]{total_win}[/]  L:[bright_red]{total_lose}[/]  WR:[yellow]{wr:.1f}%[/]")

    return Panel(Text.from_markup("\n".join(lines)), border_style=rc, padding=(0, 1),
                 title=f"[{rc}]👑 VUA THOÁT HIỂM NHIỀU ACC BY KDZ[/{rc}]")

# ═══════════════════════════════════════════════════════════════
#  SETTINGS PROMPT (dùng chung hoặc riêng)
# ═══════════════════════════════════════════════════════════════
def prompt_one_config(label: str) -> Dict:
    """Hỏi cấu hình cho 1 acc (tự chỉnh), trả về dict settings."""
    console.print(Panel.fit(f"[bold bright_cyan]⚙️  CẤU HÌNH TỰ CHỈNH: {label}[/]", border_style="bright_cyan"))

    base = safe_input("  💰 Base bet [mặc định 1]: ", default="1")
    try: base_bet = float(base)
    except Exception: base_bet = 1.0

    m = safe_input("  ✖️  Nhân sau thua (Martingale) [mặc định 2]: ", default="2")
    try: mult = float(m)
    except Exception: mult = 2.0

    w2s = safe_input("  🛡️  Win streak → Safe Mode [mặc định 3]: ", default="3")
    try: win_to_safe = int(w2s)
    except Exception: win_to_safe = 3

    sb = safe_input("  🔒 BUILD khi Safe Mode [mặc định 1.1111]: ", default="1.1111")
    try: safe_build = float(sb)
    except Exception: safe_build = 1.1111

    rar = safe_input("  ⏸️  Nghỉ sau bao nhiêu ván? (0=không) [mặc định 0]: ", default="0")
    try: rest_after = int(rar)
    except Exception: rest_after = 0

    rest_dur = 1
    if rest_after > 0:
        rdr = safe_input(f"  😴 Nghỉ bao nhiêu ván? [mặc định 1]: ", default="1")
        try: rest_dur = int(rdr)
        except Exception: rest_dur = 1

    pl = safe_input("  😴 Nghỉ bao nhiêu ván sau khi thua? [mặc định 0]: ", default="0")
    try: pause_losses = int(pl)
    except Exception: pause_losses = 0

    console.print("  [bold]Logic:[/] 1)Tỉ Phú 2)Ma Đạo 3)Hóa Thần 4)Thằng Điên 5)Ma Thần")
    alg = safe_input("  Chọn (1-5) [mặc định 1]: ", default="1")
    mapping = {"1":"TI_PHU","2":"MA_DAO","3":"HOA_THAN","4":"THANG_DIEN","5":"MA_THAN"}
    mode = mapping.get(str(alg).strip(), "TI_PHU")

    hoa_than_obs = 0
    use_hist = False
    clear_hist = False
    ma_than_min = 1; ma_than_max = 100; ma_than_random = False; ma_than_choice = "1"

    if mode == "HOA_THAN":
        obs_input = safe_input("  🔎 Quan sát bao nhiêu ván trước khi cược? [mặc định 15]: ", default="15")
        try: hoa_than_obs = int(obs_input)
        except Exception: hoa_than_obs = 15
        use_hist = safe_input("  Sử dụng lịch sử đã lưu? (y/n) [n]: ", default="n").lower().strip() == 'y'
        clear_hist = safe_input("  Xóa dữ liệu cũ? (y/n) [n]: ", default="n").lower().strip() == 'y'

    if mode == "MA_THAN":
        mn = safe_input("  Ma Thần BUILD min [1]: ", default="1")
        mx = safe_input("  Ma Thần BUILD max [100]: ", default="100")
        rr = safe_input("  Random? (y/n) [n]: ", default="n")
        ch = safe_input("  Logic phụ (1/2/3) [1]: ", default="1")
        try: ma_than_min = int(mn); ma_than_max = int(mx)
        except Exception: pass
        ma_than_random = (str(rr).lower().strip() == 'y')
        ma_than_choice = str(ch).strip()

    pt = safe_input("  🎯 Chốt lãi tại BUILD? (Enter=bỏ): ", default="")
    try:
        profit_target = float(pt) if pt.strip() else None
        stop_profit   = profit_target is not None
    except Exception:
        profit_target = None; stop_profit = False

    sl = safe_input("  🛑 Cắt lỗ tại BUILD? (Enter=bỏ): ", default="")
    try:
        stop_loss_target = float(sl) if sl.strip() else None
        stop_loss        = stop_loss_target is not None
    except Exception:
        stop_loss_target = None; stop_loss = False

    return {
        "bet_type": "custom",
        "base_bet": base_bet, "multiplier": mult,
        "win_to_safe": win_to_safe, "safe_build_amount": safe_build,
        "rest_after_rounds": rest_after, "rest_duration_rounds": rest_dur,
        "pause_after_losses": pause_losses,
        "mode": mode,
        "hoa_than_observe_count": hoa_than_obs,
        "ma_than_min": ma_than_min, "ma_than_max": ma_than_max,
        "ma_than_random": ma_than_random, "ma_than_choice": ma_than_choice,
        "profit_target": profit_target, "stop_when_profit_reached": stop_profit,
        "stop_loss_target": stop_loss_target, "stop_when_loss_reached": stop_loss,
        "use_history": use_hist, "clear_history": clear_hist,
    }

def prompt_martingale_config(label: str) -> Dict:
    """Hỏi cấu hình Bot Gấp Thếp cho 1 acc."""
    console.print(Panel.fit(f"[bold bright_magenta]🤖 BOT GẤP THẾP: {label}[/]", border_style="bright_magenta"))
    console.print("[bold cyan]━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[/]")
    console.print("[bold yellow]📌 Cơ chế:[/]")
    console.print("[dim]   Mỗi lần THUA → bet × hệ_số_nhân (nhân ngay!)[/]")
    console.print("[dim]   Mỗi lần THẮNG → trả về cược gốc[/]")
    console.print("[dim]   base_bet = số_dư / (hệ_số^(tay_thua + 1))[/]")
    console.print("[dim]   → Sau N tay thua liên tiếp thì vừa hết tiền = dừng lỗ[/]")
    console.print("[dim]   Chốt lãi: khi số dư >= 1.5 × số dư ban đầu[/]")
    console.print("[bold cyan]━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[/]")

    tay_thua = safe_input("  💔 Số tay thua liên tiếp muốn chịu? [mặc định 5]: ", default="5")
    try: min_lose = int(tay_thua)
    except Exception: min_lose = 5

    he_so = safe_input("  ✖️  Mỗi lần thua nhân lên bao nhiêu lần? [mặc định 2]: ", default="2")
    try: he_so_val = float(he_so)
    except Exception: he_so_val = 2.0

    console.print("  [bold]Logic:[/] 1)Tỉ Phú 2)Ma Đạo 3)Hóa Thần 4)Thằng Điên 5)Ma Thần")
    alg = safe_input("  Chọn (1-5) [mặc định 1]: ", default="1")
    mapping = {"1":"TI_PHU","2":"MA_DAO","3":"HOA_THAN","4":"THANG_DIEN","5":"MA_THAN"}
    mode = mapping.get(str(alg).strip(), "TI_PHU")

    hoa_than_obs = 0
    use_hist = False
    clear_hist = False
    if mode == "HOA_THAN":
        obs_input = safe_input("  🔎 Quan sát bao nhiêu ván trước khi cược? [mặc định 15]: ", default="15")
        try: hoa_than_obs = int(obs_input)
        except Exception: hoa_than_obs = 15
        use_hist = safe_input("  Sử dụng lịch sử đã lưu? (y/n) [n]: ", default="n").lower().strip() == 'y'
        clear_hist = safe_input("  Xóa dữ liệu cũ? (y/n) [n]: ", default="n").lower().strip() == 'y'

    ma_than_min = 1; ma_than_max = 100; ma_than_random = False; ma_than_choice = "1"
    if mode == "MA_THAN":
        mn = safe_input("  Ma Thần BUILD min [1]: ", default="1")
        mx = safe_input("  Ma Thần BUILD max [100]: ", default="100")
        rr = safe_input("  Random? (y/n) [n]: ", default="n")
        ch = safe_input("  Logic phụ (1/2/3) [1]: ", default="1")
        try: ma_than_min = int(mn); ma_than_max = int(mx)
        except Exception: pass
        ma_than_random = (str(rr).lower().strip() == 'y')
        ma_than_choice = str(ch).strip()

    return {
        "bet_type": "martingale_auto",
        "martingale_min_lose": min_lose,
        "martingale_he_so": he_so_val,
        "mode": mode,
        "hoa_than_observe_count": hoa_than_obs,
        "ma_than_min": ma_than_min, "ma_than_max": ma_than_max,
        "ma_than_random": ma_than_random, "ma_than_choice": ma_than_choice,
        "use_history": use_hist, "clear_history": clear_hist,
    }

def apply_config(acc: AccountState, cfg: Dict):
    # Loại cược
    bet_type = cfg.get("bet_type", "custom")
    acc.bet_type = bet_type

    if bet_type == "martingale_auto":
        # Bot Gấp Thếp
        acc.martingale_min_lose = cfg.get("martingale_min_lose", 5)
        acc.martingale_he_so    = cfg.get("martingale_he_so", 2.0)
        acc.settings["mode"]    = cfg.get("mode", "TI_PHU")
        acc.settings["ma_than_min"]    = cfg.get("ma_than_min")
        acc.settings["ma_than_max"]    = cfg.get("ma_than_max")
        acc.settings["ma_than_random"] = cfg.get("ma_than_random", False)
        acc.settings["ma_than_choice"] = cfg.get("ma_than_choice", "1")
        # Hoa Thần
        count = cfg.get("hoa_than_observe_count", 0)
        acc.hoa_than_observe_count = count
        acc.hoa_than_observed      = 0
        acc.hoa_than_observing     = count > 0
        acc.hoa_than_room_kills    = {r: 0 for r in ROOM_ORDER}
        acc.hoa_than_room_rounds   = {r: 0 for r in ROOM_ORDER}
        acc.base_bet = 1.0
        acc.multiplier = acc.martingale_he_so
        acc.current_bet = None
    else:
        # Tự chỉnh - logic cũ
        acc.base_bet             = cfg["base_bet"]
        acc.multiplier           = cfg["multiplier"]
        acc.win_to_safe          = cfg["win_to_safe"]
        acc.safe_build_amount    = cfg["safe_build_amount"]
        acc.rest_after_rounds    = cfg["rest_after_rounds"]
        acc.rest_duration_rounds = cfg["rest_duration_rounds"]
        acc.pause_after_losses   = cfg["pause_after_losses"]
        acc.settings["mode"]     = cfg["mode"]
        acc.settings["ma_than_min"]    = cfg.get("ma_than_min")
        acc.settings["ma_than_max"]    = cfg.get("ma_than_max")
        acc.settings["ma_than_random"] = cfg.get("ma_than_random", False)
        acc.settings["ma_than_choice"] = cfg.get("ma_than_choice", "1")
        acc.profit_target              = cfg["profit_target"]
        acc.stop_when_profit_reached   = cfg["stop_when_profit_reached"]
        acc.stop_loss_target           = cfg["stop_loss_target"]
        acc.stop_when_loss_reached     = cfg["stop_when_loss_reached"]

    # Xử lý lịch sử cho Hóa Thần
    if acc.settings.get("mode") == "HOA_THAN":
        use_history = cfg.get("use_history", False)
        clear_history = cfg.get("clear_history", False)
        if clear_history:
            HistoryManager.clear_history(acc.user_id)
            acc.history = []
            acc.hoa_than_observed = 0
            acc.hoa_than_observing = True
            for rid in ROOM_ORDER:
                acc.room_stats[rid] = {"kills": 0, "survives": 0, "last_kill_round": None,
                                       "last_players": 0, "last_bet": 0, "killer_count": 0,
                                       "win_rate": 0.0, "build": 0}
        elif use_history:
            acc.history = HistoryManager.load_history(acc.user_id)
            acc.hoa_than_observed = len(acc.history)
            if acc.hoa_than_observed >= acc.hoa_than_observe_count:
                acc.hoa_than_observing = False
            else:
                acc.hoa_than_observing = True
        else:
            acc.hoa_than_observed = 0
            acc.hoa_than_observing = True

# ═══════════════════════════════════════════════════════════════
#  LINK MANAGER UI
# ═══════════════════════════════════════════════════════════════
def link_manager_ui() -> List[Tuple[int, str]]:
    """Trả về list (user_id, secret_key) đã chọn."""
    console.print(Panel.fit("[bold bright_cyan]🔑 QUẢN LÝ LINK / TÀI KHOẢN[/]", border_style="bright_cyan"))
    links = load_links()
    selected = []

    while True:
        console.print("\n[bold]📋 Links đã lưu:[/]")
        if not links:
            console.print("[dim]  Chưa có link nào.[/]")
        else:
            for idx, l in enumerate(links, 1):
                uid, _ = parse_user_from_link(l)
                console.print(f"  [bold cyan]{idx})[/] acc{uid}: {l[:60]}{'...' if len(l)>60 else ''}")

        console.print("\n[bold]Chọn:[/] [1] Dùng link đã lưu  [2] Thêm link mới  [3] Xóa link  [4] Dán link tạm  [0] Xong")
        choice = safe_input("Lựa chọn: ", default="0")

        if str(choice).strip() == "1":
            if not links:
                console.print("[red]Không có link.[/]"); continue
            sel = safe_input("Nhập số thứ tự (phân cách bằng dấu phẩy, vd: 1,2,3): ", default="")
            if not sel:
                continue
            for s in sel.split(","):
                try:
                    i = int(s.strip()) - 1
                    uid, sk = parse_user_from_link(links[i])
                    if uid and sk:
                        selected.append((uid, sk))
                        console.print(f"  [green]✅ Đã chọn acc{uid}[/]")
                    else:
                        console.print(f"  [red]Link {i+1} không hợp lệ.[/]")
                except Exception:
                    console.print(f"  [red]Số {s} không hợp lệ.[/]")

        elif str(choice).strip() == "2":
            link = safe_input("Dán link mới: ", default=None)
            if not link: continue
            uid, sk = parse_user_from_link(link)
            if uid and sk:
                add_link(link); links = load_links()
                console.print(f"[green]✅ Đã lưu link acc{uid}.[/]")
            else:
                console.print("[red]❌ Link không hợp lệ.[/]")

        elif str(choice).strip() == "3":
            if not links: console.print("[red]Không có link.[/]"); continue
            sel = safe_input("Số thứ tự cần xóa: ", default=None)
            try:
                i = int(sel) - 1
                if delete_link(i):
                    console.print("[green]✅ Đã xóa.[/]"); links = load_links()
                else:
                    console.print("[red]Xóa thất bại.[/]")
            except Exception:
                console.print("[red]Không hợp lệ.[/]")

        elif str(choice).strip() == "4":
            link = safe_input("Dán link (không lưu): ", default=None)
            if not link: continue
            uid, sk = parse_user_from_link(link)
            if uid and sk:
                selected.append((uid, sk))
                console.print(f"[green]✅ Đã thêm tạm acc{uid}[/]")
            else:
                console.print("[red]❌ Link không hợp lệ.[/]")

        elif str(choice).strip() == "0":
            if selected:
                break
            else:
                console.print("[red]Chưa chọn tài khoản nào![/]")

    return selected

# ═══════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════
def main():
    # ── Bước 1: Nhập số lượng acc ──────────────────────────
    console.print(Panel.fit("[bold bright_yellow]🚀 MULTI-THREAD SETUP[/]", border_style="bright_yellow"))
    n_acc_str = safe_input("[bold]Nhập số lượng tài khoản cần chạy: [/]", default="1")
    try:
        n_acc = int(n_acc_str)
        if n_acc < 1: raise ValueError
    except Exception:
        n_acc = 1
    console.print(f"[green]✅ Sẽ chạy [bold]{n_acc}[/] tài khoản đa luồng.[/]")

    # ── Bước 2: Nhập link / chọn acc ───────────────────────
    acc_creds: List[Tuple[int, str]] = []
    remaining = n_acc
    while len(acc_creds) < n_acc:
        console.print(f"\n[bold yellow]Còn cần thêm {remaining} tài khoản nữa...[/]")
        new_creds = link_manager_ui()
        acc_creds.extend(new_creds)
        # Bỏ trùng
        seen = set()
        acc_creds = [(uid, sk) for uid, sk in acc_creds if uid not in seen and not seen.add(uid)]
        remaining = n_acc - len(acc_creds)
        if len(acc_creds) >= n_acc:
            break
        if remaining > 0:
            cont = safe_input(f"[yellow]Mới có {len(acc_creds)}/{n_acc} acc. Tiếp tục thêm? (y/n): [/]", default="y")
            if str(cont).lower().strip() != "y":
                break

    acc_creds = acc_creds[:n_acc]
    console.print(f"\n[bold green]✅ Đã chọn {len(acc_creds)} tài khoản:[/]")
    for uid, _ in acc_creds:
        console.print(f"  → [bold cyan]acc{uid}[/]")

    # ── Bước 3: Cấu hình chung hay riêng ───────────────────
    console.print(Rule("[bold magenta]⚙️  CẤU HÌNH[/]"))
    console.print("[bold]1)[/] [bright_green]Cấu hình CHUNG[/] — nhập 1 lần, áp dụng cho tất cả")
    console.print("[bold]2)[/] [bright_cyan]Cấu hình RIÊNG[/] — nhập riêng cho từng tài khoản")
    cfg_choice = safe_input("Chọn (1/2) [mặc định 1]: ", default="1")

    # ── Bước 4: Chọn loại cược ─────────────────────────────
    console.print(Rule("[bold bright_magenta]🎯 CHỌN LOẠI CƯỢC[/]"))
    console.print("[bold]1)[/] [bright_green]✏️ Tự chỉnh[/] — chức năng như cũ (tự set base bet, nhân, safe mode...)")
    console.print("[bold]2)[/] [bright_magenta]🤖 Bot Setting Gấp Thếp[/] — mỗi thua × hệ số ngay, giữ khi thắng, chốt lãi 1.5× số dư")
    bet_type_choice = safe_input("Chọn loại cược (1/2) [mặc định 1]: ", default="1")

    accounts: List[AccountState] = []

    if str(cfg_choice).strip() == "2":
        # Cấu hình riêng từng acc
        for uid, sk in acc_creds:
            label = f"acc{uid}"
            if str(bet_type_choice).strip() == "2":
                cfg = prompt_martingale_config(label)
            else:
                cfg = prompt_one_config(label)
            acc = AccountState(uid, sk, label)
            apply_config(acc, cfg)
            accounts.append(acc)
    else:
        # Cấu hình chung 1 lần
        if str(bet_type_choice).strip() == "2":
            cfg = prompt_martingale_config("TẤT CẢ TÀI KHOẢN")
        else:
            cfg = prompt_one_config("TẤT CẢ TÀI KHOẢN")
        for uid, sk in acc_creds:
            label = f"acc{uid}"
            acc   = AccountState(uid, sk, label)
            apply_config(acc, cfg)
            accounts.append(acc)

    # ── Bước 5: Khởi động tất cả ──────────────────────────
    console.print(Rule("[bold bright_green]🚀 KHỞI ĐỘNG ĐA LUỒNG[/]"))
    safe_input("[bold bright_green]💯 Nhấn ENTER để bắt đầu chạy tất cả! [/]", default="GO")

    # ── XÓA SẠCH MÀN HÌNH — chỉ còn bảng console chạy tool ──
    console.print("\033[2J\033[H", end="")

    for acc in accounts:
        acc.start()
        time.sleep(0.3)

    time.sleep(1.5)   # chờ kết nối

    # ── Bước 6: Live Dashboard ─────────────────────────────
    def build_live():
        with _rainbow_lock:
            rc = _rainbow_color
        rows = []
        # Global summary panel
        rows.append(build_global_panel(accounts))
        rows.append(Rule(f"[{rc}]{'═'*60}[/{rc}]"))
        # Mỗi acc chiếm 1 panel
        row_buf = []
        for acc in accounts:
            row_buf.append(build_acc_panel(acc))
            if len(row_buf) == 3:   # 3 cột
                t = Table.grid(expand=True)
                for _ in row_buf: t.add_column(ratio=1)
                t.add_row(*row_buf)
                rows.append(t)
                row_buf = []
        if row_buf:
            t = Table.grid(expand=True)
            for _ in row_buf: t.add_column(ratio=1)
            t.add_row(*row_buf)
            rows.append(t)
        return Group(*rows)

    all_stopped = lambda: all(a.stop_flag for a in accounts)

    with Live(build_live(), refresh_per_second=2, console=console,
              screen=True, transient=False) as live:
        try:
            while not all_stopped():
                live.update(build_live())
                time.sleep(0.5)
            console.print("[bold bright_yellow]⏹️  Tất cả tài khoản đã dừng.[/]")
        except KeyboardInterrupt:
            console.print("[bold yellow]👋 Thoát bởi người dùng.[/]")
            for acc in accounts:
                acc.stop_flag = True

if __name__ == "__main__":
    main()
