#!/usr/bin/python3.12
# ══ 旧版 (v1) 场景导入 Replay V2: saves/default.json → saves/v2_legacy_default.json ══
# 只读 v1 存档 (绝不修改), 生成独立的 v2 场景 (v2_ 前缀; 页面用 ?scene=v2_legacy_default 打开)。
# 口径:
#   · 去重与 index.html 的 normalizeTrades() 相同 —— v1 早期把每笔卖出记了两次 (带 pnl 的那条才是真记录);
#   · 成交原样照搬: 日期 / 方向 / 股数 / 价格都不改。v1 记的是当时页面上的复权价, 其中一部分与当前数据对不上
#     (见下方分类), 没有可辨识的换算基准, 所以不改写, 只标记;
#   · 现金 = 100 万 + Σ(卖 - 买), 必须与 v1 存档的 cash 完全相等, 否则不生成;
#   · 场景的 t = seenMax = 最后一笔成交日 (之后是锁死的未来, 可从这天继续模拟), start = 第一笔成交日。
# rule 标记 (图上字母见 v2.html 的 RULE): '收盘价' = 与当日收盘一致 (尾盘成交); '条件线价' = 线价落在当日 K 线区间内;
#                                '旧版异常' = 价格不在当日 K 线区间内, 或当前数据没有这一天 (v1 当时的序列与现在不同)。
# 注意: 导入的成交不是委托产生的 —— 在 V2 里回退到某笔导入成交之前, 这笔成交会被撤销且不会自动恢复 (页面会先确认)。
# 用法: replay_legacy_import.py [--src default] [--dst v2_legacy_default] [--force]     (目标已存在且未加 --force 时不覆盖)
import glob, gzip, hashlib, json, os, sys, time

RP = '/mnt/e/stockSurface/replay'
INIT_CASH = 1000000
args = sys.argv[1:]
def opt(name, default):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
SRC, DST, FORCE = opt('--src', 'default'), opt('--dst', 'v2_legacy_default'), '--force' in args
import re
assert re.fullmatch(r'v2_[a-z0-9_]{1,20}', DST), '目标场景名必须是 v2_ 前缀'
assert DST != SRC and not DST.startswith('default'), '不允许写到 v1 的 default 场景'
src, dst = f'{RP}/saves/{SRC}.json', f'{RP}/saves/{DST}.json'
md5 = lambda p: hashlib.md5(open(p, 'rb').read()).hexdigest()
md5_before = md5(src)
d = json.load(open(src, encoding='utf-8'))
trades = d.get('trades') or []


def normalize(tr):                                   # 与 index.html normalizeTrades() 逐条对应
    used = {}
    for t in tr:
        if t.get('side') == 'SELL' and t.get('pnl') is not None:
            k = (t.get('sym'), t.get('d'), t.get('q'), t.get('px')); used[k] = used.get(k, 0) + 1
    out = []
    for t in tr:
        if t.get('side') == 'SELL' and t.get('pnl') is None:
            k = (t.get('sym'), t.get('d'), t.get('q'), t.get('px'))
            if used.get(k, 0) > 0:
                used[k] -= 1; continue
        out.append(t)
    return out


tr = normalize(trades)
cal = json.load(open(f'{RP}/calendar.json', encoding='utf-8'))['dates']; DI = {x: i for i, x in enumerate(cal)}
fills, cat, s, pos = [], {}, 0.0, {}
for t in tr:
    code, day, q, px, side = t['sym'], str(t['d']), int(t['q']), float(t['px']), t['side']
    assert day in DI, f'{code} {day} 不在日历里'
    k = DI[day]
    f = f'{RP}/stock/{code}.json.gz'; rule = '旧版异常'
    if os.path.exists(f):
        z = json.load(gzip.open(f)); ri = next((i for i, r in enumerate(z['rows']) if r[0] == day), None)
        if ri is not None:
            a = z['adj'][ri]; r = z['rows'][ri]; lo, hi, cl = r[3] / a, r[2] / a, r[4] / a; raw = px / a
            if abs(raw - cl) <= 0.006: rule = '收盘价'
            elif lo - 0.011 <= raw <= hi + 0.011: rule = '条件线价'
    f = {'code': code, 'name': t.get('name', ''), 'side': side, 'px': px, 'q': q, 'k': k, 'd': day, 'rule': rule}
    if rule == '旧版异常': f['note'] = 'v1价格不在当日K线区间'
    fills.append(f); cat[rule] = cat.get(rule, 0) + 1
    s += (1 if side == 'SELL' else -1) * px * q; pos[code] = pos.get(code, 0) + (q if side == 'BUY' else -q)
cash = INIT_CASH + s
assert all(v == 0 for v in pos.values()), f'去重后仍有未平仓持仓: {pos}'
assert abs(cash - float(d['cash'])) < 0.005, f'账不平: 100万+Σ = {cash:.2f}, v1 cash = {d["cash"]}'
days = [f['d'] for f in fills]; last, first = max(days), min(days)       # v1 存档里的记录不按时间顺序 (旧页的时钟是按标的走的), 取最晚/最早日期
fills.sort(key=lambda x: x['k'])                                         # v2 的世界时钟按日期排列成交 (净值增量缓存按顺序推进); 稳定排序, 同一只股票内部先后不变
days = [f['d'] for f in fills]; assert days == sorted(days)
focus = max(pos, key=lambda c: sum(f['q'] for f in fills if f['code'] == c))
scene = {'scene': DST, 'cash': round(cash, 6), 'fills': fills, 'orders': [], 't': last, 'mode': 'sim', 'focus': focus, 'view': 44,
         'start': first, 'seenMax': last,
         'legacy': {'imported_from': f'saves/{SRC}.json', 'v1_md5': md5_before, 'v1_cash': d['cash'], 'v1_trades_raw': len(trades),
                    'v1_trades': len(fills), 'v1_dup_removed': len(trades) - len(fills), 'by_rule': cat, 'first': first, 'last': last,
                    'imported_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'note': 'v1 成交原样照搬。"旧版异常" = 价格不在当日 K 线区间内 (v1 当时的序列与当前数据不同), 未改写。导入的成交回退后不会自动恢复。'}}
if os.path.exists(dst) and not FORCE:
    old = json.load(open(dst, encoding='utf-8'))
    same = old.get('cash') == scene['cash'] and len(old.get('fills', [])) == len(fills) and old.get('legacy', {}).get('v1_md5') == md5_before
    print(f'{dst} 已存在 ({"内容相同" if same else "内容不同, 目标场景可能已有新的模拟; 未覆盖, 要覆盖加 --force"})'); sys.exit(0)
tmp = dst + '.tmp'
json.dump(scene, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':')); os.replace(tmp, dst)
assert md5(src) == md5_before, 'v1 存档被动了!'
print(f'导入完成: {len(fills)} 笔成交 (v1 原始 {len(trades)} 条, 去掉重复卖出 {len(trades) - len(fills)} 条) → {dst}')
print(f'  分类: {cat}')
print(f'  首笔 {first} / 末笔 {last}; 期末现金 {cash:,.0f} (v1 cash {float(d["cash"]):,.0f}, 差 {cash - float(d["cash"]):+.4f})')
print(f'  v1 存档 md5 前后一致: {md5_before[:12]}…; v2 场景 md5 {md5(dst)[:12]}…')
