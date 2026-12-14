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
          if (!(s.r === s.t - s.woff && s.r >= 0 && s.r <= s.t && s.t <= s.seenMax && s.start <= s.t && s.drawn.focus.maxIdx <= s.r && s.drawn.timebar.maxIdx === s.r && s.drawn.heat.maxIdx <= s.r)) bad++;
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
  } catch (e) { rep.error = String(e && e.stack || e); }
  await fin();
  rep.cleanup = R.state().account; rep.allPass = !rep.error && ['A1', 'A2', 'A3', 'A4', 'engine', 'open', 'panels', 'controls', 'latest'].every(k => rep[k] && rep[k].pass);
  return JSON.stringify(rep);
})()
