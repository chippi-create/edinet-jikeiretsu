#!/usr/bin/env python3
"""
ms.py — MSワラント（行使価額修正条項付新株予約権・MSCB）の届出書を集めて一覧にする

  MS_START=2025-01-01 MS_LIMIT=150 python ms.py

1. EDINETの書類一覧を日ごとに見て、有価証券届出書（030）と訂正届出書（040）を拾う
   （有報の索引 docs_index.json とは別に持つ。索引の上書き事故に巻き込まれないように）
2. 提出本文書のZIPを取り、「行使価額修正条項付」「転換価額の修正」がある届出書だけ読む（ms_parse）
3. 書類ごとに data/ms/{docID}.json、全体を data/ms.json（案件ごと・回号ごと）に書く

一度見た日・一度読んだ書類は data/ms_state.json に記録して飛ばす。直近2日は毎回見直す
（夕方に出た書類が翌日の一覧に入ることがあるため）。
数字はAIに読ませない。拾えなかった項目は空欄で、元の書類へのリンクで確かめる。
"""
import csv
import datetime
import json
import os
import re
import time

import fetch2
import sections
import ms_parse

DATA = "data"
DOC_DIR = os.path.join(DATA, "ms")
STATE = os.path.join(DATA, "ms_state.json")
OUT = os.path.join(DATA, "ms.json")
OUT_CLAUSES = os.path.join(DATA, "ms_clauses.json")  # 条項の原文。一覧を軽くするため別にし、画面で開いたときだけ読む
# どこから遡るか。空なら直近7日。
MS_START = os.environ.get("MS_START", "").strip()
MS_LIMIT = int(os.environ.get("MS_LIMIT", "150") or 150)
TYPES = ("030", "040")
# 読み取り（ms_parse）の版。読み方を直したら変える。版が違うMSワラントの書類は取り直して読み直す
# （MSワラントの書類だけなので数は少ない）。
PARSE_VERSION = "2026-12-27c 借株の貸し手・行使要請と行使指定の区別"
MARK = re.compile(r"行使価額修正条項付|転換価額の修正")


def log(*a):
    print(*a, flush=True)


def to_text(html):
    html = re.sub(r"</t[dh]>", " ｜ </td>", html, flags=re.I)
    return sections.text_of(html)


def load_state():
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    return {"days": {}, "docs": {}}


def save_state(st):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=0, sort_keys=True)


def list_days(st):
    today = datetime.date.today()
    start = datetime.date.fromisoformat(MS_START) if MS_START else today - datetime.timedelta(days=7)
    d, out = start, []
    while d <= today:
        key = d.isoformat()
        if d.weekday() < 5 and (key not in st["days"] or (today - d).days <= 2):
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def scan(st):
    """日ごとの一覧から、まだ読んでいない届出書・訂正届出書を集める。"""
    found = []
    for d in list_days(st):
        r = fetch2.get(f"{fetch2.BASE}/documents.json",
                       {"date": d.isoformat(), "type": 2, "Subscription-Key": fetch2.API_KEY}, 60)
        if r is None:
            log(f"  {d} 一覧を取れませんでした")
            continue
        n = 0
        for x in r.json().get("results") or []:
            if x.get("docTypeCode") in TYPES and x.get("secCode") and x["docID"] not in st["docs"]:
                found.append(x)
                n += 1
        st["days"][d.isoformat()] = n
    return found


def read_doc(x):
    z = sections.fetch_zip(x["docID"])
    if z is None:
        return None
    names = sorted(n for n in z.namelist() if "/PublicDoc/" in n and n.endswith(".htm"))
    text = "\n\n".join(to_text(z.read(n).decode("utf-8", "replace")) for n in names)
    head = ms_parse.norm(text)
    i = head.find("第一部")
    if i < 0 or not MARK.search(head[i:i + 200000]):
        return False
    deal = ms_parse.parse_deal(text)
    if not any(t["修正条項付"] for t in deal["回号"]) and not deal["ASR"]:
        return False
    meta = {k: x.get(k) for k in ("docID", "docTypeCode", "parentDocID", "secCode", "filerName",
                                   "docDescription", "submitDateTime", "edinetCode")}
    return {"meta": meta, "版": PARSE_VERSION, **deal}


# 案件に載せる項目（届出書全体）。後ろの行は発行概要・会社概要の表のためのもの。
DEAL_KEYS = ("ASR", "決議日", "割当予定先", "払込金額の総額", "発行諸費用の概算額",
             "差引手取概算額", "発行諸費用率", "発行諸費用の内訳", "資金使途", "使途の単位",
             "希薄化率", "貸株", "貸株の相手", "貸株の内容", "複数回号")
INFO_KEYS = ("基準株価", "発行済株式総数", "議決権総数", "本店", "市場_届出書")

BIZ = re.compile(r"主たる事業|主な事業|主要な事業|主たる業務|事業を営|事業を行|事業を展開|小売業|製造|販売|開発|提供|運営|サービス|創薬")
BIZ_SKIP = re.compile(r"構成され|構成して|により構成|連結子会社[0-9]+社|事業年度|連結会計年度|以下に示す区分|セグメントの?区分|単一セグメント|"
                      r"位置付け|のとおりで|系統図|ご参照|省略して|特徴|撤退|目利き")


def business_line(text):
    """事業内容：有報「事業の内容」から、何をしている会社かを述べた文をそのまま1〜2文（要約はしない）。"""
    t = ms_parse.norm(text)
    t = re.sub(r"^\s*3\s*【事業の内容】", "", t.strip())
    t = re.sub(r"[(（](?:以下|注|※)[^()（）]*[)）]|[(（]※\d*[)）]|※\d+", "", re.sub(r"\s*\n\s*", " ", t))
    sents = [re.sub(r"^\s*(?:[(（]\d+[)）]|\d+[.)、])?\s*(?:事業の(?:概要|内容)|概要|事業について)?\s*", "", x) + "。"
             for x in re.split(r"。", t[:4000]) if x.strip()]
    # 見出しの語が文の頭に残ったもの（「美容ICT事業 美容ICT事業では、…」）は、くり返しを外す
    sents = [re.sub(r"^(\S{2,20})\s+(?=\1)", "", x) for x in sents]
    # 「当社グループは、当社及び連結子会社3社により構成されており、通販事業…を営んでおります」は後ろ半分を使う
    sents = [re.sub(r"^(当社グループ|当社|当企業集団)は、[^。]*?(?:構成され|構成し|からな)[^、。]*、(?=[^。]*(?:営|行|展開|事業と))", r"\1は、", x) for x in sents]
    good = [x for x in sents if BIZ.search(x) and not BIZ_SKIP.search(x) and 15 <= len(x) <= 300]

    def score(n, x):
        """当社を主語にして、前のほうで、何の事業かを言い切っている文ほど高い。"""
        if not re.match(r"(?:当社|当グループ|当企業集団|株式会社)", x) or re.match(r"当社[^は、]{0,12}(?:では|が)", x):
            return 0
        main = bool(re.search(r"主たる|主な(?:事業|業務)|主要な?事業|主力|を営|事業を展開|事業を行|ベンチャー|創薬企業|専門", x))
        does = bool(re.search(r"(?:行って|展開して|取り組んで|手がけて|手掛けて|提供して|販売して|運営して|営んで)(?:おり|い)|(?:企業|会社|カンパニー)です", x))
        return 2 + main * 2 + does + (3 if n < 4 else 1 if n < 9 else 0)
    best = max(((score(n, x), -n) for n, x in enumerate(sents) if x in good), default=(0, 0))
    if best[0] < 4:
        return None
    k = -best[1]
    out = sents[k]
    if len(out) < 90 and k + 1 < len(sents) and score(k + 1, sents[k + 1]) and sents[k + 1] in good and len(out) + len(sents[k + 1]) <= 230:
        out += sents[k + 1]
    return out.strip()


def business_names(text):
    """文を選べず、セグメントも無いときの最後の手段：事業の内容にくり返し出てくる「○○事業」の名前。"""
    t = ms_parse.norm(text)[:6000]
    names = re.findall(r"(?<![一-龥ァ-ヶーA-Za-z0-9&・])((?:[ァ-ヶー]+|[一-龥]+|[A-Za-z0-9&]+|・){1,6}事業)(?![者年所部等会体化法])", t)
    names = [x for x in names if 4 <= len(x) <= 18 and not re.search(r"^(?:当該|各|主|同|本|他|全|新規|報告|既存|関連)|連結|当社|主要|単一", x)]
    keep = [x for x in dict.fromkeys(names) if names.count(x) >= 2][:5]
    return "、".join(keep) if len(keep) >= 2 or (keep and len(keep[0]) >= 6) else None


def year_month(s):
    """沿革の日付を「2018年10月」にそろえる。昭和・平成は西暦に直す。"""
    if not s or re.search(r"[〜～~]", s):
        return None
    s = ms_parse.norm(s)
    m = re.search(r"(昭和|平成|大正|明治)\s*(\d+|元)年", s)
    if m:
        y = {"明治": 1867, "大正": 1911, "昭和": 1925, "平成": 1988}[m.group(1)] + (1 if m.group(2) == "元" else int(m.group(2)))
        s = s.replace(m.group(0), f"{y}年")
    m = re.search(r"(\d{4})年\s*(\d{1,2}月)?", s)
    return f"{m.group(1)}年{m.group(2) or ''}" if m else None


def ym_key(s):
    m = re.match(r"(\d{4})年(?:(\d+)月)?", s or "")
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def company_info(codes):
    """会社概要の材料。設立・上場日は有報の沿革、事業内容は有報の事業の内容、市場・業種はJPXの一覧から。"""
    info = {c: {} for c in codes}
    jpx = {}
    if os.path.exists(os.path.join(DATA, "jpx.json")):
        with open(os.path.join(DATA, "jpx.json"), encoding="utf-8") as f:
            jpx = json.load(f)
    csv.field_size_limit(10 ** 8)
    path = os.path.join(DATA, "business.csv")
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.reader(f):
                if r and r[0] in info and len(r) > 3:
                    info[r[0]]["事業内容"] = business_line(r[3])
                    info[r[0]]["事業名"] = business_names(r[3])
    # 事業の内容から文を選べなかったときは、有報のセグメント名を並べる
    path = os.path.join(DATA, "segments.csv")
    if os.path.exists(path):
        segs = {}
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.reader(f):
                if r and r[0] in info and len(r) > 3 and re.search(r"事業|業$|サービス", r[3]) and not re.search(r"計|調整", r[3]):
                    segs.setdefault(r[0], []).append(r[3].strip())
        for c, names in segs.items():
            if not info[c].get("事業内容"):
                info[c]["事業内容"] = "、".join(dict.fromkeys(names))
    for x in info.values():
        x["事業内容"] = x.get("事業内容") or x.get("事業名")
    # 届出書から株数を読めなかったときの代わり（直近の有報）
    path = os.path.join(DATA, "timeseries.csv")
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.reader(f):
                if r and r[0] in info and len(r) > 6 and r[5] in ("議決権の個数", "発行済株式数"):
                    old = info[r[0]].get("有報_" + r[5])
                    if not old or r[4] >= old[0]:
                        info[r[0]]["有報_" + r[5]] = (r[4], ms_parse.num(r[6]))
    for c, x in info.items():
        x["市場"] = (jpx.get(c) or {}).get("市場")
        x["業種"] = (jpx.get(c) or {}).get("業種")
        path = os.path.join(DATA, "history", f"{c}.json")
        rows = []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                rows = [r for r in json.load(f) if len(r) > 1]
        # 「株式会社○○（現連結子会社）が株式移転により当社を設立」を子会社の話と取り違えないよう、括弧の中は見ない
        rows = [(re.sub(r"\s+", "", r[0]), re.sub(r"[(（][^()（）]*[)）]", "", r[1])) for r in rows]
        sub = re.compile(r"子会社|関連会社|合弁")
        born = re.compile(r"設立|創業|創立")
        x["設立"] = next((d for d, t in rows if born.search(t) and not sub.search(t)),
                       next((d for d, t in rows if born.search(t)), None))
        # 期間でまとめられた行（2010年10月〜2026年5月）や市場変更の行しか無いときは、上場日が分からないので空欄にする
        hit = next(((d, t) for d, t in rows if re.search(r"上場|店頭(?:登録|公開|売買)|株式(?:を|の)?(?:店頭)?公開", t)
                    and not re.search(r"廃止|子会社|目指|準備|上場会社|上場企業", t)), None)
        x["上場日"] = year_month(hit[0]) if hit and not re.search(r"市場変更|指定替え|移行|区分の見直し", hit[1]) else None
        x["設立"] = year_month(x["設立"])
        # 上場より後の設立は、子会社や持株会社の設立を拾っている。沿革の最初の設立の行を見直す
        if x["上場日"] and ym_key(x["設立"]) > ym_key(x["上場日"]):
            x["設立"] = next((year_month(d) for d, t in rows if born.search(t)
                            and year_month(d) and ym_key(year_month(d)) <= ym_key(x["上場日"])), None)
    return info


def with_info(deals):
    """案件に、発行概要・会社概要の表で使う項目を足す。"""
    info = company_info({d["コード"] for d in deals})
    # 事業内容の短い要約（AIが有報の「事業の内容」から作り、手で保存したもの）。無い会社は有報の文をそのまま出す
    short, path = {}, os.path.join(DATA, "biz_short.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            short = json.load(f)
    for d in deals:
        x = info.get(d["コード"], {})
        d["会社"] = {k: x.get(k) for k in ("市場", "業種", "設立", "上場日", "事業内容")}
        d["会社"]["事業内容_短"] = short.get(d["コード"])
        d["会社"]["市場"] = d["会社"]["市場"] or d.pop("市場_届出書", None)
        d["会社"]["本店"] = d.pop("本店", None)
        d.pop("市場_届出書", None)
        for key, ts in (("発行済株式総数", "発行済株式数"), ("議決権総数", "議決権の個数")):
            if not d.get(key) and x.get("有報_" + ts):
                d[key], d[key + "_有報"] = x["有報_" + ts][1], True
    return deals


def merge_clauses(cur, orig):
    """訂正届出書は訂正箇所だけのことがある。条項が読めないときは、元の届出書の同じ回号のものを使う。"""
    raws = list(cur.get("条項の原文") or [])
    if cur is orig or not orig.get("回号"):
        return raws
    base = {x["回号"]: x.get("条項") or {} for x in orig["回号"]}
    taken = set()
    for x in cur.get("回号", []):
        c = x.get("条項") or {}
        for key, o in base.get(x["回号"], {}).items():
            if o.get("有無") in ("有", "一部") and (c.get(key) or {}).get("有無") in (None, "無", "要確認"):
                c[key] = o
                taken.add(key)
        x["条項"] = c
        for key in ("プット", "停止指定"):
            x[key] = (c.get(key) or {}).get("有無")
    return [r for r in raws if r["条項"] not in taken] + [r for r in orig.get("条項の原文") or [] if r["条項"] in taken]


def build(st):
    """書類ごとの記録を案件にまとめる。訂正届出書は元の届出書（parentDocID）にひも付け、
    回号の数字が読めていれば訂正後の値を使う（条件決定日の後に数字が確定する型があるため）。"""
    docs = {}
    for fn in sorted(os.listdir(DOC_DIR)) if os.path.isdir(DOC_DIR) else []:  # 並びを環境によらず同じにする
        with open(os.path.join(DOC_DIR, fn), encoding="utf-8") as f:
            j = json.load(f)
        docs[j["meta"]["docID"]] = j
    originals = {k: v for k, v in docs.items() if v["meta"]["docTypeCode"] == "030"}
    fixes = {}
    for k, v in docs.items():
        if v["meta"]["docTypeCode"] == "040":
            fixes.setdefault(v["meta"].get("parentDocID") or "", []).append(v)
    deals, raw = [], {}
    for k, o in originals.items():
        fx = sorted(fixes.get(k, []), key=lambda v: v["meta"]["submitDateTime"] or "")
        cur = o
        for v in fx:
            if v.get("回号"):
                cur = {**v, "meta": o["meta"]}
        raw[k] = merge_clauses(cur, o)
        # 訂正で省かれた文は元の届出書から補う（行使を求める条項の強さ・借株の貸し手）
        power = next((c.get("強さ") for t in o.get("回号") or [] for c in [(t.get("条項") or {}).get("行使指定") or {}] if c.get("強さ")), None)
        for t in cur.get("回号") or []:
            c = (t.get("条項") or {}).get("行使指定") or {}
            if c.get("有無") == "有" and c.get("強さ") in (None, "不明") and power:
                c["強さ"] = power
        sec = (o["meta"]["secCode"] or "")[:4]
        deals.append({
            "docID": k, "訂正": [v["meta"]["docID"] for v in fx],
            "提出日": (o["meta"]["submitDateTime"] or "")[:10], "コード": sec,
            "会社名": o["meta"]["filerName"],
            **{key: cur.get(key) for key in DEAL_KEYS},
            # 訂正届出書は訂正箇所だけのことがあるので、無ければ元の届出書の値を使う
            **{key: cur.get(key) or o.get(key) for key in INFO_KEYS},
            "回号": cur.get("回号", []),
        })
        d = deals[-1]
        if d["貸株"] == "有" and not d.get("貸株の相手"):
            d["貸株の相手"] = o.get("貸株の相手")
        # 届出書は決議した日に出す。提出日より後の日付は、条件決定日などを取り違えたもの
        if d["決議日"] and d["決議日"] > d["提出日"]:
            d["決議日"] = d["提出日"]
        # 条件決定日がある案件は、条件決定日の前日の株価を使う。訂正届出書で決まるまでは決議日の前日の株価（決定前）
        d["条件決定日"] = cur.get("条件決定日") or o.get("条件決定日")
        if d["条件決定日"] and d["条件決定日"] != "未定":
            d["基準株価"] = cur.get("基準株価")  # 読めなければ空欄。決議日の前日の株価で埋めない
        elif d["基準株価"] and d["基準株価"].get("日") and d["決議日"] and d["基準株価"]["日"] >= d["決議日"]:
            d["条件決定日"] = "後日"  # 「条件決定日」と呼ばないが、後日の取締役会で条件を決める型
    # 訂正届出書だけがあり、元の届出書を読めていないもの（期間の外など）も載せる
    seen = set(originals)
    for parent, fx in fixes.items():
        if parent in seen or not fx:
            continue
        v = max(fx, key=lambda x: x["meta"]["submitDateTime"] or "")  # 訂正が複数あれば最新のもの
        raw[v["meta"]["docID"]] = v.get("条項の原文") or []
        deals.append({
            "docID": v["meta"]["docID"], "訂正": [], "訂正のみ": True,
            "提出日": (v["meta"]["submitDateTime"] or "")[:10], "コード": (v["meta"]["secCode"] or "")[:4],
            "会社名": v["meta"]["filerName"],
            **{key: v.get(key) for key in DEAL_KEYS + INFO_KEYS}, "条件決定日": v.get("条件決定日"),
            "回号": v.get("回号", []),
        })
    deals.sort(key=lambda d: (d["決議日"] or d["提出日"] or ""), reverse=True)
    with_info(deals)
    gen = time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.gmtime(time.time() + 9 * 3600))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"generated": gen, "deals": deals}, f, ensure_ascii=False, separators=(",", ":"))
    with open(OUT_CLAUSES, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in raw.items() if v}, f, ensure_ascii=False, separators=(",", ":"))
    return len(deals)


def main():
    if not fetch2.API_KEY:
        raise SystemExit("EDINET_API_KEY が設定されていません。")
    os.makedirs(DOC_DIR, exist_ok=True)
    st = load_state()
    found = scan(st)
    # 読み取りの版が古いMSワラントの書類を先に読み直す
    stale = []
    for fn in sorted(os.listdir(DOC_DIR)):
        with open(os.path.join(DOC_DIR, fn), encoding="utf-8") as f:
            j = json.load(f)
        if j.get("版") != PARSE_VERSION and j.get("回号"):
            stale.append(j["meta"])
    if stale:
        log(f"■ MSワラント：読み取りの版が古い書類 {len(stale)}件を読み直す")
    found = stale + found
    log(f"■ MSワラント：未読の届出書・訂正届出書 {len(found)}件（今回 {min(len(found), MS_LIMIT)}件まで）")
    hit = 0
    for x in found[:MS_LIMIT]:
        try:
            j = read_doc(x)
        except Exception as e:  # 1件の読み取りの失敗で全体を止めない
            log(f"  {x['docID']} {x.get('filerName')}: 読み取りに失敗（{e}）")
            st["docs"][x["docID"]] = "fail"
            continue
        if j is None:
            log(f"  {x['docID']} {x.get('filerName')}: ZIPを取得できませんでした")
            continue
        if j is False:
            # 訂正届出書は訂正箇所だけのことが多く、読めなくても元の届出書がMSワラントならひも付けて残す
            if x.get("docTypeCode") == "040" and st["docs"].get(x.get("parentDocID") or "") == "ms":
                j = {"meta": {k: x.get(k) for k in ("docID", "docTypeCode", "parentDocID", "secCode", "filerName",
                                                     "docDescription", "submitDateTime", "edinetCode")}, "回号": []}
            else:
                st["docs"][x["docID"]] = "no"
                # 読み直した結果MSワラントでなかったものは、前の記録を消す
                old = os.path.join(DOC_DIR, f"{x['docID']}.json")
                if os.path.exists(old):
                    os.remove(old)
                continue
        with open(os.path.join(DOC_DIR, f"{x['docID']}.json"), "w", encoding="utf-8") as f:
            json.dump(j, f, ensure_ascii=False, separators=(",", ":"))
        st["docs"][x["docID"]] = "ms"
        hit += 1
        ms_tr = [t for t in j["回号"] if t["修正条項付"]]
        log(f"  {x['docID']} {x.get('secCode')} {x.get('filerName')} {x.get('docDescription')}: "
            f"回号{[t['回号'] for t in ms_tr]} 当初{[t['当初行使価額'] for t in ms_tr]} "
            f"下限{[t['下限行使価額'] for t in ms_tr]} 希薄化{j['希薄化率']}%")
    # 上限で読み残した日は、次回また一覧から拾えるように「見た日」から外す
    if len(found) > MS_LIMIT:
        rest = {x["submitDateTime"][:10] for x in found[MS_LIMIT:] if x.get("submitDateTime")}
        for d in rest:
            st["days"].pop(d, None)
    save_state(st)
    n = build(st)
    log(f"■ MSワラント：今回 {hit}件を追加 / 一覧 {n}件")


if __name__ == "__main__":
    main()
