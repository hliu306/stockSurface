#!/usr/bin/python3.12
# ══ Replay V2 数据层构建 (由 replay_daily_update.py 调用; 幂等; 原子写; 成功静默失败报警) ══
#   calendar.json   全部交易日 (世界时钟的唯一时间真源)
#   universe2.json  时间点证券主表: 每个代码在库内的首/末K线日期 + 上市/退市日 + 名称/行业
# 用法: replay_v2_build.py [--check]
import json, os, sys, time
import pandas as pd, requests

RP   = '/mnt/e/stockSurface/replay'
OHLC = f'{RP}/ohlc_full.parquet'
CROSS = f'{RP}/cross.json'
SBD  = RP                                       # stock_basic 缓存: replay/stock_basic_{L|D}.parquet
TKF  = '/home/hongbo/tk.csv'


def _atomic_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(obj, f, separators=(',', ':'), ensure_ascii=False)
    os.replace(tmp, path)


def build_calendar():
    """交易日历 = ohlc_full 的日期并集; 与 cross.json 逐日一致性、每日代码数为硬断言"""
    d = pd.read_parquet(OHLC, columns=['trade_date'])
    cnt = d.trade_date.value_counts().sort_index()
    dates = [str(int(x)) for x in cnt.index]
    assert len(dates) == len(set(dates)) and dates == sorted(dates), '日历未严格递增'
    cross = [str(x) for x in json.load(open(CROSS))['dates']]
    # 行业矩阵(cross.json)来自同花顺行业K线, 其更新常晚于本管线(实测滞后1个交易日) → 允许滞后, 但必须是日历的前缀且顺序一致
    if cross != dates[:len(cross)]:
        only_b = sorted(set(cross) - set(dates))[:5]
        raise RuntimeError(f'行业矩阵与日历错位: cross含日历外日期{only_b} (cross尾={cross[-1]} 日历尾={dates[-1]})')
    if len(cross) < len(dates):
        print(f'  提示: cross.json 滞后日历 {len(dates) - len(cross)} 个交易日 (cross尾={cross[-1]}), 行业热力最新列待其更新后补齐')
    assert int(cnt.min()) >= 1000, f'存在代码数<1000的交易日: {cnt.idxmin()}={int(cnt.min())}'
    _atomic_json(f'{RP}/calendar.json', {'n': len(dates), 'first': dates[0], 'last': dates[-1], 'dates': dates, 'min_codes': int(cnt.min())})
    return len(dates), dates[-1]


def load_stock_basic(max_age_days=7):
    """tushare stock_basic: 在市(L)与退市(D)分别缓存在 replay/stock_basic_{L|D}.parquet, 各自 7 天刷新。
       本 token 实测限 1 次/小时 → 每次构建最多发 1 个请求 (先 L 后 D), D 的刷新顺延到下一次日更; 接口失败回退旧缓存"""
    frames, did_call, src = [], False, []
    for st in ('L', 'D'):
        p = f'{RP}/stock_basic_{st}.parquet'
        stale = not (os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400)
        if stale and not did_call:
            did_call = True
            why = 'exc'
            try:
                tk = open(TKF).read().split('\n')[1].strip()
                j = requests.post('http://api.tushare.pro', json={'api_name': 'stock_basic', 'token': tk,
                                  'params': {'list_status': st}}, timeout=30).json()
                data = j.get('data') or {}; its = data.get('items') or []
                why = ((j.get('msg') or 'empty')[:40])
            except Exception as e:
                its = []; print(f'  stock_basic[{st}] 请求异常: {e}')
            if its:
                pd.DataFrame([dict(zip(data.get('fields') or [], it)) for it in its]).to_parquet(p + '.tmp')
                os.replace(p + '.tmp', p)
                src.append(f'{st}=api'); print(f'  stock_basic[{st}] {len(its)} 行')
            else:
                src.append(f'{st}=fail({why})')
        else:
            src.append(f'{st}=' + ('stale' if stale else 'cache'))
        if os.path.exists(p):
            frames.append(pd.read_parquet(p))
    if not frames:
        return pd.DataFrame(), ','.join(src)
    df = pd.concat(frames, ignore_index=True)
    for c in ('list_date', 'delist_date'):
        if c not in df.columns: df[c] = float('nan')
    return df, ','.join(src)


def build_universe2(cal_last):
    """证券主表 items: [ts_code, 名称, 同花顺行业(名,可空), 首根K线日, 末根K线日, 上市日, 退市日, tushare行业(仅无同花顺行业时填)]
       名称/行业为现行值 (已知局限: 历史名称不可得); 上市/退市日来自 tushare stock_basic (缺失为0)"""
    d = pd.read_parquet(OHLC, columns=['ts_code', 'trade_date'])
    g = d.groupby('ts_code').trade_date.agg(['min', 'max']).sort_index()
    del d
    uni = json.load(open(f'{RP}/universe.json'))
    sb, src = load_stock_basic()
    sbx = {r.get('ts_code'): r for r in sb.to_dict('records')} if len(sb) else {}
    items = []
    for ts, r in g.iterrows():
        u = uni.get(ts) or {}
        s = sbx.get(ts) or {}
        ld = s.get('list_date'); dd = s.get('delist_date')
        ind = u.get('ind', '')
        items.append([ts, u.get('name') or s.get('name') or '', ind, int(r['min']), int(r['max']),
                      int(ld) if ld == ld and ld is not None else 0, int(dd) if dd == dd and dd is not None else 0,
                      '' if ind else (s.get('industry') or '')])
    _atomic_json(f'{RP}/universe2.json', {'generated_from': 'ohlc_full+stock_basic', 'stock_basic': src, 'cal_last': str(cal_last),
                                           'n': len(items), 'items': items})
    return len(items), sum(1 for it in items if it[1] == ''), sum(1 for it in items if it[2] == ''), src


if __name__ == '__main__':
    if '--check' in sys.argv:
        c = json.load(open(f'{RP}/calendar.json')); u = json.load(open(f'{RP}/universe2.json'))
        ds = c['dates']
        assert ds == sorted(ds) and len(ds) == c['n']
        assert ds[:len(json.load(open(CROSS))['dates'])] == [str(x) for x in json.load(open(CROSS))['dates']]; assert ds[-1] >= [str(x) for x in json.load(open(CROSS))['dates']][-1]
        assert all(len(it) == 8 for it in u['items'])
        print(f'calendar {c["n"]}日 {c["first"]}~{c["last"]} | universe2 {u["n"]}个代码')
        sys.exit(0)
    n, last = build_calendar()
    m, noname, noind, src = build_universe2(last)
    print(f'  calendar.json: {n}交易日 尾={last}')
    print(f'  universe2.json: {m}个代码 (无名{noname} 无同花顺行业{noind} stock_basic来源={src}) 尾={last}')
