#!/usr/bin/env python3

# -*- coding: utf-8 -*-

"""

KING OF SPEED - BOT V2 (OPTIMIZED MULTI-ACCOUNT)

Logic 2: Thu thập dữ liệu kết quả từng kỳ (thứ hạng, prop VĐV)

Logic 1: Phân tích dữ liệu đó để dự đoán winner/not_winner

Đặc điểm: Hỗ trợ nhiều tài khoản, cấu hình cược thường & gấp thếp, đặt lệnh 5 giây cuối.

"""



import random

import requests

import sys

import os

import time

import threading

import hashlib

import hmac

import secrets

import json

import base64

import traceback

import io

import inspect

import math

import statistics

import collections

import itertools

import datetime

import decimal

import importlib

import subprocess

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional, Dict, Any, Tuple, List, Union

from urllib.parse import urlencode, urlparse, urlunparse, parse_qsl

from colorama import init, Fore, Back, Style



init(autoreset=True)



# ============================================================================

# PHẦN 0: TIỆN ÍCH HIỂN THỊ

# ============================================================================



def prints(r, g, b, text="", end="\n"):

    print(f"\033[38;2;{r};{g};{b}m{text}\033[0m", end=end)



NV_NAME = {

    1: 'Bậc thầy tấn công',

    2: 'Quyền sắt',

    3: 'Thợ lặn sâu',

    4: 'Cơn lốc sân cỏ',

    5: 'Hiệp sĩ phi nhanh',

    6: 'Vua home run'

}



PROP_NAME = {

    'speed_up': '⚡ Tăng tốc',

    'slow_down': '🐢 Làm chậm',

    None: '➖ Bình thường'

}



def display_rank_table(athlete_rank: list, athlete_data: dict):

    """Hiển thị bảng xếp hạng VĐV đẹp mắt"""

    prints(255, 215, 0, "─" * 60)

    prints(255, 215, 0, f"{'Hạng':<6}{'VĐV':<6}{'Tên':<26}{'Prop':<18}{'Giây'}")

    prints(255, 215, 0, "─" * 60)



    for rank, nv_id in enumerate(athlete_rank, 1):

        nv_str = str(nv_id)

        data = athlete_data.get(nv_str, {})

        prop = data.get('prop') or {}

        prop_type = prop.get('type') if prop else None

        prop_ratio = prop.get('ratio') if prop else None

        seconds = data.get('seconds', [])

        total_sec = sum(seconds)



        prop_display = PROP_NAME.get(prop_type, '➖ Bình thường')

        if prop_ratio:

            prop_display += f" x{prop_ratio}"



        if rank == 1:

            r, g, b = 255, 215, 0   

        elif rank == 2:

            r, g, b = 192, 192, 192 

        elif rank == 3:

            r, g, b = 205, 127, 50  

        elif prop_type == 'slow_down':

            r, g, b = 255, 80, 80   

        elif prop_type == 'speed_up':

            r, g, b = 80, 255, 120  

        else:

            r, g, b = 200, 200, 200



        name = NV_NAME.get(nv_id, f"VĐV {nv_id}")

        prints(r, g, b, f"  #{rank:<4}{nv_id:<6}{name:<26}{prop_display:<18}{total_sec:.1f}s")



    prints(255, 215, 0, "─" * 60)



# ============================================================================

# PHẦN 1: THU THẬP & LƯU TRỮ DỮ LIỆU

# ============================================================================



DATA_FILE = 'ks_data.json'



def load_data() -> dict:

    if os.path.exists(DATA_FILE):

        try:

            with open(DATA_FILE, 'r', encoding='utf-8') as f:

                return json.load(f)

        except:

            pass

    return {

        'history': [],          

        'nv_stats': {           

            str(i): {

                'win_count': 0,

                'total_count': 0,

                'rank_sum': 0,

                'speed_up_count': 0,

                'slow_down_count': 0,

                'win_after_speed_up': 0,

                'win_after_slow_down': 0,

                'rank_history': [],     

                'prop_history': [],     

            } for i in range(1, 7)

        },

        'sequence': [],         

        'total_rounds': 0

    }



def save_data(data: dict):

    try:

        with open(DATA_FILE, 'w', encoding='utf-8') as f:

            json.dump(data, f, ensure_ascii=False, indent=2)

    except Exception as e:

        prints(255, 100, 0, f"Lỗi lưu dữ liệu: {e}")



def collect_result(data: dict, issue_id, athlete_rank: list, athlete_data: dict):

    if not athlete_rank:

        return

    

    if any(r.get('issue_id') == issue_id for r in data['history']):

        return



    winner = athlete_rank[0]

    round_info = {

        'issue_id': issue_id,

        'rank': athlete_rank,       

        'winner': winner,

        'nv_detail': {}

    }



    for rank_pos, nv_id in enumerate(athlete_rank, 1):

        nv_str = str(nv_id)

        nv_data = athlete_data.get(str(nv_id), {})

        prop = nv_data.get('prop') or {}

        prop_type = prop.get('type') if prop else None

        prop_ratio = prop.get('ratio') if prop else None



        round_info['nv_detail'][nv_str] = {

            'rank': rank_pos,

            'prop': prop_type,

            'prop_ratio': prop_ratio,

            'seconds': nv_data.get('seconds', [])

        }



        stats = data['nv_stats'][nv_str]

        stats['total_count'] += 1

        stats['rank_sum'] += rank_pos

        stats['rank_history'].append(rank_pos)

        stats['prop_history'].append(prop_type)



        if prop_type == 'speed_up':

            stats['speed_up_count'] += 1

            if rank_pos == 1:

                stats['win_after_speed_up'] += 1

        elif prop_type == 'slow_down':

            stats['slow_down_count'] += 1

            if rank_pos == 1:

                stats['win_after_slow_down'] += 1



        if rank_pos == 1:

            stats['win_count'] += 1



        if len(stats['rank_history']) > 200:

            stats['rank_history'] = stats['rank_history'][-100:]

        if len(stats['prop_history']) > 200:

            stats['prop_history'] = stats['prop_history'][-100:]



    data['history'].append(round_info)

    data['sequence'].append(winner)



    if len(data['history']) > 500:

        data['history'] = data['history'][-300:]

    if len(data['sequence']) > 500:

        data['sequence'] = data['sequence'][-300:]



    data['total_rounds'] += 1

    save_data(data)



# ============================================================================

# PHẦN 2: PHÂN TÍCH & DỰ ĐOÁN (LOGIC 1)

# ============================================================================



def analyze_and_predict(data: dict, So_nv: int, type_bet: str) -> list:

    if data['total_rounds'] < 5:

        return random.sample(range(1, 7), min(So_nv, 6))



    scores = {}  



    for nv_id in range(1, 7):

        nv_str = str(nv_id)

        stats = data['nv_stats'][nv_str]

        total = stats['total_count']

        if total == 0:

            scores[nv_id] = 0.5

            continue



        win_rate = stats['win_count'] / total

        avg_rank = stats['rank_sum'] / total

        rank_score = (7 - avg_rank) / 6  



        recent_ranks = stats['rank_history'][-20:]

        if recent_ranks:

            recent_avg = statistics.mean(recent_ranks)

            recent_score = (7 - recent_avg) / 6

        else:

            recent_score = rank_score



        recent_props = stats['prop_history'][-10:]

        prop_score = 0.5

        if recent_props:

            last_prop = recent_props[-1]

            slow_down_count = recent_props.count('slow_down')



            if last_prop == 'speed_up':

                prop_score = 0.7  

            elif last_prop == 'slow_down':

                prop_score = 0.3  

            else:

                prop_score = 0.5



            if slow_down_count >= 3:

                prop_score += 0.1



        pattern_score = _pattern_score(data['sequence'], nv_id)



        combined = (

            win_rate       * 0.30 +

            rank_score     * 0.20 +

            recent_score   * 0.25 +

            prop_score     * 0.15 +

            pattern_score  * 0.10

        )

        scores[nv_id] = combined



    sorted_nv = sorted(scores.items(), key=lambda x: x[1], reverse=True)



    if type_bet == 'winner':

        chosen = [nv_id for nv_id, _ in sorted_nv[:So_nv]]

    else:

        chosen = [nv_id for nv_id, _ in sorted_nv[-So_nv:]]



    return chosen



def _pattern_score(sequence: list, nv_id: int) -> float:

    if len(sequence) < 4:

        return 0.5



    recent = sequence[-30:]

    freq = recent.count(nv_id)

    freq_rate = freq / len(recent)

    inverse_score = 1 - freq_rate



    pattern_boost = 0

    if len(sequence) >= 3:

        last2 = tuple(sequence[-2:])

        count_after = 0

        count_total = 0

        for i in range(len(sequence) - 3):

            if tuple(sequence[i:i+2]) == last2:

                count_total += 1

                if sequence[i+2] == nv_id:

                    count_after += 1

        if count_total > 0:

            pattern_boost = (count_after / count_total) * 0.3



    return min(1.0, inverse_score * 0.7 + pattern_boost)



def display_analysis_summary(data: dict):

    if data['total_rounds'] < 1:

        prints(255, 165, 0, "Chưa có dữ liệu phân tích.")

        return



    prints(0, 255, 255, "=" * 60)

    prints(0, 255, 255, f"  PHÂN TÍCH {data['total_rounds']} KỲ ĐÃ THU THẬP")

    prints(0, 255, 255, "=" * 60)

    prints(255, 215, 0, f"{'VĐV':<6}{'Tên':<26}{'Thắng':<8}{'T.Lệ':<8}{'Hạng TB':<10}{'SpeedUp':<10}SlowDown")

    prints(255, 215, 0, "─" * 70)



    for nv_id in range(1, 7):

        nv_str = str(nv_id)

        s = data['nv_stats'][nv_str]

        total = s['total_count']

        if total == 0:

            continue

        win_rate = s['win_count'] / total * 100

        avg_rank = s['rank_sum'] / total

        name = NV_NAME.get(nv_id, f"VĐV {nv_id}")



        if win_rate >= 20:

            r, g, b = 0, 255, 120

        elif win_rate >= 14:

            r, g, b = 255, 215, 0

        else:

            r, g, b = 200, 100, 100



        prints(r, g, b, f"  {nv_id:<6}{name:<26}{s['win_count']:<8}{win_rate:<7.1f}%{avg_rank:<10.2f}{s['speed_up_count']:<10}{s['slow_down_count']}")



    if data['sequence']:

        recent_seq = data['sequence'][-100:]

        seq_str = ' → '.join([f"{x}({NV_NAME.get(x,'?')[:6]})" for x in recent_seq])

        prints(0, 200, 255, f"\nChuỗi 15 kỳ gần nhất:")

        prints(255, 255, 255, seq_str)



    prints(0, 255, 255, "=" * 60)



# ============================================================================

# PHẦN 3: HTTP & BẢO MẬT

# ============================================================================



class SecurityMonitor:

    def __init__(self):

        self._suspicious_patterns = [

            'hook', 'inject', 'monkey', 'patch', 'frida',

            'mitmproxy', 'burp', 'intercept', 'proxy', 'debug',

            'trace', 'mitm', 'charles', 'fiddler'

        ]

        self._baseline_modules = set(sys.modules.keys())

        self._check_count = 0



    def check_environment(self):

        if sys.gettrace() is not None:

            return False, "Debugger detected"

        suspicious_vars = [

            'PYCHARM_HOSTED', 'VSCODE_CWD', 'DEBUGPY_PROCESS_ID',

            'PYTHONBREAKPOINT', 'PYTHONINSPECT'

        ]

        for var in suspicious_vars:

            if os.environ.get(var):

                return False, f"Suspicious env: {var}"

        self._check_count += 1

        if self._check_count % 10 == 0:

            current_modules = set(sys.modules.keys())

            new_modules = current_modules - self._baseline_modules

            for mod_name in new_modules:

                for pattern in self._suspicious_patterns:

                    if pattern in mod_name.lower():

                        return False, f"Suspicious module: {mod_name}"

        return True, "OK"



class CryptoEngine:

    def __init__(self, key=None):

        self._key = key or secrets.token_bytes(32)



    def generate_signature(self, *components):

        timestamp = int(time.time() * 1000)

        nonce = secrets.token_hex(16)

        message = "|".join(str(c) for c in components) + f"|{timestamp}|{nonce}"

        signature = hmac.new(self._key, message.encode('utf-8'), hashlib.sha256).hexdigest()

        return {'signature': signature, 'timestamp': timestamp, 'nonce': nonce}



class SecureRequestEngine:

    def __init__(self):

        self._crypto = CryptoEngine()

        self._monitor = SecurityMonitor()

        self._lock = threading.Lock()

        self._initialized = False



    def initialize(self):

        with self._lock:

            if self._initialized:

                return True

            try:

                import pycurl

                import certifi

                self.pycurl = pycurl

                self.certifi = certifi

                self._initialized = True

                return True

            except Exception as e:

                prints(255, 0, 0, f'[!] PyCURL init failed: {e}')

                return False



    def execute_request(self, config):

        ok, reason = self._monitor.check_environment()

        if not ok:

            print(f"\n[!!!] SECURITY BREACH: {reason}", file=sys.stderr)

            os._exit(1)



        if not self._initialized:

            if not self.initialize():

                return {"error": "Failed to initialize PyCURL", "status": 0, "body": b''}



        url = config.get('url', '')

        method = config.get('method', 'GET').upper()

        headers = config.get('headers') or {}

        cookies = config.get('cookies')

        params = config.get('params')

        data = config.get('data')

        json_body = config.get('json')

        proxy = config.get('proxy')

        timeout = config.get('timeout', 15)

        verify = config.get('verify', True)



        if params:

            parsed = urlparse(url)

            query = dict(parse_qsl(parsed.query))

            query.update(params)

            url = urlunparse((

                parsed.scheme, parsed.netloc, parsed.path,

                parsed.params, urlencode(query, doseq=True), parsed.fragment

            ))



        body_bytes = None

        if json_body is not None:

            body_bytes = json.dumps(json_body).encode('utf-8')

        elif data:

            if isinstance(data, dict):

                body_bytes = urlencode(data, doseq=True).encode('utf-8')

            elif isinstance(data, str):

                body_bytes = data.encode('utf-8')

            elif isinstance(data, (bytes, bytearray)):

                body_bytes = bytes(data)



        header_list = []

        for k, v in headers.items():

            header_list.append(f"{k}: {v}")



        if cookies:

            cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items()) if isinstance(cookies, dict) else str(cookies)

            header_list.append(f"Cookie: {cookie_str}")



        if body_bytes and not any('content-type' in h.lower() for h in header_list):

            if json_body is not None:

                header_list.append("Content-Type: application/json")

            elif isinstance(data, dict):

                header_list.append("Content-Type: application/x-www-form-urlencoded")



        buf = io.BytesIO()

        header_buf = io.BytesIO()

        c = self.pycurl.Curl()



        try:

            c.setopt(self.pycurl.URL, url)

            c.setopt(self.pycurl.WRITEFUNCTION, buf.write)

            c.setopt(self.pycurl.HEADERFUNCTION, header_buf.write)

            c.setopt(self.pycurl.TIMEOUT, int(timeout))

            c.setopt(self.pycurl.CONNECTTIMEOUT, int(timeout // 2))

            c.setopt(self.pycurl.FOLLOWLOCATION, 1)

            c.setopt(self.pycurl.MAXREDIRS, 5)

            c.setopt(self.pycurl.NOSIGNAL, 1)



            if verify:

                try:

                    c.setopt(self.pycurl.CAINFO, self.certifi.where())

                except:

                    c.setopt(self.pycurl.SSL_VERIFYPEER, 0)

            else:

                c.setopt(self.pycurl.SSL_VERIFYPEER, 0)

                c.setopt(self.pycurl.SSL_VERIFYHOST, 0)



            if proxy:

                c.setopt(self.pycurl.PROXY, proxy)



            if method == 'GET':

                c.setopt(self.pycurl.HTTPGET, 1)

            elif method == 'POST':

                c.setopt(self.pycurl.POST, 1)

                if body_bytes:

                    c.setopt(self.pycurl.POSTFIELDS, body_bytes)

            else:

                c.setopt(self.pycurl.CUSTOMREQUEST, method)

                if body_bytes:

                    c.setopt(self.pycurl.POSTFIELDS, body_bytes)



            if header_list:

                c.setopt(self.pycurl.HTTPHEADER, header_list)



            c.perform()

            return {

                'status': c.getinfo(self.pycurl.RESPONSE_CODE),

                'body': buf.getvalue(),

                'headers': header_buf.getvalue().decode('utf-8', errors='ignore'),

                'url': c.getinfo(self.pycurl.EFFECTIVE_URL),

                'error': None

            }

        except Exception as e:

            return {'status': 0, 'body': b'', 'headers': '', 'url': url, 'error': str(e)}

        finally:

            c.close()

            buf.close()

            header_buf.close()



class SecureHTTP:

    _instance = None

    _lock = threading.Lock()



    def __new__(cls):

        if cls._instance is None:

            with cls._lock:

                if cls._instance is None:

                    cls._instance = super().__new__(cls)

                    cls._instance._engine = SecureRequestEngine()

        return cls._instance



    def request(self, url, method='GET', **kwargs):

        return self._engine.execute_request({'url': url, 'method': method, **kwargs})



    def get(self, url, **kwargs):

        return self.request(url, 'GET', **kwargs)



    def post(self, url, **kwargs):

        return self.request(url, 'POST', **kwargs)



def check_and_install_deps():

    needed = {'pycurl': 'pycurl', 'certifi': 'certifi', 'colorama': 'colorama'}

    for mod, pkg in needed.items():

        try:

            importlib.import_module(mod)

        except ImportError:

            prints(255, 255, 0, f"[*] Đang cài {pkg}...")

            try:

                subprocess.check_call([sys.executable, "-m", "pip", "install", pkg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            except Exception as e:

                prints(255, 0, 0, f"[!] Lỗi cài {pkg}: {e}")

                return False

    return True



# ============================================================================

# PHẦN 4: API CALLS

# ============================================================================



def api_home(headers, Coin):

    res = http.get('https://api.sprintrun.win/sprint/home', params={'asset': Coin}, headers=headers)

    if res.get('status') != 200: return None

    try: return json.loads(res['body'].decode('utf-8', errors='ignore'))

    except: return None



def api_issue_result(headers, issue_id, Coin):

    try:

        res = http.get('https://api.sprintrun.win/sprint/issue_result', params={'issue': str(issue_id), 'asset': Coin}, headers=headers)

        if res.get('status') != 200: return None

        data = json.loads(res['body'].decode('utf-8'))

        if data.get('code') != 0: return None

        d = data.get('data', {})

        if d.get('athlete_rank'): return d

        return None

    except: return None



def api_bet(headers, issue_id, nv_id, Coin, bet_amount, type_bet):

    try:

        json_data = {'issue_id': int(issue_id), 'bet_group': type_bet, 'asset_type': Coin, 'athlete_id': nv_id, 'bet_amount': bet_amount}

        res = http.post('https://api.sprintrun.win/sprint/bet', headers=headers, json=json_data)

        if res.get('status') != 200: return False

        resp = json.loads(res['body'].decode('utf-8'))

        return resp.get('code') == 0 and resp.get('msg') == 'ok'

    except: return False



def api_user_asset(headers):

    try:

        json_data = {'user_id': int(headers['user-id']), 'source': 'home'}

        res = http.post('https://wallet.3games.io/api/wallet/user_asset', headers=headers, json=json_data)

        if res.get('status') != 200: return None

        ua = json.loads(res['body'].decode('utf-8'))['data']['user_asset']

        return {'USDT': ua['USDT'], 'WORLD': ua['WORLD'], 'BUILD': ua['BUILD']}

    except: return None



# ============================================================================

# PHẦN 5: LUỒNG CHÍNH VÀ ĐẶT CƯỢC MULTI-ACCOUNT 5S CUỐI

# ============================================================================



def _process_and_collect(data: dict, issue_id, result: dict):

    if result:

        athlete_rank = result.get('athlete_rank', [])

        athlete_data = result.get('athlete_data', {})

        collect_result(data, issue_id, athlete_rank, athlete_data)



def wait_for_result(headers, Coin, issue_id, timeout=60):

    deadline = time.time() + timeout

    while time.time() < deadline:

        result = api_issue_result(headers, issue_id, Coin)

        if result: return result

        time.sleep(2)

    return None



def play_round(accounts_list, Coin, data, accounts_history, he_so, bet_amount0, type_bet, So_nv, mode_cuoc, so_tay_thua):

    prints(255, 165, 0, "⚡ Đang theo dõi và chờ đến 5 giây cuối cùng để đặt cược...")

    

    first_headers = accounts_list[0]['headers']

    last_checked_issue = None

    

    while True:

        res = api_home(first_headers, Coin)

        if not res or 'data' not in res:

            time.sleep(1)

            continue



        issue_id = res['data']['issue_id']

        expire = int(res['data'].get('expire_seconds', 999))



        if last_checked_issue and issue_id != last_checked_issue:

            old_result = api_issue_result(first_headers, last_checked_issue, Coin)

            if old_result:

                _process_and_collect(data, last_checked_issue, old_result)



        last_checked_issue = issue_id



        if 1 <= expire <= 5:

            prints(0, 255, 120, f"\n⏰ Thời gian chuẩn xác! Kỳ #{issue_id} còn {expire}s. Tiến hành phân tích...")

            break

        

        prints(255, 255, 0, f"Kỳ #{issue_id} còn {expire}s... Chờ đến 5s cuối   ", end='\r')

        time.sleep(0.001)



    chosen = analyze_and_predict(data, So_nv, type_bet)

    print()

    prints(0, 255, 255, f"Kỳ #{issue_id} | Điểm đặt lệnh ở {expire}s cuối")

    prints(0, 200, 255, f"Dự đoán {type_bet.upper()}: {chosen}")



    round_bets = {}

    round_bets_lock = threading.Lock()



    def _place_bets_for_account(acc):

        user_id = acc['user_id']

        headers = acc['headers']

        history = accounts_history[user_id]



        asset = api_user_asset(headers)

        balance = asset[Coin] if asset else 0.0



        if mode_cuoc == 'thuong':

            current_bet_amount0 = bet_amount0

            if history['bet_history'] and not history['bet_history'][0].get('kq', True):

                current_bet_amount0 = history['bet_history'][0]['my_total_bet'] * he_so

        else:

            # Gấp thếp logic mới: số dư : (hệ số nhân + 1) : số tay thua muốn chịu

            base_bet = balance / (he_so + 1) / so_tay_thua

            if history['bet_history'] and not history['bet_history'][0].get('kq', True):

                current_bet_amount0 = history['bet_history'][0]['my_total_bet'] * he_so

            else:

                current_bet_amount0 = base_bet



        bet_amount_per_nv = current_bet_amount0 / len(chosen) if chosen else current_bet_amount0



        prints(0, 255, 238, f"👤 TK {user_id} | Số dư: {balance:.4f} {Coin} | Tính toán cược ván này: {current_bet_amount0:.4f}")



        success_count = 0

        # Đặt cược từng VĐV song song để giảm thời gian chờ trong 1 tài khoản

        with ThreadPoolExecutor(max_workers=max(1, len(chosen))) as nv_executor:

            futures = {

                nv_executor.submit(api_bet, headers, issue_id, nv_id, Coin, bet_amount_per_nv, type_bet): nv_id

                for nv_id in chosen

            }

            for future in as_completed(futures):

                nv_id = futures[future]

                try:

                    ok = future.result()

                except Exception:

                    ok = False

                if ok:

                    prints(0, 255, 0, f"  ✓ [{user_id}] Đặt thành công VĐV {nv_id}")

                    success_count += 1

                else:

                    prints(255, 0, 0, f"  ✗ [{user_id}] Đặt thất bại VĐV {nv_id}")



        if success_count > 0:

            with round_bets_lock:

                round_bets[user_id] = {

                    'my_total_bet': bet_amount_per_nv * success_count,

                    'success_count': success_count,

                    'headers': headers

                }



    # Đặt cược cho tất cả tài khoản song song (thay vì tuần tự) để tăng tốc đặt lệnh khi chạy nhiều acc

    with ThreadPoolExecutor(max_workers=max(1, len(accounts_list))) as acc_executor:

        acc_futures = [acc_executor.submit(_place_bets_for_account, acc) for acc in accounts_list]

        for f in as_completed(acc_futures):

            try:

                f.result()

            except Exception as e:

                prints(255, 0, 0, f"Lỗi đặt cược cho 1 tài khoản: {e}")

    if not round_bets:

        prints(255, 0, 0, "Không đặt thành công lệnh nào phiên này cho tất cả tài khoản.")

        return None



    prints(255, 165, 0, "Đang chờ tính toán kết quả từ máy chủ...")

    time.sleep(6)

    result = wait_for_result(first_headers, Coin, issue_id)



    if not result:

        prints(255, 0, 0, "Không phản hồi kết quả phiên!")

        return None



    athlete_rank = result['athlete_rank']

    athlete_data = result.get('athlete_data', {})

    winner = athlete_rank[0]



    prints(255, 215, 0, f"\nKẾT QUẢ KỲ #{issue_id}:")

    display_rank_table(athlete_rank, athlete_data)



    kq = winner in chosen if type_bet == 'winner' else winner not in chosen

    

    for user_id, b_info in round_bets.items():

        history = accounts_history[user_id]

        stats = history['stats']

        my_total_bet = b_info['my_total_bet']

        

        acc_result = api_issue_result(b_info['headers'], issue_id, Coin)

        my_total_award = 0.0

        if acc_result:

            my_total_award = acc_result.get('my_total_award', 0) if kq else 0.0

        else:

            my_total_award = result.get('my_total_award', 0) if kq else 0.0



        if kq:

            prints(0, 255, 0, f"✓ TK [{user_id}] THẮNG! Đặt: {my_total_bet:.4f} | Nhận: {my_total_award:.4f}")

            stats['win'] += 1

            stats['win_streak'] += 1

            stats['lose_streak'] = 0

        else:

            prints(255, 0, 0, f"✗ TK [{user_id}] THUA! Đặt: {my_total_bet:.4f} | Mất hoàn toàn")

            stats['lose'] += 1

            stats['lose_streak'] += 1

            stats['win_streak'] = 0

            

        stats['earn'] += (-my_total_bet + my_total_award)

        

        history['bet_history'].insert(0, {

            'issue_id': issue_id, 'winner': winner, 'bot_chon': chosen, 'kq': kq,

            'my_total_bet': my_total_bet, 'my_total_award': my_total_award, 'athlete_rank': athlete_rank

        })



    _process_and_collect(data, issue_id, result)

    return True



# ============================================================================

# PHẦN 6: MENU & ĐIỀU HƯỚNG CHƯƠNG TRÌNH

# ============================================================================



def banner():

    print(Fore.CYAN + "╔══════════════════════════════════════════════════════╗")

    print(Fore.CYAN + "║          KING OF SPEED - BOT V2 MULTI-ACCOUNT        ║")

    print(Fore.CYAN + "║   Đặc biệt: Phân tích & Đặt cược ở 5 giây cuối cùng  ║")

    print(Fore.CYAN + "╚══════════════════════════════════════════════════════╝")

    prints(255, 215, 0, "  Zalo: 0936353069\n")



def cauhinh():

    if os.path.exists('cauhinhacc.txt'):

        prints(255, 255, 0, 'Sử dụng lại tài khoản cũ đã lưu? (y/n): ', end='')

        if input().strip().lower() != 'n': pass

        else: _nhap_acc()

    else: _nhap_acc()



    if os.path.exists('lc-configch.txt'):

        prints(255, 255, 0, 'Sử dụng lại cấu hình game cũ đã lưu? (y/n): ', end='')

        if input().strip().lower() != 'n': return

    _nhap_config()



def _nhap_acc():

    prints(218, 255, 125, "\n📋 Nhập danh sách link URL Game (Ấn Enter trống để dừng nhập): ")

    accounts = []

    while True:

        prints(218, 255, 125, f"Nhập URL Game tài khoản #{len(accounts) + 1}: ", end='')

        link = input().strip()

        if not link:

            if accounts: break

            else:

                prints(255, 0, 0, "Bạn chưa nhập tài khoản nào!")

                continue

        try:

            user_id = link.split('&')[0].split('?userId=')[1]

            user_secretkey = link.split('&')[1].split('secretKey=')[1]

            accounts.append({'user-id': user_id, 'user-secret-key': user_secretkey})

            prints(0, 255, 0, f'✓ Đã ghi nhận tài khoản: {user_id}')

        except Exception as e:

            prints(255, 0, 0, f'Lỗi phân tích URL: {e}')

            

    with open('cauhinhacc.txt', 'w', encoding='utf-8') as f:

        json.dump(accounts, f, indent=4)

    prints(0, 255, 0, f'✓ Đã lưu thành công {len(accounts)} tài khoản!')



def _nhap_config():

    prints(219, 237, 138, "\n⚡ Loại token cược: 1.USDT  2.BUILD  3.WORLD")

    while True:

        x = input('Lựa chọn (1/2/3): ').strip()

        if x == '1': Coin = 'USDT'; break

        if x == '2': Coin = 'BUILD'; break

        if x == '3': Coin = 'WORLD'; break

        prints(255, 0, 0, 'Lựa chọn không hợp lệ!')



    prints(219, 237, 138, "\n⚡ Chọn chế độ quản lý vốn: 1. Cược thường (Logic cũ)  2. Gấp thếp (Martingale)")

    while True:

        m = input('Lựa chọn (1/2): ').strip()

        if m == '1': mode_cuoc = 'thuong'; break

        if m == '2': mode_cuoc = 'gap_thep'; break

        prints(255, 0, 0, 'Lựa chọn không hợp lệ!')



    if mode_cuoc == 'thuong':

        bet_amount0 = float(input(f'Số lượng {Coin} gốc mỗi ván: '))

        he_so = float(input('Hệ số nhân khi thua (Martingale - Ví dụ: 2): '))

        so_tay_thua = 0

    else:

        he_so = float(input('Hệ số nhân khi gấp thếp (Ví dụ: 2): '))

        so_tay_thua = int(input('Số tay thua muốn chịu đựng (Ví dụ: 5): '))

        bet_amount0 = 0.0



    prints(255, 255, 0, '\n  1. Đặt vào người thắng cuộc (winner)')

    prints(255, 255, 0, '  2. Đặt vào người THUA cuộc (not_winner)')

    type_bet = 'winner' if input('Chọn chế độ (1/2): ').strip() == '1' else 'not_winner'

    So_nv = max(1, min(6, int(input('Số lượng nhân vật phân phối vốn (1-6): '))))



    with open('lc-configch.txt', 'w', encoding='utf-8') as f:

        json.dump({

            'Coin': Coin, 

            'mode_cuoc': mode_cuoc, 

            'he_so': he_so, 

            'so_tay_thua': so_tay_thua, 

            'bet_amount0': bet_amount0, 

            'type_bet': type_bet, 

            'So_nv': So_nv

        }, f, indent=4)

    prints(0, 255, 0, '✓ Cấu hình game đã ghi nhận!')



def main_bot():

    banner()

    try:

        with open('cauhinhacc.txt', 'r') as f: 

            acc_data = json.load(f)

            acc_list = [acc_data] if isinstance(acc_data, dict) else acc_data

        with open('lc-configch.txt', 'r') as f: cfg = json.load(f)

    except:

        prints(255, 0, 0, 'Cần cấu hình trước khi chạy bot!'); time.sleep(2); return



    accounts_list = []

    accounts_history = {}

    

    for a in acc_list:

        u_id = str(a['user-id'])

        headers = {

            'accept': '*/*', 'content-type': 'application/json', 'origin': 'https://sprintrun.win',

            'user-agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15',

            'user-id': u_id, 'user-login': 'login_v2', 'user-secret-key': a['user-secret-key'],

        }

        accounts_list.append({'user_id': u_id, 'headers': headers})

        accounts_history[u_id] = {

            'stats': {'win': 0, 'lose': 0, 'win_streak': 0, 'lose_streak': 0, 'earn': 0.0},

            'bet_history': []

        }



    Coin = cfg['Coin']

    mode_cuoc = cfg.get('mode_cuoc', 'thuong')

    he_so = cfg['he_so']

    so_tay_thua = cfg.get('so_tay_thua', 0)

    bet_amount0 = cfg['bet_amount0']

    type_bet = cfg['type_bet']

    So_nv = cfg['So_nv']

    

    data = load_data()

    global_rounds = 0



    prints(0, 255, 0, f"🤖 BOT MULTI-ACCOUNT CHẠY TẠI 5 GIÂY CUỐI! Cược {Coin} | Số TK: {len(accounts_list)}")

    prints(0, 255, 0, f"⚙️ Chế độ vốn: {mode_cuoc.upper()} | Phân phối {So_nv} VĐV")



    try:

        while True:

            print('═' * 60)

            for acc in accounts_list:

                u_id = acc['user_id']

                h = acc['headers']

                history = accounts_history[u_id]

                stats = history['stats']

                

                asset = api_user_asset(h)

                bal_str = f"USDT: {asset['USDT']:.4f} | WORLD: {asset['WORLD']:.4f} | BUILD: {asset['BUILD']:.4f}" if asset else "N/A"

                total_games = stats['win'] + stats['lose']

                

                prints(0, 255, 238, f"👤 TK: {u_id} | {bal_str}")

                if total_games > 0:

                    prints(5, 255, 0, f"  -> Thắng/Thua: {stats['win']}/{total_games} ({stats['win']/total_games*100:.1f}%) | Lời lỗ: {stats['earn']:+.4f} {Coin}")



            if global_rounds > 0 and global_rounds % 5 == 0: 

                display_analysis_summary(data)



            res = play_round(accounts_list, Coin, data, accounts_history, he_so, bet_amount0, type_bet, So_nv, mode_cuoc, so_tay_thua)

            if res:

                global_rounds += 1

            time.sleep(1)

    except KeyboardInterrupt:

        prints(255, 255, 0, "\nBot đã dừng hạ cánh an toàn.")



def mode_collect_only():

    banner()

    prints(255, 215, 0, "📊 CHẾ ĐỘ CHỈ QUÉT THU THẬP DỮ LIỆU (KHÔNG UPDATE CƯỢC)")

    try:

        with open('cauhinhacc.txt', 'r') as f: 

            acc_data = json.load(f)

            acc_list = [acc_data] if isinstance(acc_data, dict) else acc_data

        with open('lc-configch.txt', 'r') as f: cfg = json.load(f)

    except: return



    first_acc = acc_list[0]

    headers = {'accept': '*/*', 'content-type': 'application/json', 'user-id': str(first_acc['user-id']), 'user-login': 'login_v2', 'user-secret-key': first_acc['user-secret-key']}

    Coin = cfg['Coin']

    data = load_data()



    try:

        last_issue = None

        while True:

            res = api_home(headers, Coin)

            if not res or 'data' not in res: time.sleep(2); continue

            expire = res['data'].get('expire_seconds', 999)

            issue_id = res['data'].get('issue_id')



            if int(expire) <= 1 and issue_id != last_issue:

                time.sleep(7)

                result = api_issue_result(headers, issue_id, Coin)

                if result:

                    collect_result(data, issue_id, result['athlete_rank'], result.get('athlete_data', {}))

                    prints(0, 255, 0, f"✓ Thu thập thành công Kỳ #{issue_id}. Tổng Database: {data['total_rounds']}")

                    last_issue = issue_id

            else:

                prints(255, 255, 0, f"Kỳ #{issue_id} đang trôi dần về {expire}s...  ", end='\r')

            time.sleep(1)

    except KeyboardInterrupt:

        prints(255, 255, 0, "\nDừng quét cập nhật.")



if __name__ == "__main__":

    if not check_and_install_deps():

        sys.exit(1)

    http = SecureHTTP()



    while True:

        banner()

        print("  1. Thiết lập danh sách tài khoản & cấu hình game")

        print("  2. Chạy Bot tối ưu hóa Multi-Account (Cược chuẩn 5s cuối)")

        print("  3. Chế độ chỉ thu thập dữ liệu ngầm")

        print("  4. Xem bảng thống kê phân tích chuyên sâu")

        print("  5. Làm trống (Xóa) dữ liệu đã lưu")

        print("  6. Thoát")

        

        choice = input(Fore.LIGHTWHITE_EX + 'Lựa chọn của bạn (1-6): ').strip()

        if choice == '1': cauhinh()

        elif choice == '2': main_bot()

        elif choice == '3': mode_collect_only()

        elif choice == '4': data = load_data(); display_analysis_summary(data); input("\nNhấn Enter để quay lại...")

        elif choice == '5':

            prints(255, 0, 0, f'Bạn chắc chắn muốn xóa file {DATA_FILE}? (yes/no): ', end='')

            if input().strip().lower() == 'yes':

                if os.path.exists(DATA_FILE): os.remove(DATA_FILE)

                prints(0, 255, 0, 'Đã dọn sạch cơ sở dữ liệu!')

            time.sleep(1)

        elif choice == '6': sys.exit(0)

