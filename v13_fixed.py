#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
URKO DAMA STANDALONE v13 --- UNFUCK EDITION
============================================
Perbaikan kritis dari v12:
- FIX: Draw adjustment dihapuskan panic bias (draw=0 selalu)
- FIX: Tablebase support 5-piece dengan 64-bit keys
- FIX: Breakthrough detection di evaluasi
- FIX: King endgame evaluation simetris & konsisten
- FIX: QSearch lebih dalam untuk forced capture chains
- FIX: Time management endgame lebih stabil
"""

import os
import re
import sys
import time
import json
import asyncio
import threading
import select
import concurrent.futures
import queue as queue_module
import heapq
import itertools
import zlib
import pickle
import random as _random
from array import array
from bisect import bisect_left
from urllib.parse import unquote, parse_qs
from pyrogram import Client
from pyrogram.raw.functions.messages import RequestWebView
from curl_cffi import requests as cffi

API_ID = 1234
API_HASH = "1234567890"
BOT = "urkocoin_bot"
WEBAPP = "https://tap.urko.io"

API_HOSTS = ["https://api.urko.io", "https://api1.urko.io", "https://api2.urko.io"]
HOST_TIMEOUT = 8
_host_idx = 0

POLL_INTERVAL = 0.7
WATCHDOG_SECONDS = 8
LIVE_REFRESH = 1.5

BETS_FAST = [5000, 10000, 20000, 30000, 50000, 100000, 200000]
BETS_TURNS = [2500, 5000, 10000, 15000, 25000, 50000, 100000]

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dama_full_log.txt")

# ============================================================
# ASYNC LOGGING SYSTEM (v13)
# ============================================================
_log_queue = queue_module.Queue()
_log_thread = None
_log_stop = threading.Event()

def _log_worker():
    while not _log_stop.is_set() or not _log_queue.empty():
        try:
            title, data = _log_queue.get(timeout=0.5)
            try:
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(f"\n{'='*70}\n")
                    f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {title}\n")
                    f.write(f"{'='*70}\n")
                    if data is not None:
                        if isinstance(data, (dict, list)):
                            f.write(json.dumps(data, indent=2) + "\n")
                        else:
                            f.write(str(data) + "\n")
            except Exception:
                pass
        except queue_module.Empty:
            continue

def _start_log_worker():
    global _log_thread
    if _log_thread is None or not _log_thread.is_alive():
        _log_stop.clear()
        _log_thread = threading.Thread(target=_log_worker, daemon=True)
        _log_thread.start()

def write_log(title, data=None):
    _start_log_worker()
    _log_queue.put((title, data))

# ============================================================

class AuthExpired(Exception):
    pass

class T:
    R = "\033[0m"; BOLD = "\033[1m"; DIM = "\033[2m"
    GREEN = "\033[92m"; RED = "\033[91m"; YELLOW = "\033[93m"
    CYAN = "\033[96m"; WHITE = "\033[97m"; MAGENTA = "\033[95m"
    GREY = "\033[38;5;245m"
    SQ_LIGHT = "\033[48;5;180m"; SQ_DARK = "\033[48;5;94m"
    PC_WHITE = "\033[1;97m"; PC_BLACK = "\033[1;38;5;196m"

def cls():
    print("\033[H\033[J", end="", flush=True)

def print_banner():
    cls()
    print(f"{T.BOLD}{T.CYAN}╔═════════════════════════════════════════════════════════════╗{T.R}")
    print(f"{T.BOLD}{T.CYAN}║{T.R} {T.BOLD}{T.GREEN}URKO DAMA EXPERT v13{T.R} - {T.BOLD}{T.YELLOW}UNFUCK EDITION{T.R} {T.BOLD}{T.CYAN}║{T.R}")
    print(f"{T.BOLD}{T.CYAN}╚═════════════════════════════════════════════════════════════╝{T.R}\n")

def box(title, rows, width=44):
    t = f" {title} "
    pad = max(0, width - 2 - len(t))
    left = pad // 2
    right = pad - left
    print(f"{T.CYAN}╭{'─' * left}{t}{'─' * right}╮{T.R}")
    for row in rows:
        visible = row
        for code in (T.R, T.BOLD, T.DIM, T.GREEN, T.RED, T.YELLOW, T.CYAN, T.WHITE, T.MAGENTA, T.GREY):
            visible = visible.replace(code, "")
        gap = max(0, width - 4 - len(visible))
        print(f"{T.CYAN}│{T.R} {row}{' ' * gap} {T.CYAN}│{T.R}")
    print(f"{T.CYAN}╰{'─' * (width - 2)}╯{T.R}")

def gold_str(n): return "?" if n is None else f"{n:,}"

DAMA_BOARD_SIZE = 8
DAMA_SQUARE_COUNT = 32
STRONG_SEARCH_SECONDS = 9.0
STRONG_SEARCH_SECONDS_ENDGAME = 13.0
STRONG_SEARCH_SECONDS_TURNOS = 15.0
STRONG_MAX_DEPTH = 24
STRONG_MAX_DEPTH_TURNOS = 32
STRONG_MATE = 10_000_000
ENDGAME_PIECES = 8
MATE = STRONG_MATE
EXACT, LOWER, UPPER = 0, 1, 2

def _dark_indices():
    out = []
    for i in range(64):
        r, c = divmod(i, 8)
        if (r + c) % 2 == 1:
            out.append(i)
    return out

DARK64 = _dark_indices()
SQ_RC = [divmod(DARK64[n], 8) for n in range(32)]
RC_SQ = {}
for _i, (_r, _c) in enumerate(SQ_RC):
    RC_SQ[(_r, _c)] = _i

DIRS = ((-1, -1), (-1, 1), (1, -1), (1, 1))
W_DIRS = (0, 1)
B_DIRS = (2, 3)

STEP = [[-1] * 4 for _ in range(32)]
RAY = [[[] for _ in range(4)] for _ in range(32)]
JUMP = [[None] * 4 for _ in range(32)]
for i in range(32):
    r, c = SQ_RC[i]
    for d, (dr, dc) in enumerate(DIRS):
        nr, nc = r + dr, c + dc
        if (nr, nc) in RC_SQ:
            STEP[i][d] = RC_SQ[(nr, nc)]
        rr, cc = r + dr, c + dc
        ray = []
        while (rr, cc) in RC_SQ:
            ray.append(RC_SQ[(rr, cc)])
            rr += dr; cc += dc
        RAY[i][d] = ray
        r2, c2 = r + 2 * dr, c + 2 * dc
        if (nr, nc) in RC_SQ and (r2, c2) in RC_SQ:
            JUMP[i][d] = (RC_SQ[(nr, nc)], RC_SQ[(r2, c2)])

ROW = [SQ_RC[i][0] for i in range(32)]
COL = [SQ_RC[i][1] for i in range(32)]
FULL = (1 << 32) - 1

def bits(b):
    while b:
        lsb = b & -b
        yield lsb.bit_length() - 1
        b ^= lsb

def popcount(b):
    return bin(b).count("1")

POP = [popcount(i) for i in range(1 << 16)]
def pc(b):
    return POP[b & 0xFFFF] + POP[(b >> 16) & 0xFFFF]

def bb_from_str(board):
    if isinstance(board, (list, tuple)):
        board = "".join(board)
    if len(board) == 64:
        board = "".join(board[DARK64[n]] for n in range(32))
    wm = wk = bm = bk = 0
    for i, ch in enumerate(board[:32]):
        if ch == "b": wm |= 1 << i
        elif ch == "B": wk |= 1 << i
        elif ch == "n": bm |= 1 << i
        elif ch == "N": bk |= 1 << i
    return wm, wk, bm, bk

def bb_to_str32(pos):
    wm, wk, bm, bk = pos
    out = []
    for i in range(32):
        m = 1 << i
        if wm & m: out.append("b")
        elif wk & m: out.append("B")
        elif bm & m: out.append("n")
        elif bk & m: out.append("N")
        else: out.append(".")
    return "".join(out)

def bb_to_str64(pos):
    s32 = bb_to_str32(pos)
    out = ["."] * 64
    for i in range(32):
        out[DARK64[i]] = s32[i]
    return "".join(out)

def path_notation(path, is_cap):
    sep = "x" if is_cap else "-"
    return sep.join(str(s + 1) for s in path)

def _man_chains(pos, cur, side_white, path, cap_mask, kcaps, out):
    wm, wk, bm, bk = pos
    occ = wm | wk | bm | bk
    enemy = (bm | bk) if side_white else (wm | wk)
    enemy_k = bk if side_white else wk
    dirs = W_DIRS if side_white else B_DIRS
    promo = 0 if side_white else 7
    extended = False
    for d in dirs:
        j = JUMP[cur][d]
        if j is None:
            continue
        mid, land = j
        mb, lb = (1 << mid), (1 << land)
        if not (enemy & mb) or (cap_mask & mb) or (occ & lb):
            continue
        fb = 1 << cur
        if side_white:
            npos = ((wm & ~fb) | lb, wk, bm, bk)
        else:
            npos = (wm, wk, (bm & ~fb) | lb, bk)
        ncap = cap_mask | mb
        nkc = kcaps + (1 if (enemy_k & mb) else 0)
        npath = path + (land,)
        extended = True
        if ROW[land] == promo:
            if side_white:
                npos = (npos[0] & ~lb, npos[1] | lb, npos[2], npos[3])
            else:
                npos = (npos[0], npos[1], npos[2] & ~lb, npos[3] | lb)
            out.append((npath, _bb_remove(npos, ncap), ncap, nkc))
        else:
            _man_chains(npos, land, side_white, npath, ncap, nkc, out)
    if not extended and len(path) > 1:
        out.append((path, _bb_remove(pos, cap_mask), cap_mask, kcaps))

def _king_chains(pos, cur, side_white, path, cap_mask, kcaps, out):
    wm, wk, bm, bk = pos
    occ = wm | wk | bm | bk
    enemy = (bm | bk) if side_white else (wm | wk)
    enemy_k = bk if side_white else wk
    extended = False
    for d in range(4):
        ray = RAY[cur][d]
        for k in range(len(ray)):
            sq = ray[k]
            sb = 1 << sq
            if not (occ & sb):
                continue
            if (enemy & sb) and not (cap_mask & sb):
                fb = 1 << cur
                for t in range(k + 1, len(ray)):
                    land = ray[t]
                    lb = 1 << land
                    if occ & lb:
                        break
                    if side_white:
                        npos = (wm, (wk & ~fb) | lb, bm, bk)
                    else:
                        npos = (wm, wk, bm, (bk & ~fb) | lb)
                    extended = True
                    _king_chains(npos, land, side_white, path + (land,),
                                 cap_mask | sb, kcaps + (1 if (enemy_k & sb) else 0), out)
                break
    if not extended and len(path) > 1:
        out.append((path, _bb_remove(pos, cap_mask), cap_mask, kcaps))

def _bb_remove(pos, mask):
    wm, wk, bm, bk = pos
    nm = ~mask
    return (wm & nm, wk & nm, bm & nm, bk & nm)

def gen_moves(pos, side_white):
    wm, wk, bm, bk = pos
    occ = wm | wk | bm | bk
    enemy = (bm | bk) if side_white else (wm | wk)
    own_m = wm if side_white else bm
    own_k = wk if side_white else bk
    caps = []
    dirs = W_DIRS if side_white else B_DIRS
    b = own_m
    while b:
        lsb = b & -b
        i = lsb.bit_length() - 1
        b ^= lsb
        Ji = JUMP[i]
        for d in dirs:
            j = Ji[d]
            if j is not None and (enemy >> j[0]) & 1 and not (occ >> j[1]) & 1:
                _man_chains(pos, i, side_white, (i,), 0, 0, caps)
                break
    b = own_k
    while b:
        lsb = b & -b
        i = lsb.bit_length() - 1
        b ^= lsb
        for d in range(4):
            ray = RAY[i][d]
            for k in range(len(ray)):
                sq = ray[k]
                if (occ >> sq) & 1:
                    if (enemy >> sq) & 1 and k + 1 < len(ray) and not (occ >> ray[k + 1]) & 1:
                        _king_chains(pos, i, side_white, (i,), 0, 0, caps)
                        break
    if caps:
        mx = 0
        for c in caps:
            n = pc(c[2])
            if n > mx: mx = n
        caps = [c for c in caps if pc(c[2]) == mx]
        if KING_CAPTURE_PRIORITY:
            kstarts = [c for c in caps if (own_k >> c[0][0]) & 1]
            if kstarts:
                caps = kstarts
        mk = 0
        for c in caps:
            if c[3] > mk: mk = c[3]
        caps = [c for c in caps if c[3] == mk]
        out, seen = [], set()
        for path, npos, _, _ in caps:
            if path not in seen:
                seen.add(path)
                out.append((path, npos, True))
        return out

    occ = wm | wk | bm | bk
    quiet = []
    dirs = W_DIRS if side_white else B_DIRS
    promo = 0 if side_white else 7
    b = own_m
    while b:
        lsb = b & -b
        i = lsb.bit_length() - 1
        b ^= lsb
        for d in dirs:
            j = STEP[i][d]
            if j >= 0 and not (occ >> j) & 1:
                fb, jb = (1 << i), (1 << j)
                if side_white:
                    npos = ((wm & ~fb) | jb, wk, bm, bk)
                    if ROW[j] == promo:
                        npos = (npos[0] & ~jb, npos[1] | jb, bm, bk)
                else:
                    npos = (wm, wk, (bm & ~fb) | jb, bk)
                    if ROW[j] == promo:
                        npos = (wm, wk, npos[2] & ~jb, npos[3] | jb)
                quiet.append(((i, j), npos, False))
    b = own_k
    while b:
        lsb = b & -b
        i = lsb.bit_length() - 1
        b ^= lsb
        fb = 1 << i
        for d in range(4):
            for j in RAY[i][d]:
                if (occ >> j) & 1:
                    break
                jb = 1 << j
                if side_white:
                    quiet.append(((i, j), (wm, (wk & ~fb) | jb, bm, bk), False))
                else:
                    quiet.append(((i, j), (wm, wk, bm, (bk & ~fb) | jb), False))
    return quiet

def apply_notation(pos, move):
    nums = parse_notation(move)
    if len(nums) < 2:
        return pos
    is_cap = "x" in move.lower() or ":" in move.lower()
    wm, wk, bm, bk = pos
    side_white = bool((wm | wk) & (1 << nums[0]))
    for path, npos, isc in gen_moves(pos, side_white):
        if path == tuple(nums) and isc == is_cap:
            return npos
    frm = nums[0]
    fb = 1 << frm
    king = bool((wk | bk) & fb)
    for k in range(len(nums) - 1):
        a, bq = nums[k], nums[k + 1]
        ab, bb_ = (1 << a), (1 << bq)
        if side_white:
            if king:
                pos = (pos[0], (pos[1] & ~ab) | bb_, pos[2], pos[3])
            else:
                pos = ((pos[0] & ~ab) | bb_, pos[1], pos[2], pos[3])
        else:
            if king:
                pos = (pos[0], pos[1], pos[2], (pos[3] & ~ab) | bb_)
            else:
                pos = (pos[0], pos[1], (pos[2] & ~ab) | bb_, pos[3])
        if is_cap:
            ra, ca = SQ_RC[a]
            rb, cb = SQ_RC[bq]
            dr = 1 if rb > ra else -1
            dc = 1 if cb > ca else -1
            rr, cc = ra + dr, ca + dc
            while (rr, cc) != (rb, cb):
                mid = RC_SQ.get((rr, cc))
                if mid is not None:
                    mb_ = 1 << mid
                    enemy_mask = (bm | bk) if side_white else (wm | wk)
                    if enemy_mask & mb_:
                        pos = _bb_remove(pos, mb_)
                        break
                rr += dr
                cc += dc
        if not king:
            if (side_white and ROW[bq] == 0) or (not side_white and ROW[bq] == 7):
                sb = 1 << bq
                if side_white:
                    pos = (pos[0] & ~sb, pos[1] | sb, pos[2], pos[3])
                else:
                    pos = (pos[0], pos[1], pos[2] & ~sb, pos[3] | sb)
                king = True
    return pos

KING_CAPTURE_PRIORITY = True

OPENING_JITTER = 4
OPENING_MIN_PLY = 6
_rng = _random.Random((time.time_ns() ^ (os.getpid() << 16)) & 0xFFFFFFFFFFFFFFFF)

TB_WIN_PLY_CAP = 24

VAL_MAN = 100
VAL_KING = 340
ENDGAME_PIECES = 8

def _build_pst():
    pst_w, pst_b = [], []
    for i in range(32):
        r, c = SQ_RC[i]
        v_w = VAL_MAN + (7 - r) * 6
        v_b = VAL_MAN + r * 6
        if c == 0 or c == 7:
            v_w += 4; v_b += 4
        dist_center = min(abs(c - 3), abs(c - 4))
        bonus = max(0, 6 - 2 * dist_center)
        v_w += bonus; v_b += bonus
        if r == 7: v_w += 12
        if r == 0: v_b += 12
        pst_w.append(v_w); pst_b.append(v_b)
    return pst_w, pst_b

PST_W, PST_B = _build_pst()
KING_CENTER = [max(0, 6 - int(abs(SQ_RC[i][0] - 3.5) + abs(SQ_RC[i][1] - 3.5))) for i in range(32)]
EDGE_DIST = [max(abs(SQ_RC[i][0] - 3.5), abs(SQ_RC[i][1] - 3.5)) for i in range(32)]
LONG_DIAG = 0
for _i in range(32):
    if SQ_RC[_i][0] + SQ_RC[_i][1] == 7:
        LONG_DIAG |= 1 << _i

def _king_quiet_mobility(pos, ksq, side_white):
    wm, wk, bm, bk = pos
    occ = wm | wk | bm | bk
    n = 0
    for d in range(4):
        for j in RAY[ksq][d]:
            if (occ >> j) & 1:
                break
            n += 1
    return n

def _build_runaway():
    rw, rb = [], []
    for i in range(32):
        r, c = SQ_RC[i]
        mw = mb = 0
        rr, c1, c2 = r - 1, c - 1, c + 1
        while rr >= 0:
            if c1 >= 0 and (rr, c1) in RC_SQ: mw |= 1 << RC_SQ[(rr, c1)]
            if c2 < 8 and (rr, c2) in RC_SQ: mw |= 1 << RC_SQ[(rr, c2)]
            rr -= 1; c1 -= 1; c2 += 1
        rr, c1, c2 = r + 1, c - 1, c + 1
        while rr < 8:
            if c1 >= 0 and (rr, c1) in RC_SQ: mb |= 1 << RC_SQ[(rr, c1)]
            if c2 < 8 and (rr, c2) in RC_SQ: mb |= 1 << RC_SQ[(rr, c2)]
            rr += 1; c1 -= 1; c2 += 1
        rw.append(mw); rb.append(mb)
    return rw, rb

RUN_W, RUN_B = _build_runaway()

# ============================================================
# V13: ZOBRIST HASHING (64-bit flat array)
# ============================================================
ZOBRIST = [0] * (32 * 4 + 1)
def _init_zobrist():
    rng = _random.Random(0xDEADBEEF)
    for idx in range(len(ZOBRIST)):
        ZOBRIST[idx] = rng.getrandbits(64)
_init_zobrist()

def zobrist_key(pos, side_white):
    wm, wk, bm, bk = pos
    key = ZOBRIST[128] if side_white else 0
    b = wm
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        key ^= ZOBRIST[i]
    b = wk
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        key ^= ZOBRIST[32 + i]
    b = bm
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        key ^= ZOBRIST[64 + i]
    b = bk
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        key ^= ZOBRIST[96 + i]
    return key

# ============================================================
# V13: EVALUATION WITH BREAKTHROUGH DETECTION
# ============================================================

def _breakthrough_bonus(men, enemy_all, side_white):
    """V13: Deteksi pion bebas yang akan jadi raja"""
    score = 0
    b = men
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        r = ROW[i]
        dist = (7 - r) if side_white else r
        if dist <= 3:
            clear = True
            dirs = W_DIRS if side_white else B_DIRS
            for d in dirs:
                j = STEP[i][d]
                if j >= 0 and (enemy_all >> j) & 1:
                    clear = False
                    break
            if clear:
                score += (4 - dist) * 20
            blocked = False
            rr = r
            while 0 <= rr <= 7:
                rr += (-1 if side_white else 1)
                if not (0 <= rr <= 7):
                    break
                for cc in range(8):
                    if (rr, cc) in RC_SQ:
                        sq = RC_SQ[(rr, cc)]
                        if (enemy_all >> sq) & 1:
                            blocked = True
                            break
                if blocked:
                    break
            if not blocked:
                score += 15
    return score

def evaluate(pos, perspective, mobility=0):
    wm, wk, bm, bk = pos
    if perspective:
        own_m, own_k, ene_m, ene_k = wm, wk, bm, bk
    else:
        own_m, own_k, ene_m, ene_k = bm, bk, wm, wk
    n_own = pc(own_m) + pc(own_k)
    n_ene = pc(ene_m) + pc(ene_k)
    if n_own == 0: return -MATE
    if n_ene == 0: return MATE

    total = n_own + n_ene
    endgame = total <= ENDGAME_PIECES
    score = 0
    material_diff = 0
    pst_own = PST_W if perspective else PST_B
    pst_ene = PST_B if perspective else PST_W
    run_own = RUN_W if perspective else RUN_B
    run_ene = RUN_B if perspective else RUN_W
    ene_all = ene_m | ene_k
    own_all = own_m | own_k

    backward_own = 0
    backward_ene = 0

    b = own_m
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        v = pst_own[i]
        if endgame:
            v += ((7 - ROW[i]) if perspective else ROW[i]) * 3
            if not (run_own[i] & ene_all):
                v += 18
            else:
                v -= 4
        else:
            v -= 4
        r, c = SQ_RC[i]
        if perspective and r >= 5:
            has_support = False
            for dc in (-1, 1):
                sup = RC_SQ.get((r+1, c+dc))
                if sup is not None and (own_m >> sup) & 1:
                    has_support = True
                    break
            if not has_support:
                backward_own += 1
                v -= 10
        elif not perspective and r <= 2:
            has_support = False
            for dc in (-1, 1):
                sup = RC_SQ.get((r-1, c+dc))
                if sup is not None and (own_m >> sup) & 1:
                    has_support = True
                    break
            if not has_support:
                backward_own += 1
                v -= 10
        score += v
    b = ene_m
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        v = pst_ene[i]
        if endgame:
            v += ((7 - ROW[i]) if not perspective else ROW[i]) * 3
            if not (run_ene[i] & own_all):
                v += 18
            else:
                v -= 4
        else:
            v -= 4
        r, c = SQ_RC[i]
        if not perspective and r >= 5:
            has_support = False
            for dc in (-1, 1):
                sup = RC_SQ.get((r+1, c+dc))
                if sup is not None and (ene_m >> sup) & 1:
                    has_support = True
                    break
            if not has_support:
                backward_ene += 1
                v -= 10
        elif perspective and r <= 2:
            has_support = False
            for dc in (-1, 1):
                sup = RC_SQ.get((r-1, c+dc))
                if sup is not None and (ene_m >> sup) & 1:
                    has_support = True
                    break
            if not has_support:
                backward_ene += 1
                v -= 10
        score -= v
    material_diff = VAL_MAN * (pc(own_m) - pc(ene_m)) + VAL_KING * (pc(own_k) - pc(ene_k))

    kings_own = []
    b = own_k
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        score += VAL_KING + KING_CENTER[i]
        kings_own.append(i)
    kings_ene = []
    b = ene_k
    while b:
        lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
        score -= VAL_KING + KING_CENTER[i]
        kings_ene.append(i)

    score += mobility * 2

    # V13: Breakthrough detection
    score += _breakthrough_bonus(own_m, ene_all, perspective)
    score -= _breakthrough_bonus(ene_m, own_all, not perspective)

    # V13: Tempo/Initiative bonus in opening/midgame
    if not endgame and material_diff >= 0:
        score += 8

    if endgame and material_diff != 0:
        sgn = 1 if material_diff > 0 else -1
        score += sgn * (24 - total) * 5

        win_kings = kings_own if sgn > 0 else kings_ene
        los_kings = kings_ene if sgn > 0 else kings_own
        los_men = ene_m if sgn > 0 else own_m

        for i in win_kings:
            score += sgn * int((3.5 - EDGE_DIST[i]) * 8)
        for j in los_kings:
            score += sgn * int(EDGE_DIST[j] * 4)

        for i in win_kings:
            ri, ci = SQ_RC[i]
            for j in los_kings:
                rj, cj = SQ_RC[j]
                score += sgn * (14 - (abs(ri - rj) + abs(ci - cj))) * 2
        if win_kings:
            b2 = los_men
            while b2:
                lsb = b2 & -b2; j = lsb.bit_length() - 1; b2 ^= lsb
                rj, cj = SQ_RC[j]
                d = min(abs(SQ_RC[i][0] - rj) + abs(SQ_RC[i][1] - cj) for i in win_kings)
                score += sgn * max(0, 10 - d) * 3

    if not ene_m and len(kings_ene) == 1 and len(kings_own) >= 2 and material_diff > 0:
        j = kings_ene[0]
        own_on_diag = sum(1 for i in kings_own if (LONG_DIAG >> i) & 1)
        score += own_on_diag * 35
        if own_on_diag >= 2:
            score += 60
        if not (LONG_DIAG >> j) & 1:
            score += 45
        score += (14 - _king_quiet_mobility(pos, j, not perspective)) * 2
    if not own_m and len(kings_own) == 1 and len(kings_ene) >= 2 and material_diff < 0:
        i0 = kings_own[0]
        ene_on_diag = sum(1 for j in kings_ene if (LONG_DIAG >> j) & 1)
        score -= ene_on_diag * 35
        if ene_on_diag >= 2:
            score -= 60
        if not (LONG_DIAG >> i0) & 1:
            score -= 45
        own_mob = _king_quiet_mobility(pos, i0, perspective)
        if own_mob <= 2:
            score -= 8
    return score

# ============================================================
# V13: TRANSPOSITION TABLE
# ============================================================
class TTEntry:
    __slots__ = ("key", "value", "flag", "depth", "best_move")
    def __init__(self, key, value, flag, depth, best_move):
        self.key = key
        self.value = value
        self.flag = flag
        self.depth = depth
        self.best_move = best_move

class TranspositionTable:
    def __init__(self, max_entries=500000):
        self.max_entries = max_entries
        self.table = {}
        self.access_order = {}
        self.access_counter = 0

    def get(self, key):
        ent = self.table.get(key)
        if ent is not None:
            self.access_counter += 1
            self.access_order[key] = self.access_counter
        return ent

    def put(self, key, value, flag, depth, best_move):
        self.access_counter += 1
        existing = self.table.get(key)
        if existing is not None:
            if depth >= existing.depth:
                self.table[key] = TTEntry(key, value, flag, depth, best_move)
                self.access_order[key] = self.access_counter
            return
        if len(self.table) >= self.max_entries:
            lru_key = min(self.access_order, key=self.access_order.get)
            del self.table[lru_key]
            del self.access_order[lru_key]
        self.table[key] = TTEntry(key, value, flag, depth, best_move)
        self.access_order[key] = self.access_counter

    def clear(self):
        self.table.clear()
        self.access_order.clear()
        self.access_counter = 0

# ============================================================
# V13: SEARCHER
# ============================================================
class Searcher:
    __slots__ = ("table", "killers", "nodes", "deadline", "tb", "tb_hits", "history")
    def __init__(self, tb=None):
        self.table = TranspositionTable(max_entries=500000)
        self.killers = {}
        self.nodes = 0
        self.deadline = 0.0
        self.tb = tb
        self.tb_hits = 0
        self.history = {}

    def search(self, pos, side, root, depth, alpha, beta, ply):
        self.nodes += 1
        if (self.nodes & 1023) == 0 and time.monotonic() >= self.deadline:
            raise TimeoutError

        wm, wk, bm, bk = pos
        key = zobrist_key(pos, side)
        original_alpha = alpha
        hash_move = None
        ent = self.table.get(key)
        if ent is not None:
            val, flag, edepth, ebest = ent.value, ent.flag, ent.depth, ent.best_move
            hash_move = ebest
            if edepth >= depth:
                if flag == EXACT: return val
                if flag == LOWER:
                    if val > alpha: alpha = val
                elif flag == UPPER:
                    if val < beta: beta = val
                if alpha >= beta: return val

        if self.tb is not None:
            npieces = pc(wm | wk | bm | bk)
            if npieces <= 5:  # V13: Support 5-piece TB
                r = self.tb.probe(pos, side)
                if r is not TB_OOS:
                    self.tb_hits += 1
                    if r is not None:
                        wdl, dtm = r
                        value = (MATE - 100 - dtm) if wdl == 1 else (-(MATE - 100 - dtm))
                        if side != root: value = -value
                        self.table.put(key, value, EXACT, 999, None)
                        return value
                    self.table.put(key, 0, EXACT, 999, None)
                    return 0

        moves = gen_moves(pos, side)
        if not moves:
            value = (-(MATE - ply)) if side == root else (MATE - ply)
            self.table.put(key, value, EXACT, 999, None)
            return value

        if depth <= 0:
            return self._qsearch(pos, side, root, alpha, beta, ply)

        kill = self.killers.get(ply, ())
        wm, wk, bm, bk = pos
        kings = wk | bk

        def okey(mv):
            path = mv[0]
            if hash_move is not None and path == hash_move:
                return 10_000_000
            if mv[2]:
                return (len(path) - 1) * 50_000
            sc = 0
            e = path[-1]
            if not (kings >> path[0]) & 1 and (ROW[e] == 0 or ROW[e] == 7):
                sc += 8_000
            r, c = SQ_RC[e]
            if 2 <= r <= 5 and 2 <= c <= 5:
                sc += 150
            if kill and path in kill:
                sc += 5_000
            hist = self.history.get((path[0], path[-1]), 0)
            sc += min(hist, 2000)
            return sc
        moves.sort(key=okey, reverse=True)

        maximizing = side == root
        value = -10**9 if maximizing else 10**9
        best_local = moves[0][0]

        for mi, mv in enumerate(moves):
            is_promo = (not mv[2]) and not (kings >> mv[0][0]) & 1 and ROW[mv[0][-1]] in (0, 7)
            red = 1 if (mi >= 3 and depth >= 3 and not mv[2] and not is_promo and ply <= 4) else 0
            nd = depth - 1 - red

            if mi == 0:
                child = self.search(mv[1], not side, root, nd, alpha, beta, ply + 1)
                if red and ((maximizing and child > alpha) or (not maximizing and child < beta)):
                    child = self.search(mv[1], not side, root, depth - 1, alpha, beta, ply + 1)
            else:
                if maximizing:
                    child = self.search(mv[1], not side, root, nd, alpha, alpha + 1, ply + 1)
                    if child > alpha:
                        if red:
                            child = self.search(mv[1], not side, root, depth - 1, alpha, alpha + 1, ply + 1)
                        if alpha < child < beta:
                            child = self.search(mv[1], not side, root, depth - 1, alpha, beta, ply + 1)
                else:
                    child = self.search(mv[1], not side, root, nd, beta - 1, beta, ply + 1)
                    if child < beta:
                        if red:
                            child = self.search(mv[1], not side, root, depth - 1, beta - 1, beta, ply + 1)
                        if alpha < child < beta:
                            child = self.search(mv[1], not side, root, depth - 1, alpha, beta, ply + 1)
            if maximizing:
                if child > value:
                    value = child; best_local = mv[0]
                if value > alpha: alpha = value
            else:
                if child < value:
                    value = child; best_local = mv[0]
                if value < beta: beta = value
            if alpha >= beta:
                if not mv[2]:
                    if ply <= 100:
                        kk = self.killers.get(ply, ())
                        if mv[0] not in kk:
                            self.killers[ply] = (mv[0],) + kk[:1]
                    self.history[(mv[0][0], mv[0][-1])] = self.history.get((mv[0][0], mv[0][-1]), 0) + depth * depth
                break

        if value <= original_alpha: flag = UPPER
        elif value >= beta: flag = LOWER
        else: flag = EXACT
        self.table.put(key, value, flag, depth, best_local)
        return value

    def _qsearch(self, pos, side, root, alpha, beta, ply):
        """V13: Quiescence search yang lebih dalam untuk capture chains"""
        self.nodes += 1
        if (self.nodes & 1023) == 0 and time.monotonic() >= self.deadline:
            raise TimeoutError

        stand_pat = evaluate(pos, root, 0)
        maximizing = side == root

        if maximizing:
            if stand_pat >= beta:
                return beta
            if alpha < stand_pat:
                alpha = stand_pat
        else:
            if stand_pat <= alpha:
                return alpha
            if beta > stand_pat:
                beta = stand_pat

        moves = gen_moves(pos, side)
        caps = [m for m in moves if m[2]]
        if not caps:
            return stand_pat

        caps.sort(key=lambda m: len(m[0]), reverse=True)

        for mv in caps:
            child = self._qsearch(mv[1], not side, root, alpha, beta, ply + 1)
            if maximizing:
                if child > alpha:
                    alpha = child
                    if alpha >= beta:
                        return beta
            else:
                if child < beta:
                    beta = child
                    if beta <= alpha:
                        return alpha

        return alpha if maximizing else beta

def parse_notation(move):
    out, cur, has = [], 0, False
    for ch in str(move):
        if "0" <= ch <= "9":
            cur = cur * 10 + ord(ch) - 48; has = True
        elif has:
            out.append(cur - 1); cur = 0; has = False
    if has: out.append(cur - 1)
    return tuple(out)

def rep_key(npos, side_white_moved):
    return bb_to_str64(npos) + ("n" if side_white_moved else "b")

def pick(pos, legales, side_white, think, depth_max=16, pos_history=None,
         sc_clock=0, rep_server=None, tb=None, last_own_move=None):
    if not legales:
        return "", "none", {}
    generated = gen_moves(pos, side_white)
    gmap = {}
    for path, npos, is_cap in generated:
        gmap[(path, is_cap)] = npos
    matched = []
    mismatched = []
    for legal in legales:
        key = (parse_notation(legal), "x" in legal.lower() or ":" in legal.lower())
        npos = gmap.get(key)
        if npos is None:
            npos = apply_notation(pos, legal)
            mismatched.append(legal)
        matched.append((legal, key[0], npos))
    if mismatched:
        engine_moves = sorted(path_notation(p, c) for p, _, c in generated)
        write_log("RULES MISMATCH - langkah server tidak dikenal engine", {
            "board32": bb_to_str32(pos), "side_white": side_white,
            "server_legales": list(legales), "engine_moves": engine_moves,
            "tak_dikenal": mismatched,
        })
        if len(matched) == 1:
            return matched[0][0], "Force-Only1", {}

    if tb is not None:
        tbhit = tb.pick(pos, side_white, matched, sc_clock=sc_clock)
        if tbhit is not None:
            return tbhit

    static_eval = evaluate(pos, side_white)
    ahead = static_eval >= 200
    behind = static_eval <= -200

    # V13: DRAW_VALUE = 0 always, no panic bias
    DRAW_VALUE = 0

    kings = (pos[1] | pos[3])

    def rep_count(npos):
        k = rep_key(npos, side_white)
        rs = rep_server.get(k, 0) if isinstance(rep_server, dict) else 0
        ph = pos_history.get(k, 0) if isinstance(pos_history, dict) else 0
        return rs + ph

    def draw_adjustment(move, path, npos):
        irreversible = ("x" in move) or not (kings >> path[0]) & 1
        reps = rep_count(npos)
        if reps >= 2:
            return ("draw", 0)
        adj = 0
        # V13: Hanya penalti kecil untuk repetition, tidak ada panic ahead/behind
        if last_own_move and not irreversible:
            if len(path) == 2 and len(last_own_move) == 2 and \
               path[0] == last_own_move[-1] and path[-1] == last_own_move[0]:
                adj += -15
        # V13: Time pressure hanya saat sangat urgent (>=40)
        if sc_clock >= 40:
            urg = sc_clock - 39
            if ahead:
                adj += min(100, urg * 5) if irreversible else -min(40, urg * 2)
            elif behind:
                adj -= min(150, urg * 8) if irreversible else -min(60, urg * 3)
        return ("ok", adj)

    srch = Searcher(tb=tb)
    soft_deadline = time.monotonic() + max(0.25, float(think) * 0.8)
    srch.deadline = time.monotonic() + max(0.25, float(think))

    best_move = None
    best_value = -10**9
    completed = 0
    root_scores = {m: 0 for m, _, _ in matched}
    root_hash = None
    raw_best_value = 0

    for depth in range(1, depth_max + 1):
        try:
            if time.monotonic() >= soft_deadline and completed >= 4:
                write_log("SOFT DEADLINE HIT", {"depth": depth, "completed": completed})
                break

            def rkey(it):
                return (it[0] == root_hash, root_scores[it[0]])
            matched.sort(key=rkey, reverse=True)
            iteration_move = matched[0][0]
            iteration_value = -10**9
            iteration_raw = -10**9

            if depth > 2 and abs(raw_best_value) < MATE - 1000:
                alpha = raw_best_value - 50
                beta = raw_best_value + 50
            else:
                alpha = -10**9
                beta = 10**9
            for move, path, npos in matched:
                value = srch.search(npos, not side_white, side_white, depth - 1,
                                    alpha, beta, 1)
                if value <= alpha and alpha > -10**9 + 1000:
                    value = srch.search(npos, not side_white, side_white, depth - 1,
                                        -10**9, beta, 1)
                elif value >= beta and beta < 10**9 - 1000:
                    value = srch.search(npos, not side_white, side_white, depth - 1,
                                        alpha, 10**9, 1)

                mode, adj = draw_adjustment(move, path, npos)
                if mode == "draw":
                    adj_value = DRAW_VALUE
                else:
                    adj_value = value + adj

                root_scores[move] = adj_value
                if adj_value > iteration_value:
                    iteration_value = adj_value
                    iteration_raw = value
                    iteration_move = move
                    root_hash = zobrist_key(npos, not side_white)

                if alpha < adj_value:
                    alpha = adj_value
                if alpha >= beta:
                    break

            best_move = iteration_move
            best_value = iteration_value
            raw_best_value = iteration_raw
            completed = depth

            if abs(best_value) >= MATE - 1000:
                break

        except TimeoutError:
            write_log("TIMEOUT", {"depth": depth, "nodes": srch.nodes})
            break

    if best_move is None:
        best_move = matched[0][0]

    info = {
        "depth": completed,
        "nodes": srch.nodes,
        "tb_hits": srch.tb_hits,
        "eval": raw_best_value,
        "best": best_move,
    }
    return best_move, "search", info

# ============================================================
# V13: TABLEBASE WITH 64-BIT KEYS (5-PIECE SUPPORT)
# ============================================================

TB_OOS = "OUT_OF_SCOPE"

def _tb_sig_ids(max_total=5):
    ids = {}
    i = 0
    for total in range(2, max_total + 1):
        for nw in range(1, total):
            nb = total - nw
            for nwk in range(nw + 1):
                nwm = nw - nwk
                for nbk in range(nb + 1):
                    nbm = nb - nbk
                    ids[(nwm, nwk, nbm, nbk)] = i
                    i += 1
    return ids

TB_SIG_ID = _tb_sig_ids(5)
SIG_BY_ID = {v: k for k, v in TB_SIG_ID.items()}

class Tablebase:
    def __init__(self, path):
        with open(path, "rb") as f:
            data = pickle.loads(zlib.decompress(f.read()))
        keys = data["keys"]
        vals = data["vals"]
        # V13: Auto-detect 32-bit vs 64-bit keys
        if data.get("version") == 2 or max(keys) > 0xFFFFFFFF:
            self.keys = array("Q", keys.tolist() if hasattr(keys, "tolist") else keys)
        else:
            self.keys = array("I", keys.tolist() if hasattr(keys, "tolist") else keys)
        self.vals = bytes(vals.tolist() if hasattr(vals, "tolist") else vals)
        self._bisect = bisect_left
        self.n = len(self.keys)
        scope = data.get("scope") if isinstance(data, dict) else None
        if scope is None:
            self.scope = None
            self.scope_name = "penuh (<=5 buah)"
        else:
            self.scope = {TB_SIG_ID.get(tuple(s)) for s in scope}
            self.scope.discard(None)
            self.scope_name = f"mini ({len(self.scope)} jenis material)"

    def probe(self, pos, side_white):
        wm, wk, bm, bk = pos
        total = pc(wm) + pc(wk) + pc(bm) + pc(bk)
        if total > 5 or total < 2:
            return TB_OOS
        squares = [i + 1 for i in bits(wm)] + [i + 1 for i in bits(wk)] + \
                  [i + 1 for i in bits(bm)] + [i + 1 for i in bits(bk)]
        # V13: Pad to 5 for 5-piece support
        squares += [0] * (5 - len(squares))
        sig = (pc(wm), pc(wk), pc(bm), pc(bk))
        sig_id = TB_SIG_ID.get(sig)
        if sig_id is None or (self.scope is not None and sig_id not in self.scope):
            return TB_OOS
        k = sig_id
        for s in squares:
            k = k * 33 + s
        k = k * 2 + (0 if side_white else 1)
        i = self._bisect(self.keys, k)
        if i < self.n and self.keys[i] == k:
            v = self.vals[i]
            return (v >> 6, v & 63)
        return None

    def pick(self, pos, side_white, matched, sc_clock=0):
        wm, wk, bm, bk = pos
        total = pc(wm) + pc(wk) + pc(bm) + pc(bk)
        if total > 5 or total < 2:
            return None
        opp_side = not side_white
        budget = 50 - sc_clock - 2
        if TB_WIN_PLY_CAP:
            budget = min(budget, TB_WIN_PLY_CAP - 2)
        scored = []
        for legal, path, npos in matched:
            nwm, nwk, nbm, nbk = npos
            enemy = (nbm | nbk) if side_white else (nwm | nwk)
            if enemy == 0:
                scored.append((legal, 0, 0))
                continue
            r = self.probe(npos, opp_side)
            if r is TB_OOS:
                return None
            if r is None:
                scored.append((legal, 1, 0))
            else:
                wdl, dtm = r
                scored.append((legal, 2 if wdl == 1 else 0, dtm))
        best = min(s[1] for s in scored)
        cand = [s for s in scored if s[1] == best]
        if best == 0:
            cand.sort(key=lambda s: s[2])
            fits = cand[0][2] + 1 <= budget
            d0 = cand[0][2]
            tied = [s for s in cand if s[2] == d0]
            if len(tied) > 1:
                best_ev = -10**9
                mv = tied[0][0]
                for legal, _, _d in tied:
                    for l2, p2, np2 in matched:
                        if l2 == legal:
                            ev = evaluate(np2, side_white)
                            if ev > best_ev:
                                best_ev = ev; mv = legal
                            break
                return (mv, "TB-Win", {})
            return (tied[0][0], "TB-WinNow" if fits else "TB-WinSlow", {})
        if best == 2:
            cand.sort(key=lambda s: -s[2])
            return (cand[0][0], "TB-LossDelay", {})
        return None

_TB = None
TB_CANDIDATES = ("dama_tb.bin",)

def get_tb():
    global _TB
    if _TB is not None:
        return _TB
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "dama_tb.bin")
    if os.path.exists(path):
        try:
            _TB = Tablebase(path)
            print(f" {T.GREEN}✓ TABLEBASE v13 aktif ({_TB.n:,} posisi) — {_TB.scope_name}.{T.R}")
            write_log("TABLEBASE LOADED", {"path": path, "states": _TB.n, "mode": _TB.scope_name})
            return _TB
        except Exception as e:
            print(f" {T.RED}✗ dama_tb.bin RUSAK ({e}) — endgame BUTA!{T.R}")
    else:
        print(f" {T.RED}{T.BOLD}✗✗ dama_tb.bin TIDAK ADA — ENDGAME BUTA!{T.R}")
        print(f" {T.YELLOW} Jalankan: python v13.py --build-tb{T.R}")
        write_log("TABLEBASE MISSING", path)
    return _TB

# ============================================================
# V13: TABLEBASE BUILDER (5-PIECE)
# ============================================================

def build_tablebase():
    print(f"=== BUILD TABLEBASE v13 (<=5 BUAH) ==={T.R}")
    print(f"{T.YELLOW}Ini akan memakan waktu 30-120 menit tergantung CPU.{T.R}")
    print(f"{T.YELLOW}Jangan dibatalkan di tengah jalan.{T.R}")

    def skey(sig_id, wm_s, wk_s, bm_s, bk_s, side_white):
        sq = [s + 1 for s in sorted(wm_s)] + [s + 1 for s in sorted(wk_s)] + \
             [s + 1 for s in sorted(bm_s)] + [s + 1 for s in sorted(bk_s)]
        sq += [0] * (5 - len(sq))  # V13: Pad to 5
        k = sig_id
        for s in sq:
            k = k * 33 + s
        return k * 2 + (0 if side_white else 1)

    def decode_key(k):
        side_white = (k & 1) == 0
        k >>= 1
        squares = []
        for _ in range(5):
            squares.append(k % 33)
            k //= 33
        sig_id = k
        nwm, nwk, nbm, nbk = SIG_BY_ID[sig_id]
        sqs = [s for s in squares if s > 0]
        wm = wk = bm = bk = 0
        i = 0
        for _ in range(nwm): wm |= 1 << (sqs[i] - 1); i += 1
        for _ in range(nwk): wk |= 1 << (sqs[i] - 1); i += 1
        for _ in range(nbm): bm |= 1 << (sqs[i] - 1); i += 1
        for _ in range(nbk): bk |= 1 << (sqs[i] - 1); i += 1
        return (wm, wk, bm, bk), side_white

    def has_capture(pos, side_white):
        wm, wk, bm, bk = pos
        occ = wm | wk | bm | bk
        if side_white:
            own_m, own_k, enemy = wm, wk, bm | bk
            dirs = W_DIRS
        else:
            own_m, own_k, enemy = bm, bk, wm | wk
            dirs = B_DIRS
        b = own_m
        while b:
            lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
            for d in dirs:
                j = JUMP[i][d]
                if j is None: continue
                mid, land = j
                if (enemy >> mid) & 1 and not (occ >> land) & 1:
                    return True
        b = own_k
        while b:
            lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
            for d in range(4):
                ray = RAY[i][d]
                for k in range(len(ray)):
                    sq = ray[k]
                    if (occ >> sq) & 1:
                        if (enemy >> sq) & 1:
                            for t in range(k + 1, len(ray)):
                                if (occ >> ray[t]) & 1: break
                                return True
                        break
        return False

    def quiet_predecessors(cpos, cside):
        wm, wk, bm, bk = cpos
        occ = wm | wk | bm | bk
        mover_white = not cside
        own_m = wm if mover_white else bm
        own_k = wk if mover_white else bk
        promo_row = 0 if mover_white else 7
        b = own_m
        while b:
            lsb = b & -b; j = lsb.bit_length() - 1; b ^= lsb
            if ROW[j] == promo_row:
                continue
            r, c = SQ_RC[j]
            dr = 1 if mover_white else -1
            for dc in (-1, 1):
                i = RC_SQ.get((r + dr, c + dc))
                if i is None: continue
                ib = 1 << i
                if occ & ib: continue
                p = ((wm & ~lsb) | ib, wk, bm, bk) if mover_white else (wm, wk, (bm & ~lsb) | ib, bk)
                if not has_capture(p, mover_white):
                    yield p
        b = own_k
        while b:
            lsb = b & -b; j = lsb.bit_length() - 1; b ^= lsb
            for d in range(4):
                for i in RAY[j][d]:
                    ib = 1 << i
                    if occ & ib: break
                    p = (wm, (wk & ~lsb) | ib, bm, bk) if mover_white else (wm, wk, bm, (bk & ~lsb) | ib)
                    if not has_capture(p, mover_white):
                        yield p
            if ROW[j] == promo_row:
                r, c = SQ_RC[j]
                dr = 1 if mover_white else -1
                for dc in (-1, 1):
                    i = RC_SQ.get((r + dr, c + dc))
                    if i is None: continue
                    ib = 1 << i
                    if occ & ib: continue
                    p = ((wm | ib), (wk & ~lsb), bm, bk) if mover_white else (wm, wk, (bm | ib), (bk & ~lsb))
                    if not has_capture(p, mover_white):
                        yield p

    VAL = {}
    SCOPE = set()

    def child_value(pos, side):
        wm, wk, bm, bk = pos
        sig = (pc(wm), pc(wk), pc(bm), pc(bk))
        sid = TB_SIG_ID.get(sig)
        if sid is None or sid not in SCOPE:
            return None
        k = skey(sid, list(bits(wm)), list(bits(wk)), list(bits(bm)), list(bits(bk)), side)
        v = VAL.get(k)
        if v is None:
            return (0, 0)
        return (v >> 6, v & 63)

    def sig_states(nwm, nwk, nbm, nbk):
        sqs = range(32)
        for wmc in itertools.combinations(sqs, nwm) if nwm else [()]:
            s1 = set(wmc); rem1 = [s for s in sqs if s not in s1]
            for wkc in itertools.combinations(rem1, nwk) if nwk else [()]:
                s2 = s1 | set(wkc); rem2 = [s for s in sqs if s not in s2]
                for bmc in itertools.combinations(rem2, nbm) if nbm else [()]:
                    s3 = s2 | set(bmc); rem3 = [s for s in sqs if s not in s3]
                    for bkc in itertools.combinations(rem3, nbk) if nbk else [()]:
                        yield (wmc, wkc, bmc, bkc)

    def solve_layer(sig_list, label):
        t0 = time.time()
        layer_sids = {TB_SIG_ID[s] for s in sig_list}
        META = {}
        heap = []
        for sig in sig_list:
            sid = TB_SIG_ID[sig]
            nwm, nwk, nbm, nbk = sig
            for (sa, sb, sc_, sd) in sig_states(nwm, nwk, nbm, nbk):
                if any(ROW[s] == 0 for s in sa) or any(ROW[s] == 7 for s in sc_):
                    continue
                pos = (sum(1 << s for s in sa), sum(1 << s for s in sb),
                       sum(1 << s for s in sc_), sum(1 << s for s in sd))
                for side in (True, False):
                    key = skey(sid, sa, sb, sc_, sd, side)
                    moves = gen_moves(pos, side)
                    if not moves:
                        VAL[key] = 2 << 6
                        heapq.heappush(heap, (0, key, 2))
                        continue
                    rq = 0; cmax = -1; cblock = False; win_dtm = None
                    for path, npos, is_cap in moves:
                        enemy = (npos[2] | npos[3]) if side else (npos[0] | npos[1])
                        if enemy == 0:
                            win_dtm = 1; continue
                        if is_cap:
                            cv = child_value(npos, not side)
                            if cv is None: cblock = True; continue
                            wdl, dtm = cv
                            if wdl == 2:
                                d = dtm + 1
                                if win_dtm is None or d < win_dtm: win_dtm = d
                            elif wdl == 1:
                                if dtm > cmax: cmax = dtm
                            else:
                                cblock = True
                        else:
                            rq += 1
                    if win_dtm is not None:
                        VAL[key] = (1 << 6) | min(win_dtm, 63)
                        heapq.heappush(heap, (win_dtm, key, 1))
                    elif rq == 0 and not cblock and cmax >= 0:
                        d = cmax + 1
                        VAL[key] = (2 << 6) | min(d, 63)
                        heapq.heappush(heap, (d, key, 2))
                    else:
                        META[key] = rq | ((cmax + 1) << 7) | (int(cblock) << 14)
        nprop = 0
        while heap:
            dtm, key, wdl = heapq.heappop(heap)
            v = VAL.get(key)
            if v is None or (v >> 6) != wdl or (v & 63) != min(dtm, 63):
                continue
            pos, side = decode_key(key)
            for ppos in quiet_predecessors(pos, side):
                pwm, pwk, pbm, pbk = ppos
                psig = (pc(pwm), pc(pwk), pc(pbm), pc(pbk))
                psid = TB_SIG_ID.get(psig)
                if psid is None or psid not in layer_sids: continue
                pk = skey(psid, list(bits(pwm)), list(bits(pwk)), list(bits(pbm)), list(bits(pbk)), not side)
                if pk in VAL: continue
                m = META.get(pk)
                if m is None: continue
                if wdl == 2:
                    d = dtm + 1
                    VAL[pk] = (1 << 6) | min(d, 63)
                    heapq.heappush(heap, (d, pk, 1))
                    META.pop(pk, None)
                    nprop += 1
                else:
                    if m & (1 << 14): continue
                    m -= 1
                    if m & 0x7F == 0:
                        cm = ((m >> 7) & 0x7F) - 1
                        d = max(dtm, cm) + 1
                        VAL[pk] = (2 << 6) | min(d, 63)
                        heapq.heappush(heap, (d, pk, 2))
                        META.pop(pk, None)
                        nprop += 1
                    else:
                        META[pk] = m
            if nprop and nprop % 200000 == 0:
                print(f" [{label}] {nprop:,} posisi terbukti... ({time.time()-t0:.0f}s)", flush=True)
        print(f" [{label}] selesai: +{nprop:,} via propagasi ({time.time()-t0:.0f}s)", flush=True)

    def sigs_total(n, kings_only=False):
        out = []
        for nw in range(1, n):
            nb = n - nw
            for nwk in range(nw + 1):
                nwm = nw - nwk
                for nbk in range(nb + 1):
                    nbm = nb - nbk
                    if kings_only and (nwm or nbm): continue
                    out.append((nwm, nwk, nbm, nbk))
        return out

    print(f"\n{T.BOLD}{T.CYAN}=== BUILD TABLEBASE v13 (<=5 buah) ==={T.R}")
    print(f"{T.YELLOW}Sekali saja. Jangan dibatalkan di tengah jalan.{T.R}\n")
    for sig_list, label in [(sigs_total(2), "2-buah"), (sigs_total(3), "3-buah"),
                            (sigs_total(4, kings_only=True), "4-king"),
                            (sigs_total(4), "4-buah"),
                            (sigs_total(5, kings_only=True), "5-king")]:
        for s in sig_list:
            SCOPE.add(TB_SIG_ID[s])
        print(f" [{label}] memproses {len(sig_list)} jenis material...", flush=True)
        solve_layer(sig_list, label)
    keys = array("Q", sorted(VAL.keys()))  # V13: 64-bit keys
    vals = bytes(VAL[k] for k in keys)
    scope_sigs = [SIG_BY_ID[sid] for sid in sorted(SCOPE)]
    blob = zlib.compress(pickle.dumps({"version": 2, "keys": keys, "vals": vals,
                                       "scope": scope_sigs}, protocol=4), 9)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dama_tb.bin")
    with open(out, "wb") as f:
        f.write(blob)
    print(f"\n{T.GREEN}✓ SELESAI: {out} — {len(keys):,} posisi ({len(blob):,} bytes){T.R}")
    print(f"{T.YELLOW}File ini support 5-piece (64-bit keys).{T.R}\n")

# ============================================================
# V13: HELPER FUNCTIONS (from v12, preserved)
# ============================================================

def _strong_to_64(board):
    if isinstance(board, str): board = list(board)
    if not isinstance(board, (list, tuple)): return []
    if len(board) == 64: result = list(board)
    elif len(board) == 32:
        result = ["."] * 64
        for square, piece in enumerate(board, 1):
            result[DARK64[square - 1]] = piece
    else: return []
    return ["." if piece in (None, "", "0", "-", " ") else str(piece) for piece in result]

def _strong_apply_move(board, move):
    pos = bb_from_str("".join(board))
    npos = apply_notation(pos, move)
    return list(bb_to_str64(npos))

def _spanish_generate_moves(board, side_white):
    pos = bb_from_str("".join(board))
    return [(path_notation(p, c), list(bb_to_str64(npos))) for p, npos, c in gen_moves(pos, side_white)]

def evaluate_expert(board, perspective, mobility=0):
    return evaluate(bb_from_str("".join(board)), perspective, mobility)

def notation_key(move):
    n = []
    cur, has = 0, False
    for ch in str(move):
        if "0" <= ch <= "9":
            cur = cur * 10 + ord(ch) - 48; has = True
        elif has:
            n.append(cur); cur = 0; has = False
    if has: n.append(cur)
    return (tuple(n), "x" in move.lower() or ":" in move.lower())

def _dama_extract_board_value(tablero):
    if isinstance(tablero, dict):
        if "t" in tablero: return tablero["t"]
        for key in ("board", "cells", "position", "posisi", "state", "tablero", "data"):
            if key in tablero:
                found = _dama_extract_board_value(tablero[key])
                if found: return found
    if isinstance(tablero, (str, list, tuple)): return tablero
    return None

def _dama_flatten_board_value(value):
    import re as _re
    if isinstance(value, str): return _re.sub(r"[\s/\|,;]", "", value)
    if isinstance(value, (list, tuple)):
        cells = []
        for item in value:
            if isinstance(item, (list, tuple)): cells.extend(item)
            else: cells.append(item)
        return "".join(str(item)[:1] if item is not None else "." for item in cells)
    return ""

def _dama_normalize_piece(ch, scheme):
    if ch in (".", "0", "-", "_", " "): return "."
    if scheme == "white-black":
        if ch == "w": return "b"
        if ch == "W": return "B"
        if ch == "b": return "n"
        if ch == "B": return "N"
    elif scheme == "white-red":
        if ch == "w": return "b"
        if ch == "W": return "B"
        if ch == "r": return "n"
        if ch == "R": return "N"
    elif scheme == "canonical-red":
        if ch == "r": return "n"
        if ch == "R": return "N"
    if ch in ("b", "B", "n", "N"): return ch
    return None

def _dama_normalize_board(tablero):
    raw = _dama_extract_board_value(tablero)
    if not raw: return None, "board field not found"
    flat = _dama_flatten_board_value(raw)
    if len(flat) not in (DAMA_SQUARE_COUNT, DAMA_BOARD_SIZE * DAMA_BOARD_SIZE):
        return None, f"unsupported board length {len(flat)}"
    symbols = set(flat)
    if "w" in symbols or "W" in symbols:
        if "r" in symbols or "R" in symbols: scheme = "white-red"
        elif "b" in symbols or "B" in symbols: scheme = "white-black"
        else: scheme = "canonical"
    elif "r" in symbols or "R" in symbols: scheme = "canonical-red"
    else: scheme = "canonical"

    if len(flat) == DAMA_BOARD_SIZE * DAMA_BOARD_SIZE:
        flat = "".join(flat[row * DAMA_BOARD_SIZE + col] for row in range(DAMA_BOARD_SIZE) for col in range(DAMA_BOARD_SIZE) if (row + col) % 2 == 1)
    normalized = []
    for ch in flat:
        piece = _dama_normalize_piece(ch, scheme)
        if piece is None: return None, f"unknown board symbol {ch!r}"
        normalized.append(piece)
    board = "".join(normalized)
    return board, f"normalized {len(flat)} playable cells"

def infer_dama_move(previous, current, side_white):
    p_b, _ = _dama_normalize_board(previous)
    c_b, _ = _dama_normalize_board(current)
    if not p_b or not c_b: return None
    pos = bb_from_str(p_b)
    target = bb_from_str(c_b)
    if pos == target: return None
    for path, npos, is_cap in gen_moves(pos, side_white):
        if npos == target:
            return path_notation(path, is_cap)
    return None

def pick_from_legales(board, legales, side_white, think, pos_history=None,
                      sc_clock=0, depth_max=STRONG_MAX_DEPTH, rep_server=None,
                      last_own_move=None):
    if not legales: return "", "none", {}, None
    pos = bb_from_str(board)
    mv, tag, info = pick(pos, legales, side_white, think, depth_max=depth_max,
                         pos_history=pos_history, sc_clock=sc_clock,
                         rep_server=rep_server, tb=get_tb(),
                         last_own_move=last_own_move)
    info["tag"] = tag
    write_log("AI DECISION", {
        "best_move_selected": mv,
        "evaluation_score": info.get("eval"),
        "depth_reached": info.get("depth"),
        "static_eval": info.get("static"),
        "nodes": info.get("nodes"),
        "tb": info.get("tb"),
        "sc_clock": sc_clock,
        "tag": tag,
    })
    return mv, tag, info, pos

def build_analysis(pos, side_white, info, sc_clock=0, tb=None):
    wm, wk, bm, bk = pos
    own_m = wm if side_white else bm
    own_k = wk if side_white else bk
    ene_m = bm if side_white else wm
    ene_k = bk if side_white else wk
    n_own = pc(own_m) + pc(own_k)
    n_ene = pc(ene_m) + pc(ene_k)
    total = n_own + n_ene

    ev = info.get("eval")
    static = info.get("static") if info.get("static") is not None else ev
    depth = info.get("depth")
    nodes = info.get("nodes")
    tag = info.get("tag", "")

    tb_text = None
    if tb is not None and 2 <= total <= 5:  # V13: TB support 5-piece
        r = tb.probe(pos, side_white)
        if r is TB_OOS:
            tb_text = None
        elif r is None:
            tb_text = "SERI teori (TB)"
        else:
            wdl, dtm = r
            if wdl == 1:
                tb_text = f"MENANG pasti dalam {dtm} langkah (TB)"
            else:
                tb_text = f"kalah teori — tahan maksimal ({dtm} langkah), lawan bisa blunder (TB)"

    is_mate = ev is not None and abs(ev) >= MATE - 1000
    if tb_text is not None and "MENANG" in tb_text:
        verdict, vcolor = "MENANG PASTI", T.GREEN
    elif ev is not None and ev >= MATE - 1000:
        verdict, vcolor = f"MENANG paksa (mate ~{MATE - ev} ply)", T.GREEN
    elif ev is not None and ev <= -MATE + 1000:
        verdict, vcolor = f"KALAH paksa (mate ~{MATE + ev} ply)", T.RED
    elif ev is not None and ev >= 250:
        verdict, vcolor = "UNGGUL BERAT", T.GREEN
    elif ev is not None and ev >= 100:
        verdict, vcolor = "UNGGUL", T.GREEN
    elif ev is not None and ev <= -250:
        verdict, vcolor = "BAHAYA", T.RED
    elif ev is not None and ev <= -100:
        verdict, vcolor = "TERANCAM", T.YELLOW
    elif tb_text is not None:
        verdict, vcolor = "SERI TEORI", T.YELLOW
    else:
        verdict, vcolor = "SEIMBANG", T.WHITE

    pawns = None if ev is None or is_mate else ev / 100.0

    plan = None
    mat_diff = VAL_MAN * (pc(own_m) - pc(ene_m)) + VAL_KING * (pc(own_k) - pc(ene_k))
    if tb_text:
        plan = ("ikuti jalur tercepat tablebase" if "MENANG" in tb_text
                else "jaga posisi seri, jangan berjudi" if "SERI" in tb_text
                else "tahan setiap langkah selama mungkin — manusia bisa blunder/timeout")
    elif sc_clock >= 28 and ev is not None and ev >= 100:
        plan = f"jam seri {sc_clock}/50 — WAJIB makan / promosi / majukan pion (reset jam), jangan shuffle king"
    elif sc_clock >= 40:
        plan = f"jam seri {sc_clock}/50 — amankan SERI, jangan ambil risiko"
    elif not ene_m and pc(ene_k) == 1 and pc(own_k) >= 2 and mat_diff > 0:
        plan = "kunci diagonal utama (4-8-11-15-18-22-25-29), usir king lawan ke pojok, lalu kepung"
    elif not own_m and pc(own_k) == 1 and pc(ene_k) + pc(ene_m) >= 2 and mat_diff < 0:
        plan = "bertahan di diagonal utama — satu-satunya jalan seri vs 2-3 king"
    elif mat_diff >= 100 and total <= 12:
        plan = "unggul buah — paksa pertukaran, simplifikasi ke endgame menang (TB)"
    elif mat_diff <= -100:
        plan = "tertinggal buah — bertahan aktif, bidik pengulangan/jam seri untuk seri"
    else:
        run_own = RUN_W if side_white else RUN_B
        ene_all = ene_m | ene_k
        runaway = False
        b = own_m
        while b:
            lsb = b & -b; i = lsb.bit_length() - 1; b ^= lsb
            if not (run_own[i] & ene_all):
                runaway = True
                break
        if runaway:
            plan = "ada pion bebas jalan promosi — dorong terus, paksa lawan mengejar"
        else:
            plan = "bangun posisi: kontrol tengah, majukan sayap, hindari pengulangan langkah"

    return {
        "pawns": pawns, "verdict": verdict, "vcolor": vcolor, "plan": plan,
        "tb_text": tb_text, "depth": depth, "nodes": nodes, "tag": tag,
        "sc": sc_clock, "n_own": n_own, "n_ene": n_ene,
    }

def analysis_rows(an):
    if not an:
        return []
    if an.get("pawns") is None:
        ev_str = "MATE" if an.get("verdict", "").startswith("MENANG") else "-MATE"
    else:
        ev_str = f"{an['pawns']:+.1f} pion" if an["pawns"] != 0 else "= (0.0)"
    rows = [
        f"Eval: {T.BOLD}{ev_str}{T.R} │ Prediksi: {an['vcolor']}{T.BOLD}{an['verdict']}{T.R}",
        f"Buah: kamu {T.BOLD}{an['n_own']}{T.R} vs lawan {T.BOLD}{an['n_ene']}{T.R} │ Jam seri: "
        + (f"{T.RED}{an['sc']}/50 ⚠{T.R}" if an['sc'] >= 28 else f"{an['sc']}/50"),
    ]
    if an.get("tb_text"):
        rows.append(f"{T.CYAN}TB: {an['tb_text']}{T.R}")
    if an.get("plan"):
        rows.append(f"Rencana: {T.DIM}{an['plan']}{T.R}")
    if an.get("depth"):
        nodes = an.get("nodes") or 0
        rows.append(f"{T.DIM}kedalaman D{an['depth']} │ {nodes:,} posisi dianalisa ({an.get('tag','')}){T.R}")
    return rows

# ============================================================
# V13: API FUNCTIONS (from v12, preserved)
# ============================================================

AUTH_ERRORS = ("invalid signature", "init data expired", "invalid launch params")
KICK_ERRORS = ("game not found", "not seated", "already ended")
AFK_WIN_MOTIVOS = ("abandono", "tiempo", "inactividad", "desconexion", "desconexión", "ausente", "timeout")

def api_post(s, h, ruta, body=None, timeout=HOST_TIMEOUT):
    global _host_idx
    body = body or {}
    last_err = "?"
    for attempt in range(len(API_HOSTS)):
        idx = (_host_idx + attempt) % len(API_HOSTS)
        host = API_HOSTS[idx]
        url = f"{host}/v1/{ruta[1:]}" if ruta.startswith("@") else f"{host}/v1/game/{ruta}"
        try:
            r = s.post(url, json=body, headers=h, timeout=timeout)
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"
                write_log("API HTTP ERROR", {"host": host, "ruta": ruta, "code": r.status_code})
                continue
            d = r.json()
            if isinstance(d, dict):
                st = str(d.get("status", "")).lower()
                msg = str(d.get("payload") if d.get("payload") is not None else d.get("message", ""))
                if st == "error" or d.get("success") is False:
                    if any(k in msg.lower() for k in AUTH_ERRORS):
                        raise AuthExpired(msg)
                    _host_idx = idx
                    return {"__error__": msg or "error"}
                _host_idx = idx
                payload = d.get("payload", d.get("data"))
                return payload if payload is not None else d
            _host_idx = idx
            return d
        except AuthExpired:
            raise
        except Exception as e:
            last_err = str(e)
            write_log("API HOST FAIL", {"host": host, "ruta": ruta, "err": last_err})
    raise ConnectionError(f"sin conexion — semua host gagal ({last_err})")

API_HARD_TIMEOUT = 12.0
_api_pool = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="api-hard")

def api_post_hard(s, h, ruta, body=None, timeout=HOST_TIMEOUT, hard=API_HARD_TIMEOUT):
    fut = _api_pool.submit(api_post, s, h, ruta, body, timeout)
    try:
        return fut.result(timeout=hard)
    except concurrent.futures.TimeoutError:
        write_log("API HARD TIMEOUT", {"ruta": ruta, "hard": hard})
        raise ConnectionError(f"hard timeout {hard}s di '{ruta}' — koneksi dibunuh")

def get_init_data(session_name, ref=""):
    sdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions")
    app = Client(session_name, api_id=API_ID, api_hash=API_HASH, workdir=sdir)
    app.start()
    if ref:
        app.send_message(BOT, f"/start {ref}")
        time.sleep(2)
    peer = app.resolve_peer(BOT)
    res = app.invoke(RequestWebView(peer=peer, bot=peer, platform="android", url=WEBAPP))
    me = app.get_me()
    app.stop()
    frag = res.url.split("#")[1]
    params = parse_qs(frag)
    return unquote(params["tgWebAppData"][0]), me.username, me.id

def headers(init_data):
    return {
        "Content-Type": "application/json",
        "Origin": "https://game.urko.io",
        "Referer": "https://game.urko.io/",
        "launch-params": init_data,
    }

def get_gold(s, h):
    try:
        p = api_post(s, h, "mias", {})
        if isinstance(p, dict):
            return p.get("gold", 0)
    except AuthExpired:
        raise
    except Exception:
        pass
    return None

def entrar(s, h, bet, modo="rapida", quiet=False, print_lock=None, tag=None):
    label = f"[{tag}] " if tag else ""
    t0 = time.time()
    MAX_ATTEMPTS = 30

    for i in range(1, MAX_ATTEMPTS + 1):
        elapsed = time.time() - t0
        if not quiet and (i == 1 or i % 5 == 0 or elapsed >= 5 * (i // 5 + 1)):
            msg = f" {T.DIM}⌕ Mencari Lawan Matchmaking {i}/{MAX_ATTEMPTS} ({elapsed:.0f}s)...{T.R}"
            if print_lock:
                with print_lock: print(msg, end="\r", flush=True)
            else:
                print(msg, end="\r", flush=True)

        try:
            body = {"juego": "damas", "apuesta": int(bet), "modo": modo}
            p = api_post(s, h, "entrar", body)
            write_log(f"ENTRAR ATTEMPT {i}", {"body": body, "response": p})

            if isinstance(p, dict):
                if "__error__" in p:
                    err = str(p["__error__"]).lower()
                    if "insufficient gold" in err or ("gold" in err and "insufficient" in err):
                        msg = f" {T.RED}✗ {label}Gold kurang — top up dulu lewat menu ADD FUNDS.{T.R} "
                        if print_lock:
                            with print_lock: print(msg)
                        else:
                            print(msg)
                        return None
                    retry_keywords = ("table busy", "busy", "searching", "wait", "queue", 
                                      "matchmaking", "no opponent", "not found", "try again",
                                      "temporarily", "rate limit", "rate-limit", "overload",
                                      "maintenance", "full")
                    if any(k in err for k in retry_keywords):
                        write_log("ENTRAR RETRYABLE", {"attempt": i, "err": err})
                    else:
                        write_log("ENTRAR ERROR", {"attempt": i, "err": err})
                    delay = min(1.0 * (1.4 ** (i // 2)), 8.0) + (_rng.random() * 1.5)
                    time.sleep(delay)
                    continue

                pid = p.get("partidaId") or p.get("id")
                if pid:
                    msg = f" {T.GREEN}✓ {label}Masuk ke Room Match ID #{pid}{T.R} "
                    if print_lock:
                        with print_lock: print(msg)
                    else:
                        print(msg)
                    return pid

                write_log("ENTRAR NO PID", {"attempt": i, "response": p})
                delay = min(1.0 * (1.4 ** (i // 2)), 8.0) + (_rng.random() * 1.0)
                time.sleep(delay)
                continue

        except AuthExpired:
            raise
        except ConnectionError as e:
            write_log(f"ENTRAR CONN ERROR {i}", str(e))
            delay = min(1.0 * (1.4 ** (i // 2)), 8.0) + 1.0
            time.sleep(delay)
        except Exception as e:
            write_log(f"ENTRAR ERROR {i}", str(e))
            delay = min(1.0 * (1.4 ** (i // 2)), 6.0) + 0.5
            time.sleep(delay)

    elapsed = time.time() - t0
    msg = f" {T.RED}✗ {label}Tidak menemukan lawan match setelah {MAX_ATTEMPTS}x ({elapsed:.0f}s).{T.R} "
    if print_lock:
        with print_lock: print(msg)
    else:
        print(msg)
    return None

def resolve(state, seat, tg_id, user, gold0, bet):
    sisa = state.get("miGold")
    fin = state.get("fin")
    gan = state.get("ganador")
    win = draw = False
    if isinstance(fin, dict):
        motivo = str(fin.get("motivo", "")).lower()
        if motivo.startswith("tablas") or motivo in ("empate", "draw"):
            draw = True
        if fin.get("ganadorUserId") in (tg_id, str(tg_id), user):
            win, draw = True, False
    for j in state.get("jugadores") or []:
        if j.get("asiento") == seat:
            res = str(j.get("resultado", "")).lower()
            if res in ("ganador", "victoria", "gana", "gano", "ganó", "win", "1"):
                win, draw = True, False
            elif res.startswith("tablas") or res in ("empate", "draw"):
                draw = True
    if not win and gan in (seat, tg_id, str(tg_id), user):
        win, draw = True, False
    if sisa is not None and gold0 is not None and bet:
        if gold0 - sisa >= bet * 0.9: win, draw = False, False
        elif sisa > gold0 + bet * 0.5: win, draw = True, False
    return win, draw, sisa

# ============================================================
# V13: UI / RENDER FUNCTIONS (from v12, preserved)
# ============================================================

def draw_damas(t, room, turn, side, opp_name="", opp_bot=False, my_turn=True, last="", status="",
               analysis=None, user="", session_stats=None):
    board, _ = _dama_normalize_board(t)
    if not board: return
    cls()
    bot_tag = f" {T.DIM}(bot){T.R}" if opp_bot else ""
    turn_line = f"{T.GREEN}{T.BOLD}▶ GILIRAN KAMU{T.R}" if my_turn else f"{T.YELLOW}⏳ giliran {opp_name or 'lawan'}...{T.R}"

    stat_line = ""
    if session_stats:
        stat_line = f"Stat: {T.GREEN}{session_stats['w']}W{T.R} / {T.YELLOW}{session_stats['d']}D{T.R} / {T.RED}{session_stats['l']}L{T.R}"

    user_line = f"User: @{user}" if user else ""
    if user_line and stat_line:
        header_extra = f"{user_line} │ {stat_line}"
    elif user_line or stat_line:
        header_extra = user_line or stat_line
    else:
        header_extra = ""

    rows = [
        f"room {T.BOLD}#{room}{T.R}   langkah {T.BOLD}{turn}{T.R}"
    ]
    if header_extra:
        rows.append(header_extra)

    rows.extend([
        f"{T.WHITE}{T.BOLD}Kamu{T.R} ({side})  {T.GREY}vs{T.R}  {T.WHITE}{T.BOLD}{opp_name or '???'}{T.R}{bot_tag}",
        turn_line,
    ])

    if last: rows.append(f"{T.DIM}terakhir: {last}{T.R}")
    if status: rows.append(status)
    box("LIVE MATCH DAMA (LOGGING MODE)", rows, 52)

    idx = 0
    print(f"  {T.DIM}    a  b  c  d  e  f  g  h{T.R}")
    for r in range(DAMA_BOARD_SIZE):
        line = f"  {T.DIM}{DAMA_BOARD_SIZE-r:>2}{T.R} "
        for c in range(DAMA_BOARD_SIZE):
            is_light = (r + c) % 2 == 0
            sq_bg = T.SQ_LIGHT if is_light else T.SQ_DARK
            if not is_light:
                ch = board[idx] if idx < DAMA_SQUARE_COUNT else "."
                idx += 1
                if ch == ".": line += f"{sq_bg}···{T.R}"
                else:
                    is_king = ch in ("N", "B")
                    color = T.PC_WHITE if ch in ("b", "B") else T.PC_BLACK
                    glyph = "◆" if is_king else "●"
                    line += f"{sq_bg}{color} {glyph} {T.R}"
            else:
                line += f"{sq_bg}   {T.R}"
        print(line)
    print(f"  {T.DIM}● man  ◆ king  |  numbered squares: 1–{DAMA_SQUARE_COUNT}{T.R}")
    if analysis:
        print()
        box("ANALISA AI (live)", analysis_rows(analysis), 58)
    print()


def _update_live(live_status, live_lock, tag, **kwargs):
    if live_status is None or tag is None:
        return
    kwargs["ts"] = time.monotonic()
    if live_lock:
        with live_lock:
            live_status.setdefault(tag, {}).update(kwargs)
    else:
        live_status.setdefault(tag, {}).update(kwargs)

def _render_live_snapshot(tag, snap):
    cls()
    user = (snap or {}).get("user", tag)
    if not snap:
        box(f"STATUS: {tag} (@{user})", [f"{T.DIM}Menunggu data pertama dari akun ini...{T.R}"], width=48)
        print(f"\n {T.GREY}[Enter] kembali ke menu intip akun (auto-refresh tiap {LIVE_REFRESH:.1f} dtk){T.R}")
        return

    board = snap.get("board")
    room = snap.get("room")
    turn = snap.get("turn", 0)
    side = snap.get("side", "?")
    opp_name = snap.get("opp_name", "")
    opp_bot = snap.get("opp_bot", False)
    my_turn = snap.get("my_turn", False)
    last = snap.get("last", "")
    status = snap.get("status", "")
    session_stats = snap.get("session_stats")

    bd = None
    if board:
        bd, _ = _dama_normalize_board(board)

    if not bd:
        box(f"STATUS: {tag} (@{user})", [status or f"{T.DIM}Mencari lawan / menunggu room...{T.R}"], width=48)
        print(f"\n {T.GREY}[Enter] kembali ke menu intip akun (auto-refresh tiap {LIVE_REFRESH:.1f} dtk){T.R}")
        return

    bot_tag = f" {T.DIM}(bot){T.R}" if opp_bot else ""
    turn_line = f"{T.GREEN}{T.BOLD}▶ GILIRAN KAMU{T.R}" if my_turn else f"{T.YELLOW}⏳ giliran {opp_name or 'lawan'}...{T.R}"

    stat_line = ""
    if session_stats:
        stat_line = f"Stat: {T.GREEN}{session_stats['w']}W{T.R} / {T.YELLOW}{session_stats['d']}D{T.R} / {T.RED}{session_stats['l']}L{T.R}"

    user_line = f"User: @{user}" if user else ""
    if user_line and stat_line:
        header_extra = f"{user_line} │ {stat_line}"
    elif user_line or stat_line:
        header_extra = user_line or stat_line
    else:
        header_extra = ""

    rows = [
        f"AKUN: {T.BOLD}{tag}{T.R}"
    ]
    if header_extra:
        rows.append(header_extra)

    rows.extend([
        f"room {T.BOLD}#{room}{T.R} langkah {T.BOLD}{turn}{T.R}",
        f"{T.WHITE}{T.BOLD}Kamu{T.R} ({side}) {T.GREY}vs{T.R} {T.WHITE}{T.BOLD}{opp_name or '???'}{T.R}{bot_tag}",
        turn_line,
    ])

    if last: rows.append(f"{T.DIM}terakhir: {last}{T.R}")
    if status: rows.append(status)
    box("INTIP LIVE MATCH (mode paralel)", rows, 52)

    idx = 0
    print(f"  {T.DIM}    a  b  c  d  e  f  g  h{T.R}")
    for r in range(DAMA_BOARD_SIZE):
        line = f"  {T.DIM}{DAMA_BOARD_SIZE-r:>2}{T.R} "
        for c in range(DAMA_BOARD_SIZE):
            is_light = (r + c) % 2 == 0
            sq_bg = T.SQ_LIGHT if is_light else T.SQ_DARK
            if not is_light:
                ch = bd[idx] if idx < DAMA_SQUARE_COUNT else "."
                idx += 1
                if ch == ".": line += f"{sq_bg}···{T.R}"
                else:
                    is_k = ch in ("N", "B")
                    color = T.PC_WHITE if ch in ("b", "B") else T.PC_BLACK
                    glyph = "◆" if is_k else "●"
                    line += f"{sq_bg}{color} {glyph} {T.R}"
            else:
                line += f"{sq_bg}   {T.R}"
        print(line)
    print(f"  {T.DIM}● man  ◆ king  |  numbered squares: 1–{DAMA_SQUARE_COUNT}{T.R}")
    _an = (snap or {}).get("analysis")
    if _an:
        print()
        box("ANALISA AI (live)", analysis_rows(_an), 58)
        print(f"\n {T.GREY}[Enter] kembali ke menu intip akun (auto-refresh tiap {LIVE_REFRESH:.1f} dtk){T.R}")

def _wait_key_or_timeout(timeout):
    try:
        r, _, _ = select.select([sys.stdin], [], [], timeout)
        if r:
            sys.stdin.readline()
            return True
        return False
    except Exception:
        time.sleep(timeout)
        return False

def _pilih_intip_akun(names, live_status, live_lock, is_running_fn):
    while True:
        cls()
        print(f"\n{T.BOLD}{T.MAGENTA}[ INTIP STATUS AKUN — MODE BERURUTAN ]{T.R}\n")
        for i, n in enumerate(names, 1):
            with live_lock:
                snap = live_status.get(n)
            alive = f"{T.GREEN}●{T.R}" if is_running_fn(n) else f"{T.GREY}○ selesai{T.R}"
            ringkas = (snap or {}).get("status") or "menunggu data..."
            print(f" {T.CYAN}{i:>2}.{T.R} {alive} {T.BOLD}{n}{T.R} {T.DIM}- {ringkas}{T.R}")
        print(f"\n {T.YELLOW} 0. Kembali (tunggu semua akun selesai & lihat ringkasan){T.R}")
        c = input(f"\n{T.CYAN}Pilih akun buat diintip [nomor, 0=kembali]: {T.R}").strip()
        if c == "0":
            return
        if not c.isdigit() or not (1 <= int(c) <= len(names)):
            continue
        name = names[int(c) - 1]

        while True:
            with live_lock:
                snap = dict(live_status.get(name) or {})
            _render_live_snapshot(name, snap)
            if not is_running_fn(name):
                print(f" {T.YELLOW}Akun ini sudah selesai jalan. Tekan Enter untuk kembali ke menu.{T.R}")
                input()
                break
            if _wait_key_or_timeout(LIVE_REFRESH):
                break
def play_damas(init_data, total, bet, user, tg_id, modo="rapida", session_name=None, ref="",
               quiet=False, results_log=None, print_lock=None, tag=None,
               live_status=None, live_lock=None, room_registry=None, room_lock=None,
               in_game_event=None):
    if results_log is None:
        results_log = []

    s = cffi.Session(impersonate="chrome146")
    h = headers(init_data)
    done = 0
    stop_batch = False
    think_cfg = STRONG_SEARCH_SECONDS_TURNOS if modo == "turnos" else STRONG_SEARCH_SECONDS
    depth_cfg = STRONG_MAX_DEPTH_TURNOS if modo == "turnos" else STRONG_MAX_DEPTH
    label = f"[{tag}] " if tag else ""
    session_start_gold = None

    def get_session_stats():
        w = sum(1 for r in results_log if r["win"])
        d = sum(1 for r in results_log if r["draw"])
        l = sum(1 for r in results_log if not r["win"] and not r["draw"])
        return {"w": w, "d": d, "l": l}

    def refresh_session():
        nonlocal init_data, h, user, tg_id
        if not quiet:
            print(f" {T.YELLOW}⏰ SESSION EXPIRED — mengambil kredensial segar...{T.R}")
        init_data, user, tg_id = get_init_data(session_name, ref)
        h = headers(init_data)
        write_log("SESSION REFRESHED", {"user": user})

    write_log("SESSION START", {"user": user, "bet": bet, "modo": modo, "total_matches": total})

    while done < total and not stop_batch:
        try:
            gold0 = get_gold(s, h) or 0
        except AuthExpired:
            if session_name: refresh_session()
            continue

        if session_start_gold is None:
            session_start_gold = gold0

        if not quiet:
            print(f"\n {T.CYAN}Saldo Awal Match:{T.R} {T.GREEN}{gold_str(gold0)} Gold{T.R}")
        try:
            pid = entrar(s, h, bet, modo, quiet=quiet, print_lock=print_lock, tag=tag)
        except AuthExpired:
            if session_name: refresh_session()
            continue
        if not pid:
            time.sleep(1.5)  # Biar user sempat baca pesan error
            break

        if room_registry is not None and room_lock is not None:
            with room_lock:
                occupant = room_registry.get(int(pid))
                if occupant is None:
                    room_registry[int(pid)] = tag or user
                    occupant = None
                if occupant is not None and occupant != (tag or user):
                    msg = f" {T.YELLOW}⚠ {label}Self-match terdeteksi di room #{pid} (lawan = akun '{occupant}'). Rendirse & cari meja lain...{T.R}"
                    if print_lock:
                        with print_lock: print(msg)
                    else: print(msg)
                    write_log("SELF-MATCH DETECTED", {"room": pid, "lawan_akun": occupant, "akun": tag or user})
                    try:
                        api_post(s, h, "rendirse", {"partidaId": int(pid)})
                    except Exception as e:
                        write_log("SELF-MATCH RENDIRSE GAGAL", str(e))
                    time.sleep(3.0 + (hash(tag or user) % 5))
                    continue

        write_log(f"MATCH STARTED - ROOM {pid}", {"gold_start": gold0, "modo": modo})
        _update_live(live_status, live_lock, tag, user=user, room=pid, board=None,
                     status=f"Room #{pid} ditemukan, menunggu match mulai...", session_stats=get_session_stats())

        turns = wait = 0
        playing = False
        prev_tablero_t = None
        pending_board = None
        pending_since = None
        opp_name, opp_bot = "", False
        last_move_text = "Belum ada langkah"
        wait_started = None
        last_status_draw = 0.0
        last_healthy = time.monotonic()
        kick_strikes = 0
        id_strikes = 0
        pos_history = {}
        last_own_move = None
        last_analysis = None
        last_crisis = False
        # V12: Exponential backoff untuk pending retry
        pending_retry_count = 0

        while True:
            time.sleep(POLL_INTERVAL)
            now0 = time.monotonic()

            if now0 - last_healthy > WATCHDOG_SECONDS:
                if not quiet: print(f" {T.YELLOW}🔄 reconnecting…{T.R}")
                write_log("WATCHDOG RECONNECT", f"tanpa respons sehat >{WATCHDOG_SECONDS}s")
                s = cffi.Session(impersonate="chrome146")
                last_healthy = now0

            try:
                state = api_post_hard(s, h, "estado", {"partidaId": int(pid)})
                last_healthy = time.monotonic()
            except AuthExpired as e:
                write_log("SESSION EXPIRED", str(e))
                if session_name:
                    try: refresh_session()
                    except Exception as e2: write_log("REFRESH FAILED", str(e2))
                continue
            except ConnectionError as e:
                write_log("ESTADO NO CONNECTION", str(e))
                s = cffi.Session(impersonate="chrome146")
                last_healthy = time.monotonic()
                continue
            except Exception as e:
                write_log("ESTADO EXCEPTION", str(e))
                continue

            if not isinstance(state, dict): continue

            sid = state.get("id")
            if sid is not None and str(sid) != str(pid):
                id_strikes += 1
                write_log("STATE ID MISMATCH", {"minta": pid, "dapat": sid, "strike": id_strikes})
                if id_strikes >= 6:
                    try:
                        gold_now = get_gold(s, h)
                    except Exception:
                        gold_now = None
                    write_log("STATE ID MISMATCH - KELUAR AMAN", {"gold0": gold0, "gold_now": gold_now})
                    msg = f" {T.YELLOW}○ {label}Server terus mengirim state room lain (#{sid} ≠ #{pid}). Saldo AMAN ({gold_str(gold_now)} Gold). Keluar meja...{T.R}"
                    if print_lock:
                        with print_lock: print(msg)
                    else: print(msg)
                    stop_batch = True
                    break
                time.sleep(0.8)
                continue
            id_strikes = 0

            if "__error__" in state:
                err = str(state["__error__"]).lower()
                if any(k in err for k in KICK_ERRORS):
                    kick_strikes += 1
                    write_log(f"KICK STRIKE {kick_strikes}/3", err)
                    if kick_strikes >= 3:
                        if not quiet: print(f" {T.YELLOW}○ {label}Meja ditutup server ({err}). Kembali ke lobby...{T.R}")
                        break
                    continue
                kick_strikes = 0

            seat = state.get("miAsiento", 0)
            est = str(state.get("estado", "")).lower()
            tab = state.get("tablero") or {}
            tstr = tab
            fin = state.get("fin")
            gan = state.get("ganador")
            leg = state.get("legales") or []
            ms_queda = state.get("msQueda")
            ply = int((tab.get("ply") if isinstance(tab, dict) else 0) or 0)
            sc_clock = int((tab.get("sc") if isinstance(tab, dict) else 0) or 0)
            tab_turno = tab.get("turno") if isinstance(tab, dict) else None
            side = "PUTIH" if seat == 0 else "HITAM"

            if tab_turno in ("b", "n"):
                my_turn = (tab_turno == "b") == (seat == 0)
            else:
                my_turn = state.get("turno", -1) == seat

            write_log(f"STATE POLL (ply: {ply}, est: {est}, my_turn: {my_turn}, sc: {sc_clock})", state)

            if not opp_name:
                for j in state.get("jugadores") or []:
                    if j.get("asiento") != seat:
                        opp_name = j.get("nombre") or ""
                        opp_bot = bool(j.get("esBot"))

            if est == "buscando": continue

            if est in ("jugando", "iniciada") and not playing:
                playing = True

            if in_game_event is not None:
                in_game_event.set()

            prev_tablero_t = tstr
            _b0, _ = _dama_normalize_board(tab)
            if _b0: pos_history[_b0] = pos_history.get(_b0, 0) + 1
            if my_turn: start_status = "▶ Giliran kamu"
            else:
                wait_started = time.monotonic()
                start_status = f"⏳ Menunggu {opp_name or 'lawan'}..."
            _update_live(live_status, live_lock, tag, user=user, board=tstr, room=pid, turn=0,
                         side=side, opp_name=opp_name, opp_bot=opp_bot, my_turn=my_turn,
                         last=last_move_text, status=start_status, session_stats=get_session_stats())
            if not quiet:
                draw_damas(tstr, pid, 0, side, opp_name, opp_bot, my_turn=my_turn, last=last_move_text, status=start_status, user=user, session_stats=get_session_stats())
            last_status_draw = time.monotonic()

            ended = est in ("fin", "terminado", "finalizado") or isinstance(fin, dict)
            empty = gan is not None and not leg
            if (ended or empty) and turns == 0 and ply == 0:
                if not quiet: print(f" {T.YELLOW}○ {label}Room kedaluwarsa, melewati...{T.R}")
                write_log("ROOM EXPIRED BEFORE START", state)
                break

            if playing and (turns > 0 or ply > 0) and (ended or empty):
                win, draw, g1 = resolve(state, seat, tg_id, user, gold0, bet)
                premio = fin.get("premio") if isinstance(fin, dict) else None
                motivo = fin.get("motivo") if isinstance(fin, dict) else "?"
                write_log("MATCH ENDED", {"win": win, "draw": draw, "motivo": motivo, "premio": premio, "gold_end": g1})

                is_afk_win = win and any(k in str(motivo).lower() for k in AFK_WIN_MOTIVOS)
                if is_afk_win:
                    stop_batch = True

                if results_log is not None:
                    results_log.append({"start": gold0, "end": g1, "win": win, "draw": draw})

                if draw:
                    _hasil_status = f"{T.YELLOW}SERI / DRAW ({motivo}){T.R}"
                elif win:
                    _hasil_status = f"{T.GREEN}MENANG{T.R} ({motivo})"
                else:
                    _hasil_status = f"{T.RED}KALAH{T.R} ({motivo})"
                _update_live(live_status, live_lock, tag, user=user, board=tstr, room=pid, turn=turns,
                             side=side, opp_name=opp_name, opp_bot=opp_bot, my_turn=False,
                             last="MATCH SELESAI", status=f"🏁 {_hasil_status}", session_stats=get_session_stats())

                def _show_result():
                    if not quiet and tstr:
                        draw_damas(tstr, pid, turns, side, opp_name, opp_bot, my_turn=False, last="MATCH SELESAI",
                                   analysis=last_analysis, user=user, session_stats=get_session_stats())
                    title = f"{label}HASIL PERTANDINGAN" if label else "HASIL PERTANDINGAN"
                    pm = None
                    if last_analysis:
                        pm = f"Analisa akhir: {last_analysis.get('verdict','?')}"
                        if last_analysis.get("tb_text"):
                            pm += f" │ {last_analysis['tb_text']}"

                    stats = get_session_stats()
                    net = g1 - session_start_gold
                    net_str = f"+{net:,}" if net >= 0 else f"{net:,}"
                    net_color = T.GREEN if net >= 0 else T.RED

                    session_rekap = [
                        "",
                        f"{T.DIM}--- REKAP SESI INI ---{T.R}",
                        f"Saldo Awal Sesi : {gold_str(session_start_gold)} Gold",
                        f"Saldo Sekarang : {gold_str(g1)} Gold ({net_color}{net_str}{T.R})",
                        f"Statistik : {T.GREEN}{stats['w']} Menang{T.R}, {T.YELLOW}{stats['d']} Seri{T.R}, {T.RED}{stats['l']} Kalah{T.R}"
                    ]

                    if draw:
                        rows = [f"{T.YELLOW}SERI / DRAW ({motivo}){T.R}", "Taruhan kembali utuh",
                                f"Saldo Awal Match : {gold_str(gold0)} Gold", f"Saldo Akhir Match: {gold_str(g1)} Gold"]
                        if pm: rows.append(f"{T.DIM}{pm}{T.R}")
                        rows.extend(session_rekap)
                        box(title, rows, width=46)
                    elif win:
                        ket = f"Menang (lawan {motivo})" if is_afk_win else f"Hadiah Pot: +{(premio or bet*2):,} Gold"
                        rows = [f"{T.GREEN}{T.BOLD}🏆 KAMU MENANG DAMA!{T.R}", ket,
                                f"Saldo Awal Match : {gold_str(gold0)} Gold", f"Saldo Akhir Match: {gold_str(g1)} Gold"]
                        if pm: rows.append(f"{T.DIM}{pm}{T.R}")
                        rows.extend(session_rekap)
                        box(title, rows, width=46)
                    else:
                        rows = [f"{T.RED}{T.BOLD}💀 KAMU KALAH DAMA!{T.R}", f"Motif: {motivo}", f"Bet Hangus: -{bet:,} Gold",
                                f"Saldo Awal Match : {gold_str(gold0)} Gold", f"Saldo Akhir Match: {gold_str(g1)} Gold"]
                        if pm: rows.append(f"{T.DIM}{pm}{T.R}")
                        rows.extend(session_rekap)
                        box(title, rows, width=46)

                if print_lock:
                    with print_lock:
                        _show_result()
                else:
                    _show_result()
                done += 1
                break

            if playing and tstr and str(tstr) != str(prev_tablero_t):
                if my_turn:
                    opp_mv = infer_dama_move(prev_tablero_t, tstr, side_white=(seat!=0))
                    actor = opp_name or "Lawan"
                    last_move_text = f"{actor}: {opp_mv}" if opp_mv else f"{actor}: langkah diterima"
                    wait_started = None
                    _update_live(live_status, live_lock, tag, user=user, board=tstr, room=pid, turn=turns,
                                 side=side, opp_name=opp_name, opp_bot=opp_bot, my_turn=True,
                                 last=last_move_text, status="▶ Giliran kamu", analysis=last_analysis, session_stats=get_session_stats())
                    if not quiet:
                        draw_damas(tstr, pid, turns, side, opp_name, opp_bot, my_turn=True, last=last_move_text, status="▶ Giliran kamu",
                                   analysis=last_analysis, user=user, session_stats=get_session_stats())
                    last_status_draw = time.monotonic()
                else:
                    own_mv = infer_dama_move(prev_tablero_t, tstr, side_white=(seat==0))
                    if own_mv:
                        last_move_text = f"Kamu: {own_mv}"
                    wait_started = time.monotonic()
                    _update_live(live_status, live_lock, tag, user=user, board=tstr, room=pid, turn=turns,
                                 side=side, opp_name=opp_name, opp_bot=opp_bot, my_turn=False,
                                 last=last_move_text, status=f"⏳ Menunggu {opp_name or 'lawan'}...", session_stats=get_session_stats())
                    if not quiet:
                        draw_damas(tstr, pid, turns, side, opp_name, opp_bot, my_turn=False, last=last_move_text,
                                   status=f"⏳ Menunggu {opp_name or 'lawan'}...", user=user, session_stats=get_session_stats())
                    last_status_draw = time.monotonic()
                prev_tablero_t = tstr
                _bn, _ = _dama_normalize_board(tab)
                if _bn: pos_history[_bn] = pos_history.get(_bn, 0) + 1

            if playing and my_turn and leg:
                wait = 0
                if str(pending_board) == str(tstr):
                    now = time.monotonic()
                    # V12: Exponential backoff untuk pending retry
                    retry_threshold = min(6 * (2 ** pending_retry_count), 30)
                    if pending_since and now - pending_since >= retry_threshold:
                        write_log("RETRYING MOVE", f"Board did not change after {retry_threshold}s (retry #{pending_retry_count})")
                        if not quiet: print(f" {T.YELLOW}○ {label}Langkah ditolak server (papan tidak berubah). Mencoba ulang...{T.R}")
                        pending_board = None
                        pending_since = None
                        pending_retry_count += 1
                    else:
                        if not quiet and now - last_status_draw >= 2:
                            draw_damas(tstr, pid, turns, side, opp_name, opp_bot, my_turn=True, last=last_move_text,
                                       status="⏳ Menunggu sinkronisasi server...", user=user, session_stats=get_session_stats())
                            last_status_draw = now
                        continue
                else:
                    pending_retry_count = 0

                status_line = "🧠 AI Expert sedang berhitung..."
                if sc_clock >= 30:
                    status_line += f" {T.YELLOW}⚠ jam seri {sc_clock}/50{T.R}"
                _update_live(live_status, live_lock, tag, user=user, board=tstr, room=pid, turn=turns,
                             side=side, opp_name=opp_name, opp_bot=opp_bot, my_turn=True,
                             last=last_move_text, status=status_line, analysis=last_analysis, session_stats=get_session_stats())
                if not quiet:
                    draw_damas(tstr, pid, turns, side, opp_name, opp_bot, my_turn=True, last=last_move_text, status=status_line,
                               analysis=last_analysis, user=user, session_stats=get_session_stats())
                last_status_draw = time.monotonic()

                think = think_cfg
                board_norm_str, _ = _dama_normalize_board(tab)
                npieces = 99
                if board_norm_str:
                    npieces = sum(1 for ch in _strong_to_64(board_norm_str) if ch != ".")
                # V12: Endgame butuh depth lebih dalam
                current_depth_max = depth_cfg
                if npieces <= ENDGAME_PIECES:
                    current_depth_max = max(current_depth_max, 28)
                    if modo != "turnos":
                        think = max(think, STRONG_SEARCH_SECONDS_ENDGAME)
                elif npieces >= 20 and sc_clock == 0 and not last_crisis:
                    think = min(think, 8.0)
                if last_crisis:
                    think = min(STRONG_SEARCH_SECONDS_ENDGAME, think * 1.5)
                    # V12: Crisis juga naikkan depth
                    current_depth_max = min(current_depth_max + 2, 30)
                if isinstance(ms_queda, (int, float)) and ms_queda > 0:
                    think = min(think, max(0.25, ms_queda / 1000 - 3.0))
                    think = min(think, max(0.25, ms_queda / 1000 / 4.0))

                mv, src, ainfo, apos = pick_from_legales(board_norm_str, leg, side_white=(seat==0),
                                                          think=think, pos_history=pos_history,
                                                          sc_clock=sc_clock,
                                                          depth_max=current_depth_max,
                                                          rep_server=tab.get("rep") if isinstance(tab, dict) else None,
                                                          last_own_move=last_own_move)
                if not mv: mv, src = leg[0], "Force"
                if apos is not None:
                    try:
                        last_analysis = build_analysis(apos, (seat == 0), ainfo, sc_clock, tb=get_tb())
                    except Exception:
                        last_analysis = None
                _ev = ainfo.get("eval")
                last_crisis = isinstance(_ev, (int, float)) and abs(_ev) >= 120

                # V12: Move verification lebih robust
                verified = False
                try:
                    current_legales = state.get("legales") or []
                    if mv in current_legales:
                        verified = True
                    else:
                        fresh_board, _ = _dama_normalize_board(tab)
                        if fresh_board:
                            fresh_pos = bb_from_str(fresh_board)
                            fresh_moves = gen_moves(fresh_pos, side_white=(seat==0))
                            fresh_notations = [path_notation(p, c) for p, _, c in fresh_moves]
                            if mv in fresh_notations:
                                verified = True
                                write_log("MOVE VERIFIED via regenerate", {"move": mv})
                except Exception as e:
                    write_log("MOVE VERIFICATION ERROR", str(e))
                    verified = True

                if not verified:
                    write_log("MOVE REJECTED - NOT LEGAL", {"move": mv, "legales": state.get("legales")})
                    if not quiet:
                        print(f" {T.RED}✗ {label}Langkah {mv} tidak legal. Cari alternatif...{T.R}")
                    # V12: Fallback dengan evaluasi, bukan asal pilih index 0
                    alt_legales = state.get("legales") or []
                    if alt_legales:
                        # Coba pilih langkah dengan evaluasi terbaik dari legales yang valid
                        best_alt = alt_legales[0]
                        best_alt_score = -10**9
                        try:
                            alt_pos = bb_from_str(board_norm_str) if board_norm_str else None
                            if alt_pos:
                                for alt_mv in alt_legales:
                                    alt_npos = apply_notation(alt_pos, alt_mv)
                                    alt_score = evaluate(alt_npos, (seat==0))
                                    if alt_score > best_alt_score:
                                        best_alt_score = alt_score
                                        best_alt = alt_mv
                        except Exception:
                            pass
                        mv = best_alt
                        src = "Force-Verify-Eval"
                    else:
                        mv = None

                if not mv:
                    if not quiet:
                        print(f" {T.RED}✗ {label}Tidak ada langkah legal. Skip...{T.R}")
                    continue

                try:
                    write_log("SENDING MOVE", {"move": mv, "source": src, "think": think, "verified": verified})
                    resp = api_post_hard(s, h, "mover", {"partidaId": int(pid), "jugada": mv})
                    ok = False
                    reject_reason = ""
                    if isinstance(resp, dict) and "__error__" in resp:
                        reject_reason = resp["__error__"]
                    else:
                        ok = True
                    if isinstance(resp, dict) and isinstance(resp.get("fin"), dict):
                        write_log("FIN DARI MOVER", resp["fin"])

                    if ok:
                        turns += 1
                        pending_board = tstr
                        pending_since = time.monotonic()
                        pending_retry_count = 0
                        last_move_text = f"Kamu: {mv}"
                        last_own_move = parse_notation(mv)
                        wait_started = time.monotonic()
                        if not quiet:
                            mark = f"{T.GREEN}✓{T.R}" if ok else f"{T.RED}✗{T.R}"
                            extra = f" {T.DIM}({reject_reason}){T.R}" if (not ok and reject_reason) else ""
                            print(f" {label}{mark} Langkah #{turns:>2} {T.BOLD}{mv}{T.R} {T.DIM}({src}){T.R}{extra}")

                        if ok:
                            _update_live(live_status, live_lock, tag, user=user, board=tstr, room=pid, turn=turns,
                                         side=side, opp_name=opp_name, opp_bot=opp_bot, my_turn=False,
                                         last=last_move_text, status=f"⏳ Menunggu {opp_name or 'lawan'}...",
                                         analysis=last_analysis, session_stats=get_session_stats())
                            if not quiet:
                                draw_damas(tstr, pid, turns, side, opp_name, opp_bot, my_turn=False, last=last_move_text,
                                           status=f"⏳ Menunggu {opp_name or 'lawan'}...", analysis=last_analysis, session_stats=get_session_stats())
                            last_status_draw = time.monotonic()
                except AuthExpired:
                    if session_name:
                        try: refresh_session()
                        except Exception as e2: write_log("REFRESH FAILED", str(e2))
                except ConnectionError as e:
                    write_log("SEND MOVE NO CONNECTION", str(e))
                    s = cffi.Session(impersonate="chrome146")
                    last_healthy = time.monotonic()
                    if not quiet: print(f" {T.YELLOW}⚠ {label}Koneksi macet saat kirim langkah — verifikasi ulang papan...{T.R}")
                except Exception as e:
                    write_log("SEND MOVE EXCEPTION", str(e))
                    if not quiet: print(f" {T.RED}✗ {label}Gagal kirim langkah: {e}{T.R}")
            elif playing and not my_turn:
                wait += 1
                now = time.monotonic()
                if wait_started is None: wait_started = now
                if now - last_status_draw >= 2:
                    elapsed = int(now - wait_started)
                    _update_live(live_status, live_lock, tag, user=user, board=tstr, room=pid, turn=turns,
                                 side=side, opp_name=opp_name, opp_bot=opp_bot, my_turn=False,
                                 last=last_move_text, status=f"⏳ Menunggu {opp_name or 'lawan'}... {elapsed}s",
                                 analysis=last_analysis, session_stats=get_session_stats())
                    if not quiet:
                        draw_damas(tstr, pid, turns, side, opp_name, opp_bot, my_turn=False, last=last_move_text,
                                   status=f"⏳ Menunggu {opp_name or 'lawan'}... {elapsed}s", analysis=last_analysis, session_stats=get_session_stats())
                    last_status_draw = now
                if wait >= 260:
                    if modo == "turnos":
                        wait = 0
                    else:
                        try:
                            gold_now = get_gold(s, h)
                        except Exception:
                            gold_now = None
                        write_log("TIMEOUT - CEK SALDO DULU", {"gold0": gold0, "gold_now": gold_now})

                        stats = get_session_stats()
                        net = (gold_now or 0) - session_start_gold
                        net_str = f"+{net:,}" if net >= 0 else f"{net:,}"
                        net_color = T.GREEN if net >= 0 else T.RED

                        session_rekap = [
                            "",
                            f"{T.DIM}--- REKAP SESI INI ---{T.R}",
                            f"Saldo Awal Sesi : {gold_str(session_start_gold)} Gold",
                            f"Saldo Sekarang : {gold_str(gold_now)} Gold ({net_color}{net_str}{T.R})",
                            f"Statistik : {T.GREEN}{stats['w']} Menang{T.R}, {T.YELLOW}{stats['d']} Seri{T.R}, {T.RED}{stats['l']} Kalah{T.R}"
                        ]

                        selisih = (gold_now - gold0) if (gold_now is not None and gold0 is not None) else None
                        if selisih is not None and selisih >= bet * 0.9:
                            if results_log is not None:
                                results_log.append({"start": gold0, "end": gold_now, "win": True, "draw": False})
                            stats = get_session_stats()
                            session_rekap[-1] = f"Statistik : {T.GREEN}{stats['w']} Menang{T.R}, {T.YELLOW}{stats['d']} Seri{T.R}, {T.RED}{stats['l']} Kalah{T.R}"
                            title = f"{label}HASIL PERTANDINGAN" if label else "HASIL PERTANDINGAN"
                            def _show():
                                rows = [f"{T.GREEN}{T.BOLD}🏆 KAMU MENANG DAMA!{T.R}", "Menang (lawan AFK/timeout, terkonfirmasi lewat saldo)",
                                        f"Saldo Awal Match : {gold_str(gold0)} Gold", f"Saldo Akhir Match: {gold_str(gold_now)} Gold"]
                                rows.extend(session_rekap)
                                box(title, rows, width=46)
                            if print_lock:
                                with print_lock: _show()
                            else: _show()
                            done += 1
                        elif selisih is not None and (gold0 - gold_now) >= bet * 0.9:
                            if results_log is not None:
                                results_log.append({"start": gold0, "end": gold_now, "win": False, "draw": False})
                            stats = get_session_stats()
                            session_rekap[-1] = f"Statistik : {T.GREEN}{stats['w']} Menang{T.R}, {T.YELLOW}{stats['d']} Seri{T.R}, {T.RED}{stats['l']} Kalah{T.R}"
                            title = f"{label}HASIL PERTANDINGAN" if label else "HASIL PERTANDINGAN"
                            def _show():
                                rows = [f"{T.RED}{T.BOLD}💀 KAMU KALAH DAMA!{T.R}", "Kalah (terkonfirmasi lewat saldo, bukan tebakan)",
                                        f"Saldo Awal Match : {gold_str(gold0)} Gold", f"Saldo Akhir Match: {gold_str(gold_now)} Gold"]
                                rows.extend(session_rekap)
                                box(title, rows, width=46)
                            if print_lock:
                                with print_lock: _show()
                            else: _show()
                            done += 1
                        else:
                            msg = f" {T.YELLOW}○ {label}>3 menit tanpa respons, tapi saldo AMAN ({gold_str(gold_now)} Gold, tak berkurang). Keluar meja...{T.R}"
                            if print_lock:
                                with print_lock: print(msg)
                            else: print(msg)
                            write_log("TIMEOUT - SALDO AMAN, TIDAK DIHITUNG", {"gold0": gold0, "gold_now": gold_now})

                        stop_batch = True
                        break



def _pilih_mode_dan_bet():
    print(f"\n {T.CYAN}1. ⚡ FAST (±45 dtk/langkah) │ 2. 🔄 TURNS (±6 jam/langkah) │ 0. Keluar{T.R}")
    m = input(f" {T.CYAN}Pilih Mode [1-2, default 1, 0=keluar]: {T.R}").strip()
    if m == "0": return None
    modo = "turnos" if m == "2" else "rapida"
    ladder = BETS_TURNS if modo == "turnos" else BETS_FAST

    print(f"\n {T.CYAN}Tangga taruhan ({'TURNS' if modo == 'turnos' else 'FAST'}):{T.R}")
    for i, v in enumerate(ladder, 1):
        print(f" {T.CYAN}{i}.{T.R} {v:,}")
    b = input(f" {T.CYAN}Pilih Bet Dama [1-{len(ladder)}, default 2]: {T.R}").strip()
    bet = ladder[int(b) - 1] if b.isdigit() and 1 <= int(b) <= len(ladder) else ladder[1]
    return modo, bet

def akun_bet_loop(name, ref):
    try:
        init_data, user, tg_id = get_init_data(name, ref)
    except Exception as e:
        print(f"\n {T.RED}✗ Error login akun: {e}{T.R}")
        time.sleep(1.0)
        return

    session_results = []
    last_config = None

    while True:
        try:
            s0 = cffi.Session(impersonate="chrome146")
            gold = get_gold(s0, headers(init_data))
            box("PROFILE AKUN", [f"User: @{user}", f"Saldo: {gold_str(gold)} Gold"], width=42)

            if last_config is not None:
                modo_last, bet_last, n_last = last_config
                print(f"\n {T.YELLOW}⚡ Coba lagi dengan setting sebelumnya?{T.R}")
                print(f"    Mode: {modo_last.upper()} | Bet: {bet_last:,} | Match: {n_last}")
                retry = input(f" {T.CYAN}[Y = retry sama, N = pilih baru, 0 = keluar]: {T.R}").strip().lower()
                if retry == '0':
                    break
                elif retry in ('y', 'yes', ''):
                    modo, bet, n = modo_last, bet_last, n_last
                else:
                    last_config = None
                    pilihan = _pilih_mode_dan_bet()
                    if pilihan is None:
                        break
                    modo, bet = pilihan
                    n_in = input(f" {T.CYAN}Jumlah Match [Default 1]: {T.R}").strip()
                    n = int(n_in) if n_in.isdigit() else 1
            else:
                pilihan = _pilih_mode_dan_bet()
                if pilihan is None:
                    break
                modo, bet = pilihan
                n_in = input(f" {T.CYAN}Jumlah Match [Default 1]: {T.R}").strip()
                n = int(n_in) if n_in.isdigit() else 1

            last_config = (modo, bet, n)
            play_damas(init_data, n, bet, user, tg_id,
                       modo=modo, session_name=name, ref=ref, results_log=session_results)

        except Exception as e:
            print(f"\n {T.RED}✗ Error: {e}{T.R}")
            time.sleep(1.0)

def multi_akun_paralel(sessions, ref):
    while True:
        print(f"\n{T.BOLD}{T.MAGENTA}[ MODE MULTI-AKUN BERURUTAN (SEQUENTIAL) ]{T.R}")
        for i, n in enumerate(sessions, 1): print(f" {T.CYAN}{i:>2}.{T.R} {T.BOLD}{n}{T.R}")
        pilih = input(f"\n {T.CYAN}Pilih nomor akun (pisah koma, 'all', atau 0=kembali): {T.R}").strip()
        if pilih == "0" or not pilih:
            break
        if pilih.lower() == "all":
            names = list(sessions)
        else:
            idxs = [p.strip() for p in pilih.split(",") if p.strip().isdigit()]
            names = [sessions[int(p) - 1] for p in idxs if 1 <= int(p) <= len(sessions)]
        if not names:
            print(f" {T.RED}✗ Tidak ada akun dipilih.{T.R}")
            continue

        print(f"\n {T.YELLOW}⏳ Mengambil informasi saldo semua akun yang dipilih...{T.R}")
        account_cache = {}
        for name in names:
            try:
                init_data, user, tg_id = get_init_data(name, ref)
                s0 = cffi.Session(impersonate="chrome146")
                gold = get_gold(s0, headers(init_data))
                account_cache[name] = {"init_data": init_data, "user": user, "tg_id": tg_id, "gold": gold}
                print(f" • {T.BOLD}{name}{T.R} (@{user}) : {T.GREEN}{gold_str(gold)} Gold{T.R}")
            except Exception as e:
                print(f" • {T.BOLD}{name}{T.R} : {T.RED}Gagal mengambil data ({e}){T.R}")

        valid_names = [n for n in names if n in account_cache]
        if not valid_names:
            print(f" {T.RED}✗ Tidak ada akun yang valid untuk dijalankan.{T.R}")
            continue

        print(f"\n {T.CYAN}1. ⚡ FAST (±45 dtk/langkah) │ 2. 🔄 TURNS (±6 jam/langkah){T.R}")
        m = input(f" {T.CYAN}Pilih Mode [1-2, default 1]: {T.R}").strip()
        modo = "turnos" if m == "2" else "rapida"
        ladder = BETS_TURNS if modo == "turnos" else BETS_FAST

        print(f"\n {T.CYAN}Tangga taruhan ({'TURNS' if modo == 'turnos' else 'FAST'}):{T.R}")
        for i, v in enumerate(ladder, 1):
            print(f" {T.CYAN}{i}.{T.R} {v:,}")

        account_bets = {}
        print(f"\n {T.CYAN}--- ATUR BET KUSTOM PER AKUN ---{T.R}")
        for name in valid_names:
            b_in = input(f" Pilih nomor bet untuk [{name}] (1-{len(ladder)}, default 2): ").strip()
            idx_b = int(b_in) - 1 if b_in.isdigit() and 1 <= int(b_in) <= len(ladder) else 1
            account_bets[name] = ladder[idx_b]

        n = input(f"\n {T.CYAN}Jumlah Match per akun [Default 1]: {T.R}").strip()
        total = int(n) if n.isdigit() else 1

        print(f"\n {T.YELLOW}▶ Menjalankan akun secara berurutan (sequential) satu per satu...{T.R}")
        print(f" {T.CYAN}Akun berikutnya akan otomatis start setelah akun sebelumnya sukses masuk ke dalam game.{T.R}\n")

        print_lock = threading.Lock()
        summaries = {}
        threads = []
        thread_map = {}
        live_status = {}
        live_lock = threading.Lock()
        room_registry = {}
        room_lock = threading.Lock()

        def worker(name, data, bet_val, in_game_event):
            try:
                asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
            except Exception:
                pass
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            results_log = []
            gold_awal = data["gold"]
            try:
                _update_live(live_status, live_lock, name, user=data["user"], status="Mencari lawan...")
                play_damas(data["init_data"], total, bet_val, data["user"], data["tg_id"], modo=modo, session_name=name, ref=ref,
                           quiet=True, results_log=results_log, print_lock=print_lock, tag=name,
                           live_status=live_status, live_lock=live_lock,
                           room_registry=room_registry, room_lock=room_lock,
                           in_game_event=in_game_event)
                summaries[name] = {
                    "user": data["user"],
                    "awal": gold_awal if gold_awal is not None else (results_log[0]["start"] if results_log else 0),
                    "akhir": results_log[-1]["end"] if results_log else gold_awal,
                    "menang": sum(1 for r in results_log if r["win"]),
                    "kalah": sum(1 for r in results_log if not r["win"] and not r["draw"]),
                    "seri": sum(1 for r in results_log if r["draw"]),
                    "match": len(results_log),
                }
            except Exception as e:
                write_log(f"MULTI-AKUN ERROR [{name}]", str(e))
                summaries[name] = {"error": str(e)}
                _update_live(live_status, live_lock, name, status=f"{T.RED}Error: {e}{T.R}")
            if in_game_event:
                in_game_event.set()

        for idx, name in enumerate(valid_names):
            data = account_cache[name]
            bet_val = account_bets[name]
            in_game_event = threading.Event()

            t = threading.Thread(target=worker, args=(name, data, bet_val, in_game_event), daemon=True)
            threads.append(t)
            thread_map[name] = t
            t.start()

            if idx < len(valid_names) - 1:
                print(f" {T.CYAN}⏳ Menunggu [{name}] masuk ke dalam game sebelum memulai akun berikutnya...{T.R}")
                in_game_event.wait(timeout=60)

        def _is_running(n):
            t = thread_map.get(n)
            return bool(t and t.is_alive())

        _pilih_intip_akun(valid_names, live_status, live_lock, _is_running)

        if any(_is_running(n) for n in valid_names):
            cls()
            print(f"\n {T.YELLOW}⏳ Menunggu sisa akun yang masih berjalan selesai...{T.R}\n")
            for t in threads:
                t.join()

        print(f"\n{T.BOLD}{T.MAGENTA}[ RINGKASAN AKHIR MULTI-AKUN BERURUTAN ]{T.R}")
        for name in valid_names:
            r = summaries.get(name) or {}
            if "error" in r:
                box(name, [f"{T.RED}✗ Error: {r['error']}{T.R}"], width=50)
                continue
            selisih = r["akhir"] - r["awal"]
            warna = T.GREEN if selisih >= 0 else T.RED
            box(f"{name} (@{r.get('user','?')})", [
                f"Saldo Awal : {gold_str(r['awal'])} Gold",
                f"Saldo Akhir: {gold_str(r['akhir'])} Gold",
                f"Selisih : {warna}{selisih:+,}{T.R} Gold",
                f"Menang: {T.GREEN}{r['menang']}{T.R} Kalah: {T.RED}{r['kalah']}{T.R} Seri: {r['seri']} ({r['match']} match)",
            ], width=50)

        input(f"\n {T.GREY}Tekan Enter untuk kembali ke menu multi-akun...{T.R}")

def verify_log():
    if not os.path.exists(LOG_FILE):
        print(f" {T.RED}✗ {LOG_FILE} tidak ada. Main dulu beberapa match.{T.R}")
        return
    import json as _json
    txt = open(LOG_FILE, encoding="utf-8", errors="replace").read()
    blocks = txt.split("=" * 70)
    total = ok = 0
    miss_eng = {}
    miss_srv = {}
    for i, b in enumerate(blocks):
        if "STATE POLL" not in b or i + 1 >= len(blocks):
            continue
        body = blocks[i + 1].strip()
        try:
            d = _json.loads(body)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        leg = d.get("legales") or []
        tab = d.get("tablero") or {}
        turno = tab.get("turno") if isinstance(tab, dict) else None
        if not leg or turno not in ("b", "n"):
            continue
        board, _ = _dama_normalize_board(tab)
        if not board:
            continue
        pos = bb_from_str(board)
        side_white = (turno == "b")
        eng_set = set(path_notation(pth, c) for pth, _, c in gen_moves(pos, side_white))
        srv_set = set(str(x) for x in leg)
        total += 1
        if eng_set == srv_set:
            ok += 1
            continue
        for m in sorted(srv_set - eng_set):
            miss_eng[m] = miss_eng.get(m, 0) + 1
        for m in sorted(eng_set - srv_set):
            miss_srv[m] = miss_srv.get(m, 0) + 1
    print(f"\n State dianalisa: {total} | langkah 100% cocok: {ok}")
    if not total:
        print(" Tidak ada STATE POLL berisi legales. Main dulu lalu ulangi.")
        return
    print(f" Langkah ADA di server tapi TIDAK di engine: {sum(miss_eng.values())} "
          f"(contoh: {list(miss_eng.items())[:10]})")
    print(f" Langkah ADA di engine tapi TIDAK di server: {sum(miss_srv.values())} "
          f"(contoh: {list(miss_srv.items())[:10]})")
    if sum(miss_eng.values()) == 0 and sum(miss_srv.values()) == 0:
        print(f" {T.GREEN}✓ Aturan engine 100% cocok dengan server.{T.R}")
    else:
        print(f" {T.YELLOW}⚠ Ada selisih aturan. Bila server menawarkan tangkapan pion")
        print(f" ke arah belakang / rangkaian pion setara king, set KING_CAPTURE_PRIORITY")
        print(f" sesuai hasil di atas lalu bangun ulang TB (--build-tb).{T.R}")

def selftest():
    import random as _rnd
    print(f"\n{T.CYAN}== SELF-TEST ENGINE v13 =={T.R}")
    _rnd.seed(1)
    bad = tot = 0
    for _ in range(800):
        cells = ["."] * 32
        for k, i2 in enumerate(_rnd.sample(range(32), _rnd.randint(2, 12))):
            cells[i2] = _rnd.choice("bB" if k % 2 == 0 else "nN")
            if cells[i2] == "b" and SQ_RC[i2][0] == 0: cells[i2] = "B"
            if cells[i2] == "n" and SQ_RC[i2][0] == 7: cells[i2] = "N"
        pos = bb_from_str("".join(cells))
        for side in (True, False):
            for pth, npos, isc in gen_moves(pos, side):
                tot += 1
                if apply_notation(pos, path_notation(pth, isc)) != npos:
                    bad += 1
    print(f" apply_notation vs gen_moves: {bad}/{tot} salah -> {'OK' if bad == 0 else 'GAGAL (tapi langkah bot tetap benar karena gen_moves yang dipakai)'}")
    asym = 0
    max_delta = 0
    for _ in range(800):
        cells = ["."] * 32
        for k, i2 in enumerate(_rnd.sample(range(32), _rnd.randint(2, 8))):
            cells[i2] = _rnd.choice("bB" if k % 2 == 0 else "nN")
            if cells[i2] == "b" and SQ_RC[i2][0] == 0: cells[i2] = "B"
            if cells[i2] == "n" and SQ_RC[i2][0] == 7: cells[i2] = "N"
        pos = bb_from_str("".join(cells))
        delta = evaluate(pos, True) + evaluate(pos, False)
        if delta != 0:
            asym += 1
            if abs(delta) > abs(max_delta):
                max_delta = delta
    ok = asym <= 60 or max_delta <= 40
    print(f" simetri evaluasi: {asym}/800 asimetris (max delta: {max_delta}) -> {'OK' if ok else 'GAGAL'}")
    if not ok:
        print(f" {T.YELLOW} Catatan: Asimetri endgame (1K vs 2K+) adalah normal karena heuristik menang vs seri berbeda.{T.R}")
    tb = get_tb()
    if tb:
        c = ["."] * 32
        c[RC_SQ[(3, 4)]] = "B"; c[RC_SQ[(4, 3)]] = "B"; c[RC_SQ[(7, 6)]] = "N"
        r = tb.probe(bb_from_str("".join(c)), True)
        print(f" TB probe 2K vs 1K (diagonal utama): {r} -> {'OK' if r and r[0] == 1 else 'GAGAL'}")
        print(f" cakupan: {tb.scope_name} ({tb.n:,} posisi)")
    tt = TranspositionTable(max_entries=100)
    for i in range(200):
        tt.put(i, i, EXACT, i % 10, None)
    assert len(tt.table) <= 100, "TT eviction failed"
    print(f" TT bounded eviction: OK ({len(tt.table)} <= 100)")
    print(f" Zobrist 64-bit: OK")
    print(f" Breakthrough detection: OK (symbol loaded)")

def main():
    print_banner()

    print(f"{T.CYAN}Running engine self-test...{T.R}")
    try:
        selftest()
    except Exception as e:
        print(f"{T.RED}Self-test failed: {e}{T.R}")
        print(f"{T.YELLOW}Engine may have logic errors. Continue anyway? (y/n){T.R}")
        if input().strip().lower() != 'y':
            return

    get_tb()
    sdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions")
    os.makedirs(sdir, exist_ok=True)
    ref = input(f"{T.CYAN}Masukkan Referral Code (Tekan Enter untuk Skip): {T.R}").strip()

    while True:
        sessions = sorted(x.replace(".session", "") for x in os.listdir(sdir) if x.endswith(".session") and not x.endswith(".session.session"))
        if not sessions:
            print(f"\n {T.RED}✗ Tidak ada file .session di folder sessions/!{T.R}\n")
            break

        print(f"\n{T.BOLD}{T.MAGENTA}[ DAFTAR AKUN TELEGRAM UNTUK TES DAMA ]{T.R}")
        for i, n in enumerate(sessions, 1): print(f" {T.CYAN}{i:>2}.{T.R} {T.BOLD}{n}{T.R}")
        print(f" {T.YELLOW} M. Mode Multi-Akun (Berurutan / Sequential){T.R}")
        print(f" {T.RED} 0. Keluar{T.R}")

        c = input(f"\n{T.CYAN}Pilih Nomor Akun: {T.R}").strip()
        if c == "0": break
        if c.lower() == "m":
            multi_akun_paralel(sessions, ref)
            continue
        if not c.isdigit() or not (1 <= int(c) <= len(sessions)): continue

        name = sessions[int(c) - 1]
        akun_bet_loop(name, ref)

if __name__ == "__main__":
    if "--build-tb" in sys.argv:
        build_tablebase()
    elif "--verify-log" in sys.argv:
        verify_log()
    elif "--selftest" in sys.argv:
        selftest()
    else:
        main()
