#!/usr/bin/python3.12
# ══ 行业量价数据: 板块指数(sector_close) + 行业成交额(cache_td_v2聚合) ══
# 输出 sector_px.json: {dates, ind:{tc:{name, close[], amt_yi[]}}}
#   close=同花顺板块指数收盘(来自 sector_close.json 日更链); 行业起点不一, 缺日=null
#   amt_yi=行业内全股成交额合计(亿元); cache_td_v2.amount=千元(对拍liquidity比率1000实锤) → 亿=sum/1e5
import pandas as pd, numpy as np, json, glob, time, os
t0 = time.time()
B = '/mnt/e/stockSurface'

# 行业映射(与 margin_leverage_build 同源同规)
s2ind, ind_name = {}, {}
for f in glob.glob(f'{B}/stock_heat/*.json'):
    j = json.load(open(f))
    tc = str(j['ths_code'])
    ind_name[tc] = j['industry']
    for s in j['stocks']:
        s2ind[s['ts_code']] = tc

# 板块指数(日更链产物, [[date, close]...], 各行业长度不一)
sc = json.load(open(f'{B}/sector_close.json'))
ALL_DATES = sorted({d for ser in sc['series'].values() for d, _ in ser})
DIDX = {d: i for i, d in enumerate(ALL_DATES)}

# 行业成交额(亿元): cache_td_v2.amount 千元 → 按(日,行业)求和
px = pd.read_parquet(f'{B}/cache_td_v2.parquet', columns=['ts_code', 'trade_date', 'amount'])
px['ind'] = px['ts_code'].map(s2ind)
px = px.dropna(subset=['ind'])
agg = (px.groupby(['trade_date', 'ind'])['amount'].sum() / 1e5).round(2)  # (date_int, tc) -> 亿
print(f'聚合完成 {len(agg)} 组 {time.time()-t0:.1f}s')

ind_out = {}
for tc, ser in sc['series'].items():
    close = [None] * len(ALL_DATES)
    for d, v in ser:
        close[DIDX[d]] = v
    try:
        a = agg.xs(tc, level=1)
        amap = {int(k): float(v) for k, v in a.items()}
        amt = [round(amap.get(int(d), None) or 0, 2) if amap.get(int(d)) is not None else None
               for d in ALL_DATES]
    except KeyError:
        amt = [None] * len(ALL_DATES)
    ind_out[tc] = {'name': sc['names'].get(tc, ind_name.get(tc, tc)),
                   'close': close, 'amt_yi': amt}

out = {'dates': ALL_DATES, 'ind': ind_out,
       'meta': {'note': 'close=THS板块指数(行业起点不一,null=未上市); amt_yi=行业成交额合计(亿,cache amount千元/1e5)',
                'generated': time.strftime('%Y%m%d %H:%M')}}
tmp = f'{B}/.sector_px.tmp'
with open(tmp, 'w') as f:
    json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
os.replace(tmp, f'{B}/sector_px.json')

# read-back 验证
chk = json.load(open(f'{B}/sector_px.json'))
assert chk['dates'] == ALL_DATES and len(chk['ind']) == len(ind_out)
c0 = chk['ind']['881174']
n_close = sum(1 for v in c0['close'] if v is not None)
n_amt = sum(1 for v in c0['amt_yi'] if v is not None)
d_last = chk['dates'][-1]
print(f'sector_px.json OK: {len(chk["dates"])}天 × {len(chk["ind"])}行业 '
      f'({chk["dates"][0]}→{d_last}) 厨卫电器 close非空{n_close} amt非空{n_amt} '
      f'尾日close={c0["close"][-1]} amt={c0["amt_yi"][-1]}亿 耗时{time.time()-t0:.1f}s')
# 全市场对拍: amt 合计 × 亿元 应≈2万亿量级
tot = sum((chk['ind'][tc]['amt_yi'][-1] or 0) for tc in chk['ind'])
print(f'尾日全行业成交额合计={tot:.0f}亿 (对拍liquidity 20261119约2万亿量级)')
