#!/usr/bin/env python3
"""Remember which lane an open trade belongs to.
A restart must not scratch a daily trade, or any trade whose clock was just reset, because price is a hair the wrong side of the 1h average.
"""
import os
import shutil
import py_compile

TARGET = "main.py"
BACKUP = "main.py.bak_adopt"

HELPERS = '''
def _open_lane_path() -> str:
    return str(getattr(config, "OPEN_LANE_PATH", "phoenix_open_lanes.json"))


def _read_lane_book() -> dict:
    path = _open_lane_path()
    try:
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as f:
            book = json.load(f)
        return book if isinstance(book, dict) else {}
    except Exception:
        return {}


def _write_lane_book(book: dict) -> None:
    path = _open_lane_path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(book, f)
        os.replace(tmp, path)
    except Exception as e:
        logger.warning(f"lane book write failed: {e}")


def remember_open_lane(symbol: str, payload: dict) -> None:
    book = _read_lane_book()
    book[str(symbol)] = payload
    _write_lane_book(book)


def forget_open_lane(symbol: str) -> None:
    book = _read_lane_book()
    if str(symbol) not in book:
        return
    book.pop(str(symbol), None)
    _write_lane_book(book)


def saved_open_lane(symbol: str):
    row = _read_lane_book().get(str(symbol))
    return row if isinstance(row, dict) else None


'''

CLEAR_OLD = '''def clear_symbol_occupancy(symbol: str, force: bool = False, reason: str = None):
    tag = "INVALIDATED" if reason and "INVALIDATION" in str(reason) else "CLOSED"
    occupied_symbols[symbol] = {"strategy": tag, "side": None, "ts": now_utc(), "reason": reason}
'''

CLEAR_NEW = '''def clear_symbol_occupancy(symbol: str, force: bool = False, reason: str = None):
    tag = "INVALIDATED" if reason and "INVALIDATION" in str(reason) else "CLOSED"
    occupied_symbols[symbol] = {"strategy": tag, "side": None, "ts": now_utc(), "reason": reason}
    forget_open_lane(symbol)
'''

DEFENSE_OLD = '''    peak = max(float(trade.get("peak_r") or current_r), current_r)
    trade["peak_r"] = peak
'''

DEFENSE_NEW = '''    if trade.get("daily_carry"):
        return None
    if trade.get("adopted") and not trade.get("lane_known"):
        return None
    peak = max(float(trade.get("peak_r") or current_r), current_r)
    trade["peak_r"] = peak
'''

REMEMBER_OLD = '''            append_trade_journal(
                "ENTRY", symbol, strategy_name, side, 0.0,
'''

REMEMBER_NEW = '''            remember_open_lane(symbol, {
                "side": side,
                "entry_time": now_utc().isoformat(),
                "stop_dist": float(stop_dist or 0),
                "momentum_rs": bool((quality_report or {}).get("momentum_rs")),
                "quiet_mover": bool((quality_report or {}).get("quiet_mover")),
                "impulse": bool((quality_report or {}).get("impulse")),
                "daily_carry": bool((quality_report or {}).get("daily_carry")),
                "snap": bool((quality_report or {}).get("snap")),
            })
            append_trade_journal(
                "ENTRY", symbol, strategy_name, side, 0.0,
'''

ADOPT_OLD = '''                "leverage": existing.get("leverage", config.DEFAULT_LEVERAGE) if existing else config.DEFAULT_LEVERAGE
            }
            # Always mark as occupied so no new strategy stacks on it
            mark_symbol_occupied(symbol, strategy_name, side)
'''

ADOPT_NEW = '''                "leverage": existing.get("leverage", config.DEFAULT_LEVERAGE) if existing else config.DEFAULT_LEVERAGE
            }
            row = active_trades[strategy_name][symbol]
            row["adopted"] = True
            row["lane_known"] = False
            saved = saved_open_lane(symbol)
            if isinstance(saved, dict) and str(saved.get("side") or "") == side:
                row["lane_known"] = True
                for key in ("momentum_rs", "quiet_mover", "impulse", "daily_carry", "snap"):
                    row[key] = bool(saved.get(key))
                try:
                    if float(saved.get("stop_dist") or 0) > 0:
                        row["stop_dist"] = float(saved["stop_dist"])
                except Exception:
                    pass
                try:
                    raw_t = saved.get("entry_time")
                    if raw_t:
                        et = datetime.fromisoformat(str(raw_t))
                        if et.tzinfo is None:
                            et = et.replace(tzinfo=timezone.utc)
                        row["entry_time"] = et
                except Exception:
                    pass
                logger.info(
                    f"♻️ lane restored {symbol} | daily={row.get('daily_carry')} quiet={row.get('quiet_mover')}"
                )
            # Always mark as occupied so no new strategy stacks on it
            mark_symbol_occupied(symbol, strategy_name, side)
'''

INFER_OLD = '''                open_orders = await client.futures_get_open_orders(symbol=symbol)
                has_sl = any(
'''

INFER_NEW = '''                open_orders = await client.futures_get_open_orders(symbol=symbol)
                if not row.get("lane_known") and entry_price > 0:
                    for o in open_orders or []:
                        typ = str(o.get("type") or "").upper()
                        if typ not in ("STOP_MARKET", "STOP"):
                            continue
                        try:
                            sp = float(o.get("stopPrice") or 0)
                        except Exception:
                            continue
                        if sp <= 0:
                            continue
                        gap = abs(sp - float(entry_price)) / float(entry_price)
                        if gap >= 0.025:
                            row["daily_carry"] = True
                            row["lane_known"] = True
                            logger.info(f"♻️ daily inferred {symbol} | stop={gap*100:.2f}%")
                        break
                has_sl = any(
'''


def fail(msg):
    shutil.copy2(BACKUP, TARGET)
    print(msg)
    print(f"restored from {BACKUP} — bot file was not changed")


def put(text, old, new, label):
    n = text.count(old)
    if n != 1:
        raise RuntimeError(f"{label} count={n}")
    return text.replace(old, new, 1)


def main():
    if not os.path.exists(TARGET):
        print(f"STOPPED missing {TARGET}")
        return
    shutil.copy2(TARGET, BACKUP)
    text = open(TARGET, encoding="utf-8").read().replace("\r\n", "\n").replace("\r", "\n")
    if "def remember_open_lane(" in text:
        fail("STOPPED adopt patch is already in this file")
        return
    anchor = "def clear_symbol_occupancy(symbol: str, force: bool = False, reason: str = None):\n"
    if text.count(anchor) != 1:
        fail(f"STOPPED clear count={text.count(anchor)}")
        return
    text = text.replace(anchor, HELPERS + anchor, 1)
    try:
        text = put(text, CLEAR_OLD, CLEAR_NEW, "clear")
        text = put(text, DEFENSE_OLD, DEFENSE_NEW, "defense")
        text = put(text, REMEMBER_OLD, REMEMBER_NEW, "remember")
        text = put(text, ADOPT_OLD, ADOPT_NEW, "adopt")
    except RuntimeError as e:
        fail(f"STOPPED {e}")
        return
    open(TARGET, "w", encoding="utf-8").write(text)
    try:
        py_compile.compile(TARGET, doraise=True)
    except Exception as e:
        fail(f"STOPPED compile: {e}")
        return
    print("DONE pieces=5")
    print(f"backup={BACKUP}")


if __name__ == "__main__":
    main()
