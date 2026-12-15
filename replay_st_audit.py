#!/usr/bin/python3.12
# ══ 一次性评估: Replay V2 主板 ST 档位启发式的查准率 / 查全率, 以及错判对涨跌停标记的实际影响 ══
# 被评估的规则 = replay_cs_build.py 里的 st_inf (主板: 近120根内最高涨幅从未超过5.25%, 且至少2天"收在当日最高且涨幅贴近5%"), 本脚本直接复用同一份代码算出的数组。
# 真值 = baostock 日线的逐日 isST (交易所口径的 ST 标志, 独立于价格推断)。
# 做法: 候选集 = 启发式标记过的 + 有 5% 涨跌停价格证据的 + 现名带 ST 的主板股票 → 只对候选集逐只 (串行) 拉 isST; 候选集之外按非 ST 处理 (在结论里明示)。
# 用法: replay_st_audit.py [--from 2023-01-01] [--to 2026-12-14] [--limit N] [--truth-only]
# 产物: replay/st_audit_summary.txt + replay/st_audit_by_code.csv + 缓存 replay/st_truth_cache.parquet
import argparse, importlib.util, json, os, sys, time
import numpy as np, pandas as pd

B = '/mnt/e/stockSurface'; RP = f'{B}/replay'
spec = importlib.util.spec_from_file_location('csb', f'{B}/replay_cs_build.py'); csb = importlib.util.module_from_spec(spec); spec.loader.exec_module(csb)
rhu, roll = csb.rhu, csb.roll
ap = argparse.ArgumentParser()
ap.add_argument('--from', dest='d0', default='2023-01-01'); ap.add_argument('--to', dest='d1', default='2026-12-14')
ap.add_argument('--limit', type=int, default=0); ap.add_argument('--truth-only', action='store_true')
a = ap.parse_args(); Y0, Y1 = int(a.d0.replace('-', '')), int(a.d1.replace('-', ''))
t0 = time.time()


def log(*x):
    print(*x, flush=True)


cache = f'{RP}/st_truth_cache.parquet'
truth = pd.read_parquet(cache) if os.path.exists(cache) else pd.DataFrame(columns=['ts_code', 'date', 'isST', 'tradestatus'])
if not a.truth_only:
    # ── 1. 与 replay_cs_build.main 相同的口径, 重算被评估的数组 (只取主板, 省内存) ──
    h = pd.read_parquet(f'{RP}/ohlc_full.parquet', columns=['ts_code', 'trade_date', 'high', 'low', 'close'])
    h = h[h.ts_code.str[:2].isin(['60', '00'])]
    main_codes = sorted(h.ts_code.unique()); mc = set(main_codes)
    c = pd.read_parquet(f'{B}/cache_td_v2.parquet', columns=['ts_code', 'trade_date', 'close']); c = c[c.ts_code.isin(mc)]
    aj = pd.read_parquet(f'{RP}/adj_events.parquet'); aj = aj[aj.ts_code.isin(mc)]
    cmap = pd.Series(np.arange(len(main_codes), dtype=np.int32), index=main_codes)
    for d_ in (c, h, aj):
        d_['trade_date'] = d_['trade_date'].astype('int64'); d_['cid'] = d_['ts_code'].map(cmap).astype('int32'); d_.drop(columns=['ts_code'], inplace=True)
    df = h.merge(c, on=['cid', 'trade_date'], how='left', suffixes=('', '_c'))
    df['close'] = df['close_c'].where(df['close_c'].notna(), df['close']); df = df.drop(columns=['close_c']).merge(aj, on=['cid', 'trade_date'], how='left')
    del c, h, aj
    df = df.dropna(subset=['close', 'high', 'low']); df = df[(df.close > 0) & (df.high > 0) & (df.low > 0) & (df.high >= df.low)]
    df = df.sort_values(['cid', 'trade_date']).reset_index(drop=True); df['factor'] = df.factor.fillna(1.0)
    cid = df.cid.values; g = df.groupby('cid', sort=False)
    df['prev_close'] = g.close.shift(1); df['bar_n'] = g.cumcount()
    ref = (df.prev_close * df.factor).values
    nolimit = (df.bar_n.values < 5) | (ref != ref) | (ref <= 0)
    hi, lo, cl = df.high.values, df.low.values, df.close.values
    np.seterr(invalid='ignore', divide='ignore')
    hr = hi / ref - 1; cr = cl / ref - 1
    st_inf = csb.st_infer(cid, hi, lo, cl, ref, nolimit, np.ones(len(df), bool))                 # 现行规则: 与 replay_cs_build.py 同一个函数 (本脚本只装了主板, 所以 main 全真)
    c5 = ((cl >= hi - 1e-9) & (cr >= 0.0455) & (cr <= 0.0545)).astype(float)                    # 5% 涨停收盘 (候选集 + 旧规则对照)
    d5 = ((cl <= lo + 1e-9) & (cr <= -0.0455) & (cr >= -0.0545)).astype(float)                  # 5% 跌停收盘 (只用于候选集)
    mx120 = roll(cid, np.where(np.isnan(hr), 0.0, hr), 120, 'max', 60)
    c5_120 = roll(cid, np.where(np.isnan(hr), 0.0, c5), 120, 'sum', 60)
    st_old = (mx120 <= 0.0525) & (c5_120 >= 2) & (df.bar_n.values >= 60)                         # 2026-12-15 之前的旧规则, 只作对照
    eps = 0.0051
    LU5, LD5 = rhu(ref * 1.05), rhu(ref * 0.95); LU10, LD10 = rhu(ref * 1.10), rhu(ref * 0.90)
    seal_h = (cl >= np.where(st_inf, LU5, LU10) - eps) & ~nolimit; touch_h = (hi >= np.where(st_inf, LU5, LU10) - eps) & ~nolimit
    seal5, touch5 = (cl >= LU5 - eps) & ~nolimit, (hi >= LU5 - eps) & ~nolimit
    seal10, touch10 = (cl >= LU10 - eps) & ~nolimit, (hi >= LU10 - eps) & ~nolimit
    inwin = (df.trade_date.values >= Y0) & (df.trade_date.values <= Y1) & (df.bar_n.values >= 5)
    log(f'主板 {len(main_codes)} 代码 / {len(df)} 根 K 线, 评估窗口 {Y0}-{Y1} 的股票×日 {int(inwin.sum())} ({time.time() - t0:.0f}s)')
    # 退市整理期 (末根 K 线前 15 个交易日) 近似排除: 这段时间实际是 10% 档 (首日无限制), 不是 5%
    last_di = df.groupby('cid').trade_date.transform('max').values
    tail15 = df.groupby('cid').cumcount(ascending=False).values < 15
    excl = tail15 & (last_di < Y1)
    # ── 2. 候选集 ──
    u2 = {x[0]: x[1] for x in json.load(open(f'{RP}/universe2.json'))['items']}
    names_st = {k for k, v in u2.items() if 'ST' in (v or '') and k[:2] in ('60', '00')}
    w = df[inwin]
    ev = pd.DataFrame({'cid': w.cid.values, 'f': (st_inf & inwin)[inwin], 'up': c5[inwin], 'dn': d5[inwin]}).groupby('cid').sum()
    cand_cid = set(ev.index[(ev.f > 0) | (ev.up > 0) | (ev.dn >= 3)])
    cand = {main_codes[i] for i in cand_cid}
    log(f'候选集 {len(cand)} 只: 启发式标记过 {int((ev.f > 0).sum())} | 有 5% 涨停收盘证据 {int((ev.up > 0).sum())} | 有≥3 次 5% 跌停收盘 {int((ev.dn >= 3).sum())} | 现名带 ST 的主板股票 {len(names_st)}, 其中不在候选集 {len(names_st - cand)}')
    todo = sorted(cand - set(truth.ts_code.unique()))
    if a.limit: todo = todo[:a.limit]
    # ── 3. 真值: baostock 逐日 isST (串行, 空返回熔断重登) ──
    if todo:
        import baostock as bs
        lg = bs.login(); assert lg.error_code == '0', f'baostock 登录失败 {lg.error_msg}'
        rows, fails, empty_run = [], [], 0
        def q(code):
            pre = 'sh' if code.startswith('6') else 'sz'; out = []
            rs = bs.query_history_k_data_plus(f'{pre}.{code[:6]}', 'date,code,isST,tradestatus', start_date=a.d0, end_date=a.d1, frequency='d', adjustflag='3')
            while (rs.error_code == '0') and rs.next():
                out.append(rs.get_row_data())
            return out, rs.error_code
        for i, code in enumerate(todo):
            r, ec = q(code)
            if not r:                                    # 本库在窗口内有 K 线却返回空 → 长会话静默失效: 重登一次再试
                bs.logout(); time.sleep(1); bs.login(); r, ec = q(code)
            if not r or ec != '0':
                fails.append(code); empty_run += 1
                if empty_run >= 5:
                    log('  连续 5 只失败, 中止拉取'); break
            else:
                empty_run = 0; rows += r
            if (i + 1) % 50 == 0:
                log(f'  isST {i + 1}/{len(todo)} 只 ({time.time() - t0:.0f}s)'); pd.DataFrame(rows, columns=['date', 'bs_code', 'isST', 'tradestatus']).to_parquet(cache + '.tmp'); os.replace(cache + '.tmp', cache)
        bs.logout()
        if rows:
            t = pd.DataFrame(rows, columns=['date', 'bs_code', 'isST', 'tradestatus']); t['ts_code'] = t.bs_code.str[-6:] + t.bs_code.str[:2].str.upper().map({'SH': '.SH', 'SZ': '.SZ'})
            t['date'] = t.date.str.replace('-', '').astype(int); truth = pd.concat([truth, t[['ts_code', 'date', 'isST', 'tradestatus']]], ignore_index=True).drop_duplicates(['ts_code', 'date'])
            truth.to_parquet(cache); log(f'  真值缓存: {len(truth)} 行, 覆盖 {truth.ts_code.nunique()} 只; 失败 {len(fails)} 只 {fails[:5]}')
    # ── 4. 合并真值并统计 ──
    df = df[inwin & ~excl].copy(); del w, ev
    tr = truth[truth.ts_code.isin(main_codes)].copy(); tr['cid'] = tr.ts_code.map(cmap).astype('int32')
    tr = tr[tr.tradestatus == '1'][['cid', 'date', 'isST']].rename(columns={'date': 'trade_date'})
    df['isST'] = df[['cid', 'trade_date']].merge(tr, on=['cid', 'trade_date'], how='left').isST.values
    have = df.isST.notna().values; T = (df.isST == '1').fillna(False).values     # have = 有权威标志的行; T = 真 ST 行 (含候选集之外按非 ST 的) —— 这里 df 已限定在评估窗口内
    in_c = np.array([main_codes[i] in cand for i in df.cid.values])
    df['truth'] = np.where(df.isST.isna(), np.where(in_c, np.nan, 0), df.isST.astype(float))     # 候选集之外: 按非 ST 处理
    df['pred'] = st_inf[inwin & ~excl]; df['pred_old'] = st_old[inwin & ~excl]; df = df.dropna(subset=['truth'])
    df['yr'] = df.trade_date // 10000
    L = [f'ST 档位启发式评估  窗口 {Y0}-{Y1}  主板  bar_n>=5  排除退市整理期(末根前15日)  真值=baostock 逐日 isST  (生成 {time.strftime("%Y-%m-%d %H:%M")})', '']
    L.append(f'候选集 {len(cand)} 只 (都拉了权威标志); 参与评估 {int(df.cid.nunique())} 只主板股票; 候选集之外 {len(main_codes) - len(cand)} 只按非 ST 处理。现名带 ST 的主板股票 {len(names_st)} 只, 其中 {len(names_st - cand)} 只不在候选集。')
    L.append(f'线上口径 = 权威标志优先 (replay_cs_build.py 读 st_truth_cache.parquet, replay_st_truth_refresh.py 每周增量), 没覆盖到的行才用区段法兜底: 窗口内有权威标志的主板股票日占 {have.mean():.1%}, 真ST日中有权威标志的占 {(have & T).sum() / max(1, T.sum()):.1%}。')
    HEAD = '逐年 (股票×日):  真ST日  判ST日  TP     FP    FN     查准率   查全率   | 漏记的真涨停收盘  虚记的涨停封板  虚记的触板   真涨停封板总数(真值口径)'
    def table(col):                                        # 逐年混淆矩阵 + 对涨跌停标记的实际影响
        out = [HEAD]; tot = dict(TP=0, FP=0, FN=0, miss=0, false_seal=0, false_touch=0, true_seal=0, T=0, P=0)
        for yr, d in df.groupby('yr'):
            p, t = d[col].values.astype(bool), d.truth.values.astype(bool)
            s5, s10 = seal5[d.index.values], seal10[d.index.values]; t5, t10 = touch5[d.index.values], touch10[d.index.values]
            TP, FP, FN = int((p & t).sum()), int((p & ~t).sum()), int((~p & t).sum())
            miss = int((~p & t & s5).sum())                 # 真ST且当日按5%涨停收盘, 但被按10%档处理 → 涨停榜漏记
            false_seal = int((p & ~t & s5 & ~s10).sum())    # 非ST却按5%档: 收盘≥5%档位价但没到10%涨停价 → 被记成涨停
            false_touch = int((p & ~t & t5 & ~t10).sum())
            true_seal = int(np.where(t, s5, s10).sum())
            for k, v in zip(tot, (TP, FP, FN, miss, false_seal, false_touch, true_seal, int(t.sum()), int(p.sum()))): tot[k] += v
            out.append(f'  {yr}          {int(t.sum()):6d} {int(p.sum()):6d} {TP:6d} {FP:5d} {FN:5d}   {TP / max(1, TP + FP):6.1%} {TP / max(1, TP + FN):6.1%}   | {miss:6d}            {false_seal:6d}         {false_touch:6d}      {true_seal:6d}')
        out.append(f'  合计        {tot["T"]:6d} {tot["P"]:6d} {tot["TP"]:6d} {tot["FP"]:5d} {tot["FN"]:5d}   {tot["TP"] / max(1, tot["TP"] + tot["FP"]):6.1%} {tot["TP"] / max(1, tot["TP"] + tot["FN"]):6.1%}   | {tot["miss"]:6d}            {tot["false_seal"]:6d}         {tot["false_touch"]:6d}      {tot["true_seal"]:6d}')
        return out
    L += ['']; L.append('【现行规则 = replay_cs_build.st_infer 区段法 (段长>=10 且 段内>=3 次精确 5% 档位收盘)】'); L += table('pred')
    L += ['']; L.append('【对照: 2026-12-15 之前的旧规则 (近120根内最高涨幅<=5.25% 且 >=2 次收在最高的 5% 涨停)】'); L += table('pred_old')
    # 戴帽到被判出的滞后: 按 (代码, 连续真ST区段) 统计
    lag, never = [], 0
    for (_, d) in df[df.truth.astype(bool)].groupby('cid'):
        d = d.sort_values('trade_date'); dd = d.trade_date.diff().values; brk = np.r_[True, dd > 30]
        for seg in np.split(np.arange(len(d)), np.flatnonzero(brk)[1:]):
            if len(seg) < 5: continue
            hit = np.flatnonzero(d.pred.values[seg])
            if hit.size: lag.append(int(hit[0]))
            else: never += 1
    if lag:
        L += ['', f'戴帽滞后 (真 ST 区段开始 → 首次被判为 ST 的交易日数, 共 {len(lag)} 个区段; 另有 {never} 个区段始终未被判出): 中位数 {int(np.median(lag))} 天, P25 {int(np.percentile(lag, 25))}, P75 {int(np.percentile(lag, 75))}, ≤5 天 {np.mean(np.array(lag) <= 5):.0%}, ≤20 天 {np.mean(np.array(lag) <= 20):.0%}']
    L += ['', '解读: "漏记的真涨停收盘" = 真 ST 当日按 5% 涨停收盘、却被按 10% 档处理而没进涨停榜的股票日; "虚记" = 非 ST 股票被按 5% 档记成涨停/触板 (这类日子的 K 线本就落在 5% 档位价之内, 绝大多数是戴帽前的安静日, 对成交可行性没有影响)。']
    txt = '\n'.join(L); log(txt)
    open(f'{RP}/st_audit_summary.txt', 'w').write(txt + '\n')
    df.groupby(['cid', 'yr']).agg(truth_days=('truth', 'sum'), pred_days=('pred', 'sum')).reset_index().assign(ts_code=lambda x: x.cid.map(dict(enumerate(main_codes)))).to_csv(f'{RP}/st_audit_by_code.csv', index=False)
    log(f'\n已写 {RP}/st_audit_summary.txt, st_audit_by_code.csv ({time.time() - t0:.0f}s)')
else:
    log(f'仅拉真值: 缓存 {len(truth)} 行, 覆盖 {truth.ts_code.nunique()} 只')
