#!/usr/bin/python3.12
# ══ Replay V2 晚间补齐 ══
# 由系统 crontab 在工作日 22:00 与 23:40 各触发一次 (幂等; 成功静默, 异常非0退出触发告警)
#   ① 行业K线更新后重建 cross.json。ths_kline_daily.py 在 21:30 更新 90 个行业K线, 而 18:50 的日更早于它,
#      所以 cross.json 每晚都滞后; 它是静态文件, 重建后页面刷新即可, 不需要重启服务
#   ② 错峰刷新 tushare stock_basic (本 token 上限 5次/天; 18~19 点的额度常被其他任务占用; 被拒的请求同样占额度):
#      每次运行最多发 1 个请求 (先在市L后退市D), 两次触发相隔 100 分钟; 名称/上市日另有交易所清单(akshare)兜底, tushare 只用于补退市日。随后重建 universe2.json
import glob, importlib.util, json, os, sys, time
B = '/mnt/e/stockSurface'; RP = f'{B}/replay'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def main():
    rdu = load('rdu', f'{B}/replay_daily_update.py'); v2b = load('v2b', f'{B}/replay_v2_build.py')
    log = rdu.log
    log(time.strftime('[%m-%d %H:%M:%S] replay 晚间补齐开始'))
    # ① cross.json: 行业K线尾日超过矩阵尾日 → 重建; 或矩阵末行仍有空值而更多行业已到最新 → 也重建(补齐部分更新)
    tails = []
    for f in glob.glob(f'{B}/ths_kline/881*.json'):
        try:
            rows = json.load(open(f)).get('rows') or []; tails.append(str(rows[-1][0]) if rows else '0')
        except Exception:
            tails.append('0')
    kmax = max(tails) if tails else '0'; n_at_max = sum(1 for t in tails if t == kmax)
    cj = json.load(open(f'{RP}/cross.json')); ctail = cj['dates'][-1]
    last_none = sum(1 for v in cj['mat'][-1][0] if v is None)
    if kmax > ctail or (last_none and n_at_max > len(tails) - last_none):
        before = ctail; rdu.build_cross(); after = json.load(open(f'{RP}/cross.json'))['dates'][-1]
        log(f'  cross.json 重建: {before} → {after} (行业K线尾={kmax}, 已到最新的行业 {n_at_max}/{len(tails)})')
    else:
        log(f'  cross.json 已最新 (尾={ctail}, 行业K线尾={kmax})')
    # ② stock_basic (最多1个请求) + universe2.json
    try:
        last = json.load(open(f'{RP}/calendar.json'))['last']
    except Exception:
        _, last = v2b.build_calendar()                 # 日历缺失(18:50 日更失败)时顺手补建
    m, info = v2b.build_universe2(last)
    log(f'  universe2.json: {m} 代码 | 无名 {info["no_name"]} | 无同花顺行业 {info["no_ind"]} | 无上市日 {info["no_list_date"]} | 已停止交易但无退市日 {info["stopped_no_delist_date"]} | 来源 {info}')
    log('  晚间补齐 DONE')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        print('  晚间补齐 FAIL:', repr(e)[:300], flush=True)
        sys.exit(1)
