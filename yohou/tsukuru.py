# 今日の海：16日先の地図の予報ファイルを作る（Open-Meteo を使わない・2026-12-16）
# 風・波＝ヨーロッパ ECMWF のタダの予報（CC BY 4.0）／うねり＝アメリカ NOAA GFS-Wave
# 使い方：python tsukuru.py 出す場所/long.json
import sys, json, datetime as dt, urllib.request, concurrent.futures as cf, time, math, os, tempfile
import numpy as np, eccodes

LA0, LA1, LO0, LO1, D = 2.5, 47.5, 110.0, 155.0, 1.25          # 地図の広さ・1.25度おき
LAS = np.arange(LA0, LA1 + 1e-6, D); LOS = np.arange(LO0, LO1 + 1e-6, D)
UA = {'User-Agent': 'kyounoumi-app/1.0'}

def get(url, rng=None, tries=7):   # 途中で切れることがある → 待ってやり直す
    for i in range(tries):
        try:
            h = dict(UA)
            if rng: h['Range'] = 'bytes=%d-%d' % rng
            return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120).read()
        except Exception as e:
            if i == tries - 1: raise
            time.sleep(5 * (i + 1))

def fields(buf):
    """grib の中身 → [(名前, 2次元の値, 緯度の並び, 経度の並び)]"""
    out = []
    with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as f: f.write(buf); fn = f.name
    with open(fn, 'rb') as f:
        while True:
            g = eccodes.codes_grib_new_from_file(f)
            if g is None: break
            try:
                ni, nj = eccodes.codes_get(g, 'Ni'), eccodes.codes_get(g, 'Nj')
                la1, la2 = eccodes.codes_get(g, 'latitudeOfFirstGridPointInDegrees'), eccodes.codes_get(g, 'latitudeOfLastGridPointInDegrees')
                lo1, lo2 = eccodes.codes_get(g, 'longitudeOfFirstGridPointInDegrees'), eccodes.codes_get(g, 'longitudeOfLastGridPointInDegrees')
                v = eccodes.codes_get_values(g).reshape(nj, ni)
                if eccodes.codes_get(g, 'bitmapPresent'):
                    v = np.where(v == eccodes.codes_get(g, 'missingValue'), np.nan, v)
                key = eccodes.codes_get(g, 'shortName')
                try: lv = eccodes.codes_get(g, 'level')
                except Exception: lv = 0
                di = eccodes.codes_get(g, 'iDirectionIncrementInDegrees')
                lons = (lo1 + np.arange(ni) * di + 180) % 360 - 180          # 180度から始まる地図もある（ECMWF）
                out.append((key, lv, v, np.linspace(la1, la2, nj), lons))
            finally: eccodes.codes_release(g)
    os.unlink(fn); return out

def pick(v, lats, lons):
    """地図の点（LAS×LOS）の値を、いちばん近い格子から取る"""
    lo = lons
    ii = [int(np.argmin(np.abs(lats - a))) for a in LAS]
    kk = [int(np.argmin(np.abs(((lo - b) + 180) % 360 - 180))) for b in LOS]
    return v[np.ix_(ii, kk)]

# ---------- ヨーロッパ（ECMWF） ----------
def ec_base(every=12, last=360):
    """いちばん新しい、最後（last 時間先）まで出そろったヨーロッパの予報の時刻"""
    now = dt.datetime.utcnow()
    for back in range(0, 48, 3):
        t = now - dt.timedelta(hours=back)
        b = t.replace(hour=t.hour // every * every, minute=0, second=0, microsecond=0)
        if back and b == prev: continue
        prev = b
        for stream in ('oper',):
            u = 'https://data.ecmwf.int/forecasts/%s/%02dz/ifs/0p25/%s/%s%02d0000-%dh-%s-fc.index' % (b.strftime('%Y%m%d'), b.hour, stream, b.strftime('%Y%m%d'), b.hour, last, stream)
            try: get(u, tries=1); return b, stream
            except Exception: pass
    raise SystemExit('ECMWF の予報が見つからへん')

def ec_step(b, s, short=False):
    out = {}
    for stream, want in (('oper', {'10u', '10v'}), ('wave', {'swh', 'mwd'})):   # 06・18時の予報も同じ名前
        base = 'https://data.ecmwf.int/forecasts/%s/%02dz/ifs/0p25/%s/%s%02d0000-%dh-%s-fc' % (b.strftime('%Y%m%d'), b.hour, stream, b.strftime('%Y%m%d'), b.hour, s, stream)
        idx = [json.loads(l) for l in get(base + '.index').decode().splitlines() if l.strip()]
        for r in idx:
            if r.get('param') in want and r.get('levtype', 'sfc') == 'sfc':
                for key, lv, v, la, lo in fields(get(base + '.grib2', (r['_offset'], r['_offset'] + r['_length'] - 1))):
                    out[r['param']] = pick(v, la, lo)
    return s, out

# ---------- アメリカ（NOAA GFS-Wave）：うねり ----------
def gw_base():
    now = dt.datetime.utcnow()
    for back in range(0, 36, 6):
        t = now - dt.timedelta(hours=back + 5)
        b = t.replace(hour=t.hour // 6 * 6, minute=0, second=0, microsecond=0)
        u = 'https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/gfs.%s/%02d/wave/gridded/gfswave.t%02dz.global.0p25.f384.grib2.idx' % (b.strftime('%Y%m%d'), b.hour, b.hour)
        try: get(u, tries=1); return b
        except Exception: pass
    raise SystemExit('NOAA の予報が見つからへん')

# うねり（2026-12-16 直し）：アメリカの予報は、同じ北の波を「風の波」と「うねり」に場所ごとで分けたり分けなかったりする
# → うねり3つ＋風の波（周期6秒以上）を全部見て、いちばん大きい波を「うねり」、それと向きが45度以上ちがう2番目を「ほかのうねり」にする
WV_VARS = '&var_SWELL=on&var_SWDIR=on&var_SWPER=on&var_WVHGT=on&var_WVDIR=on&var_WVPER=on&lev_1_in_sequence=on&lev_2_in_sequence=on&lev_3_in_sequence=on&lev_surface=on'

def gw_fetch(b, s, la0, la1, lo0, lo1):
    u = ('https://nomads.ncep.noaa.gov/cgi-bin/filter_gfswave.pl?dir=%%2Fgfs.%s%%2F%02d%%2Fwave%%2Fgridded&file=gfswave.t%02dz.global.0p25.f%03d.grib2'
         + WV_VARS + '&subregion=&toplat=%g&leftlon=%g&rightlon=%g&bottomlat=%g') % (b.strftime('%Y%m%d'), b.hour, b.hour, s, la1 + 1, lo0 - 1, lo1 + 1, la0 - 1)
    for i in range(6):                                    # NOAA は急ぐと断ってくる（GRIB やない返事）→ 待ってやり直す
        buf = get(u)
        if buf[:4] == b'GRIB': return fields(buf)
        time.sleep(15 * (i + 1))
    print('NOAA 取れへんかった', s, flush=True); return []

def swell_pick(F, pk):
    """F＝gw_fetch の中身 → {sh,shd,sp（いちばん大きい波）, sh2,shd2,sp2（向きのちがう2番目・0.3m未満は無し）, ww（風の波の高さ）}"""
    P = {}
    for key, lv, v, la, lo in F: P[(key, lv)] = pk(v, la, lo)
    if ('shts', 1) not in P and ('shww', 1) not in P: return {}
    z = next(iter(P.values())) * np.nan
    comp = []
    for n in (1, 2, 3):
        if ('shts', n) in P: comp.append((P[('shts', n)], P.get(('swdir', n), z), P.get(('mpts', n), z)))
    if ('shww', 1) in P:                                  # 風の波でも周期6秒以上は、うねりと同じに数える
        per = P.get(('mpww', 1), z)
        comp.append((np.where(per >= 6, P[('shww', 1)], np.nan), P.get(('wvdir', 1), z), per))
    H = np.stack([np.nan_to_num(c[0], nan=0.0) for c in comp]); Dd = np.stack([c[1] for c in comp]); Pp = np.stack([c[2] for c in comp])
    tk = lambda A, k: np.take_along_axis(A, k[None], 0)[0]
    k1 = np.argmax(H, 0); d1 = tk(Dd, k1); p1 = tk(Pp, k1)
    with np.errstate(invalid='ignore'):
        same = (np.abs(((Dd - d1) + 180) % 360 - 180) <= 45) & (H > 0)
        same = same | (np.arange(len(comp))[:, None, None] == k1[None])
        sh = np.sqrt((H ** 2 * same).sum(0))
        H2 = np.where(same, 0.0, H); k2 = np.argmax(H2, 0); h2 = tk(H2, k2)
        ok2 = h2 >= 0.3
    allnan = np.all(np.isnan(np.stack([c[0] for c in comp])), 0)
    sh = np.where(allnan, np.nan, sh)
    return {'sh': sh, 'shd': np.where(sh > 0, d1, np.nan), 'sp': np.where(sh > 0, p1, np.nan),
            'sh2': np.where(ok2, h2, np.nan), 'shd2': np.where(ok2, tk(Dd, k2), np.nan), 'sp2': np.where(ok2, tk(Pp, k2), np.nan),
            'ww': P.get(('shww', 1), z)}

def gw_step(b, s):
    return s, swell_pick(gw_fetch(b, s, LA0, LA1, LO0, LO1), pick)

def main(dst, prev=None):
    (eb, _), (es, est), gb = ec_base(12, 360), ec_base(6, 144), gw_base()
    if es <= eb: es = None                               # 短い方が新しくなければ使わない
    print('ECMWF', eb, '新しい短い', es, est if es else '', 'NOAA', gb, flush=True)
    jst = lambda t: (t + dt.timedelta(hours=9)).strftime('%Y-%m-%dT%H:%M')
    if prev and os.path.exists(prev):                    # 前と同じ予報なら作らない（1時間ごとに見に来るので）
        try:
            P = json.load(open(prev))
            if P.get('ecmwf') == jst(eb) and P.get('ecmwf_new') == (jst(es) if es else None) and P.get('noaa') == jst(gb):
                print('前と同じ予報なので作らへん', flush=True); return
        except Exception: pass
    t0 = max(es or eb, gb)                               # 時間の目盛り：6時間ごと
    T = [t0 + dt.timedelta(hours=6 * i) for i in range(65) ]
    ec_steps = [int((t - eb).total_seconds() // 3600) for t in T]
    sh_steps = [int((t - es).total_seconds() // 3600) if es else -1 for t in T]
    gw_steps = [int((t - gb).total_seconds() // 3600) for t in T]
    EC, ES, GW = {}, {}, {}
    use_short = [0 <= s <= 144 for s in sh_steps]
    with cf.ThreadPoolExecutor(6) as ex:
        for s, o in ex.map(lambda s: ec_step(eb, s), [s for s, u in zip(ec_steps, use_short) if 0 <= s <= 360 and not u]): EC[s] = o
        if es:
            for s, o in ex.map(lambda s: ec_step(es, s, True), [s for s in sh_steps if 0 <= s <= 144]): ES[s] = o
    with cf.ThreadPoolExecutor(2) as ex:
        for s, o in ex.map(lambda s: gw_step(gb, s), [s for s in gw_steps if 0 <= s <= 384]): GW[s] = o
    nl, nk, nt = len(LAS), len(LOS), len(T)
    A = {k: np.full((nl, nk, nt), np.nan) for k in ('ws', 'wd', 'wh', 'whd', 'sh', 'shd')}
    for i, (se, sg) in enumerate(zip(ec_steps, gw_steps)):
        e = ES.get(sh_steps[i]) if use_short[i] else EC.get(se)
        if e and '10u' in e:
            u, v = e['10u'], e['10v']
            A['ws'][:, :, i] = np.hypot(u, v)
            A['wd'][:, :, i] = (np.degrees(np.arctan2(-u, -v)) + 360) % 360     # 吹いてくる向き
        if e and 'swh' in e: A['wh'][:, :, i] = e['swh']; A['whd'][:, :, i] = e['mwd']
        g = GW.get(sg)
        if g and 'sh' in g: A['sh'][:, :, i] = g['sh']; A['shd'][:, :, i] = g['shd']
    # アメリカのうねりは「無い時は空っぽ」→ 海の上（波がある所）なら 0m にする
    sea = ~np.isnan(A['wh'])
    A['sh'] = np.where(np.isnan(A['sh']) & sea, 0.0, A['sh'])
    def enc(a, mul):  # 点ごと→時間ごとに並べた整数（無い所は null）
        f = a.reshape(nl * nk, nt) * mul
        return [None if math.isnan(x) else int(round(x)) for x in f.ravel()]
    out = {'made': jst(dt.datetime.utcnow()), 'ecmwf': jst(eb), 'ecmwf_new': jst(es) if es else None, 'noaa': jst(gb), 't': [jst(t) for t in T],
           'la0': LA0, 'lo0': LO0, 'd': D, 'nl': nl, 'nk': nk,
           'ws': enc(A['ws'], 10), 'wd': enc(A['wd'], 1), 'wh': enc(A['wh'], 10), 'whd': enc(A['whd'], 1), 'sh': enc(A['sh'], 10), 'shd': enc(A['shd'], 1),
           'note': '風・波＝ECMWF（CC BY 4.0）をもとに加工、うねり＝NOAA GFS-Wave をもとに加工。値は10倍の整数（向きはそのまま・吹いてくる/来る向き）'}
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    json.dump(out, open(dst, 'w'), separators=(',', ':'))
    print('できた', dst, os.path.getsize(dst) // 1024, 'KB', flush=True)

if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'data/long.json', sys.argv[2] if len(sys.argv) > 2 else None)
