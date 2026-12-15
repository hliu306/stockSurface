#!/usr/bin/python3.12
# ══ 主板 ST 逐日标志 (baostock isST, 交易所口径) 增量刷新 → replay/st_truth_cache.parquet ══
# 周日 10:30 由 cron 调用 (非交易日)。baostock 只允许串行登录 —— 不要与别的 baostock 任务同时跑。
# 只补"上次之后"的日期 + 新候选; 每次登录只拉一个时段, 不做全量重拉 (全量约 3400 只 × 4 年, 已在 2026-12-15 做过一次)。
# 候选 = 缓存里已有的代码 (续到最新) + 现名带 ST 的主板股 + 近一年切片里被推断判过 ST 的主板股 (flags bit7)。
# 任何一只失败 → 退出码 1 (cron 报警); 已拉到的部分照常原子落盘。
# 使用方: replay_cs_build.py —— 有这份标志的行直接用 (时间点正确, 不再有右缘滞后), 没覆盖到的行才用 st_infer 推断。
import json, os, sys, time
import numpy as np, pandas as pd

B = '/mnt/e/stockSurface'; RP = f'{B}/replay'; CACHE = f'{RP}/st_truth_cache.parquet'; LOG = f'{RP}/st_truth_refresh.log'
FIRST = '2023-01-01'                                      # 新候选从这天起拉; 更早的日期靠推断
COLS = ['ts_code', 'date', 'isST', 'tradestatus']


def log(m):
    print(m, flush=True)
    with open(LOG, 'a') as f:
        f.write(time.strftime('[%m-%d %H:%M:%S] ') + m + '\n')


def main():
    t0 = time.time(); today = time.strftime('%Y-%m-%d'); ymd = lambda s: int(s.replace('-', ''))
    old = pd.read_parquet(CACHE) if os.path.exists(CACHE) else pd.DataFrame(columns=COLS)
    u2 = json.load(open(f'{RP}/universe2.json'))['items']; mainb = {x[0] for x in u2 if x[0][:2] in ('60', '00')}
    cand = {c for c in old.ts_code.unique() if c in mainb} | {x[0] for x in u2 if 'ST' in (x[1] or '') and x[0] in mainb}
    codes = json.load(open(f'{RP}/cs/_codes.json'))
    for d in json.load(open(f'{RP}/calendar.json'))['dates'][-250:]:          # 近一年切片里 bit7 = 推断 ST
        p = f'{RP}/cs/{d}.bin'
        if not os.path.exists(p):
            continue
        raw = np.fromfile(p, dtype=np.uint8); n = int(raw[:16].view('<u4')[1]); fl = raw[16 + 2 * n:16 + 3 * n]
        cand |= {codes[i] for i in np.flatnonzero(fl & 128) if codes[i] in mainb}
    last = old.groupby('ts_code').date.max().to_dict() if len(old) else {}
    tail = int(max(json.load(open(f'{RP}/calendar.json'))['dates']))   # 库内最后一个交易日 (日历里是字符串); 已拉到这一天的代码不用再查
    assert len(cand) > 100, f'候选集只有 {len(cand)} 只, 不对'           # 防空跑: 候选集理应有上千只
    todo = sorted(c for c in cand if last.get(c, 0) < tail); rows, fails, empty_run = [], [], 0
    log(f'ST 标志刷新开始: 候选 {len(todo)} 只 (缓存里 {len(last)} 只), 用时起点 {today}')
    import baostock as bs
    lg = bs.login(); assert lg.error_code == '0', f'baostock 登录失败: {lg.error_msg}'

    def q(code, sd):
        pre = 'sh' if code.startswith('6') else 'sz'; out = []
        rs = bs.query_history_k_data_plus(f'{pre}.{code[:6]}', 'date,code,isST,tradestatus', start_date=sd, end_date=today, frequency='d', adjustflag='3')
        while rs.error_code == '0' and rs.next():
            out.append(rs.get_row_data())
        return out, rs.error_code

    try:
        for i, code in enumerate(todo):
            st = last.get(code)
            sd = (pd.Timestamp(str(st)) + pd.Timedelta(days=1)).strftime('%Y-%m-%d') if st else FIRST
            if ymd(sd) > ymd(today):
                continue                                             # 已经拉到今天, 没有新日期
            r, ec = q(code, sd)
            if not r and empty_run >= 20:                            # 连续 20 只空返回 → 疑似长会话静默失效: 重登一次再试
                bs.logout(); time.sleep(1); bs.login(); r, ec = q(code, sd)
            if ec != '0':
                fails.append((code, ec)); empty_run = 0
                if len(fails) >= 20:
                    log(f'  失败已达 {len(fails)} 只, 中止'); break
            else:
                rows += r; empty_run = empty_run + 1 if not r else 0
            if (i + 1) % 200 == 0:
                log(f'  {i + 1}/{len(todo)} 只, 新增 {len(rows)} 行 ({time.time() - t0:.0f}s)')
    finally:
        bs.logout()
    if rows:
        t = pd.DataFrame(rows, columns=['date', 'bs_code', 'isST', 'tradestatus'])
        t['ts_code'] = t.bs_code.str[-6:] + t.bs_code.str[:2].str.upper().map({'SH': '.SH', 'SZ': '.SZ'}); t['date'] = t.date.str.replace('-', '').astype(int)
        new = pd.concat([old[COLS], t[COLS]], ignore_index=True).drop_duplicates(['ts_code', 'date'])
        new.to_parquet(CACHE + '.tmp'); os.replace(CACHE + '.tmp', CACHE)
    msg = f'ST 标志刷新{"完成" if not fails else "部分失败"}: 候选 {len(todo)} 只, 新增 {len(rows)} 行, 失败 {len(fails)} 只 {fails[:5]}, 缓存共 {len(new) if rows else len(old)} 行 / {new.ts_code.nunique() if rows else old.ts_code.nunique()} 只, 用时 {time.time() - t0:.0f}s'
    log(msg)
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
