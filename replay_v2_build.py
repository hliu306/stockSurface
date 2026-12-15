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
NO_TS = os.environ.get('REPLAY_NO_TUSHARE') == '1'   # 为真则完全不发 tushare 请求 (见 load_stock_basic); 命令行 --no-tushare 等效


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
       本 token 实测上限 5 次/天 (2026-12-14 超限后的回包; 被拒的请求同样占额度) → 每次构建最多发 1 个请求 (先 L 后 D),
       D 的刷新顺延到下一次; 接口失败回退旧缓存。不要手工试调: 一次手工重试就等于吃掉全天的 1/5 额度。
       --no-tushare: 完全不发请求 (额度耗尽时手工补建用), 退市日留待次日定时任务"""
    if NO_TS: return pd.DataFrame(), 'skipped'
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


def load_exchange_lists(max_age_days=7):
    """兜底来源: 沪/深/北交易所证券清单 (akshare, 不占 tushare 额度, 合计约 1 分钟) → 简称 + 上市日期。
       只含现市证券 (没有退市日); 退市证券的名称沿用同花顺快照, 退市日仍只能靠 tushare。
       缓存 replay/exchange_lists.parquet, 7 天刷新; 某个市场失败时保留该市场的旧缓存"""
    p = f'{RP}/exchange_lists.parquet'
    old = pd.read_parquet(p) if os.path.exists(p) else pd.DataFrame(columns=['ts_code', 'name', 'list_date', 'mkt'])
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400:
        return old, 'cache'
    import akshare as ak
    parts = []
    for mkt, fn in (('SH', lambda: pd.concat([ak.stock_info_sh_name_code(symbol='主板A股'), ak.stock_info_sh_name_code(symbol='科创板')])),
                    ('SZ', lambda: ak.stock_info_sz_name_code(symbol='A股列表')),
                    ('BJ', lambda: ak.stock_info_bj_name_code())):
        try:
            df = fn()
            if mkt == 'SH':   df = pd.DataFrame({'code': df['证券代码'], 'name': df['证券简称'], 'ld': df['上市日期']})
            elif mkt == 'SZ': df = pd.DataFrame({'code': df['A股代码'], 'name': df['A股简称'], 'ld': df['A股上市日期']})
            else:             df = pd.DataFrame({'code': df['证券代码'], 'name': df['证券简称'], 'ld': df['上市日期']})
            df['ts_code'] = df['code'].astype(str).str.zfill(6) + '.' + mkt
            df['name'] = df['name'].astype(str).str.replace(r'\s+', '', regex=True).str.replace('Ａ', 'A').str.replace('Ｂ', 'B')
            df['list_date'] = pd.to_numeric(pd.to_datetime(df['ld'], errors='coerce').dt.strftime('%Y%m%d'), errors='coerce'); df['mkt'] = mkt
            parts.append(df[['ts_code', 'name', 'list_date', 'mkt']]); print(f'  交易所清单[{mkt}] {len(df)} 行')
        except Exception as e:
            print(f'  交易所清单[{mkt}] 失败: {str(e)[:80]}')
            if len(old): parts.append(old[old.mkt == mkt])
    if not parts:
        return old, 'fail'
    new = pd.concat(parts, ignore_index=True)
    new.to_parquet(p + '.tmp'); os.replace(p + '.tmp', p)
    return new, 'api'


def load_exchange_delist(max_age_days=7):
    """兜底来源: 沪/深交易所"终止上市公司列表" (akshare, 约 2 秒) → 已退市证券的 简称 / 上市日 / 终止上市日
       (沪市接口只有"暂停上市日期", 以它近似终止上市日; 只取 6 开头的 A 股)。缓存 replay/exchange_delist.parquet, 7 天刷新"""
    p = f'{RP}/exchange_delist.parquet'
    old = pd.read_parquet(p) if os.path.exists(p) else pd.DataFrame(columns=['ts_code', 'name', 'list_date', 'delist_date', 'mkt'])
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400:
        return old, 'cache'
    import akshare as ak
    parts = []
    try:
        sz = ak.stock_info_sz_delist()
        parts.append(pd.DataFrame({'ts_code': sz['证券代码'].astype(str).str.zfill(6) + '.SZ', 'name': sz['证券简称'], 'list_date': sz['上市日期'], 'delist_date': sz['终止上市日期'], 'mkt': 'SZ'}))
        print(f'  交易所退市清单[SZ] {len(sz)} 行')
    except Exception as e:
        print(f'  交易所退市清单[SZ] 失败: {str(e)[:80]}')
    try:
        sh = ak.stock_info_sh_delist(symbol='全部')
        sh = sh[sh['公司代码'].astype(str).str.startswith('6')]
        parts.append(pd.DataFrame({'ts_code': sh['公司代码'].astype(str).str.zfill(6) + '.SH', 'name': sh['公司简称'], 'list_date': sh['上市日期'], 'delist_date': sh['暂停上市日期'], 'mkt': 'SH'}))
        print(f'  交易所退市清单[SH] {len(sh)} 行 (A股)')
    except Exception as e:
        print(f'  交易所退市清单[SH] 失败: {str(e)[:80]}')
    if not parts:
        return old, 'fail'
    new = pd.concat(parts, ignore_index=True)
    for c in ('list_date', 'delist_date'):
        new[c] = pd.to_numeric(pd.to_datetime(new[c], errors='coerce').dt.strftime('%Y%m%d'), errors='coerce')
    new['name'] = new['name'].astype(str).str.replace(r'\s+', '', regex=True)
    new = new[['ts_code', 'name', 'list_date', 'delist_date', 'mkt']]
    new.to_parquet(p + '.tmp'); os.replace(p + '.tmp', p)
    return new, 'api'


def load_ths_universe():
    """个股 → 同花顺行业 + 简称: 直接读 ths_universe.parquet (来源: 同花顺行业板块成分页, 由 fetch_ths_universe.py 抓取), 不再经过 replay/universe.json。
       映射超过 36 小时就重抓 (约 370 个页面, 几分钟); 重抓失败沿用旧文件; 文件不存在时退回 universe.json。返回 ({ts_code: {name, ind}}, 来源说明)"""
    import importlib.util
    B = os.path.dirname(RP); p = f'{B}/ths_universe.parquet'; src = 'universe.json'
    try:
        spec = importlib.util.spec_from_file_location('ftu', f'{B}/fetch_ths_universe.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        done, n = m.fetch_ths_universe()
        src = ('ths_universe 重抓 ' if done else 'ths_universe 缓存 ') + f'{n} 只'
    except Exception as e:
        src = 'ths_universe 抓取失败, 沿用旧文件 (' + str(e)[:70] + ')'; print('  ' + src)
    if os.path.exists(p):
        tu = pd.read_parquet(p).drop_duplicates('code')
        return {str(r.code).zfill(6): {'name': r.stock_name, 'ind': r.ths_industry} for r in tu.itertuples(index=False)}, src
    return {ts[:6]: v for ts, v in json.load(open(f'{RP}/universe.json')).items()}, src + ' → universe.json'


def build_universe2(cal_last):
    """证券主表 items: [ts_code, 名称, 同花顺行业(名,可空), 首根K线日, 末根K线日, 上市日, 退市日, tushare行业(仅无同花顺行业时填)]
       名称/行业为现行值 (已知局限: 历史名称不可得)。名称: 同花顺成分表 → tushare → 交易所现市清单 → 交易所终止上市清单;
       行业: 同花顺成分表 (只含在市股票; 已退市股票没有同花顺行业); 上市日: tushare → 交易所现市清单 → 交易所终止上市清单;
       退市日: tushare → 交易所终止上市清单 (沪市为暂停上市日近似)。tushare stock_basic 上限 5 次/天, 其余来源都不占额度"""
    d = pd.read_parquet(OHLC, columns=['ts_code', 'trade_date'])
    g = d.groupby('ts_code').trade_date.agg(['min', 'max']).sort_index()
    del d
    uni6, usrc = load_ths_universe()
    uni = {ts: uni6[ts[:6]] for ts in g.index if ts[:6] in uni6}                     # 成分表以 6 位代码为键 → 换成本库的 ts_code
    sb, src = load_stock_basic()
    sbx = {r.get('ts_code'): r for r in sb.to_dict('records')} if len(sb) else {}
    ex, exsrc = load_exchange_lists(); dl, dlsrc = load_exchange_delist()
    exx = {r['ts_code']: r for r in ex.to_dict('records')} if len(ex) else {}
    dlx = {r['ts_code']: r for r in dl.to_dict('records')} if len(dl) else {}
    ok = lambda v: v is not None and v == v and v != 0 and v != ''
    first = lambda *vs: next((v for v in vs if ok(v)), None)
    items, cnt = [], dict(name_ex=0, name_dl=0, ld_ex=0, ld_dl=0, dd_dl=0)
    for ts, r in g.iterrows():
        u = uni.get(ts) or {}; s = sbx.get(ts) or {}; e = exx.get(ts) or {}; q = dlx.get(ts) or {}
        ld = first(s.get('list_date'))
        if ld is None: ld = first(e.get('list_date')); cnt['ld_ex'] += ld is not None
        if ld is None: ld = first(q.get('list_date')); cnt['ld_dl'] += ld is not None
        dd = first(s.get('delist_date'))
        if dd is None: dd = first(q.get('delist_date')); cnt['dd_dl'] += dd is not None
        name = u.get('name') or s.get('name') or ''
        if not name and e.get('name'): name = e['name']; cnt['name_ex'] += 1
        if not name and q.get('name'): name = q['name']; cnt['name_dl'] += 1
        ind = u.get('ind', '')
        items.append([ts, name, ind, int(r['min']), int(r['max']), int(ld or 0), int(dd or 0), '' if ind else (s.get('industry') or '')])
    info = {'tushare': src, 'exchange_lists': exsrc, 'exchange_delist': dlsrc, 'ths_universe': usrc, **cnt,
            'n': len(items), 'no_name': sum(1 for it in items if it[1] == ''), 'no_ind': sum(1 for it in items if it[2] == ''),
            'live_no_ind': sum(1 for it in items if it[2] == '' and it[4] == int(cal_last)),       # 仍在交易却没有同花顺行业的股票数 (目标: 0)
            'no_list_date': sum(1 for it in items if it[5] == 0), 'stopped_no_delist_date': sum(1 for it in items if it[4] < int(cal_last) and it[6] == 0)}
    _atomic_json(f'{RP}/universe2.json', {'generated_from': 'ohlc_full+同花顺行业成分表+交易所清单(现市/终止上市)+tushare stock_basic(退市日)', 'info': info,
                                           'cal_last': str(cal_last), 'n': len(items), 'items': items})
    return len(items), info


if __name__ == '__main__':
    NO_TS = NO_TS or '--no-tushare' in sys.argv
    if '--check' in sys.argv:
        c = json.load(open(f'{RP}/calendar.json')); u = json.load(open(f'{RP}/universe2.json'))
        ds = c['dates']
        assert ds == sorted(ds) and len(ds) == c['n']
        assert ds[:len(json.load(open(CROSS))['dates'])] == [str(x) for x in json.load(open(CROSS))['dates']]; assert ds[-1] >= [str(x) for x in json.load(open(CROSS))['dates']][-1]
        assert all(len(it) == 8 for it in u['items'])
        print(f'calendar {c["n"]}日 {c["first"]}~{c["last"]} | universe2 {u["n"]}个代码')
        sys.exit(0)
    n, last = build_calendar()
    m, info = build_universe2(last)
    print(f'  calendar.json: {n}交易日 尾={last}')
    print(f'  universe2.json: {m}个代码 (无名{info["no_name"]} 无同花顺行业{info["no_ind"]} 无上市日{info["no_list_date"]} 已停止交易但无退市日{info["stopped_no_delist_date"]}) 来源: {info}')
