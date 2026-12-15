#!/usr/bin/python3.12
# ══ Replay V2 截面按日切片 cs/{日期}.bin + market.json ══
# 由 replay_daily_update.py 调用 (全量重建, 数分钟); 逐文件原子写; 成功静默, 失败非0退出
# 用法: replay_cs_build.py [--force] [--check]     (数据末日未变且未加 --force 时跳过)
#
# 每个交易日一个文件, 小端:
#   头16字节: magic 'RCS1' | N uint32 (本日文件覆盖的代码数) | date uint32 | 保留 uint32
#   依次为 N 个等长数组, 顺序 = cs/_codes.json 的前 N 个代码 (该列表只追加, 不重排):
#   ret    int16   日收益(bp), 无数据 = -32768;  参考价 = 前一根原始收盘 × 当日除权因子
#   flags  uint8   bit0 触涨停 bit1 封板 bit2 一字板 bit3 触跌停 bit4 跌停收盘 bit5 一字跌停
#                  bit6 无涨跌幅限制(上市前5根) bit7 ST档位为数据推断
#   brk    uint8   当日涨跌幅档位 5/10/20/30; 无限制 = 0
#   streak uint8   连板数(截至当日; 上一根不是上一交易日则断)
#   amt    float32 成交额(亿元)        turn float32 换手率(%)
#   fmv    float32 流通市值(亿元) = 成交额 / 换手率
#   记录 17 字节 × N
import json, os, struct, sys, time
import numpy as np, pandas as pd

B = '/mnt/e/stockSurface'; RP = f'{B}/replay'; OUT = f'{RP}/cs'
t0 = time.time()


def log(*a): print(*a, flush=True)


def rhu(x):
    return np.floor(x * 100 + 0.5 + 1e-9) / 100          # 交易所口径: 涨跌停价四舍五入到分


def roll(keys, values, win, fn, minp):
    """按代码滚动, 结果与 values 等长对齐"""
    s = pd.Series(values)
    r = getattr(s.groupby(keys).rolling(win, min_periods=minp), fn)()
    return r.reset_index(level=0, drop=True).reindex(s.index).values


def st_infer(cid, hi, lo, cl, ref, nolimit, main, min_len=10, min_ev=3, eps=0.0051):
    """主板 ST 档位推断 (区段法) → 与输入等长的 bool 数组 (非主板恒为 False)。
       当日整根 K 线落在 5% 涨跌停价之内 = "5% 档位相容日"; 连续相容日为一段 (换代码或出现不相容日即开新段);
       段长 >= min_len 且段内 >= min_ev 次精确档位收盘 (涨停或跌停, 哪一侧都算) → 整段按 ST (5%) 处理。
       2026-12-15 对照 baostock 逐日 isST (2023-2026, 主板, 约 188 万股票日) 评估: 查准率 97.7% / 查全率 86.0% / 漏记 ST 涨停 907;
       旧规则 (近120根内最高涨幅<=5.25% 且 >=2 次收在最高的 5% 涨停) 为 98.2% / 48.7% / 5775 —— 旧规则 90% 的漏判来自窗口被戴帽前的日子污染。
       评估脚本: replay_st_audit.py。仍会漏的: ST 区段内因除权因子缺失等原因 K 线越过 5% 档位价而被打断、或段内精确档位收盘不足 3 次的。"""
    out = np.zeros(len(cid), bool)
    idx = np.flatnonzero(main & ~nolimit)
    if not len(idx):
        return out
    LU, LD = rhu(ref[idx] * 1.05), rhu(ref[idx] * 0.95)
    h_, l_, c_ = hi[idx], lo[idx], cl[idx]
    ok = (h_ <= LU + eps) & (l_ >= LD - eps)
    ev = ((c_ >= h_ - 1e-9) & (c_ >= LU - eps)) | ((c_ <= l_ + 1e-9) & (c_ <= LD + eps))
    c = cid[idx]
    run = np.cumsum(np.r_[True, c[1:] != c[:-1]] | ~ok)                  # 段编号: 全局唯一 (换代码也递增)
    key, _ = pd.factorize(run)
    n_ok = np.bincount(key, weights=ok).astype(np.int64); n_ev = np.bincount(key, weights=ev).astype(np.int64)
    out[idx] = ok & (n_ok[key] >= min_len) & (n_ev[key] >= min_ev)
    return out


def ew_from_slices(cal):
    """等权全A日收益(bp): 每个交易日对切片里有数据的代码取 ret 的简单平均。只读切片文件, 与切片同源;
    也供 replay_cs_build.py --bench-only 单独补算 market.json 的 ew_ret 列 (不必全量重建)"""
    out = []
    for d in cal:
        p = f'{OUT}/{d}.bin'
        if not os.path.exists(p):
            out.append(np.nan); continue
        raw = np.fromfile(p, dtype=np.uint8)
        n = int(raw[:16].view('<u4')[1])
        ret = raw[16:16 + 2 * n].view('<i2'); fl = raw[16 + 2 * n:16 + 3 * n]
        v = ret[(ret != -32768) & ((fl & 64) == 0)]                # 剔除上市前 5 根 (flags bit6 = 无涨跌幅限制): 打新收益不可复制, 不进基准
        out.append(v.mean() if v.size else np.nan)
    return np.array(out)


def write_ew(cal):
    ew = ew_from_slices(cal)
    mk = json.load(open(f'{RP}/market.json'))
    assert mk['dates'] == cal, 'market.json 与日历不一致'
    mk['cols']['ew_ret'] = [None if x != x else round(float(x) * 0.01, 4) for x in ew]      # 存成 %
    mk['units']['ew_ret'] = '% 等权全A日收益(库内有数据代码的简单平均, 由切片重算)'
    tmp = f'{RP}/market.json.tmp'
    with open(tmp, 'w') as f:
        json.dump(mk, f, separators=(',', ':'), allow_nan=False)
    os.replace(tmp, f'{RP}/market.json')
    ok = ew == ew
    log(f'  market.json +ew_ret: {int(ok.sum())}/{len(cal)} 日有值, 累计 {float(np.nancumprod(1 + np.where(ok, ew, 0) / 1e4)[-1]):.3f} 倍 (首日 {cal[0]} → {cal[-1]})')
    return True


def main(force):
    cal = json.load(open(f'{RP}/calendar.json'))['dates']; N = len(cal); DI = {d: i for i, d in enumerate(cal)}
    os.makedirs(OUT, exist_ok=True)
    mp = f'{OUT}/_meta.json'
    if (not force) and os.path.exists(mp) and json.load(open(mp)).get('last') == cal[-1] \
            and os.path.exists(f'{OUT}/{cal[-1]}.bin') and os.path.exists(f'{OUT}/{cal[0]}.bin'):
        log(f'  cs 切片已是最新 (尾={cal[-1]}), 跳过; --force 可强制重建'); return True

    c = pd.read_parquet(f'{B}/cache_td_v2.parquet', columns=['ts_code', 'trade_date', 'close', 'vol', 'amount'])
    h = pd.read_parquet(f'{RP}/ohlc_full.parquet', columns=['ts_code', 'trade_date', 'open', 'high', 'low', 'close', 'vol', 'amount'])
    tn = pd.read_parquet(f'{B}/turnover_rate.parquet', columns=['ts_code', 'trade_date', 'turnover_rate'])
    aj = pd.read_parquet(f'{RP}/adj_events.parquet')
    all_codes = sorted(pd.unique(pd.concat([c.ts_code, h.ts_code, tn.ts_code, aj.ts_code])))
    cmap = pd.Series(np.arange(len(all_codes), dtype=np.int32), index=all_codes)
    for d_ in (c, h, tn, aj):
        d_['trade_date'] = d_['trade_date'].astype('int64')
        d_['cid'] = d_['ts_code'].map(cmap).astype('int32')
        d_.drop(columns=['ts_code'], inplace=True)
    df = h.merge(c, on=['cid', 'trade_date'], how='left', suffixes=('', '_c'))
    for col in ('close', 'vol', 'amount'):                 # cache 优先, 缺失回退 ohlc_full 自带 (cache 未收录新上市股票)
        df[col] = df[col + '_c'].where(df[col + '_c'].notna(), df[col])
    df = df.drop(columns=[col + '_c' for col in ('close', 'vol', 'amount')]) \
           .merge(tn, on=['cid', 'trade_date'], how='left') \
           .merge(aj, on=['cid', 'trade_date'], how='left')
    del c, h, tn, aj
    df = df.dropna(subset=['close', 'open', 'high', 'low'])
    df = df[(df.close > 0) & (df.high > 0) & (df.low > 0) & (df.high >= df.low)]
    df['date'] = df.trade_date.astype(str)
    df = df[df.date.isin(DI)].sort_values(['cid', 'trade_date']).reset_index(drop=True)
    df['factor'] = df.factor.fillna(1.0)
    cid = df.cid.values
    g = df.groupby('cid', sort=False)
    df['prev_close'] = g.close.shift(1)
    df['bar_n'] = g.cumcount()
    df['di'] = df.date.map(DI).astype('int32')
    df['prev_di'] = g.di.shift(1)
    log(f'  合并 {len(df)} 行 / {df.cid.nunique()} 代码 ({time.time()-t0:.0f}s)')

    ref = (df.prev_close * df.factor).values
    nolimit = (df.bar_n.values < 5) | (ref != ref) | (ref <= 0)
    p2 = np.array([k[:2] for k in all_codes])[cid]
    isbj = np.array([k.endswith('.BJ') for k in all_codes])[cid]
    main = np.isin(p2, ['60', '00'])
    td8 = df.trade_date.values
    base = np.where(main, 10, np.where(p2 == '30', np.where(td8 >= 20200824, 20, 10),
                   np.where(p2 == '68', 20, np.where(isbj, 30, 10))))
    hi, lo, cl, op = df.high.values, df.low.values, df.close.values, df.open.values
    np.seterr(invalid='ignore', divide='ignore')
    hr = hi / ref - 1; cr = cl / ref - 1
    st_inf = st_infer(cid, hi, lo, cl, ref, nolimit, main)             # ST 档位推断 (仅主板, 区段法, 见 st_infer) —— 兜底
    st_known = np.zeros(len(df), bool)                                 # 有权威标志的行: baostock 逐日 isST (交易所口径, 按日对齐 = 时间点正确)
    tp = f'{RP}/st_truth_cache.parquet'
    if os.path.exists(tp):                                             # replay_st_truth_refresh.py 每周增量刷新; 文件不存在就纯推断
        st = pd.read_parquet(tp, columns=['ts_code', 'date', 'isST', 'tradestatus'])
        st = st[(st.tradestatus == '1') & st.ts_code.isin(set(all_codes))].copy()
        st['trade_date'] = st.date.astype('int64'); st['cid'] = st.ts_code.map(cmap).astype('int32')
        st = st[st.trade_date.astype(str).isin(DI)][['cid', 'trade_date', 'isST']].rename(columns={'isST': 'st_true'}); st['st_true'] = st.st_true.astype(str) == '1'
        df['st_true'] = df[['cid', 'trade_date']].merge(st, on=['cid', 'trade_date'], how='left').st_true.values
        st_known = df.st_true.notna().values
        st_inf = main & np.where(st_known, df.st_true.fillna(False).values.astype(bool), st_inf)   # 非主板 (20%/30% 档) 不受 ST 影响
    st_heur = st_inf & ~st_known                                       # 靠推断得出的 ST 行 (flags bit7); 有权威标志的行 bit7 = 0
    brk = np.where(st_inf, 5, base).astype(np.int16)
    LU = rhu(ref * (1 + brk / 100)); LD = rhu(ref * (1 - brk / 100))
    eps = 0.0051
    f_tu = hi >= LU - eps; f_su = cl >= LU - eps; f_ou = lo >= LU - eps
    f_td = lo <= LD + eps; f_sd = cl <= LD + eps; f_od = hi <= LD + eps
    for a in (f_tu, f_su, f_ou, f_td, f_sd, f_od):
        a &= ~nolimit
    brk[nolimit] = 0
    cont = (df.prev_di.values == df.di.values - 1)                  # 上一根是上一交易日
    seal = f_su & cont
    # 连板数: 全局累计封板数 − 同一代码内最近一次"非封板根"时的累计值 (向量化, 不做多组分组)
    cs_ = np.cumsum(seal.astype(np.int64))
    uc, first_pos = np.unique(cid, return_index=True)
    base0 = cs_[first_pos] - seal[first_pos].astype(np.int64)
    rc = pd.Series(np.where(seal, np.nan, cs_)).groupby(cid).ffill().values
    rc = np.where(np.isnan(rc), base0[np.searchsorted(uc, cid)], rc)
    streak = np.where(seal, np.minimum(cs_ - rc, 255), 0).astype(np.uint8)
    flags = (f_tu.astype(np.uint8) | (f_su.astype(np.uint8) << 1) | (f_ou.astype(np.uint8) << 2)
             | (f_td.astype(np.uint8) << 3) | (f_sd.astype(np.uint8) << 4) | (f_od.astype(np.uint8) << 5)
             | (nolimit.astype(np.uint8) << 6) | (st_heur.astype(np.uint8) << 7))
    valid = ~nolimit                                             # 市场汇总 (涨跌家数/中位数) 只计有涨跌幅限制的行: 上市前 5 根的无限制涨幅不可复制, 不进宽度统计
    hasret = (df.bar_n.values >= 1) & (ref == ref) & (ref > 0)   # 有收益的行 (含上市前 5 根): 切片里保留收益, 榜单才能显示上市首周的新股 (以前被当成无数据)
    ret_bp = cr * 1e4
    ret16 = np.full(len(df), -32768, np.int16)
    ret16[hasret] = np.clip(np.round(ret_bp[hasret]), -32767, 32767).astype(np.int16)
    amt = (df.amount.values / 1e5).astype(np.float32)
    turn = df.turnover_rate.values.astype(np.float32)
    fmv = np.where((turn > 0) & (turn == turn), amt / (turn / 100.0), np.nan).astype(np.float32)
    log(f'  标记完成: 触板 {int(f_tu.sum())} 封板 {int(f_su.sum())} ST行 {int(st_inf.sum())} (其中权威标志 {int((st_inf & st_known).sum())}, 推断 {int(st_heur.sum())}; 有权威标志的行合计 {int(st_known.sum())}) ({time.time()-t0:.0f}s)')

    # ── 市场汇总用滚动特征 (复权收盘 = 逐日收益累乘) ──
    lr = np.where(valid & (ret_bp == ret_bp), cl / np.where(ref > 0, ref, 1), 1.0)
    ac = pd.Series(lr).groupby(cid).cumprod().values
    ma20 = roll(cid, ac, 20, 'mean', 20); ma5 = roll(cid, ac, 5, 'mean', 5)
    hi60 = roll(cid, ac, 60, 'max', 20); lo60 = roll(cid, ac, 60, 'min', 20)
    prev_sealed = pd.Series(seal).groupby(cid).shift(1).fillna(False).values.astype(bool) & cont
    prev_LU = pd.Series(np.where(seal, LU, np.nan)).groupby(cid).shift(1).values
    prem_o = op / prev_LU - 1; prem_c = cl / prev_LU - 1
    A = pd.DataFrame({'date': df.date.values, 'rv': np.where(valid, ret_bp, np.nan),
                      'up': valid & (ret_bp > 0), 'dn': valid & (ret_bp < 0), 'fl': valid & (ret_bp == 0),
                      'bu': valid & (ret_bp >= 700), 'bd': valid & (ret_bp <= -700),
                      'tu': f_tu, 'su': f_su, 'ou': f_ou, 'sd': f_sd, 'od': f_od,
                      'st': streak, 's2': streak >= 2, 's3': streak >= 3, 'amt': amt,
                      'a20': ac > ma20, 'a5': ac > ma5, 'nh': ac >= hi60, 'nl': ac <= lo60,
                      'ps': prev_sealed, 'psu': prev_sealed & f_su,
                      'po': np.where(prev_sealed, prem_o, np.nan), 'pc': np.where(prev_sealed, prem_c, np.nan)})
    agg = A.groupby('date').agg(n=('up', 'size'), up=('up', 'sum'), dn=('dn', 'sum'), fl=('fl', 'sum'),
                                big_up=('bu', 'sum'), big_dn=('bd', 'sum'), touched=('tu', 'sum'), sealed=('su', 'sum'),
                                oneword=('ou', 'sum'), limit_dn=('sd', 'sum'), oneword_dn=('od', 'sum'),
                                max_streak=('st', 'max'), streak2=('s2', 'sum'), streak3=('s3', 'sum'),
                                amt=('amt', 'sum'), med_ret=('rv', 'median'),
                                pct_ma20=('a20', 'mean'), pct_ma5=('a5', 'mean'), new_high60=('nh', 'sum'), new_low60=('nl', 'sum'),
                                n_prev_sealed=('ps', 'sum'), promo=('psu', 'sum'),
                                prem_open=('po', 'mean'), prem_close=('pc', 'mean'))

    def lst(name, scale=1.0, nd=3, as_int=False):
        v = agg[name].reindex(cal).values
        if as_int:
            return [int(x) if x == x else None for x in v]
        return [None if x != x else round(float(x) * scale, nd) for x in v]

    cols = {k: lst(k, as_int=True) for k in ['n', 'up', 'dn', 'fl', 'big_up', 'big_dn', 'touched', 'sealed', 'oneword',
                                             'limit_dn', 'oneword_dn', 'max_streak', 'streak2', 'streak3',
                                             'new_high60', 'new_low60', 'n_prev_sealed', 'promo']}
    cols['amt_total'] = lst('amt', 1.0, 1)
    cols['med_ret'] = lst('med_ret', 0.01, 3)
    cols['pct_ma20'] = lst('pct_ma20', 100.0, 1); cols['pct_ma5'] = lst('pct_ma5', 100.0, 1)
    cols['prem_open'] = lst('prem_open', 100.0, 3); cols['prem_close'] = lst('prem_close', 100.0, 3)
    cols['promo_rate'] = [None if (not p) else round(100.0 * q / p, 1) for p, q in zip(cols['n_prev_sealed'], cols['promo'])]
    tmp = f'{RP}/market.json.tmp'
    with open(tmp, 'w') as f:
        json.dump({'dates': cal, 'last': cal[-1], 'cols': cols,
                   'units': {'ret': '%', 'prem': '% 相对昨日涨停价', 'amt_total': '亿元'},
                   'note': '涨跌停档位: 主板ST档为数据推断; 涨跌家数等计"库内有数据的代码"'},
                  f, separators=(',', ':'), allow_nan=False)
    os.replace(tmp, f'{RP}/market.json')
    log(f'  market.json: {len(cal)} 日 ({time.time()-t0:.0f}s)')

    # ── 按日切片 ──
    cp = f'{OUT}/_codes.json'
    codes = json.load(open(cp)) if os.path.exists(cp) else []
    have = set(codes)
    present = set(np.array(all_codes)[np.unique(cid)])
    for tsc in all_codes:
        if tsc in present and tsc not in have: codes.append(tsc); have.add(tsc)   # 只追加, 不重排
    ci = pd.Index(codes).get_indexer(np.array(all_codes)[cid])
    assert (ci >= 0).all()
    order = np.argsort(df.di.values, kind='stable'); ds = df.di.values[order]
    bounds = np.searchsorted(ds, np.arange(N + 1))
    nfile = 0
    for di in range(N):
        idx = order[bounds[di]:bounds[di + 1]]; n = len(idx)
        if n == 0: continue
        top = int(ci[idx].max()) + 1
        ret_a = np.full(top, -32768, np.int16); ret_a[ci[idx]] = ret16[idx]
        fl_a = np.zeros(top, np.uint8); fl_a[ci[idx]] = flags[idx]
        bk_a = np.zeros(top, np.uint8); bk_a[ci[idx]] = brk[idx].astype(np.uint8)
        sk_a = np.zeros(top, np.uint8); sk_a[ci[idx]] = streak[idx]
        am_a = np.full(top, np.nan, np.float32); am_a[ci[idx]] = amt[idx]
        tn_a = np.full(top, np.nan, np.float32); tn_a[ci[idx]] = turn[idx]
        fv_a = np.full(top, np.nan, np.float32); fv_a[ci[idx]] = fmv[idx]
        body = b''.join(a.tobytes() for a in (ret_a, fl_a, bk_a, sk_a, am_a, tn_a, fv_a))
        assert len(body) == 17 * top
        p = f'{OUT}/{cal[di]}.bin'
        with open(p + '.tmp', 'wb') as f:
            f.write(struct.pack('<4sIII', b'RCS1', top, int(cal[di]), 0)); f.write(body)
        os.replace(p + '.tmp', p); nfile += 1
    tmp = cp + '.tmp'
    with open(tmp, 'w') as f: json.dump(codes, f)
    os.replace(tmp, cp)
    tmp = mp + '.tmp'
    with open(tmp, 'w') as f: json.dump({'last': cal[-1], 'n_codes': len(codes), 'built': time.strftime('%Y-%m-%d %H:%M:%S')}, f)
    os.replace(tmp, mp)
    log(f'  cs 切片: {nfile} 个交易日 × 最多{len(codes)}代码, 尾={cal[-1]} ({time.time()-t0:.0f}s)')
    write_ew(cal)                                  # 等权全A基准列: 切片写完后由切片重算, 追加进 market.json
    yr = df.trade_date.values // 10000
    for y in sorted(set(yr[yr >= 2023])):
        m = (yr == y) & main & ~st_inf
        log(f'    {y} 主板(非推断ST): 触板 {int(f_tu[m].sum())} 封板 {int(f_su[m].sum())} '
            f'封板率 {100 * f_su[m].sum() / max(1, f_tu[m].sum()):.1f}% 一字占封板 {100 * f_ou[m & f_su].mean():.1f}%')
    return True


if __name__ == '__main__':
    if '--check' in sys.argv:
        cal = json.load(open(f'{RP}/calendar.json'))['dates']
        codes = json.load(open(f'{OUT}/_codes.json'))
        miss = [d for d in cal if not os.path.exists(f'{OUT}/{d}.bin')]
        for d in (cal[0], cal[len(cal) // 2], cal[-1]):
            raw = open(f'{OUT}/{d}.bin', 'rb').read()
            magic, n, dt, _ = struct.unpack('<4sIII', raw[:16])
            assert magic == b'RCS1' and dt == int(d) and len(raw) == 16 + 17 * n, d
        mk = json.load(open(f'{RP}/market.json'))
        assert mk['dates'] == cal and all(len(v) == len(cal) for v in mk['cols'].values())
        print(f'cs: {len(cal) - len(miss)}/{len(cal)} 日文件 代码数={len(codes)} | market.json {len(mk["cols"])} 列 '
              f'尾日: 封板={mk["cols"]["sealed"][-1]} 触板={mk["cols"]["touched"][-1]} 涨={mk["cols"]["up"][-1]} 跌={mk["cols"]["dn"][-1]}')
        sys.exit(0 if not miss else 1)
    ok = main(force='--force' in sys.argv) if '--bench-only' not in sys.argv else write_ew(json.load(open(f'{RP}/calendar.json'))['dates'])
    log('  cs DONE' if ok else '  cs FAIL')
    sys.exit(0 if ok else 1)
