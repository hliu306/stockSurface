#!/usr/bin/env python3
# ══ 流通市值全史推导 (纯本地: turnover_rate × cache_td_v2) ══
# 原理: float_shares = vol(手)×100/(turn%/100); circ_mv = close × float_shares
# 校验: 20261119 对拍官方 daily_basic — 平安银行0.17% / 万科0.12% / 全市场84.9万亿 (2026-11-11)
# 平滑: shares 15日中心滚动中位数(杀单日异常) + 前后向填充(停牌日)
import pandas as pd, numpy as np, os, time
t0 = time.time()

OUT = '/mnt/e/stockSurface/circ_mv.parquet'

turn = pd.read_parquet('/mnt/e/stockSurface/turnover_rate.parquet')
turn['trade_date'] = turn['trade_date'].astype('int32')          # 键列铁律: int32
print(f'turnover: {len(turn)} 行 {turn.trade_date.min()}~{turn.trade_date.max()}', flush=True)

td = pd.read_parquet('/mnt/e/stockSurface/cache_td_v2.parquet',
                     columns=['ts_code', 'trade_date', 'close', 'vol'])
td['trade_date'] = td['trade_date'].astype('int32')
print(f'cache_td: {len(td)} 行', flush=True)

m = turn.merge(td, on=['ts_code', 'trade_date'], how='inner')
ok = (m['turnover_rate'] > 0.05) & (m['close'].notna() & (m['close'] > 0)) & (m['vol'] > 0)
m = m[ok].sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
m['shares'] = m['vol'] * 100 / (m['turnover_rate'] / 100)         # 流通股本(股)
print(f'有效股本样本: {len(m)} 行 / {m.ts_code.nunique()} 只', flush=True)

# 15日中心中位数平滑 + ffill/bfill (组内)
g = m.groupby('ts_code', sort=False)
m['shares_s'] = g['shares'].transform(lambda s: s.rolling(15, min_periods=1, center=True).median())
m['shares_s'] = g['shares_s'].transform(lambda s: s.ffill().bfill())

# close 同样组内 ffill(停牌) — 用全日期轴的 cache close
full = td.sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
gf = full.groupby('ts_code', sort=False)
full['close_f'] = gf['close'].transform(lambda s: s.ffill().bfill())

out = full[['ts_code', 'trade_date', 'close_f']].merge(
    m[['ts_code', 'trade_date', 'shares_s']], on=['ts_code', 'trade_date'], how='left')
out['shares_s'] = out.groupby('ts_code', sort=False)['shares_s'].transform(lambda s: s.ffill().bfill())
out = out.dropna(subset=['shares_s'])
out['circ_yi'] = (out['close_f'] * out['shares_s'] / 1e8).astype('float32')  # 亿元
out['trade_date'] = out['trade_date'].astype('int32')
out = out[['ts_code', 'trade_date', 'circ_yi']].reset_index(drop=True)

# 装配断言 + 原子写 + 读回验证
assert out.duplicated(['ts_code', 'trade_date']).sum() == 0, '键重复'
tmp = OUT + '.tmp'
out.to_parquet(tmp, index=False)
chk = pd.read_parquet(tmp, columns=['trade_date', 'circ_yi'])
assert len(chk) == len(out) and chk['circ_yi'].isna().sum() == 0
os.replace(tmp, OUT)
d = pd.read_parquet(OUT, filters=[('trade_date', '=', 20261119)])
print(f'✅ {OUT} {len(out)} 行 {out.trade_date.min()}~{out.trade_date.max()} ({time.time()-t0:.0f}s)')
print(f'   20261119: {len(d)} 只 合计 {d.circ_yi.sum()/1e4:.2f} 万亿 (锚点: 84.9)')
