#!/usr/bin/env python3
# ══ 行业杠杆数据: 融资余额(margin_heat_full) ÷ 行业流通市值(circ_mv.parquet) ══
# 输出 margin_leverage.json: {dates, ind:{tc:{name, rzye_yi[], circ_yi[], lev[]}}}
#   rzye_yi=行业融资余额(亿) · circ_yi=行业流通市值(亿) · lev=融资/流通市值(%)
import pandas as pd, numpy as np, json, glob, os, time
t0 = time.time()
B = '/mnt/e/stockSurface'

# 行业映射(与 margin_build 同源同规)
s2ind, ind_name = {}, {}
for f in glob.glob(f'{B}/stock_heat/*.json'):
    j = json.load(open(f))
    tc = str(j['ths_code'])
    ind_name[tc] = j['industry']
    for s in j['stocks']:
        s2ind[s['ts_code']] = tc

# 行业融资余额序列(元) — margin_heat_full.json (日更链产物)
mh = json.load(open(f'{B}/margin_heat_full.json'))
m_dates = mh['dates']

# 行业流通市值(亿) — circ_mv 聚合
cm = pd.read_parquet(f'{B}/circ_mv.parquet')
cm['ind'] = cm['ts_code'].map(s2ind)
cm = cm.dropna(subset=['ind'])
agg = cm.groupby(['trade_date', 'ind'])['circ_yi'].sum()   # (date_int, tc) -> 亿
agg_dates = agg.index.get_level_values(0).unique().astype(str)

common = sorted(set(m_dates) & set(agg_dates))
mi = [m_dates.index(d) for d in common]                     # margin 数组下标
print(f'对齐 {len(common)} 天 ({common[0]}~{common[-1]})', flush=True)

ind_out = {}
for tc, rec in mh['ind'].items():
    rz = np.asarray(rec['rzye'], dtype=float)[mi] / 1e8     # 亿
    try:
        cv = np.asarray([float(agg.get((int(d), tc), np.nan)) for d in common])
    except Exception:
        cv = np.full(len(common), np.nan)
    # 行业市值洞(极端) 前向填充
    s = pd.Series(cv); cv = s.ffill().bfill().values
    lev = np.where(cv > 0, rz / cv * 100, 0.0)              # %
    ind_out[tc] = {'name': rec.get('name', ind_name.get(tc, tc)),
                   'rzye_yi': [round(float(v), 2) for v in rz],
                   'circ_yi': [round(float(v), 1) for v in cv],
                   'lev': [round(float(v), 4) for v in lev]}

out = {'dates': common, 'ind': ind_out,
       'meta': {'note': 'lev=行业融资余额/行业流通市值(%) · 市值推导自 close×vol/turnover (对拍daily_basic误差0.17%)',
                'generated': time.strftime('%Y-%m-%d %H:%M')}}
tmp = f'{B}/margin_leverage.json.tmp'
with open(tmp, 'w') as f:
    json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
chk = json.load(open(tmp))
assert chk['dates'][-1] == common[-1] and len(chk['ind']) == len(ind_out)
os.replace(tmp, f'{B}/margin_leverage.json')
print(f'✅ margin_leverage.json {os.path.getsize(B+"/margin_leverage.json")//1024}KB · {len(ind_out)}行业 · {len(common)}天 ({time.time()-t0:.0f}s)')
print(f'   最新日 {common[-1]}: 全市场融资余额 {sum(r["rzye_yi"][-1] for r in ind_out.values())/1e4:.2f}万亿')
