#!/usr/bin/env python3
"""
bb.py — 自己株式の取得（自社株買い）を TDnet から集めて、枠ごとに1行の一覧にする

  BB_DAYS=31 python bb.py

1. TDnetの日ごとの開示一覧から、自己株式の取得に関するお知らせを表題で拾う（一覧とPDFの取り方は po.py と同じ）
2. PDFを文字にして bb_parse で読む。PDFと本文は保存しない（転載を避ける）。残すのは数字と表題だけ
3. 決議 → 増額・期間延長 → 取得状況 → 終了・中止 を、1つの枠にまとめる。data/bb/{年月}.json と data/bb.json

毎月の「取得状況に関するお知らせ」に元の決議内容と累計が書かれているので、
集め始める前に決議された枠も、途中経過のお知らせから行を作れる。
"""
import datetime
import json
import os
import re
import time

import bb_parse
import po

DIR = os.path.join("data", "bb")
STATE = os.path.join("data", "bb_state.json")
OUT = os.path.join("data", "bb.json")
LINK = os.path.join("data", "po_bb.json")
BB_DAYS = int(os.environ.get("BB_DAYS", "4") or 4)
# 読み取りの版。読み方を直したら変える。PDFが残っている間（約1か月）のお知らせだけ読み直せる
PARSE_VERSION = "2026-12-27b"

INC = r"自己株|自社株|自己の株式|自己投資口"
EXC = r"処分|信託|新株予約権|譲渡制限|無償取得|応募結果|応募に関する|への応募|事後調整|子会社による|予約取引|成長戦略|発行済株式総数及び自己株式数"


def log(*a):
    print(*a, flush=True)


def target(title):
    return bool(re.search(INC, title) and not re.search(EXC, title))


def month_file(day):
    return os.path.join(DIR, f"{day[:7]}.json")


def scan(st):
    today = datetime.date.today()
    redo = st.get("版") != PARSE_VERSION
    n = 0
    for i in range(BB_DAYS):
        day = today - datetime.timedelta(days=i)
        key = day.isoformat()
        if key in st["days"] and i > 2 and not redo:
            continue
        rows = po.day_list(day)
        st["days"][key] = len(rows)
        book = po.load(month_file(key), {})
        hit = False
        for r in rows:
            nid = r["pdf"][:-4]
            if not target(r["title"]) or (book.get(nid) or {}).get("版") == PARSE_VERSION:
                continue
            raw = po.pdf_text(r["pdf"])
            if raw is None:
                log(f"  {key} {r['code']} {r['name']}: PDFを取れませんでした")
                continue
            book[nid] = {"id": nid, "日": key, "時刻": r["time"], "コード": r["code"][:4], "会社名_TDnet": r["name"],
                         "表題": r["title"], "版": PARSE_VERSION, **bb_parse.parse(raw, r["title"])}
            n, hit = n + 1, True
        if hit:
            po.save(month_file(key), book)
    st["版"] = PARSE_VERSION
    return n


# ---------- 枠にまとめる ----------

MANUAL = os.path.join("data", "bb_manual.json")
FIELDS = ("総額", "株数", "割合", "開始", "終了", "方法")


def best(ws):
    """お知らせに書かれた枠のうち、いちばん項目がそろっているもの（同じなら後に書かれたもの）。"""
    return max(enumerate(ws), key=lambda x: (sum(x[1].get(k) is not None for k in FIELDS), x[0]))[1] if ws else {}


def resolved(n, start):
    """決議日。枠の初日より前で、いちばん近い日付。"""
    if n["種別"] == "決議":
        near = [c for c in n["決議日候補"] if c <= n["日"] and (days(c, n["日"]) or 0) <= 4]
        return max(near) if near else (n.get("お知らせ日") or n["日"])
    # 途中で枠を変えたものは「5月14日および11月12日の取締役会」と並ぶ。初日より前の日付だけを見れば元の決議日が残る
    c = [x for x in n["決議日候補"] if x < n["日"] and (not start or x <= start)]
    if not c and start:  # 決議日が取得期間の初日より後に書かれているもの（藤倉化成）
        c = [x for x in n["決議日候補"] if x < n["日"] and days(start, x) <= 10]
    return (max(c) if start else min(c)) if c else None


def days(a, b):
    return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days


def find(ps, n, w):
    """このお知らせが、すでにあるどの枠のものか。"""
    cand = set(n["決議日候補"])
    by = [p for p in ps if p["決議日"] and p["決議日"] in cand]
    got = n.get("取得日")
    if got and not w.get("開始"):
        # 立会外の1日の買付けの結果。買付けの日が枠の初日と同じもの
        same = [p for p in ps if p.get("開始") == got]
        if same:
            return same[-1]
    if w.get("開始"):
        same = [p for p in ps if p.get("開始") == w["開始"]]
        if same:
            return next((p for p in same if p in by), same[-1])
        # 決議日が同じでも初日が違えば別の枠（同じ日に2つの枠を決議することがある）
        by = [p for p in by if not p.get("開始") or p.get("開始") == w["開始"]
              or (w.get("株数") and p.get("株数") == w["株数"])]
    if by:
        return max(by, key=lambda p: p["決議日"])
    if n["種別"] == "消却" or w.get("開始"):
        return None
    # 日付で決まらなければ、動いている枠が1つだけのときに限って、その枠のものとみなす
    live = [p for p in ps if not p["終わり"] and p["決議日"] and p["決議日"] <= n["日"]]
    return live[0] if len(live) == 1 and not cand else None


def note(p, n, kind):
    p["お知らせ"].append({"id": n["id"], "日": n["日"], "表題": n["表題"], "種別": kind})


def new(n, w, start_known):
    p = {"コード": n["コード"], "会社名_TDnet": n["会社名_TDnet"], "決議日": None, "お知らせ": [], "変更": [],
         "終わり": None, "累計": None, "消却": False, "理由": [], "収集前": not start_known, "確認": []}
    for k in FIELDS:
        p[k] = w.get(k)
    return p


def link_po(deals):
    """売出しと同じ日に決めた自社株買いを、公募増資・売出一覧（po.py の data/po.json）と結び付ける。"""
    links = {}
    for o in po.load(po.OUT, {}).get("deals", []):
        if "売出" not in (o.get("種類") or ""):
            continue
        same = [p for p in deals if p["コード"] == o["コード"] and p["決議日"] == o["決議日"] and p["状況"] != "中止"]
        named = any(re.search(r"(?:自己株|自社株).{0,12}(?:取得|買付).{0,40}(?:決定|決議|買付)|(?:自己株|自社株).{0,8}取得に関する", t) for t in o.get("同時開示") or [])
        if not same and not named:
            continue
        size = o.get("募集金額_OA含む")
        p = same[-1] if same else {}
        links[f"{o['コード']}-{o['決議日']}"] = {
            **{k: p.get(k) for k in ("総額", "株数", "割合", "開始", "終了", "方法", "状況")},
            "対売出": round(p["総額"] / size * 100, 1) if p.get("総額") and size else None}
        if p:
            p["売出"] = {"決議日": o["決議日"], "状態": o.get("状態"), "株数": o.get("売出"), "OA": o.get("OA実施", o.get("OA予定")), "規模": size,
                       "割合": o.get("売出の割合_OA含む"), "売出価格": o.get("売出価格"),
                       "条件決定日": o.get("条件決定日") or o.get("条件決定日_予定"), "受渡日": o.get("受渡日") or o.get("受渡日_予定"),
                       "確定": bool(o.get("条件決定日"))}
    return links


def build():
    notes = []
    for fn in sorted(os.listdir(DIR)) if os.path.isdir(DIR) else []:
        notes += [n for n in po.load(os.path.join(DIR, fn), {}).values() if target(n["表題"])]
    # PDFが画像などで機械では読めず、AIがPDFの画像を読んで入力したもの（お知らせのidごと）。画面では「目視入力」と印を付ける
    manual = po.load(MANUAL, {})
    for n in notes:
        if n["id"] in manual:
            n.update({"読めず": False, "手入力": True, **manual[n["id"]]})
    # 同じ日の中では、終了 → 新しい決議 の順に出ることがあるので時刻の順に見る
    notes.sort(key=lambda n: (n["日"], n.get("時刻") or "", n["id"]))
    by, alone = {}, []
    for n in notes:
        ps = by.setdefault(n["コード"], [])
        kind, w = n["種別"], dict(best(n["枠"]))
        if n.get("取得日") and not w.get("開始") and kind in ("決議", "買付"):
            w["開始"] = w["終了"] = n["取得日"]
        if w and not w.get("方法"):
            w["方法"] = n.get("方法_本文")
        if kind == "変更" and n.get("変更"):
            a, b = n["変更"]
            w = {**{k: w.get(k) for k in FIELDS}, **{k: v for k, v in b.items()}}
        p = find(ps, n, w)
        if kind == "決議":
            if n.get("読めず"):
                p = new(n, {}, True)
                p["確認"].append("画像のPDFのため読み取れません")
                p["決議日"] = n["日"]
                ps.append(p)
                note(p, n, "決議")
                continue
            if not w.get("株数") and not w.get("総額") and not re.search(r"決定|取得枠|公開買付|買付け|取得に関する", n["表題"]):
                continue
            r = resolved(n, w.get("開始"))
            # 具体的な買付け方法を後日決めたお知らせ（同じ初日・同じ枠）は、新しい枠にしない
            if p and p["決議日"] != r and w.get("開始") and p["開始"] == w["開始"] and p["総額"] == w.get("総額") and p["株数"] == w.get("株数"):
                r = p["決議日"]
            if p is None or p["決議日"] != r:
                p = new(n, w, True)
                p["決議日"] = r
                ps.append(p)
            p["理由"] = n["理由"]
            note(p, n, "決議")
        elif kind == "変更" and "公開買付届出書" in n["表題"] and any(not x["終わり"] for x in ps):
            p = [x for x in ps if not x["終わり"]][-1]  # 公開買付けの日程の変更。枠そのものは変わらない
            note(p, n, "変更")
        elif kind == "変更":
            if not n.get("変更") and not w.get("株数"):
                if p:
                    note(p, n, "変更")
                continue
            a, b = n["変更"] or ({}, {})
            if p is None:
                p = new(n, {**{k: w.get(k) for k in FIELDS}, **a}, False)
                p["決議日"] = min([c for c in n["決議日候補"] if not p["開始"] or c <= p["開始"]] or [None], key=lambda x: x or "")
                ps.append(p)
            for k in ("総額", "株数", "終了"):
                if a.get(k) and b.get(k) and a[k] != b[k]:
                    p["変更"].append({"日": n["日"], "項目": k, "前": a[k], "後": b[k]})
            for k, v in b.items():
                p[k] = v
            if w.get("方法"):
                p["方法"] = w["方法"]
            p["終わり"] = None
            note(p, n, "変更")
            if n.get("新しい枠"):
                q = new(n, n["新しい枠"], True)
                q["決議日"], q["理由"] = n["日"], n["理由"]
                note(q, n, "決議")
                ps.append(q)
        elif kind == "期間確定":
            if p is None:
                p = new(n, w, False)
                p["決議日"] = resolved(n, None)
                ps.append(p)
            if n.get("取得期間"):
                p["開始"], p["終了"] = n["取得期間"]
            note(p, n, "期間確定")
        elif kind == "中止":
            if p is None:
                p = new(n, w, False)
                p["決議日"] = resolved(n, w.get("開始"))
                ps.append(p)
            p["終わり"] = {"状況": "中止", "日": n["日"]}
            note(p, n, "中止")
            if n.get("新しい枠"):
                q = new(n, n["新しい枠"], True)
                q["決議日"], q["理由"] = n["日"], n["理由"]
                note(q, n, "決議")
                ps.append(q)
                p = q  # 消却などの記載は新しい枠のもの
        elif kind in ("状況", "終了", "買付"):
            if p is None:
                if not w.get("株数") and not w.get("総額"):
                    if n.get("読めず") or not ps:
                        alone.append(n)
                    elif ps:
                        note(ps[-1], n, kind)
                        ps[-1]["確認"].append("どの枠のお知らせか確かめられないものがあります")
                    continue
                r = resolved(n, w.get("開始") or n.get("取得日"))
                p = new(n, w, False)
                p["決議日"] = r
                if kind == "買付":
                    p["理由"] = n["理由"]
                    if not r and w.get("開始") and 0 <= days(n["日"], w["開始"]) <= 5:
                        p["決議日"], p["収集前"] = n["日"], False
                ps.append(p)
            else:
                # 後から分かった項目を埋める。変更のお知らせを見ていないのに枠が変わっていれば、新しい値にする
                for k in FIELDS:
                    if w.get(k) is None or kind == "買付" and p.get(k) is not None:
                        continue
                    if p.get(k) is not None and p[k] != w[k] and k in ("総額", "株数", "終了") and k in ("総額", "終了"):
                        p["変更"].append({"日": n["日"], "項目": k, "前": p[k], "後": w[k], "推定": True})
                    if k != "方法" or not p.get(k) or set(p[k].split("・")) < set(w[k].split("・")):
                        p[k] = w[k]
            note(p, n, kind)
            r = resolved(n, p["開始"])
            if r and (p["収集前"] and (not p["決議日"] or n.get("途中変更日") == p["決議日"]) or p["開始"] and p["決議日"] and p["決議日"] > p["開始"] >= r):
                p["決議日"], p["収集前"] = r, True  # 元の決議日が後のお知らせで分かったもの
            if n.get("手入力"):
                p["手入力"] = True
                p["変更"] += [c for c in n.get("枠の変更", []) if c not in p["変更"]]
            if n.get("途中変更日") and not any(c["日"] >= n["途中変更日"] for c in p["変更"]):
                p["以前の変更"] = n["途中変更日"]
            elif p["収集前"] and not p["決議日"] and n["決議日候補"] and p["開始"] and max(n["決議日候補"]) > p["開始"]:
                p["以前の変更"] = max(x for x in n["決議日候補"])
            got = n.get("取得日")
            if got and not p["開始"] and p["方法"] == "ToSTNeT-3":
                p["開始"] = p["終了"] = got
            c = n.get("累計")
            if not c and n.get("今回") and kind != "買付" and not (p["累計"] or {}).get("株数"):
                # 累計が書かれていなくても、1回で買い終える方法か、枠の初日からの分なら、それが累計
                b = n.get("今回の初日")
                one = re.fullmatch(r"ToSTNeT-3|公開買付け|相対取引", p["方法"] or "") or n.get("取得日")
                if one or b and (p["開始"] and b <= p["開始"] or p["決議日"] and 0 <= days(p["決議日"], b) <= 5):
                    c = n["今回"]
            if c and c["株数"] >= ((p["累計"] or {}).get("株数") or 0):
                p["累計"] = {**c, "時点": n.get("時点") if n.get("時点") and n["時点"] <= n["日"] else n.get("取得日") or n["日"]}
            # 1日で終わる買付け（立会外）は、結果のお知らせが出れば終わり
            oneday = kind == "状況" and p["開始"] and p["開始"] == p["終了"]
            if kind == "終了" or n.get("終わり") or oneday:
                p["終わり"] = {"状況": "終了", "日": n["日"]}
                if n.get("読めず"):
                    p["確認"].append("終了のお知らせが画像のPDFのため、最終の取得数を読み取れません")
                if not n.get("累計") and not p["累計"] and n.get("今回"):
                    p["確認"].append("累計の取得数がお知らせに無く、最後の期間の分だけ書かれています")
        elif kind == "訂正":
            if p is None and len(ps) == 1:
                p = ps[0]
            if p:
                note(p, n, "訂正")
                if n.get("訂正後期間"):
                    p["開始"], p["終了"] = n["訂正後期間"]
                f = n.get("訂正後")
                if f and p.get("株数") and abs(f["株数"] / p["株数"] - 1) < 0.5:
                    p["株数"] = f["株数"]
                    p["割合"] = f["割合"] or p["割合"]
        if kind == "消却":
            if p:
                note(p, n, "消却")
        if p and n.get("手入力"):
            p["手入力"] = True
        if p and n.get("消却"):
            p["消却"] = True
            p["消却日"] = n.get("消却日") or p.get("消却日")
            p["消却株数"] = n.get("消却株数") or p.get("消却株数")
            if n.get("消却済"):
                p["消却済"] = True

    # 枠を書いていない途中経過のうち、後から出たお知らせで枠が分かったものを結び付ける。
    # 終了のお知らせが画像で読めないときは、動いている枠が1つだけならそれを終了にする（実績は不明のまま）
    rest = []
    for n in alone:
        ps = by.get(n["コード"], [])
        hit = [p for p in ps if p["決議日"] and p["決議日"] in n["決議日候補"]]
        live = [p for p in ps if not p["終わり"] and p["決議日"] and p["決議日"] < n["日"]]
        if len(hit) == 1 and n["種別"] == "状況":
            note(hit[0], n, "状況")
            hit[0]["お知らせ"].sort(key=lambda x: x["日"])
        elif n.get("読めず") and n["種別"] == "終了" and len(live) == 1:
            p = live[0]
            note(p, n, "終了")
            p["終わり"] = {"状況": "終了", "日": n["日"]}
            p["確認"].append("終了のお知らせが画像のPDFのため、最終の取得数を読み取れません")
        else:
            rest.append(n)
    alone = rest

    today = datetime.date.today().isoformat()
    out = [p for ps in by.values() for p in ps]
    j = po.jpx()
    for p in out:
        info = j.get(p["コード"]) or {}
        p["会社名"] = po.short_name(info.get("名前") or re.sub(r"^[ＡＰＧＳＲ]－", "", p["会社名_TDnet"]))
        p["市場"] = info.get("市場") or ("REIT等" if p["会社名_TDnet"].startswith("Ｒ－") else None)
        p["業種"] = info.get("業種")
        c = p["累計"] or {}
        rate = lambda a, b: round(a / b * 100, 1) if a is not None and b else None
        p["進み_金額"], p["進み_株数"] = rate(c.get("金額"), p["総額"]), rate(c.get("株数"), p["株数"])
        if max(p["進み_金額"] or 0, p["進み_株数"] or 0) > 101:
            p["確認"].append("取得の累計が枠を超えています（株式分割や読み取り違いの可能性）")
        if p["終わり"]:
            p["状況"] = p["終わり"]["状況"]
        elif p["終了"] and p["終了"] < today:
            p["状況"] = "期間満了（結果未確認）"
        elif p["開始"] and p["開始"] > today:
            p["状況"] = "開始前"
        else:
            p["状況"] = "取得中"
        if p["開始"] and p["終了"] and p["終了"] < p["開始"]:
            p["確認"].append("お知らせに書かれた取得期間の終わりが、初日より前になっています")
        p["確認"] = list(dict.fromkeys(p["確認"]))
        if not p["総額"] and not p["株数"] and not p["確認"]:
            p["確認"].append("枠の数字を読み取れません")
        del p["会社名_TDnet"]
    out.sort(key=lambda p: (p["決議日"] or "", p["コード"]), reverse=True)
    gen = time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.gmtime(time.time() + 9 * 3600))
    since = (datetime.date.today() - datetime.timedelta(days=45)).isoformat()
    lost = [{"id": a["id"], "日": a["日"], "コード": a["コード"], "会社名": po.short_name((j.get(a["コード"]) or {}).get("名前") or a["会社名_TDnet"])}
            for a in alone if a["日"] >= since]
    po.save(LINK, link_po(out))
    po.save(OUT, {"generated": gen, "alone": lost[::-1], "deals": out})
    return len(out), alone


def main():
    os.makedirs(DIR, exist_ok=True)
    st = po.load(STATE, {"days": {}})
    n = scan(st)
    po.save(STATE, st, indent=0)
    m, alone = build()
    log(f"■ 自社株買い：今回 {n}件のお知らせを読み、一覧 {m}件（枠に結び付かないお知らせ {len(alone)}件）")
    for a in alone[:20]:
        log(f"  結び付かず：{a['日']} {a['コード']} {a['会社名_TDnet']} {a['表題'][:40]}")


if __name__ == "__main__":
    main()
