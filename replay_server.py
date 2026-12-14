#!/usr/bin/env python3.12
"""replay服务: 静态页 + 动态API
- GET /replay/            → index.html (replay主页面)
- GET /replay/universe.json
- GET /replay/ind/{code}.json     → 行业OHLC (ths_kline原样)
- GET /replay/stock/{ts}.json.gz  → 个股OHLC (按需生成缓存: date,o,h,l,c,vol,amount)
- 交易记录POST/GET /replay/trade  → 本地JSON持久化(按场景分文件)
仅绑定127.0.0.1:8791"""
import json, gzip, os, io, glob, re
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import pandas as pd
import numpy as np

BASE = '/mnt/e/stockSurface'
RP = f'{BASE}/replay'
os.makedirs(f'{RP}/stock', exist_ok=True)
os.makedirs(f'{RP}/saves', exist_ok=True)

# 底表 = ohlc_full (全部代码与日期, 2015-2026; 其自带的 close/vol/amount 为日更产物, 历史上多为NaN)
# close/vol/amount 优先取 cache_td_v2, 缺失时回退 ohlc_full 自带值。
# 原先以 cache 为底表左连: cache 未收录的代码 (2026-09 起上市的 39 只新股) 会整体丢失 → 404
_tdc = pd.read_parquet(f'{BASE}/cache_td_v2.parquet',
                       columns=['ts_code','trade_date','close','vol','amount'])
_ohl = pd.read_parquet(f'{RP}/ohlc_full.parquet',
                       columns=['ts_code','trade_date','open','high','low','close','vol','amount'])
TD = _ohl.merge(_tdc, on=['ts_code','trade_date'], how='left', suffixes=('_o','_c'))
for _c in ('close','vol','amount'):                      # cache 有值用 cache, 否则用 ohlc_full 自带
    TD[_c] = TD[_c+'_c'].where(TD[_c+'_c'].notna(), TD[_c+'_o'])
TD = TD.drop(columns=[_c+s for _c in ('close','vol','amount') for s in ('_o','_c')])
TD = TD[TD['close'].notna()]                             # 两边都没有收盘价的行无意义
TD['trade_date'] = TD['trade_date'].astype(str)
CODES = set(TD.ts_code.unique())

# 前复权(qfq, 基准=最新交易日): 除权因子表(adj_events, 源cache_td_v2的pre_close)
#   每日factor = pre_close[t]/close[t-1], 除权日≠1; qfq[t] = raw[t] × ∏_{s>t} factor[s]
#   TD每股按日期升序, 从尾部反向累乘, shift(-1)使当日乘的是"之后所有因子"
_adj = pd.read_parquet(f'{RP}/adj_events.parquet')   # ts_code, trade_date(int32), factor
_adj['trade_date'] = _adj['trade_date'].astype(str)
TD = TD.sort_values(['ts_code','trade_date'])
TD = TD.merge(_adj, on=['ts_code','trade_date'], how='left')
TD['factor'] = TD['factor'].fillna(1.0)
TD['rcum'] = TD['factor'][::-1].groupby(TD['ts_code'][::-1]).cumprod()[::-1]   # rcum[t]=∏_{s>=t} f[s]
TD['cumf'] = (TD['rcum'] / TD['factor']).astype(float)                         # cumf[t]=∏_{s>t} f[s]
for c in ['open','high','low','close']:
    TD[c] = (TD[c] * TD['cumf']).round(3)
TD['factor'] = TD['factor'].astype(float)
TD['adj'] = TD['cumf'].astype(float)          # 每根K线的累计前复权因子: 复权价 = 原始价 × adj (V2 撮合用原始价)
TD = TD.drop(columns=['factor','cumf','rcum'])
TD = TD.sort_values(['ts_code','trade_date']).reset_index(drop=True)

IND_NAME = {}
for fp in glob.glob(f'{BASE}/stock_heat/881*.json'):
    h = json.load(open(fp))
    IND_NAME[str(h['ths_code'])] = h['industry']

# ── V2: 按代码二分切片 (TD 已按 ts_code, trade_date 排序) 与 gz 缓存新鲜度 ──
_ids, _uniq = pd.factorize(TD.ts_code, sort=True)   # 整数代码ID (排序与 ts_code 字典序一致)。注意: 对 object 数组做 searchsorted 每次都是 O(N), 整数列才是真二分
CODE_ID = _ids.astype(np.int32)
CODE_IDX = pd.Index(_uniq)                          # ts_code -> 整数ID (哈希查找)
CAL_LAST = str(TD.trade_date.max())           # 数据末日(YYYYMMDD)
CACHE_VER = 2                                 # 2 = 载荷含 adj/last 字段
META_PATH = f'{RP}/stock/_meta.json'
META = json.load(open(META_PATH)) if os.path.exists(META_PATH) else {}

def slice_code(ts):
    """取单只股票的全部行: 哈希定位代码 + 整数列两次二分 O(log n), 替代 TD[TD.ts_code==ts] 的 1200 万行整列扫描"""
    cid = CODE_IDX.get_loc(ts)
    lo = int(np.searchsorted(CODE_ID, cid, 'left'))
    hi = int(np.searchsorted(CODE_ID, cid, 'right'))
    return TD.iloc[lo:hi]

def stock_cache_ok(ts, fp):
    """gz 缓存可用 = 文件存在 且 版本一致 且 生成时的数据末日 == 当前末日"""
    m = META.get(ts)
    return os.path.exists(fp) and m is not None and m.get('v') == CACHE_VER and m.get('last') == CAL_LAST

def _save_meta():
    tmp = META_PATH + '.tmp'
    open(tmp, 'w').write(json.dumps(META))
    os.replace(tmp, META_PATH)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body, ctype='application/json', extra=None):
        if isinstance(body, str): body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k,v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        try:
            if p in ('/replay', '/replay/'):
                self._send(200, open(f'{RP}/index.html','rb').read(), 'text/html; charset=utf-8')
            elif p == '/replay/universe.json':
                self._send(200, open(f'{RP}/universe.json','rb').read())
            elif p.startswith('/replay/ind/'):
                code = re.sub(r'\D','', p.split('/')[-1].split('.')[0])
                fp = f'{BASE}/ths_kline/{code}.json'
                if not os.path.exists(fp): return self._send(404, '{"e":"no ind"}')
                j = json.load(open(fp))
                j['name'] = IND_NAME.get(code) or j.get('name') or code
                self._send(200, json.dumps(j, separators=(',',':')).encode())
            elif p.startswith('/replay/stock/'):
                ts = p.split('/')[-1].replace('.json.gz','').upper()
                if ts not in CODE_IDX: return self._send(404, '{"e":"no stock"}')   # 以"有数据"为准, 不再受 universe.json 是否收录限制(该表曾两个月未更新, 新股取不到)
                fp = f'{RP}/stock/{ts}.json.gz'
                if not stock_cache_ok(ts, fp):
                    g = slice_code(ts)
                    rows = []; adj = []
                    for r in g.itertuples():
                        if not (r.close==r.close): continue     # close NaN→跳过
                        o_,h_,l_ = r.open, r.high, r.low
                        if not (o_==o_): o_ = h_ = l_ = r.close  # OHLC缺→平盘蜡烛
                        if not (h_==h_): h_ = max(o_, r.close)
                        if not (l_==l_): l_ = min(o_, r.close)
                        rows.append([r.trade_date, round(float(o_),3), round(float(h_),3),
                                     round(float(l_),3), round(float(r.close),3),
                                     float(r.vol) if r.vol==r.vol else 0,
                                     float(r.amount) if r.amount==r.amount else 0])
                        adj.append(round(float(r.adj), 8))
                    buf = io.BytesIO()
                    with gzip.open(buf,'wt',encoding='utf-8') as f:
                        json.dump({'code':ts,'rows':rows,'adj':adj,'last':CAL_LAST}, f, separators=(',',':'), allow_nan=False)
                    tmp = fp+'.tmp'
                    open(tmp,'wb').write(buf.getvalue())
                    os.replace(tmp, fp)
                    META[ts] = {'v': CACHE_VER, 'last': CAL_LAST}; _save_meta()
                self._send(200, open(fp,'rb').read(), 'application/json',
                           extra={'Content-Encoding':'gzip'})
            elif p.startswith('/replay/cs/'):
                # V2 截面按日切片: 只放行 YYYYMMDD.bin 与 _codes.json/_meta.json (白名单, 无目录穿越)
                fn = os.path.basename(p)
                if not re.fullmatch(r'(\d{8}\.bin|_codes\.json|_meta\.json)', fn): return self._send(404, '{"e":"nf"}')
                fp = f'{RP}/cs/{fn}'
                if not os.path.exists(fp): return self._send(404, '{"e":"nf"}')
                self._send(200, open(fp,'rb').read(),
                           'application/json' if fn.endswith('.json') else 'application/octet-stream')
            elif p.startswith('/replay/marks'):
                # 持仓盯市: 各代码在日期 d 当日或之前的最后收盘(复权, 与 /replay/stock 的 rows[4] 同口径)
                qs = parse_qs(u.query)
                d = re.sub(r'\D','', qs.get('d',[''])[0])[:8] or CAL_LAST
                want = [c.strip().upper() for c in qs.get('codes',[''])[0].split(',') if c.strip()][:200]
                marks = {}
                for ts in want:
                    if ts not in CODES: continue
                    g = slice_code(ts)
                    g = g[g.trade_date <= d]
                    if not len(g): continue
                    r = g.iloc[-1]
                    if not (r.close==r.close): continue
                    marks[ts] = [r.trade_date, round(float(r.close), 3)]   # TD.close 载入时已前复权, 勿再乘 adj
                self._send(200, json.dumps({'d': d, 'marks': marks}, separators=(',',':')).encode())
            elif p.startswith('/replay/trade'):
                qs = parse_qs(u.query)
                scene = re.sub(r'[^a-zA-Z0-9_-]','', qs.get('scene',['default'])[0]) or 'default'
                fp = f'{RP}/saves/{scene}.json'
                data = open(fp,'rb').read() if os.path.exists(fp) else b'{"trades":[],"cash":1000000}'
                self._send(200, data)
            elif p.startswith('/replay/') and '/' not in p[len('/replay/'):]:
                fp = f'{RP}/{os.path.basename(p)}'
                if not os.path.exists(fp): return self._send(404, '{"e":"nf"}')
                self._send(200, open(fp,'rb').read(),
                           'application/json' if fp.endswith('.json') else 'text/html; charset=utf-8')
            else:
                self._send(404, '{"e":"nf"}')
        except Exception as e:
            self._send(500, json.dumps({'e':str(e)}).encode())

    def do_POST(self):
        u = urlparse(self.path)
        if u.path.startswith('/replay/trade'):
            n = int(self.headers.get('Content-Length','0'))
            body = json.loads(self.rfile.read(n) or b'{}')
            scene = re.sub(r'[^a-zA-Z0-9_-]','', str(body.get('scene','default')))
            fp = f'{RP}/saves/{scene}.json'
            tmp = fp+'.tmp'
            open(tmp,'w').write(json.dumps(body, ensure_ascii=False, separators=(',',':')))
            os.replace(tmp, fp)
            self._send(200, b'{"ok":1}')
        else:
            self._send(404, b'{"e":"nf"}')

if __name__ == '__main__':
    srv = HTTPServer(('127.0.0.1', 8791), H)
    print('replay server on 127.0.0.1:8791', flush=True)
    srv.serve_forever()
