#!/usr/bin/env python3
"""3탄 미국주식 거치식·적립식 백테스트 — data.json 월별 자동 갱신 (Yahoo Finance chart API, 표준 라이브러리만)

- 대상: 대표 ETF 8종 + 2026-12 시총 상위 10대 개별주 + USD/KRW 월말 환율
- 방식: 일별 수정주가(adjclose, 배당 재투자·분할 조정)를 받아 월말(마지막 완료 거래일) 값으로 집계
- 기존 data.json 이 있으면 **이미 마감된 과거 월은 그대로 보존**하고, 마지막 월(직전 실행의 부분 월)과 새 월만 갱신한다.
  (검수·검증에 쓴 과거 수치를 흔들지 않기 위함)
- 장중에 실행되면 미완성 당일 봉은 제외한다.
"""
import datetime
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'data.json')

UA = 'Mozilla/5.0'

ASSETS = [
    ('VOO', 'Vanguard S&P 500', 'ETF'),
    ('SPY', 'SPDR S&P 500', 'ETF'),
    ('QQQ', 'Invesco QQQ (나스닥100)', 'ETF'),
    ('QLD', 'ProShares QQQ 2배', 'ETF'),
    ('TQQQ', 'ProShares QQQ 3배', 'ETF'),
    ('SOXX', 'iShares 반도체', 'ETF'),
    ('USD', 'ProShares 반도체 2배', 'ETF'),
    ('SOXL', 'Direxion 반도체 3배', 'ETF'),
    ('AAPL', 'Apple', '시총1'),
    ('GOOGL', 'Alphabet', '시총2'),
    ('MSFT', 'Microsoft', '시총3'),
    ('NVDA', 'NVIDIA', '시총4'),
    ('AMZN', 'Amazon', '시총5'),
    ('AVGO', 'Broadcom', '시총6'),
    ('META', 'Meta', '시총7'),
    ('TSM', 'TSMC', '시총8'),
    ('TSLA', 'Tesla', '시총9'),
    ('BRK-B', 'Berkshire Hathaway', '시총10'),
]


def fetch_chart(symbol, p1=0):
    p2 = int(time.time())
    qs = urllib.parse.urlencode({
        'period1': p1, 'period2': p2, 'interval': '1d',
        'events': 'div,split', 'includeAdjustedClose': 'true',
    })
    last_err = None
    for host in ('query1.finance.yahoo.com', 'query2.finance.yahoo.com'):
        for attempt in range(3):
            try:
                url = f'https://{host}/v8/finance/chart/{urllib.parse.quote(symbol)}?{qs}'
                req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.load(resp)
                res = data['chart']['result'][0]
                if not res.get('timestamp'):
                    raise RuntimeError('empty timestamp')
                return res
            except Exception as e:  # noqa: BLE001
                last_err = e
                time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f'Yahoo chart fetch failed for {symbol}: {last_err}')


def completed_rows(res, date_tz=None):
    """완료된 일봉만 [(date, close, adj)] 오름차순. 미완성 당일 봉은 제외."""
    meta = res['meta']
    ts = res['timestamp']
    q = res['indicators']['quote'][0]
    adj_list = (res['indicators'].get('adjclose') or [{}])[0].get('adjclose') or q['close']
    tz = ZoneInfo(meta['exchangeTimezoneName']) if date_tz is None else date_tz
    reg = (meta.get('currentTradingPeriod') or {}).get('regular') or {}
    now = time.time()
    rows = []
    for i, t in enumerate(ts):
        c = q['close'][i]
        a = adj_list[i]
        if c is None or a is None:
            continue
        rows.append((t, datetime.datetime.fromtimestamp(t, tz).date(), float(c), float(a)))
    if rows and reg.get('end') and now < reg['end'] and rows[-1][0] >= reg.get('start', 0):
        rows = rows[:-1]
    if not rows:
        raise RuntimeError('no completed daily bar')
    return [(d, c, a) for _, d, c, a in rows]


def monthly_from_rows(rows, use_adj=True):
    """{ym: (last_date, close, adj)} — 월의 마지막 거래일 값."""
    out = {}
    for d, c, a in rows:
        out[d.strftime('%Y-%m')] = (d.isoformat(), c, a)
    return out


def main():
    baseline = None
    if os.path.exists(OUT):
        with open(OUT, encoding='utf-8') as f:
            baseline = json.load(f)

    meta_by_sym = {a['sym']: (a.get('name', a['sym']), a.get('grp', '')) for a in (baseline or {}).get('assets', [])}
    asset_list = [(a['sym'], meta_by_sym.get(a['sym'], (a.get('name'), a.get('grp')))[0],
                   meta_by_sym.get(a['sym'], (a.get('name'), a.get('grp')))[1]) for a in (baseline or {}).get('assets', [])] or ASSETS

    base_last = (baseline or {}).get('updated')  # 'YYYY-MM-DD'
    base_last_ym = base_last[:7] if base_last else None

    fresh_assets = {}
    last_dates = set()
    for i, (sym, name, grp) in enumerate(asset_list):
        res = fetch_chart(sym)
        rows = completed_rows(res)
        mo = monthly_from_rows(rows)
        last_ym = max(mo)
        last_date, last_close, _ = mo[last_ym]
        last_dates.add(last_date)
        fresh_assets[sym] = {'name': name, 'grp': grp, 'mo': mo, 'last_ym': last_ym,
                             'last_date': last_date, 'last_close': last_close}
        time.sleep(0.4)

    if len(last_dates) != 1:
        raise RuntimeError(f'last trading dates differ across assets: {sorted(last_dates)}')
    new_last = last_dates.pop()
    new_last_ym = new_last[:7]

    res_fx = fetch_chart('KRW=X')
    fx_rows = completed_rows(res_fx, date_tz=datetime.timezone.utc)
    fx_fresh = {d.strftime('%Y-%m'): round(c, 2) for d, c, _ in fx_rows}

    if baseline and new_last <= base_last:
        print(f'no new session: baseline updated {base_last}, market last {new_last}')
        out = baseline
        out['as_of'] = out['updated']
    else:
        if baseline:
            fx = dict(baseline['fx'])
            for ym, v in fx_fresh.items():
                if ym >= base_last_ym:
                    fx[ym] = v
            assets_out = []
            for a in baseline['assets']:
                sym = a['sym']
                fa = fresh_assets[sym]
                p = dict(a['p'])
                for ym, (d, c, adj) in fa['mo'].items():
                    if ym >= base_last_ym:
                        p[ym] = round(adj, 4)
                last_ym = max(p)
                last_date, last_close, _ = fa['mo'][last_ym]
                assets_out.append({
                    'sym': sym, 'name': a.get('name', fa['name']), 'grp': a.get('grp', fa['grp']),
                    'start': a['start'], 'end': last_ym,
                    'lastDate': last_date, 'lastPrice': round(last_close, 4),
                    'p': dict(sorted(p.items())),
                })
            updated = new_last
        else:
            fx = {ym: v for ym, v in sorted(fx_fresh.items()) if ym >= '2003-12'}
            assets_out = []
            for sym, name, grp in asset_list:
                fa = fresh_assets[sym]
                p = {ym: round(adj, 4) for ym, (d, c, adj) in sorted(fa['mo'].items())}
                assets_out.append({
                    'sym': sym, 'name': name, 'grp': grp,
                    'start': min(p), 'end': max(p),
                    'lastDate': fa['last_date'], 'lastPrice': round(fa['last_close'], 4),
                    'p': p,
                })
            updated = new_last

        out = {'updated': updated, 'as_of': updated, 'fx': dict(sorted(fx.items())), 'assets': assets_out}

    # --- 검증 ---
    assert len(out['assets']) == len(asset_list) >= 18
    fxv = list(out['fx'].values())
    assert min(fxv) > 500 and max(fxv) < 3000, (min(fxv), max(fxv))
    for a in out['assets']:
        assert a['lastDate'] == out['updated'], (a['sym'], a['lastDate'])
        assert a['end'] == out['updated'][:7]
        assert a['lastPrice'] > 0 and all(v > 0 for v in a['p'].values())
        assert len(a['p']) >= 100
    today = datetime.datetime.now(datetime.timezone.utc).date()
    last = datetime.date.fromisoformat(out['updated'])
    if (today - last).days > 45:
        raise RuntimeError(f'stale data: as_of {out["updated"]} is {(today - last).days} days old')
    assert out['updated'][:7] in out['fx'], 'latest month fx missing'

    text = json.dumps(out, ensure_ascii=False, separators=(',', ':')) + '\n'
    old = open(OUT, encoding='utf-8').read() if os.path.exists(OUT) else None
    if old != text:
        with open(OUT, 'w', encoding='utf-8') as f:
            f.write(text)
        print('wrote', OUT, len(text), 'bytes')
    else:
        print('data.json unchanged')

    print(f"as_of {out['updated']} · fx {out['fx'][out['updated'][:7]]} · assets {len(out['assets'])} · fx months {len(out['fx'])}")
    for a in out['assets']:
        print(f"  {a['sym']:6s} last {a['lastPrice']:>10} ({a['lastDate']})  months {len(a['p'])}  {min(a['p'])}~{a['end']}")


if __name__ == '__main__':
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print('ERROR:', e, file=sys.stderr)
        sys.exit(1)
