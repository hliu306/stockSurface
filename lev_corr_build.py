#!/usr/bin/python3.12
# ══ 相关性曲线数据: 领先滞后互相关(k=-40..40) + 滚动时变相关 ══
# 输出 lev_corr.json 供 lev_corr.html 渲染; 随 margin_pipeline ②b 日更
import numpy as np, pandas as pd, json, time
t0=time.time(); B='/mnt/e/stockSurface'; np.random.seed(42)

ml=json.load(open(f'{B}/margin_leverage.json'))
px=json.load(open(f'{B}/sector_px.json'))
dset=set(px['dates']); dates=[d for d in ml['dates'] if d in dset]
N=len(dates); pdi={d:i for i,d in enumerate(px['dates'])}
tcs=sorted(set(ml['ind'])&set(px['ind'])); I=len(tcs)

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
levp=np.full((I,N),np.nan)
for a in range(I):
    levp[a]=pd.Series(lev[a]).rolling(750,min_periods=250).apply(
        lambda x:(x[:-1]<x[-1]).mean(),raw=True).values

def zday(X):
    Z=np.full_like(X,np.nan)
    for j in range(X.shape[1]):
        c=X[:,j]; m,s=np.nanmean(c),np.nanstd(c)
        if s>0 and not np.isnan(m): Z[:,j]=(c-m)/s
    return Z
Zdm,Zlp,Ztn,Zret=zday(dm),zday(levp),zday(turn),zday(ret)

def fwd(h):
    F=np.full((I,N),np.nan)
    v=np.where(np.isnan(ret),0.0,ret); ok=(~np.isnan(ret)).astype(float)
    cs=np.cumsum(v,axis=1); cok=np.cumsum(ok,axis=1)
    for j in range(N-h):
        cnt=cok[:,j+h]-cok[:,j]
        with np.errstate(invalid='ignore'):
            r=np.where(cnt==h,cs[:,j+h]-cs[:,j],np.nan)
        F[:,j]=r-np.nanmean(r)
    return F
zF20=zday(fwd(20))

def boot_ci(x,nboot=500,blk=21):
    x=np.asarray(x); x=x[~np.isnan(x)]; n=len(x); stats=[]
    for _ in range(nboot):
        pos=[]; p=0
        while p<n:
            L=min(n-p,int(np.random.geometric(1/blk))+1)
            st=np.random.randint(n); pos.extend([(st+q)%n for q in range(L)]); p+=L
        stats.append(x[np.array(pos[:n])].mean())
    return np.percentile(stats,2.5),np.percentile(stats,97.5)

# ── 领先滞后曲线 (k=-40..+40): corr(zFactor_t, zRet_{t+k}) ──
def xcorr_daily(Za,k):
    Zb=Zret
    if k>=0: A,B=Za[:,:N-k],Zb[:,k:]
    else:    A,B=Za[:,-k:],Zb[:,:N+k]
    with np.errstate(invalid='ignore'):
        d=np.nanmean(A*B,axis=0)
    return d
ks=list(range(-40,41))
lag={}
for key,Z in [('dm',Zdm),('turn',Ztn),('crowd',Zlp)]:
    mean=[];lo=[];hi=[]
    for k in ks:
        d=xcorr_daily(Z,k); mean.append(np.nanmean(d))
        a,b=boot_ci(d); lo.append(a); hi.append(b)
    lag[key]={'mean':[round(v,4) for v in mean],
              'lo':[round(v,4) for v in lo],'hi':[round(v,4) for v in hi]}
    mk=ks[int(np.nanargmax(mean))]
    print(f'{key}: 峰值k={mk:+d} corr={max(mean):+.4f}; k=+1:{mean[ks.index(1)]:+.4f} k=+20:{mean[ks.index(20)]:+.4f}')

# ── 滚动250日时变相关 ──
def daily_cs(Za,Zb):
    with np.errstate(invalid='ignore'):
        P=Za*Zb
        return np.nanmean(P,axis=0)
pairs=[('dm_ret','ΔM × 当日收益(追涨强度)',Zdm,Zret,1),
       ('dm_f20','ΔM × 前瞻20日收益',Zdm,zF20,20),
       ('turn_f20','换手 × 前瞻20日收益',Ztn,zF20,20),
       ('crowd_f20','拥挤度 × 前瞻20日收益',Zlp,zF20,20)]
RW=250; RMIN=120
roll_dates=[]; roll={}
for j in range(N):
    if j>=RW: roll_dates.append(dates[j])
for key,lab,Za,Zb,ov in pairs:
    cs=daily_cs(Za,Zb)
    vals=[];band=[]
    for j in range(N):
        if j<RMIN: vals.append(None); band.append(None); continue
        w=cs[max(0,j-RW+1):j+1]; w=w[~np.isnan(w)]
        if len(w)<RMIN*0.6: vals.append(None); band.append(None); continue
        m=w.mean(); sd=w.std(ddof=1)
        vals.append(round(float(m),4))
        band.append(round(float(1.96*sd/np.sqrt(len(w)/ov)),4))
    roll[key]={'label':lab,'vals':vals,'band':band,
               'mean':round(float(np.nanmean([v for v in vals if v is not None])),4)}
    print(f'{key}: 全期均值={roll[key]["mean"]:+.4f} 最新={vals[-1]}')

out={'built':dates[-1],'meta':{'n_days':N,'n_ind':I,'start':dates[0],'end':dates[-1],
     'lag_range':[-40,40],'roll_window':RW,'boot':500,'seed':42},
     'ks':ks,'lag':lag,'roll_dates':roll_dates,'roll':roll}
with open(f'{B}/lev_corr.json','w') as f: json.dump(out,f,separators=(',',':'))
import os
print(f"lev_corr.json {os.path.getsize(f'{B}/lev_corr.json')/1024:.0f}KB 耗时{time.time()-t0:.1f}s")
