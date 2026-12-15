#!/usr/bin/env python3.12
# ══ 同花顺 90 行业成分股 → /mnt/e/stockSurface/ths_universe.parquet (合并式增量刷新) ══
# 数据源: http://q.10jqka.com.cn/thshy/detail/code/{881xxx}/[field/{f}/order/{asc|desc}/]page/{n}/  —— 同花顺行业板块的服务端渲染页, 每页 20 只
# 已知限制 (2026-12 实测):
#   · 渲染页每种排序只给前 5 页 (100 只); 成分 ajax 接口与 https 页面对本机出口 IP 返回网关 403 (真实浏览器同样被拒)
#   · akshare 1.18.94 已删除同花顺成分股函数; tushare ths_member 无权限; F10 页面只有申万分类
#   → 大行业 (成员 > 100) 用"多排序字段取并集"补全 (union_fetch.py 2026-08 的做法, 本文件已并入), 以当日"上涨+下跌家数"为完整性目标
# 两种模式:
#   默认 (轻量, 供夜间任务): 每个行业只抓默认排序前 100 只 → 与现有映射合并 (新增股票 / 更正归类 / 保留没出现的股票)
#   --full: 对被封顶 (>=100) 的行业追加多排序并集, 直到凑够真家数或字段用尽; 首次运行或每周跑一次
# 合并规则: 当天抓到的 (股票, 行业) 为准; 当天没出现的旧记录保留 (已退市股票的行业只有这里有); 绝不删除。
# 用法: fetch_ths_universe.py [--force] [--full]      缓存未超过 max_age_hours 不重抓 (--force 无视); 校验不过不落盘并抛异常
# 依赖方: compute_stock_heat / compute_market_score_ths* / ths_daily_update* / refresh_index / replay_v2_build (universe2.json 的行业归属)
import os, re, shutil, sys, time
import requests, pandas as pd

BASE = '/mnt/e/stockSurface'
OUT = f'{BASE}/ths_universe.parquet'
LOG = f'{BASE}/ths_fetch.log'
PARTS = f'{BASE}/ths_union_parts'            # --full 模式的逐行业断点 (持久盘, 不用 /tmp); 成功后清空
HDR = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
PAT = re.compile(r'stockpage\.10jqka\.com\.cn/(\d{6})[/"][^>]{0,40}?>([^<]{2,14})</a>')   # 每只股票出现两次: 代码链接 + 名称链接
FIELDS = ['10', '13', '199112', '264648', '1968584', '19', '3475914', '526792', '1771976', '407']   # 有效的排序字段 (前 4 个 2026-12 验证有效, 其余无效时首页即为空)
COLS = ['ths_industry', 'ths_code', 'code', 'stock_name', 'src', 'seen']   # src: base=历史完整快照 / ssr=渲染页; seen: 最近一次在渲染页出现的日期


def log(msg):
    print(msg, flush=True)
    with open(LOG, 'a') as lg:
        lg.write(msg + '\n')


def industry_list():
    """行业清单 (name, code=881xxx): 仓库里的 ths_industry.csv; 没有时退回 akshare 的同花顺行业名单"""
    p = f'{BASE}/ths_industry.csv'
    if os.path.exists(p):
        return pd.read_csv(p)
    import akshare as ak
    df = ak.stock_board_industry_name_ths()
    return pd.DataFrame({'name': df['name'], 'code': df['code']})


def true_counts(inds):
    """各行业当日真实家数 (上涨家数 + 下跌家数, 不含平盘与停牌): akshare 同花顺行业汇总; 失败时退回仓库里的 ths_industry_true_counts.csv"""
    out = {}
    try:
        import akshare as ak
        s = ak.stock_board_industry_summary_ths()
        for nm, up, dn in zip(s['板块'], s['上涨家数'], s['下跌家数']):
            try:
                out[str(nm).strip()] = int(float(up)) + int(float(dn))
            except Exception:
                pass
        if len(out) >= 80:
            return out, 'akshare 当日汇总'
    except Exception as e:
        log(f'  行业汇总接口失败: {str(e)[:80]}')
    p = f'{BASE}/ths_industry_true_counts.csv'
    if os.path.exists(p):
        t = pd.read_csv(p)
        for nm, n in zip(t['industry'], t['n_true']):
            out.setdefault(str(nm).strip(), int(n))
    return out, 'ths_industry_true_counts.csv'


def fetch_page(s, code, field, order, page, lg):
    """一页 → [(6位代码, 名称)]; 空页返回 []; 连续失败返回 None"""
    u = f'http://q.10jqka.com.cn/thshy/detail/code/{code}/' + (f'field/{field}/order/{order}/' if field else '') + f'page/{page}/'
    for attempt in range(3):
        try:
            r = s.get(u, timeout=25)
            if r.status_code == 401:                       # 限流: 冷却后重试
                lg(f'  {code} {field}/{order} p{page}: 401 限流, 冷却 75s'); time.sleep(75); continue
            if r.status_code != 200:
                lg(f'  {code} {field}/{order} p{page}: HTTP {r.status_code}'); return None
            return [(c, n.strip()) for c, n in PAT.findall(r.text) if n.strip() and not n.strip().isdigit()]
        except Exception as e:
            lg(f'  {code} {field}/{order} p{page}: {repr(e)[:80]}'); time.sleep(3)
    return None


def fetch_ths_universe(force=False, max_age_hours=36, full=False, sleep=0.5):
    """返回 (本次是否重抓, 唯一股票数)。缓存未过期直接返回; 抓取结果先校验再原子落盘, 校验不过抛异常且旧文件保持不动"""
    if not force and os.path.exists(OUT) and time.time() - os.path.getmtime(OUT) < max_age_hours * 3600:
        return False, int(pd.read_parquet(OUT, columns=['code']).code.nunique())
    t0 = time.time(); today = int(time.strftime('%Y%m%d'))
    inds = industry_list().reset_index(drop=True)
    assert len(inds) >= 80, f'行业清单只有 {len(inds)} 个'
    truen, truesrc = true_counts(inds)
    base = pd.read_parquet(OUT) if os.path.exists(OUT) else pd.DataFrame(columns=COLS)
    if 'src' not in base.columns:                       # 旧文件只有 4 列
        base['src'] = 'base'
    if 'seen' not in base.columns:
        base['seen'] = int(time.strftime('%Y%m%d', time.localtime(os.path.getmtime(OUT)))) if os.path.exists(OUT) else 0
    base_code_ind = dict(zip(base.code.astype(str), base.ths_code.astype(str).str.zfill(6)))
    s = requests.Session(); s.headers.update(HDR)
    rows, capped, short, failed = {}, [], [], []
    os.makedirs(PARTS, exist_ok=True)
    log(time.strftime('[%m-%d %H:%M:%S] ths_universe 抓取开始') + f' (模式: {"full" if full else "轻量"}, 家数来源: {truesrc})')
    for i, r in inds.iterrows():
        name, code = r['name'], str(r['code']).zfill(6)
        union = {}
        ck = f'{PARTS}/{code}.json'
        if full and os.path.exists(ck):                      # 断点续抓
            union = {x['code']: x['name'] for x in __import__('json').load(open(ck))['stocks']}
        if not union:
            for page in range(1, 6):                          # 第 1 遍: 默认排序, 最多 5 页
                got = fetch_page(s, code, '', '', page, log)
                if got is None:
                    failed.append(name); break
                if not got:
                    break
                union.update(dict(got)); time.sleep(sleep)
            n_true = truen.get(name)
            if full and n_true and len(union) < n_true:       # 第 2 遍 (仅 --full): 没凑够真家数的行业 (渲染页每种排序只给前 100 只), 多排序取并集直到凑够或字段用尽
                stop = False
                for f in FIELDS:
                    for order in ('asc', 'desc'):
                        for page in range(1, 8):
                            got = fetch_page(s, code, f, order, page, log)
                            if got is None:
                                stop = True; break
                            if not got:
                                break
                            union.update(dict(got)); time.sleep(sleep)
                            if len(union) >= n_true:
                                stop = True; break
                        if stop:
                            break
                    if stop:
                        break
                __import__('json').dump({'industry': name, 'ths_code': code, 'n_true': n_true, 'stocks': [{'code': c, 'name': n} for c, n in sorted(union.items())]}, open(ck, 'w'), ensure_ascii=False)
        if len(union) >= 100:
            capped.append(name)
        if truen.get(name) and len(union) < truen[name]:
            short.append((name, len(union), truen[name]))
        for c, n in union.items():
            rows[(c, code)] = (name, n)
        log(f'  {code} {name}: {len(union)} 只' + (f' (真家数≈{truen[name]})' if name in truen else ''))
        if (i + 1) % 15 == 0:
            log(f'  … {i + 1}/{len(inds)} 行业, 已 {len(set(c for c, _ in rows))} 只, 用时 {time.time() - t0:.0f}s')
    assert not failed, f'这些行业抓取失败, 不落盘: {failed}'
    new = pd.DataFrame([{'ths_industry': v[0], 'ths_code': k[1], 'code': k[0], 'stock_name': v[1], 'src': 'ssr', 'seen': today} for k, v in rows.items()], columns=COLS)
    per = new.groupby('ths_code').code.nunique()
    assert len(per) == len(inds), f'有成分的行业 {len(per)} 个 != 清单 {len(inds)} 个'
    small = per[per < 5]
    assert not len(small), f'成分过少的行业: {small.to_dict()}'
    assert new.code.nunique() >= 4600, f'渲染页只抓到 {new.code.nunique()} 只 (2026-12 基线约 4700; 疑似被限流)'
    new_codes = set(new.code.astype(str))
    keep = base[~base.code.astype(str).isin(new_codes)]        # 当天没出现的旧记录保留 (多为已退市或排不进前 100 的股票)
    merged = pd.concat([new, keep[COLS] if len(keep) else keep], ignore_index=True)
    added = new_codes - set(base_code_ind)
    moved = [c for c in new_codes & set(base_code_ind) if base_code_ind[c] != new[new.code.astype(str) == c].ths_code.iloc[0]]
    assert merged.code.nunique() >= max(len(base_code_ind), 5000), f'合并后唯一股票 {merged.code.nunique()} 少于旧表 {len(base_code_ind)}'
    if os.path.exists(OUT):
        os.makedirs(f'{BASE}/backup', exist_ok=True); shutil.copy2(OUT, f'{BASE}/backup/ths_universe.prev.parquet')
    merged.to_parquet(OUT + '.tmp'); os.replace(OUT + '.tmp', OUT)
    if full:
        shutil.rmtree(PARTS, ignore_errors=True)
    msg = (f'DONE 模式={"full" if full else "轻量"} 渲染页={new.code.nunique()}只 合并后={merged.code.nunique()}只 新增={len(added)} 归类变更={len(moved)} 保留未出现={len(keep)} '
           f'封顶行业={len(capped)} 不足真家数={len(short)} 用时={time.time() - t0:.0f}s')
    log('  ' + msg)
    if short:
        log('  不足真家数的行业: ' + '; '.join(f'{a} {b}/{c}' for a, b, c in short[:20]))
    return True, int(merged.code.nunique())


if __name__ == '__main__':
    done, n = fetch_ths_universe(force='--force' in sys.argv, full='--full' in sys.argv)
    print('ths_universe', '已重抓' if done else '缓存有效', n, '只')
