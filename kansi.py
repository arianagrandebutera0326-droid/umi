#!/usr/bin/env python3
# 今日の海アプリの「見張り番」：GitHub の自動実行で、昼は10分ごと・夜は1時間ごとに動く（.github/workflows/kansi.yml）
#  1) 雨の通知：気象庁の雨雲レーダー（高解像度降水ナウキャスト）を見て、宮古島（平良のあたり・3km以内）に
#     雨雲がかかりそうなら、ntfy でスマホに知らせる（朝6時〜夜7時だけ）
#  2) 集める：アプリから届いた「自分のポイント」「浜の答え合わせ」を ntfy から集めて data/atsume.jsonl に足す
#  3) 集計：data/matome.json と data/matome.md（読む用）を作り直す
#     ※ 集計はアプリには入らない。海亀兄弟で見て、良さそうな物だけ kakutei.json に入れると、みんなのアプリに出る
# 気をつけること：ntfy.sh は届いた物を12時間しか持ってない → 夜も1時間ごとに集める
import datetime, io, json, math, os, sys, time, urllib.request
from collections import Counter, defaultdict

NTFY = 'https://ntfy.sh/'
TOPIC_AME = 'umi-ame-9551fb1981'      # 雨の通知（アプリの「雨の通知」と同じ名前）
TOPIC_IN = 'umi-atsume-bd7ba64210'    # アプリから届く物
APP = 'https://arianagrandebutera0326-droid.github.io/umi/'
PT = dict(name='宮古島', lat=24.80, lon=125.28)   # アプリの宮古島の場所と同じ
KM = 3                    # この半径に雨雲が来たら「近い」（アプリの「近く（3km以内）」と同じ）
HOURS = (6, 19)           # 知らせる時間（日本時間・6時〜19時まで）
QUIET = 30 * 60           # 雨がやんでこれだけたったら、次の雨をまた知らせる
MIN_C = 1                 # 知らせる強さ：1＝1時間に1mm以上（ぱらつく程度だけの時は知らせない）
D = 'data'
JST = datetime.timezone(datetime.timedelta(hours=9))
NCOL = [(242, 242, 255, '1mm未満'), (160, 210, 255, '1〜5mm'), (33, 140, 255, '5〜10mm'), (0, 65, 255, '10〜20mm'),
        (250, 245, 0, '20〜30mm'), (255, 153, 0, '30〜50mm'), (255, 40, 0, '50〜80mm'), (180, 0, 104, '80mm以上')]
NWORD = ['ぱらつく程度の雨', '雨', 'しっかりした雨', 'やや強い雨', '強い雨', '激しい雨', '非常に激しい雨', '猛烈な雨']
BT = [0.2, 0.65, 1.3]     # 答え合わせ：おだやか・ふつう・荒れてた（アプリと同じ）
BV = ['おだやか', 'ふつう', '荒れてた']


def get(url, t=25):
    req = urllib.request.Request(url, headers={'User-Agent': 'umi-app-kansi (github actions)'})
    with urllib.request.urlopen(req, timeout=t) as r:
        return r.read()


def load(p, d):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return d


def save(p, o, text=None):
    os.makedirs(os.path.dirname(p) or '.', exist_ok=True)
    s = text if text is not None else json.dumps(o, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
    old = open(p, encoding='utf-8').read() if os.path.exists(p) else None
    if old != s:
        with open(p, 'w', encoding='utf-8') as f:
            f.write(s)


def jst_hm(v):  # 気象庁の時刻（世界時 YYYYMMDDhhmmss）→ 日本時間の「15:20」
    d = datetime.datetime.strptime(v[:12], '%Y%m%d%H%M').replace(tzinfo=datetime.timezone.utc).astimezone(JST)
    return f'{d.hour}:{d.minute:02d}', d


def ncls(px):
    r, g, b, a = px
    if a < 128:
        return -1
    bi, bd = -1, 1e9
    for i, c in enumerate(NCOL):
        dd = (c[0] - r) ** 2 + (c[1] - g) ** 2 + (c[2] - b) ** 2
        if dd < bd:
            bd, bi = dd, i
    return bi if bd < 3000 else -1


# ---------- 1) 雨雲レーダー ----------
def nowcast():
    from PIL import Image
    N = 'https://www.jma.go.jp/bosai/jmatile/data/nowc/'
    n1 = json.loads(get(N + 'targetTimes_N1.json'))
    n2 = json.loads(get(N + 'targetTimes_N2.json'))
    now = n1[0]
    fut = sorted([f for f in n2 if f['validtime'] > f['basetime']], key=lambda f: f['validtime'])
    z = 10
    n = 2 ** z
    la = math.radians(PT['lat'])
    gx = (PT['lon'] + 180) / 360 * n * 256
    gy = (1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n * 256
    R = round(KM * 1000 / (156543.03 * math.cos(la) / n))

    def frame(f):
        tiles, ok = {}, [0]

        def px(X, Y):
            tx, ty = int(X // 256), int(Y // 256)
            if (tx, ty) not in tiles:
                try:
                    tiles[(tx, ty)] = Image.open(io.BytesIO(get(f"{N}{f['basetime']}/none/{f['validtime']}/surf/hrpns/{z}/{tx}/{ty}.png"))).convert('RGBA')
                    ok[0] += 1
                except Exception:
                    tiles[(tx, ty)] = None
            im = tiles[(tx, ty)]
            return -1 if im is None else ncls(im.getpixel((int(X) - tx * 256, int(Y) - ty * 256)))

        here = px(gx, gy)
        near = -1
        for dy in range(-R, R + 1, 2):
            for dx in range(-R, R + 1, 2):
                if dx * dx + dy * dy <= R * R:
                    near = max(near, px(gx + dx, gy + dy))
        return dict(v=f['validtime'], here=here, near=near) if ok[0] else None

    a = frame(now)
    fs = [x for x in (frame(f) for f in fut) if x]
    return a, fs


def ntfy_send(title, msg, tags, prio=4):
    body = json.dumps(dict(topic=TOPIC_AME, title=title, message=msg, tags=tags, priority=prio, click=APP), ensure_ascii=False).encode()
    req = urllib.request.Request(NTFY, data=body, headers={'Content-Type': 'application/json', 'User-Agent': 'umi-app-kansi'})
    with urllib.request.urlopen(req, timeout=20) as r:
        print('通知を送った', r.status, title)


def ame(state):
    s = state.setdefault('ame', {})
    nowj = datetime.datetime.now(JST)
    ts = int(time.time())
    try:
        a, fs = nowcast()
    except Exception as e:
        print('雨雲レーダーが読めへんかった', e)
        return
    if not a:
        print('雨雲レーダーの絵がなかった')
        return
    sta = next((x for x in fs if x['here'] >= 0), None)
    wet = a['here'] >= 0 or sta is not None
    print('いま', a, '／この先', [x['here'] for x in fs])
    if not wet:
        if s.get('wet'):
            s['wet'] = False
            s['dry_from'] = ts
        return
    if not s.get('wet'):  # 新しい雨のはじまり
        s['wet'] = True
        s['done'] = False
    if s.get('done') or (s.get('done') is None and ts - s.get('sent_at', 0) < 3 * 3600):  # この雨はもう知らせた（か、知らせない雨）
        return
    mx = max([a['here']] + [x['here'] for x in fs])
    if mx < MIN_C:
        print('ぱらつく程度なので、まだ知らせない')
        return
    s['done'] = True
    if ts - s.get('dry_from', 0) < QUIET and ts - s.get('sent_at', 0) < 3 * 3600:
        print('少しやんで、また降るだけ → 知らせない')
        return
    if not (HOURS[0] <= nowj.hour < HOURS[1]):
        print('夜なので知らせない')
        return
    sta = next((x for x in fs if x['here'] >= MIN_C), sta)
    W = lambda c: f'{NWORD[c]}（1時間に{NCOL[c][3]}）'
    if a['here'] >= 0:
        stop = next((x for x in fs if x['here'] < 0), None)
        title = f"☔ {PT['name']}（平良のあたり）で雨が降りだした"
        msg = f"いま：{W(a['here'])}。" + (f"強い時は{NWORD[mx]}（1時間に{NCOL[mx][3]}）。" if mx > a['here'] else '') + (f"{jst_hm(stop['v'])[0]}ごろやむ見込み。" if stop else 'この先1時間は降り続く見込み。')
    else:
        hm, d = jst_hm(sta['v'])
        mins = max(5, round((d - nowj).total_seconds() / 60 / 5) * 5)
        title = f"☔ あと{mins}分くらいで雨（{PT['name']}・平良のあたり）"
        msg = f"{hm}ごろから雨の見込み：{W(mx)}。"
    msg += '（気象庁の雨雲レーダー）押すと「今日の海」が開く'
    try:
        ntfy_send(title, msg, ['umbrella'])
        s['sent_at'] = ts
    except Exception as e:
        print('通知が送れへんかった', e)


# ---------- 2) 集める ----------
def clean(raw, mid, mtime):
    try:
        o = json.loads(raw)
    except Exception:
        return None
    if not isinstance(o, dict):
        return None
    k = o.get('k')
    if k not in ('spot', 'spotdel', 'chk', 'chkdel'):
        return None

    def num(x, lo, hi):
        try:
            x = float(x)
        except Exception:
            return None
        return x if math.isfinite(x) and lo <= x <= hi else None

    def txt(x, n=30):
        x = ''.join(ch for ch in str(x or '') if ch.isprintable()).strip()
        return x[:n]

    out = dict(k=k, dev=txt(o.get('dev'), 16), _id=mid, _t=mtime)
    if not out['dev']:
        return None
    if k in ('spot', 'spotdel'):
        out['id'] = txt(o.get('id'), 24)
        if not out['id']:
            return None
    if k in ('spot', 'chk'):
        out['n'] = txt(o.get('n'), 30)
        out['lat'] = num(o.get('lat'), 20, 46)
        out['lon'] = num(o.get('lon'), 122, 154)
        if out['lat'] is None or out['lon'] is None or not out['n']:
            return None
        out['place'] = txt(o.get('place'), 20)
    if k in ('chk', 'chkdel'):
        out['date'] = txt(o.get('date'), 10)
        out['key'] = txt(o.get('key'), 80)
        if not out['date'] or not out['key']:
            return None
    if k == 'chk':
        v = o.get('v')
        if v not in (0, 1, 2):
            return None
        out['v'] = v
        out['s'] = num(o.get('s'), 0, 50)
        C = o.get('C') if isinstance(o.get('C'), dict) else {}
        out['C'] = {kk: num(C.get(kk), 0, 360) for kk in ('wd', 'ws', 'vd', 'vh', 'sd', 'sh')}
        out['my'] = bool(o.get('my'))
        if out['s'] is None:
            return None
    return out


def atsume(state):
    p = os.path.join(D, 'atsume.jsonl')
    have = set()
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            try:
                have.add(json.loads(line)['_id'])
            except Exception:
                pass
    state.pop('in_last', None)  # 前の版の印（同じ秒の物が行ったり来たりして毎回書きかわるので、時刻に変えた）
    t0 = state.get('in_t')
    since = t0 - 1 if t0 else '12h'  # 1秒前から聞く（同じ秒の物を取りこぼさない・2回目の物は下ではじく）
    try:
        raw = get(f'{NTFY}{TOPIC_IN}/json?poll=1&since={since}', 40).decode('utf-8')
    except Exception as e:
        print('集めるのに失敗', e)
        return 0
    new, per_dev = [], Counter()
    for line in raw.splitlines():
        try:
            m = json.loads(line)
        except Exception:
            continue
        if m.get('event') != 'message':
            continue
        state['in_t'] = max(state.get('in_t') or 0, int(m.get('time') or 0))
        if m['id'] in have:
            continue
        o = clean(m.get('message', ''), m['id'], m.get('time'))
        if not o:
            continue
        per_dev[o['dev']] += 1
        if per_dev[o['dev']] > 100:  # いたずら・まちがいで大量に来た時
            continue
        new.append(o)
    if new:
        os.makedirs(D, exist_ok=True)
        with open(p, 'a', encoding='utf-8') as f:
            for o in new:
                f.write(json.dumps(o, ensure_ascii=False, sort_keys=True) + '\n')
    print('新しく届いた', len(new))
    return len(new)


# ---------- 3) 集計 ----------
def km(a, b):
    R = 6371
    dl = math.radians(b[0] - a[0])
    dn = math.radians(b[1] - a[1])
    x = math.sin(dl / 2) ** 2 + math.cos(math.radians(a[0])) * math.cos(math.radians(b[0])) * math.sin(dn / 2) ** 2
    return 2 * R * math.asin(math.sqrt(x))


def matome():
    p = os.path.join(D, 'atsume.jsonl')
    rows = []
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    # ポイント：消された物を引いて、300m以内は同じ所としてまとめる
    spots = {}
    for r in rows:
        if r['k'] == 'spot':
            spots[(r['dev'], r['id'])] = r
        elif r['k'] == 'spotdel':
            spots.pop((r['dev'], r['id']), None)
    cl = []
    for s in sorted(spots.values(), key=lambda r: r['_t'] or 0):
        for c in cl:
            if km((c['lat'], c['lon']), (s['lat'], s['lon'])) < 0.3:
                c['m'].append(s)
                c['lat'] = sum(x['lat'] for x in c['m']) / len(c['m'])
                c['lon'] = sum(x['lon'] for x in c['m']) / len(c['m'])
                break
        else:
            cl.append(dict(lat=s['lat'], lon=s['lon'], m=[s]))
    sp = []
    for c in cl:
        sp.append(dict(lat=round(c['lat'], 5), lon=round(c['lon'], 5), names=Counter(x['n'] for x in c['m']).most_common(),
                       hito=len({x['dev'] for x in c['m']}), kaisuu=len(c['m']),
                       saigo=datetime.datetime.fromtimestamp(max(x['_t'] or 0 for x in c['m']), JST).strftime('%Y-%m-%d %H:%M')))
    sp.sort(key=lambda x: (-x['hito'], -x['kaisuu']))
    # 浜の答え合わせ：同じ人・同じ日・同じ浜は最後の1つだけ
    ch = {}
    for r in rows:
        if r['k'] == 'chk':
            ch[(r['dev'], r['date'], r['key'])] = r
        elif r['k'] == 'chkdel':
            ch.pop((r['dev'], r['date'], r['key']), None)
    by = defaultdict(list)
    for r in ch.values():
        if not r.get('my'):
            by[r['key']].append(r)
    hm = {}
    for key, a in by.items():
        n = len(a)
        m = sum(math.log(BT[r['v']] / max(r['s'], 0.12)) for r in a) / n
        k = min(4, max(0.25, math.exp(m * n / (n + 2))))
        hm[key] = dict(n=a[0]['n'], kaisuu=n, hito=len({r['dev'] for r in a}), k=round(k, 2),
                       kekka={BV[i]: sum(1 for r in a if r['v'] == i) for i in range(3)},
                       hibi=sorted({r['date'] for r in a})[-5:])
    out = dict(koushin=datetime.datetime.now(JST).strftime('%Y-%m-%d %H:%M'), spots=sp, beach=hm)
    save(os.path.join(D, 'matome.json'), out)
    # 読む用
    L = ['# 今日の海アプリ：みんなから届いた物の集計（自動）', '',
         f"更新：{out['koushin']}（日本時間）。ここに出てもアプリにはまだ入らない。良さそうな物だけ kakutei.json に入れる。", '',
         '## 自分のポイント（300m以内は同じ所としてまとめた）', '']
    if sp:
        L += ['| 名前（多い順） | 場所 | 人数 | 回数 | 最後 |', '|---|---|---|---|---|']
        for x in sp:
            L.append(f"| {'・'.join(f'{n}（{c}）' for n, c in x['names'])} | {x['lat']}, {x['lon']} | {x['hito']} | {x['kaisuu']} | {x['saigo']} |")
    else:
        L.append('まだなし')
    L += ['', '## 浜の答え合わせ（k＝計算の点数に掛ける数。1より小さい＝計算よりおだやか・大きい＝荒れてた）', '']
    if hm:
        L += ['| 浜 | 回数 | 人数 | おだやか | ふつう | 荒れてた | k | 最近の日 |', '|---|---|---|---|---|---|---|---|']
        for key, x in sorted(hm.items(), key=lambda kv: -kv[1]['kaisuu']):
            L.append(f"| {x['n']} | {x['kaisuu']} | {x['hito']} | {x['kekka']['おだやか']} | {x['kekka']['ふつう']} | {x['kekka']['荒れてた']} | {x['k']} | {'・'.join(d[5:] for d in x['hibi'])} |")
    else:
        L.append('まだなし')
    save(os.path.join(D, 'matome.md'), None, '\n'.join(L) + '\n')


def main():
    state = load(os.path.join(D, 'state.json'), {})
    if os.environ.get('TAMESHI', '').strip().lower() in ('yes', 'y', 'はい'):
        ntfy_send('🔔 ためしの通知（今日の海）', 'これが届いたら準備OK。雨雲が近づいたら、こんな感じで知らせるで。', ['bell'], 3)
    h = datetime.datetime.now(JST).hour
    if HOURS[0] - 1 <= h < HOURS[1] + 1:
        ame(state)
    n = atsume(state)
    if n or not os.path.exists(os.path.join(D, 'matome.md')):  # 新しく届いた時だけ書き直す（毎回の保存を減らす）
        matome()
    y, w, _ = datetime.datetime.now(JST).isocalendar()
    state['ikiteru'] = f'{y}-W{w:02d}'  # 週に1回は書きかわる → GitHub が「使ってない」と止めるのを防ぐ
    save(os.path.join(D, 'state.json'), state)


if __name__ == '__main__':
    main()
