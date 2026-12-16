# 今日の海：場所ごとのページ用の予報（日本のまわり・0.25度おき・3時間ごと・8日先まで）を 2度×2度のタイルに分けて作る（2026-12-16）
# 風・突風・気温・湿度・雨・雲・水温＝ヨーロッパ ECMWF（CC BY 4.0）／波＝ECMWF／うねり・風の波＝アメリカ NOAA GFS-Wave
# 使い方：python tile.py 出す所（例 data/pt）
import sys, os, json, math, datetime as dt, concurrent.futures as cf, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tsukuru as T

LAS = np.round(np.arange(23.5, 46.0 + 1e-6, 0.25), 2); LOS = np.round(np.arange(122.0, 146.0 + 1e-6, 0.25), 2)
NT = 70                                                    # 3時間ごと × 70 ＝ 8日と18時間
OPER = ['10u', '10v', '10fg', '10fg3', '10fg6', '2t', '2d', 'tp', 'tcc', 'skt', 'mucape']   # 突風は時間によって 10fg・10fg3・10fg6 と名前がちがう
WAVE = ['swh', 'mwd', 'mwp']

def pick(v, lats, lons):
    ii = [int(np.argmin(np.abs(lats - a))) for a in LAS]
    kk = [int(np.argmin(np.abs(((lons - b) + 180) % 360 - 180))) for b in LOS]
    return v[np.ix_(ii, kk)]

def ranges(idx, want):
    rs = sorted((r['_offset'], r['_offset'] + r['_length'] - 1) for r in idx if r.get('param') in want and r.get('levtype', 'sfc') == 'sfc')
    out = []
    for a, b in rs:                                        # となり合う所はまとめて1回で取る
        if out and a == out[-1][1] + 1: out[-1] = (out[-1][0], b)
        else: out.append((a, b))
    return out

def ec_get(b, s, stream, want):
    base = 'https://data.ecmwf.int/forecasts/%s/%02dz/ifs/0p25/%s/%s%02d0000-%dh-%s-fc' % (b.strftime('%Y%m%d'), b.hour, stream, b.strftime('%Y%m%d'), b.hour, s, stream)
    idx = [json.loads(l) for l in T.get(base + '.index').decode().splitlines() if l.strip()]
    out = {}
    for rg in ranges(idx, want):
        for key, lv, v, la, lo in T.fields(T.get(base + '.grib2', rg)):
            out['10fg' if key.startswith('10fg') else key] = pick(v, la, lo)
    return out

def ec_job(b, s, sp, fb=None):
    o = ec_get(b, s, 'oper', set(OPER))
    if '10fg' not in o and fb:                           # 6・18時の予報は90時間より先に突風が無い → 長い予報の突風
        try: o.update({k: v for k, v in ec_get(fb[0], fb[1], 'oper', {'10fg'}).items()})
        except Exception: pass
    o.update(ec_get(b, s, 'wave', set(WAVE)))
    if sp is not None and sp > 0: o['tp_prev'] = ec_get(b, sp, 'oper', {'tp'}).get('tp')
    o['_dh'] = s - (sp if sp is not None else s)
    return o

def gw_job(b, s):
    return T.swell_pick(T.gw_fetch(b, s, LAS[0], LAS[-1], LOS[0], LOS[-1]), pick)

# アメリカの天気の予報（GFS・0.25度）：風・向き・突風だけ。アメダスとくらべて、当たってる方を多めにまぜるため（2026-12-16）
def gfs_base():
    now = dt.datetime.utcnow()
    for back in range(0, 36, 6):
        t = now - dt.timedelta(hours=back + 4)
        bb = t.replace(hour=t.hour // 6 * 6, minute=0, second=0, microsecond=0)
        try: T.get('https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/gfs.%s/%02d/atmos/gfs.t%02dz.pgrb2.0p25.f240.idx' % (bb.strftime('%Y%m%d'), bb.hour, bb.hour), tries=1); return bb
        except Exception: pass
    return None

def gfs_job(b, s):
    u = ('https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl?dir=%%2Fgfs.%s%%2F%02d%%2Fatmos&file=gfs.t%02dz.pgrb2.0p25.f%03d'
         '&var_UGRD=on&var_VGRD=on&var_GUST=on&lev_10_m_above_ground=on&lev_surface=on&subregion=&toplat=%g&leftlon=%g&rightlon=%g&bottomlat=%g') % (
        b.strftime('%Y%m%d'), b.hour, b.hour, s, LAS[-1] + 1, LOS[0] - 1, LOS[-1] + 1, LAS[0] - 1)
    for i in range(6):
        buf = T.get(u)
        if buf[:4] == b'GRIB': break
        time.sleep(15 * (i + 1))
    else:
        print('GFS 取れへんかった', s, flush=True); return {}
    return {key: pick(v, la, lo) for key, lv, v, la, lo in T.fields(buf) if key in ('10u', '10v', 'gust')}

def main(dst):
    (eb, _), (es, _), gb = T.ec_base(12, 360), T.ec_base(6, 144), T.gw_base()
    if es <= eb: es = None
    print('ECMWF', eb, es, 'NOAA', gb, flush=True)
    now = dt.datetime.utcnow()
    t0 = (now + dt.timedelta(hours=9)).replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(hours=9 + 3)   # 日本の今日0時の3時間前（UTC）
    TT = [t0 + dt.timedelta(hours=3 * i) for i in range(NT)]
    plan = []                                              # (時間の番号, 予報の時刻, 何時間先, 前の何時間先)
    for i, t in enumerate(TT):
        for b, mx in ((es, 144), (eb, 360)):
            if b is None: continue
            s = int((t - b).total_seconds() // 3600)
            ok = 0 <= s <= mx and (s % 3 == 0 if s <= 144 else s % 6 == 0)
            if ok:
                sl = int((t - eb).total_seconds() // 3600)
                plan.append((i, b, s, (s - 3 if s <= 144 else s - 6) if s > 0 else None, (eb, sl) if b != eb and 0 <= sl <= 360 and (sl <= 144 or sl % 6 == 0) else None)); break
    gplan = [(i, int((t - gb).total_seconds() // 3600)) for i, t in enumerate(TT)]
    gplan = [(i, s) for i, s in gplan if 0 <= s <= 384]
    EC, GW = {}, {}
    with cf.ThreadPoolExecutor(4) as ex:
        for (i, b, s, sp, fb), o in zip(plan, ex.map(lambda p: ec_job(p[1], p[2], p[3], p[4]), plan)): EC[i] = o
    with cf.ThreadPoolExecutor(2) as ex:
        for (i, s), o in zip(gplan, ex.map(lambda p: gw_job(gb, p[1]), gplan)): GW[i] = o
    fb = gfs_base(); FP = []                               # 今日の朝の分は1つ前・2つ前の予報で埋める（アメダスとくらべるため）
    if fb:
        for i, t in enumerate(TT):
            for bb in (fb, fb - dt.timedelta(hours=6), fb - dt.timedelta(hours=12)):
                s = int((t - bb).total_seconds() // 3600)
                if 0 <= s <= 240 and (s <= 120 or s % 3 == 0): FP.append((i, bb, s)); break
    print('GFS', fb, len(FP), flush=True)
    GF = {}
    with cf.ThreadPoolExecutor(2) as ex:
        for (i, bb, s), o in zip(FP, ex.map(lambda p: gfs_job(p[1], p[2]), FP)): GF[i] = o
    nl, nk = len(LAS), len(LOS)
    V = {k: np.full((nl, nk, NT), np.nan) for k in ('ws', 'wd', 'gu', 't2', 'rh', 'pr', 'cc', 'wc', 'st', 'wh', 'whd', 'wp', 'sh', 'shd', 'sp', 'sh2', 'shd2', 'sp2', 'ww', 'gws', 'gwd', 'ggu')}
    for i in range(NT):
        e = EC.get(i)
        if e and '10u' in e:
            u, v = e['10u'], e['10v']
            V['ws'][:, :, i] = np.hypot(u, v); V['wd'][:, :, i] = (np.degrees(np.arctan2(-u, -v)) + 360) % 360
            if '10fg' in e: V['gu'][:, :, i] = e['10fg']
            t2 = e['2t'] - 273.15; td = e['2d'] - 273.15
            V['t2'][:, :, i] = t2
            V['rh'][:, :, i] = np.clip(100 * np.exp(17.625 * td / (243.04 + td) - 17.625 * t2 / (243.04 + t2)), 0, 100)
            cc = np.clip(e['tcc'], 0, 1) * (100 if e['tcc'].max() <= 1.01 else 1)
            V['cc'][:, :, i] = cc
            pr = None
            if 'tp_prev' in e and e['tp_prev'] is not None and e['_dh'] > 0:
                pr = np.clip((e['tp'] - e['tp_prev']) * 1000 / e['_dh'], 0, None)      # 1時間あたり mm
                V['pr'][:, :, i] = pr
            # 天気の番号（WMO と同じ）：雲の量・雨の強さ・雪・雷
            wc = np.where(cc < 10, 0, np.where(cc < 40, 1, np.where(cc < 75, 2, 3))).astype(float)
            if pr is not None:
                cape = e.get('mucape', np.zeros_like(pr))
                wc = np.where(pr >= 0.2, np.where(t2 < 1, 71, 61), wc)
                wc = np.where(pr >= 1, np.where(t2 < 1, 73, 63), wc)
                wc = np.where(pr >= 4, np.where(t2 < 1, 75, 65), wc)
                wc = np.where((pr >= 1) & (cape >= 800), 95, wc)
            V['wc'][:, :, i] = wc
            if 'swh' in e:
                V['wh'][:, :, i] = e['swh']; V['whd'][:, :, i] = e['mwd']; V['wp'][:, :, i] = e['mwp']
                V['st'][:, :, i] = np.where(np.isnan(e['swh']), np.nan, e['skt'] - 273.15)   # 海の上の表面の温度＝水温の目安
        g = GW.get(i)
        if g:
            for k in ('sh', 'shd', 'sp', 'sh2', 'shd2', 'sp2', 'ww'):
                if k in g: V[k][:, :, i] = g[k]
        f = GF.get(i)
        if f and '10u' in f:
            V['gws'][:, :, i] = np.hypot(f['10u'], f['10v']); V['gwd'][:, :, i] = (np.degrees(np.arctan2(-f['10u'], -f['10v'])) + 360) % 360
            if 'gust' in f: V['ggu'][:, :, i] = f['gust']
    sea = ~np.isnan(V['wh'])
    V['sh'] = np.where(np.isnan(V['sh']) & sea, 0.0, V['sh'])   # うねりが無い時は空っぽ → 0m
    jst = lambda t: (t + dt.timedelta(hours=9)).strftime('%Y-%m-%dT%H:%M')
    MUL = {'ws': 10, 'gu': 10, 't2': 10, 'pr': 10, 'st': 10, 'wh': 10, 'wp': 10, 'sh': 10, 'sp': 10, 'sh2': 10, 'sp2': 10, 'ww': 10, 'gws': 10, 'ggu': 10}
    os.makedirs(dst, exist_ok=True)
    seaAny = sea.any(axis=2)
    n = 0
    for a in range(int(LAS[0] // 2 * 2), int(LAS[-1]) + 1, 2):
        for b in range(int(LOS[0] // 2 * 2), int(LOS[-1]) + 1, 2):
            ii = [x for x in range(nl) if a <= LAS[x] <= a + 2]; kk = [x for x in range(nk) if b <= LOS[x] <= b + 2]
            if not ii or not kk: continue
            pts = [[float(LAS[x]), float(LOS[y]), int(seaAny[x, y])] for x in ii for y in kk]
            vals = {}
            for k, arr in V.items():
                m = MUL.get(k, 1); f = []
                for x in ii:
                    for y in kk:
                        f.append([None if math.isnan(z) else int(round(z * m)) for z in arr[x, y]])
                vals[k] = f
            json.dump({'made': jst(now), 'ecmwf': jst(eb), 'ecmwf_new': jst(es) if es else None, 'noaa': jst(gb), 'gfs': jst(fb) if fb else None, 't': [jst(t) for t in TT], 'pts': pts, 'v': vals,
                       'note': 'ECMWF（CC BY 4.0）と NOAA GFS・GFS-Wave をもとに加工。ws gu t2 pr st wh wp sh sp sh2 sp2 ww gws ggu は10倍の整数。向きは吹いてくる・来る向き。sh＝いちばん大きいうねり、sh2＝向きのちがう2番目。g〜＝GFS の風'},
                      open(os.path.join(dst, '%d_%d.json' % (a, b)), 'w'), separators=(',', ':'))
            n += 1
    print('できた', dst, n, 'こ', flush=True)

if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'data/pt')
