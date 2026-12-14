/* Replay V2 自动化验收 (在 v2.html 页面上下文中执行; 返回 JSON 报告, allPass 为总结论)
   用法: 必须在隔离场景里跑 —— 打开 http://127.0.0.1:8791/replay/v2.html?scene=v2_test 后, 在该标签页的脚本环境执行本文件全部内容并取返回值。
         整个脚本约 30~90 秒, 须异步启动后轮询结果 (单次等待会超过浏览器调试通道的响应上限)。跑完删除 saves/v2_test.json。
   A5 的"旧存档文件哈希不变"须在页面外用 md5sum 核对; 本脚本只写当前 URL 指定的 v2_ 场景。
   覆盖: A1 时钟不变量 | A2 防偷看不变量 | A3/A4 无数据与停牌焦点 | 执行规则(打板成交/一字板/T+1/回退) | S1 面板对账 | 未来锁死与回放控件 | 跳到最新 */
(async () => {
  const R = window.__replay;
  if (!R) return JSON.stringify({ error: 'no __replay hook' });
  const rep = {}; const st0 = R.state(); window.confirm = () => true;          // 回退/重新开始的确认一律视为同意
  const fin = async () => { R.reset(); if (R.state().mode !== 'review') R.setMode('review'); await R.jump(st0.t); await R.setFocus(st0.focus); R.zoom(st0.view);
    await R.ready(); await new Promise(res => setTimeout(res, 500)); await R.ready(); };
  const key = async k => { document.body.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true })); await new Promise(res => setTimeout(res, 400)); await R.ready(); };
  const gap = ms => new Promise(res => setTimeout(res, ms));   // 成功下单后 350ms 内的点击视为连点: 连续下单之间要隔开
  try {
    /* A1 时钟不变量: 50 只样本(已停止交易/晚上市/其他)逐只换焦点 */
    { const codes = R.codes(), m = c => R.meta(c);
      const stopped = codes.filter(c => m(c).last < 20261110 && m(c).last > 20150101).slice(0, 15);
      const late = codes.filter(c => m(c).first > 20200101 && m(c).first < 20260101).slice(0, 15);
      const rnd = []; for (let i = 0; i < 20; i++) rnd.push(codes[(i * 7919) % codes.length]);
      const s0 = R.state(); const bad = [];
      for (const c of [...stopped, ...late, ...rnd]) { await R.setFocus(c); await R.ready(); const s = R.state();
        if (s.t !== s0.t || s.date !== s0.date || s.account !== s0.account || s.dateShown !== s0.dateShown || s.mode !== s0.mode) bad.push(c); }
      await R.setFocus(s0.focus); await R.ready();
      rep.A1 = { n: 50, bad: bad.length, pass: bad.length === 0 }; }
    /* A2 防偷看不变量: 复盘/模拟各 300 次随机操作。任何面板绘制的日期 ≤ r ≤ t ≤ 已揭示的最远日 seenMax, 且 seenMax 只增不减 */
    { const run = async seed => { const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
        const codes = R.codes(); let bad = 0, seenBad = 0, prevSeen = -1, moves = 0;
        for (let i = 0; i < 300; i++) { const op = rnd();
          if (op < 0.3) { if (await R.step((rnd() < 0.5 ? -1 : 1) * (1 + Math.floor(rnd() * 20)))) moves++; }
          else if (op < 0.5) R.zoom(25 + Math.floor(rnd() * 576));
          else if (op < 0.75) R.pan(Math.floor((rnd() - 0.5) * 120));
          else await R.setFocus(codes[Math.floor(rnd() * codes.length)]);
          await R.ready(); const s = R.state();
          if (!(s.r === s.t - s.woff && s.r >= 0 && s.r <= s.t && s.t <= s.seenMax && s.start <= s.t && s.drawn.focus.maxIdx <= s.r && s.drawn.timebar.maxIdx === s.r && s.drawn.heat.maxIdx <= s.r && s.drawn.equity.maxIdx <= s.r)) bad++;
          if (s.seenMax < prevSeen) seenBad++; prevSeen = s.seenMax; }
        return { bad, seenBad, moves }; };
      R.reset(); if (R.state().mode !== 'review') R.setMode('review'); await R.jump(2400); await R.ready();
      const rv = await run(12345); R.setMode('sim'); await R.ready(); const sm = await run(98765);
      rep.A2 = { review: rv, sim: sm, pass: rv.bad === 0 && sm.bad === 0 && rv.seenBad === 0 && sm.seenBad === 0 }; }
    /* A3/A4 无数据焦点 / 停牌焦点 / 停牌跨日步进 */
    { R.reset(); if (R.state().mode !== 'review') R.setMode('review'); await R.jump(20160104); await R.ready();
      const t0 = R.state().t, d0 = R.state().date; const lateCode = R.codes().find(c => R.meta(c).first > 20260101);
      await R.setFocus(lateCode); await R.ready(); const a = R.state();
      const late = { bars: a.drawn.focus.bars, notice: a.notice, same: a.t === t0 && a.date === d0 };
      await R.jump(20150708); await R.ready(); const t1 = R.state().t; let susp = null;
      for (const c of R.codes().filter(c => { const m = R.meta(c); return m.first <= 20150110 && m.last > 20160101; })) {
        await R.setFocus(c); await R.ready(); if (R.hasBar(t1 - 5) && !R.hasBar(t1) && R.lastBarPos() > t1) { susp = c; break; } }
      R.setMode('sim'); await R.ready(); const s1 = R.state(); const buy = await R.trade('BUY');
      await R.setFocus('000001.SZ'); await R.ready(); const normalTd = R.state().tradeDisabled;
      await R.setFocus(susp); await R.ready(); await R.step(1); await R.ready(); const s2 = R.state();
      rep.A3 = { late, susp, notice: s1.notice, tradeDisabled: s1.tradeDisabled, normalTradeDisabled: normalTd, buyRejected: !buy.ok, buyWhy: buy.why,
        pass: late.bars === 0 && late.notice === 'nodata' && late.same && s1.notice === 'suspended' && s1.tradeDisabled === true && !normalTd && !buy.ok };
      rep.A4 = { before: s1.date, after: s2.date, pass: s1.date === '20150708' && s2.date === '20150709' && s2.t === s1.t + 1 }; }
    /* 执行规则: 打板单按涨停价成交 / 一字板不成交 / 非焦点订单逐日评估 / T+1 / 回退撤销成交并恢复委托 */
    { R.reset(); if (R.state().mode !== 'review') R.setMode('review'); await R.jump(20240927); await R.ready();
      const t = R.state().t, k = t + 1; let cS = null, cO = null;
      for (const [c] of await R.codesWith(k, 3, 4, 6)) { await R.setFocus(c); await R.ready(); if (R.hasBar(t)) { cS = c; break; } }
      for (const [c] of await R.codesWith(k, 7, 0, 3)) { await R.setFocus(c); await R.ready(); if (R.hasBar(t)) { cO = c; break; } }
      R.setMode('sim'); await R.ready(); document.getElementById('qty').value = '100';
      await R.setFocus(cS); await R.ready(); const b1 = R.board(); await new Promise(res => setTimeout(res, 420));   // 成功下单后 350ms 内的点击视为连点
      await R.setFocus(cO); await R.ready(); const b2 = R.board(); await new Promise(res => setTimeout(res, 420));
      await R.setFocus('000001.SZ'); await R.ready(); await R.step(1); await R.ready();
      const acc = JSON.parse(R.state().account), fS = acc.fills.filter(f => f.code === cS), fO = acc.fills.filter(f => f.code === cO);
      const bK = R.bar(cS, k), bP = R.bar(cS, t);
      const expectLU = Math.round(Math.floor((bP.c / bK.adj) * 1.1 * 100 + 0.5 + 1e-9) / 100 * bK.adj * 1000) / 1000;
      const bB = await R.trade('BUY'); await new Promise(res => setTimeout(res, 420)); const s0 = await R.trade('SELL'); await R.step(1); await R.ready(); const s1 = await R.trade('SELL');
      const nBefore = JSON.parse(R.state().account).fills.length;
      await R.jump(20240927); await R.ready(); const a1 = JSON.parse(R.state().account);                  // 回到下单日: 3 笔成交全撤销, cS 的打板单恢复
      await R.step(1); await R.ready(); const a2 = JSON.parse(R.state().account);                          // 再前进: 打板单重新成交
      rep.engine = { cS, cO, sealFills: fS.length, sealPx: fS[0] && fS[0].px, expectLU, oneFills: fO.length, engineDays: R.engineDays(),
        sellSameDay: s0, sellNextDay: s1.ok, rewind: { fillsBefore: nBefore, fillsAfter: a1.fills.length, cashAfter: Math.round(a1.cash), ordersAfter: a1.orders.filter(o => !o.expired).length, refills: a2.fills.length },
        pass: b1.ok && b2.ok && fS.length === 1 && Math.abs(fS[0].px - expectLU) < 1e-6 && fO.length === 0 && acc.orders.filter(o => !o.expired).length === 1
                  && bB.ok && !s0.ok && s1.ok && nBefore >= 3 && a1.fills.length === 0 && Math.abs(a1.cash - 1000000) < 0.5
                  && a1.orders.filter(o => !o.expired).length === 2 && a2.fills.length === 1 }; }
    /* 开盘价成交: 开盘买按当日开盘价成交; 一字板(开盘即封死)开盘买被拒; 账户金额精确显示 */
    { R.reset(); await R.jump(20240930); await R.setFocus('000001.SZ'); await R.ready(); document.getElementById('qty').value = '100';
      await new Promise(res => setTimeout(res, 420));                              // 与上一笔成功下单隔开防连点窗口
      const ob = await R.trade('BUY', true); const obF = JSON.parse(R.state().account).fills.slice(-1)[0]; const obar = R.bar('000001.SZ', R.state().t);
      const owCode = (await R.codesWith(R.state().t, 7, 0, 1))[0][0];                // 当日一字板
      await new Promise(res => setTimeout(res, 420)); await R.setFocus(owCode); await R.ready(); const ow = await R.trade('BUY', true);
      const eqText = document.getElementById('eq').textContent, pnlText = document.getElementById('pnl').textContent;
      rep.open = { ok: ob.ok, px: obF && obF.px, open: obar && obar.o, rule: obF && obF.rule, oneWordWhy: ow.why, eqText, pnlText,
        pass: ob.ok && obF.px === obar.o && obF.rule === '开盘价' && !ow.ok && /^\d{1,3}(,\d{3})+$/.test(eqText) && eqText !== '1,000,000' }; }
    /* S1 面板: 热力图 90 行且右缘 = r; 涨停/炸板/跌停榜总数与 market.json 逐项对账; 行业排名 90 行; 点行业 → 涨停榜按行业筛选 */
    { R.reset(); if (R.state().mode !== 'review') R.setMode('review'); await R.jump(20240930); await R.ready();
      const s = R.state(); const tot = R.mk('sealed', s.r), one = R.mk('oneword', s.r), brk = R.mk('touched', s.r) - tot, dn = R.mk('limit_dn', s.r);
      await R.setTab('up'); const hUp = R.listHead(); await R.setTab('broken'); const hBr = R.listHead(); await R.setTab('dn'); const hDn = R.listHead();
      await R.setTab('ind'); const nInd = document.querySelectorAll('#lt tbody tr[data-i]').length;
      const first = document.querySelector('#lt tbody tr[data-i]'); const indCode = first ? first.dataset.i : null; if (first) first.click(); await R.ready();
      const hFil = R.listHead(), rowsFil = R.listRows(), tabFil = document.querySelector('#tabs button.on').dataset.tab;
      const inInd = async mask => (await R.codesWith(s.r, mask, 0, 1e9)).map(x => x[0]).filter(c => R.indOf(c) === indCode).length;   // 该行业当日: mask=0 全部有数据, mask=2 封板
      const nMem = await inInd(0), nSealInd = await inInd(2);
      document.querySelector('#lt th[data-k="amt"]').click(); await R.ready();                    // 点表头 = 按成交额降序
      const amts = [...document.querySelectorAll('#lt tbody tr[data-c]')].map(tr => parseFloat(tr.children[5].textContent)).filter(x => !isNaN(x));
      const sortedDesc = amts.length > 1 && amts.every((v, i) => i === 0 || amts[i - 1] >= v);
      await R.setTab('up'); const hUp2 = R.listHead(), rowsUp2 = R.listRows();                    // 其它榜单不受行业选择影响
      await R.setTab('ind'); document.querySelector('#lt tbody tr[data-i="' + indCode + '"]').click(); await R.ready();
      const toggledOff = document.querySelector('#tabs button.on').dataset.tab === 'ind' && !document.querySelector('#lt tbody tr.warn');   // 再点一次同一行业 = 取消选择(回到行业排名, 无高亮行)
      rep.panels = { heatRows: R.heatRows(), heatMax: s.drawn.heat.maxIdx, r: s.r, hUp, hBr, hDn, nInd, indCode, hFil, tabFil, nMem, nSealInd, rowsFil, sortedDesc, hUp2, rowsUp2, toggledOff,
        pass: R.heatRows() === 90 && s.drawn.heat.maxIdx === s.r && hUp.indexOf(tot + ' 只') >= 0 && hUp.indexOf('一字 ' + one) >= 0
                  && hBr.indexOf(brk + ' 只') >= 0 && hDn.indexOf(dn + ' 只') >= 0 && nInd === 90
                  && tabFil === 'member' && rowsFil === nMem && nMem >= nSealInd && hFil.indexOf('全部 ' + nMem + ' 只') >= 0 && hFil.indexOf('· 涨停 ' + nSealInd + ' ·') >= 0 && sortedDesc
                  && hUp2.indexOf(tot + ' 只') >= 0 && hUp2.indexOf('仅') < 0 && rowsUp2 === Math.min(80, tot) && toggledOff }; }
    /* 未来锁死 + 回放控件: 从此日开始(清空账户, 设起点) / 翻阅(转到·拖时间条·回退)不能越过已播放位置 / 播放(›·快进)逐日揭示 / 播放到此日途中逐日过引擎 / 不能翻到起点之前 / 快捷键 */
    { R.reset(); await R.ready();
      const okStart = R.startAt(2400); await R.ready(); const s0 = R.state(), a0 = JSON.parse(s0.account);
      const wall1 = await R.jump(2450), sW = R.state();                                            // 转到还没播放到的日期 → 拒绝, 时钟不动
      const wall2 = await R.goTo(2500, true);                                                      // 拖动中越过已播放位置 → 拒绝
      const tb = document.getElementById('tb'), rc = tb.getBoundingClientRect(), mouseup = () => window.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
      const tbClick = async fx => { tb.dispatchEvent(new MouseEvent('mousedown', { clientX: rc.left + rc.width * fx, clientY: rc.top + 20, bubbles: true })); await new Promise(res => setTimeout(res, 300)); mouseup(); await R.ready(); };
      await tbClick(0.9); const sDrag = R.state();                                                 // 在遮罩区按下时间条
      const okStep = await R.step(1); await R.ready(); const s1 = R.state();                       // › 逐日前进 → 揭示一天
      const okFf = await R.step(5); await R.ready(); const s2 = R.state();                         // 5日» → 逐日过引擎的快进
      const back = await R.jump(2400); await R.ready(); const s3 = R.state();                      // 往回翻: 已播放范围内允许
      const before = await R.jump(2390); await R.ready(); const s4 = R.state();                    // 起点之前 → 停在起点
      await R.jump(2406); await tbClick(0.02); const sEdge = R.state();                            // 把时间条拖到起点以左 → 停在起点
      const okStart2 = R.startAt(20240927); await R.setFocus('000069.SZ'); await R.ready(); document.getElementById('qty').value = '100';
      const b = R.board(); await R.ready();                                                        // 9/30 一字板的打板单
      const okPU = R.playUntil(20241010); await new Promise(res => setTimeout(res, 900)); await R.ready();   // 播放到此日: 途中每一天都过引擎 → 10/08 成交
      const s5 = R.state(), a5 = JSON.parse(s5.account), f5 = a5.fills[0];
      const t5 = s5.t; R.playToggle(); await new Promise(res => setTimeout(res, 1500)); R.stopPlay(); await R.ready();   // 匀速播放
      const played = R.state().t - t5, stopped = R.state().playing === false;
      await key('ArrowRight'); const kR = R.state().t, kRs = R.state().seenMax; await key('ArrowLeft'); const kL = R.state().t;
      await key('Home'); const kHome = R.state().t, kHomeSeen = R.state().seenMax, kHomeStart = R.state().start;
      const okRestart = R.startAt(2400); await R.ready(); const s6 = R.state();
      rep.controls = { okStart, wall1, wall2, wallToast: sW.toast, dragT: sDrag.t, okStep, okFf, back, before, edgeT: sEdge.t, b: b.ok, okPU,
        pu: { date: s5.date, seen: s5.seenMax, t: s5.t, fills: a5.fills.length, fillDate: f5 && f5.d, pending: a5.orders.filter(o => !o.expired).length, toast: s5.toast, playing: s5.playing },
        played, stopped, kR, kRs, kL, kHome, kHomeSeen, kHomeStart, okRestart,
        start: { t: s0.t, seen: s0.seenMax, st: s0.start, fills: a0.fills.length, cash: a0.cash, mode: s0.mode },
        pass: okStart && s0.t === 2400 && s0.seenMax === 2400 && s0.start === 2400 && a0.fills.length === 0 && a0.cash === 1000000 && s0.mode === 'sim'
                  && wall1 === false && wall2 === false && sW.t === 2400 && sW.toast.indexOf('未来已锁死') >= 0 && sDrag.t === 2400
                  && okStep && s1.t === 2401 && s1.seenMax === 2401 && okFf && s2.t === 2406 && s2.seenMax === 2406
                  && back && s3.t === 2400 && s3.seenMax === 2406 && before && s4.t === 2400 && sEdge.t === 2400
                  && b.ok && okPU && s5.date === '20241010' && s5.t === s5.seenMax && a5.fills.length === 1 && f5.d > '20240930' && f5.d <= '20241010'
                  && a5.orders.filter(o => !o.expired).length === 0 && s5.playing === false
                  && played >= 2 && played <= 9 && stopped && kR === t5 + played + 1 && kRs === t5 + played + 1 && kL === t5 + played
                  && kHome === 0 && kHomeSeen === 0 && kHomeStart === 0 && okRestart && s6.t === 2400 && s6.seenMax === 2400 && s6.start === 2400 }; }
    /* 跳到最新: 未来锁死的唯一例外 —— 一键逐日经过到最后一日(途中委托照常成交); 已在最新一日时不动; End 键 */
    { R.reset(); await R.ready(); const NL = R.nDays();
      const okStart = R.startAt(20240927); await R.setFocus('000069.SZ'); await R.ready(); document.getElementById('qty').value = '100';
      const b = R.board(); await R.ready();
      const ok = await R.jumpLatest(); await R.ready(); const s1 = R.state(), a1 = JSON.parse(s1.account);
      const again = await R.jumpLatest(); const s2 = R.state();
      const okBack = R.startAt(2400); await R.ready(); await key('End'); const s3 = R.state();
      rep.latest = { NL, okStart, b: b.ok, ok, t1: s1.t, seen1: s1.seenMax, date1: s1.date, fills: a1.fills.length, fillDate: a1.fills[0] && a1.fills[0].d,
        pending: a1.orders.filter(o => !o.expired).length, toast1: s1.toast, again, toast2: s2.toast, endT: s3.t, endSeen: s3.seenMax,
        pass: okStart && b.ok && ok && s1.t === NL - 1 && s1.seenMax === NL - 1 && a1.fills.length === 1 && a1.fills[0].d > '20240930' && a1.orders.filter(o => !o.expired).length === 0
                  && again === false && s2.t === NL - 1 && s2.toast.indexOf('已经在最新一日') >= 0 && okBack && s3.t === NL - 1 && s3.seenMax === NL - 1 }; }
    /* 条件单 / 次日开盘 / 竞价卖出 —— 真实样本: 浦发银行 600000.SH (2024-09-26~10-16, 复权因子恒定), 平安银行 000001.SZ (10-09→10-10 除权), 华侨城A 000069.SZ (09-30 一字板)
       每个场景: 从某日开始 → 当天下单 → 前进到次一交易日 → 核对成交价 / 方式 / 委托状态 */
    { const PF = '600000.SH', PA = '000001.SZ', acc = () => JSON.parse(R.state().account), TOL = 0.011;
      const init = async (d0, code) => { R.reset(); R.startAt(d0); await R.setFocus(code); await R.ready(); document.getElementById('qty').value = '100'; };
      const fwd = async () => { await gap(420); await R.step(1); await R.ready(); return { s: R.state(), a: acc() }; };
      const near = (x, y) => Math.abs(x - y) < TOL;
      await init(20241010, PF); const c1 = R.cond('LOW', 9.40), r1 = await fwd(), b1 = R.bar(PF, r1.s.t);            // ① 低吸 @触发价 (10-11 开 9.611 低 9.286)
      const rewOk = await R.jump(20241010); await R.ready(); const rew = acc();                                    // ⑬ 回退: 成交撤销, 条件单恢复
      await gap(420); await R.step(1); await R.ready(); const ref = acc();                                          //     再前进: 条件单重新成交
      await init(20241015, PF); const c2 = R.cond('LOW', 9.55), r2 = await fwd(), b2 = R.bar(PF, r2.s.t);            // ② 低吸 跳空低开 (10-16 开 9.407)
      await init(20240927, PF); const c3 = R.cond('BRK', 9.45), r3 = await fwd(), b3 = R.bar(PF, r3.s.t);            // ③ 突破 @触发价 (09-30 开 9.323 高 9.537)
      await init(20240930, PF); const c4 = R.cond('BRK', 9.60), r4 = await fwd(), b4 = R.bar(PF, r4.s.t);            // ④ 突破 跳空高开 (10-08 开 10.083)
      await init(20240930, PF); const t5 = await R.trade('BUY'); await gap(420); const c5 = R.cond('TGT', 9.60), r5 = await fwd(), b5 = R.bar(PF, r5.s.t);   // ⑤ 止盈 跳空高开
      await init(20241008, PA); const t6 = await R.trade('BUY'); await gap(420); const c6 = R.cond('STOP', 11.20), r6 = await fwd(), b6 = R.bar(PA, r6.s.t); // ⑥ 止损 跳空低开 (10-09 开 11.117)
      await init(20241009, PF); const t7 = await R.trade('BUY'); await gap(420); const c7a = R.cond('STOP', 9.50); await gap(420); const c7b = R.cond('TGT', 9.60), r7 = await fwd(), b7 = R.bar(PF, r7.s.t);   // ⑦ 同一根K线双触发 (10-10 开 9.323 高 9.722 低 9.314)
      await init(20241009, PA); const c8 = R.cond('LOW', 10.40), r8 = await fwd(), b8 = R.bar(PA, r8.s.t), b8p = R.bar(PA, r8.s.t - 1);   // ⑧ 除权 (adj 0.8802→0.8994): 10-10 最低 10.434 高于 10.40, 按原始价折算后才触发
      await init(20241009, PF); const n9 = R.nextOpen('BUY'), r9 = await fwd(), b9 = R.bar(PF, r9.s.t);              // ⑨ 次日开盘买 (10-10 开 9.323)
      await gap(420); const n10 = R.nextOpen('SELL'), r10 = await fwd(), b10 = R.bar(PF, r10.s.t);                    // ⑩ 竞价卖出 (10-11 开 9.611; 10-10 买入, T+1 满足)
      await init(20240927, '000069.SZ'); const n11 = R.nextOpen('BUY'), r11 = await fwd();                            // ⑪ 一字板: 次日开盘买不成交
      await init(20241010, PF); document.getElementById('qty').value = '200000'; const c12 = R.cond('LOW', 9.40), r12 = await fwd();   // ⑫ 触发时现金不足 → 作废
      const F = (r, i) => r.a.fills[i], pending = a => a.orders.filter(o => !o.expired).length, dead = a => a.orders.filter(o => o.expired);
      rep.orders = {
        low: { date: r1.s.date, px: F(r1, 0) && F(r1, 0).px, rule: F(r1, 0) && F(r1, 0).rule, bar: b1 },
        lowGap: { date: r2.s.date, px: F(r2, 0) && F(r2, 0).px, bar: b2 }, brk: { date: r3.s.date, px: F(r3, 0) && F(r3, 0).px, bar: b3 }, brkGap: { date: r4.s.date, px: F(r4, 0) && F(r4, 0).px, bar: b4 },
        tgtGap: { date: r5.s.date, px: F(r5, 1) && F(r5, 1).px, bar: b5 }, stopGap: { date: r6.s.date, px: F(r6, 1) && F(r6, 1).px, bar: b6 },
        both: { date: r7.s.date, fills: r7.a.fills.map(f => f.rule + (f.note ? '!' : '')), px: F(r7, 1) && F(r7, 1).px, note: F(r7, 1) && F(r7, 1).note, dead: dead(r7.a).map(o => o.kind + ':' + o.expired), bar: b7 },
        exDiv: { date: r8.s.date, px: F(r8, 0) && F(r8, 0).px, raw: F(r8, 0) && F(r8, 0).ord.raw, adjBefore: b8p.adj, adjAfter: b8.adj, low: b8.l, bar: b8 },
        nextOpen: { date: r9.s.date, px: F(r9, 0) && F(r9, 0).px, rule: F(r9, 0) && F(r9, 0).rule }, auction: { date: r10.s.date, px: F(r10, 1) && F(r10, 1).px, rule: F(r10, 1) && F(r10, 1).rule },
        oneWord: { date: r11.s.date, fills: r11.a.fills.length, why: dead(r11.a).map(o => o.expired)[0] }, noCash: { fills: r12.a.fills.length, why: dead(r12.a).map(o => o.expired)[0] },
        rewind: { ok: rewOk, fills: rew.fills.length, pending: pending(rew), kind: rew.orders[0] && rew.orders[0].kind, raw: rew.orders[0] && rew.orders[0].raw, refills: ref.fills.length },
        pass: [c1, c2, c3, c4, c5, c6, c7a, c7b, c8, n9, n10, n11, c12].every(x => x.ok) && t5.ok && t6.ok && t7.ok
          && r1.s.date === '20241011' && F(r1, 0).rule === '低吸' && near(F(r1, 0).px, 9.40) && b1.o > 9.40 && b1.l <= 9.40
          && r2.s.date === '20241016' && F(r2, 0).rule === '低吸' && near(F(r2, 0).px, b2.o) && F(r2, 0).px < 9.55 - 0.05
          && r3.s.date === '20240930' && F(r3, 0).rule === '突破' && near(F(r3, 0).px, 9.45) && b3.o < 9.45 && b3.h >= 9.45
          && r4.s.date === '20241008' && F(r4, 0).rule === '突破' && near(F(r4, 0).px, b4.o) && F(r4, 0).px > 9.60 + 0.05
          && r5.s.date === '20241008' && F(r5, 1).rule === '止盈' && F(r5, 1).side === 'SELL' && near(F(r5, 1).px, b5.o) && F(r5, 1).px > 9.60 + 0.05 && r5.a.fills.length === 2
          && r6.s.date === '20241009' && F(r6, 1).rule === '止损' && F(r6, 1).side === 'SELL' && near(F(r6, 1).px, b6.o) && F(r6, 1).px < 11.20 - 0.05
          && r7.s.date === '20241010' && F(r7, 1).rule === '止损' && /不利/.test(F(r7, 1).note || '') && r7.a.fills.filter(f => f.rule === '止盈').length === 0 && dead(r7.a).length === 1 && /了结/.test(dead(r7.a)[0].expired)
          && b7.l <= 9.50 && b7.h >= 9.60 && near(F(r7, 1).px, b7.o)
          && r8.s.date === '20241010' && F(r8, 0).rule === '低吸' && b8p.adj !== b8.adj && b8.l > 10.40 && near(F(r8, 0).ord.raw, 10.40 / b8p.adj) && near(F(r8, 0).px, b8.o)
          && r9.s.date === '20241010' && F(r9, 0).rule === '次日开盘' && near(F(r9, 0).px, b9.o)
          && r10.s.date === '20241011' && F(r10, 1).rule === '竞价卖出' && F(r10, 1).side === 'SELL' && near(F(r10, 1).px, b10.o) && r10.a.fills.length === 2 && pending(r10.a) === 0
          && r11.s.date === '20240930' && r11.a.fills.length === 0 && pending(r11.a) === 0 && /一字/.test(dead(r11.a)[0].expired)
          && r12.a.fills.length === 0 && /现金不足/.test(dead(r12.a)[0].expired)
          && rewOk && rew.fills.length === 0 && pending(rew) === 1 && rew.orders[0].kind === 'LOW' && near(rew.orders[0].raw, 9.40 / b1.adj) && ref.fills.length === 1 }; }
    /* 净值 vs 等权全A基准: 模拟起点前一日 = 1.00; 策略 = 现金 + 持仓×收盘; 基准 = market.json 的 ew_ret 累乘; 只画到窗口右缘 */
    { R.reset(); R.startAt(20240926); await R.setFocus('600000.SH'); await R.ready(); document.getElementById('qty').value = '100';
      R.pan(1); await R.ready(); await gap(80); const E0 = R.equity(); R.pan(-1); await R.ready(); await gap(80); const t0 = R.state().t, E1 = R.equity();     // 窗口右缘在起点之前: 不画; 起点当日: 策略 = 1, 基准 = 1 + 当日等权收益 (平移不等待渲染, 稍等再读)
      await R.trade('BUY'); await gap(420); await R.step(1); await R.ready(); await R.step(1); await R.ready();     // → 2024-09-30
      const s = R.state(), E = R.equity(), b1 = R.bar('600000.SH', s.t), b27 = R.bar('600000.SH', s.t - 1), buyPx = JSON.parse(s.account).fills[0].px;
      let eb = 1; for (let k = E.start; k <= s.t; k++) eb *= 1 + (R.mk('ew_ret', k) || 0) / 100;
      R.pan(1); await R.ready(); await gap(80); const sp = R.state(), Ep = R.equity();
      rep.equity = { flatBeforeStart: E0.last, start: E.start, t: s.t, maxIdx: E.maxIdx, n: E.eq.length, eq: E.eq.map(x => Math.round(x * 100) / 100), bench: E.bench.map(x => Math.round(x * 1e6) / 1e6), strat: E.last.strat, benchLast: E.last.bench, rel: E.last.rel, expBench: eb,
        panned: { r: sp.r, maxIdx: sp.drawn.equity.maxIdx, strat: Ep.last.strat, points: sp.drawn.equity.points },
        pass: E0.last === null && Math.abs(E1.last.strat - 1) < 1e-12 && Math.abs(E1.last.bench - (1 + (R.mk('ew_ret', t0) || 0) / 100)) < 1e-12 && E.maxIdx === s.r && E.eq.length === E.D + 1 && E.eq[0] === 1000000 && t0 === E.start
                  && Math.abs(E.eq[1] - 1000000) < 1e-6 && Math.abs(E.eq[2] - (1e6 - buyPx * 100 + 100 * b27.c)) < 1e-6 && Math.abs(E.eq[3] - (1e6 - buyPx * 100 + 100 * b1.c)) < 1e-6
                  && Math.abs(E.last.strat - E.eq[3] / 1e6) < 1e-12 && Math.abs(E.bench[1] - (1 + (R.mk('ew_ret', E.start) || 0) / 100)) < 1e-12
                  && Math.abs(E.last.bench - eb) < 1e-12 && Math.abs(E.last.rel - (E.last.strat / eb - 1)) < 1e-12
                  && sp.r === s.t - 1 && sp.drawn.equity.maxIdx === sp.r && Math.abs(Ep.last.strat - E.eq[2] / 1e6) < 1e-12 && sp.drawn.equity.points >= 1 }; }
  } catch (e) { rep.error = String(e && e.stack || e); }
  await fin();
  rep.cleanup = R.state().account; rep.allPass = !rep.error && ['A1', 'A2', 'A3', 'A4', 'engine', 'open', 'panels', 'controls', 'latest', 'orders', 'equity'].every(k => rep[k] && rep[k].pass);
  return JSON.stringify(rep);
})()
