#!/usr/bin/python3.12
# ══ 杠杆×量价 关联检验: 预注册四假设, 全结果输出(含阴性) ══
# 数据: margin_leverage.json(rzye/circ/lev) + sector_px.json(close/amt)
# 变换: ret=log差分; ΔM=Δlog融资余额; 换手=成交额/流通市值; 拥挤=lev 750日滚动分位
# 全部按日截面z-score(剥市场共同因子); 前瞻收益=行业减市场
import numpy as np, pandas as pd, json, time
t0=time.time(); B='/mnt/e/stockSurface'; np.random.seed(42)

ml=json.load(open(f'{B}/margin_leverage.json'))
px=json.load(open(f'{B}/sector_px.json'))
dset=set(px['dates']); dates=[d for d in ml['dates'] if d in dset]
N=len(dates); pdi={d:i for i,d in enumerate(px['dates'])}
tcs=sorted(set(ml['ind'])&set(px['ind'])); I=len(tcs)
print(f'样本: {N}天({dates[0]}→{dates[-1]}) × {I}行业')

close=np.full((I,N),np.nan); amt=np.full((I,N),np.nan)
rzye=np.full((I,N),np.nan); circ=np.full((I,N),np.nan); lev=np.full((I,N),np.nan)
for a,tc in enumerate(tcs):
    m=ml['ind'][tc]; p=px['ind'][tc]
    for j,d in enumerate(dates):
        k=pdi[d]
        close[a,j]=p['close'][k]; amt[a,j]=p['amt_yi'][k]
        rzye[a,j]=m['rzye_yi'][j]; circ[a,j]=m['circ_yi'][j]; lev[a,j]=m['lev'][j]

ret=np.full((I,N),np.nan); ret[:,1:]=np.log(close[:,1:]/close[:,:-1])
dm=np.full((I,N),np.nan);  dm[:,1:]=np.log(rzye[:,1:]/rzye[:,:-1])
turn=amt/circ*100
W=750
levp=np.full((I,N),np.nan)
for a in range(I):
    s=pd.Series(lev[a])
    levp[a]=s.rolling(W,min_periods=250).apply(lambda x:(x[:-1]<x[-1]).mean(),raw=True).values

def zday(X):
    Z=np.full_like(X,np.nan)
    for j in range(X.shape[1]):
        c=X[:,j]; m,s=np.nanmean(c),np.nanstd(c)
        if s>0 and not np.isnan(m): Z[:,j]=(c-m)/s
    return Z
Zdm,Zlp,Ztn,Zret=zday(dm),zday(levp),zday(turn),zday(ret)

# 前瞻h日累计收益(区间内须全有效), 再减当日截面均值
def fwd(h):
    F=np.full((I,N),np.nan)
    v=np.where(np.isnan(ret),0.0,ret); ok=(~np.isnan(ret)).astype(float)
    cs=np.cumsum(v,axis=1); cok=np.cumsum(ok,axis=1)
    for j in range(N-h):
        cnt=cok[:,j+h]-(cok[:,j] if j>=0 else 0)
        F[:,j]=np.where(cnt==h,cs[:,j+h]-cs[:,j],np.nan) - np.nanmean(np.where(cnt==h,cs[:,j+h]-cs[:,j],np.nan))
    return F
F1,F5,F20=fwd(1),fwd(5),fwd(20)

def boot_mean(x,nboot=500,blk=21):
    x=np.asarray(x); x=x[~np.isnan(x)]; n=len(x); stats=[]
    for _ in range(nboot):
        pos=[]; p=0
        while p<n:
            L=min(n-p,int(np.random.geometric(1/blk))+1)
            st=np.random.randint(n); pos.extend([(st+q)%n for q in range(L)]); p+=L
        stats.append(x[np.array(pos[:n])].mean())
    return x.mean(),np.percentile(stats,2.5),np.percentile(stats,97.5)

# ── H1 领先滞后: corr面板(zΔM_t, zRet_{t+k}); k>0=钱在价格前 ──
def xcorr_daily(Za,Zb,k):
    if k>=0: A,B=Za[:,:N-k],Zb[:,k:]
    else:    A,B=Za[:,-k:],Zb[:,:N+k]
    with np.errstate(invalid='ignore'):
        d=np.nanmean(A*B,axis=0)
    return d[~np.isnan(d)]
print('\n══ H1 领先滞后: 面板相关 corr(zΔM_t, zRet_{t+k}) · k>0=融资领先价格 ══')
print('  (k>0 显著正=钱领先价; k<0 显著正=价领先钱=追涨; * =95%CI不含0)')
for k in [-20,-15,-10,-5,-3,-2,-1,0,1,2,3,5,10,15,20]:
    d=xcorr_daily(Zdm,Zret,k); m,lo,hi=boot_mean(d)
    print(f'  k={k:+3d}: {m:+.4f} [{lo:+.4f},{hi:+.4f}]{"*" if (lo>0 or hi<0) else "  "}')

# ── H2/H3: 截面五分组前瞻收益 ──
def sorts(Z,F,label):
    q=np.full((I,N),np.nan)
    for j in range(N):
        c=Z[:,j]; ok=~np.isnan(c)
        if ok.sum()>=20:
            r=pd.qcut(c[ok],5,labels=False,duplicates='drop')
            qq=np.full(I,np.nan); qq[ok]=r; q[:,j]=qq
    rets={g:[] for g in range(5)}; spr=[]
    for j in range(N-1):
        if np.all(np.isnan(F[:,j])): continue
        m1,m5=q[:,j]==0,q[:,j]==4
        for g in range(5):
            m=q[:,j]==g
            if m.sum()>=5: rets[g].append(np.nanmean(F[m,j]))
        if m5.sum()>=5 and m1.sum()>=5:
            spr.append(np.nanmean(F[m5,j])-np.nanmean(F[m1,j]))
    spr=np.array([s for s in spr if not np.isnan(s)])
    m,lo,hi=boot_mean(spr)
    qs=[np.mean(rets[g]) for g in range(5)]
    print(f'  {label}: Q1={qs[0]*100:+.2f} Q2={qs[1]*100:+.2f} Q3={qs[2]*100:+.2f} Q4={qs[3]*100:+.2f} Q5={qs[4]*100:+.2f} | Q5-Q1={m*100:+.3f}% [{lo*100:+.3f},{hi*100:+.3f}]{"*" if (lo>0 or hi<0) else ""}')
print('\n══ H2 拥挤度(lev 750日分位)→前瞻行业相对收益(%) ══')
sorts(Zlp,F5,'拥挤→ 5日'); sorts(Zlp,F20,'拥挤→20日')
print('══ H3 净买入(Δlog M)→前瞻 ══')
sorts(Zdm,F1,'净买→ 1日'); sorts(Zdm,F5,'净买→ 5日'); sorts(Zdm,F20,'净买→20日')
print('══ 参考: 换手率→前瞻(动量/反转对照) ══')
sorts(Ztn,F5,'换手→ 5日'); sorts(Ztn,F20,'换手→20日')

# ── H4: 面板回归 双FE(日+行业) 按日聚类SE ──
def panel_reg(F,label):
    X4=[Zdm,Zlp,Ztn,Zdm*Ztn]
    M=~np.isnan(F)
    for Xk in X4: M&=~np.isnan(Xk)
    ii,jj=np.where(M)
    y=F[M]; X=np.column_stack([Xk[M] for Xk in X4])
    # 交替去均值(日FE+行业FE, FWL)
    def deme(A,g1,g2,it=5):
        A=A.copy()
        for _ in range(it):
            A-=(np.bincount(g1,weights=A,minlength=g1.max()+1)/np.bincount(g1,minlength=g1.max()+1))[g1]
            A-=(np.bincount(g2,weights=A,minlength=g2.max()+1)/np.bincount(g2,minlength=g2.max()+1))[g2]
        return A
    yd=deme(y,jj,ii)
    Xd=np.column_stack([deme(X[:,k],jj,ii) for k in range(4)])
    b=np.linalg.lstsq(Xd,yd,rcond=None)[0]; e=yd-Xd@b
    meat=np.zeros((4,4))
    for g in np.unique(jj):
        m=jj==g; Xg=Xd[m].T@e[m]; meat+=np.outer(Xg,Xg)
    G=jj.max()+1; XtXi=np.linalg.inv(Xd.T@Xd)
    se=np.sqrt(np.diag(XtXi@meat@XtXi*(G/(G-1))))
    r2=1-e.var()/yd.var()
    names=['zΔM(净买入)','z拥挤(lev分位)','z换手','zΔM×z换手']
    print(f'\n══ H4 {label} (双FE按日聚类, R²={r2:.3f}, N={len(y)} obs, {G}日) ══')
    for nm,bb,ss in zip(names,b,se):
        t=bb/ss; sig='***' if abs(t)>2.9 else ('**' if abs(t)>2.33 else ('*' if abs(t)>1.96 else ''))
        print(f'  {nm:12s} β={bb*100:+.3f}%/sd (t={t:+.2f}){sig}')
panel_reg(F5,'前瞻5日收益')
panel_reg(F20,'前瞻20日收益')
print(f'\n耗时{time.time()-t0:.1f}s')
