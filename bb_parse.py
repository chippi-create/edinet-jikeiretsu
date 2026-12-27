"""
bb_parse.py — 自己株式の取得（自社株買い）のお知らせを読む

お知らせの決まった言い回しから、枠（取得し得る株式の総数・取得価額の総額・取得期間・取得方法）、
累計の実績、変更前と変更後、消却の予定を拾う。数字はAIに読ませない。拾えなければ None。
"""
import calendar
import re

from po_parse import norm

D = r"(\d{4})年(\d{1,2})月(\d{1,2})日(?:\([^()]{1,6}\))?"
D2 = r"(?:(\d{4})年|(同年|翌年))?(\d{1,2})月(\d{1,2})日"
N = r"(\d[\d,.兆億万千百十]*)"
SH = N + r"(?:株|口)"
YEN = r"(?:金)?" + N + r"円"
KABU = r"(?:株式|投資口)"
WHAT = KABU + r"の?(?:総数|数|総口数|口数)"
# 枠の株数の見出し。「取得した株式の総数」（実績）は含めない
LIMIT = r"(?:取得(?:し得る|しうる|する|できる|することができる|することのできる|予定)|買付け?る|買付予定|買い付ける)(?:当社|自己)?(?:普通)?" + WHAT
DONE = r"(?:取得し?た|買い?付け?た|取得済み?)(?:当社|自己)?(?:普通)?" + KABU + r"の?(?:総数|数|総口数|口数|累計総数|累計|総額(?=[\d,]+株))|(?:取得|買付)" + WHAT
SUM = r"(?:(?<!1株当たりの)(?<!1株あたりの)取得(?:した)?(?:" + KABU + r"の)?(?:価[額格]|金額)の?(?:総額|累計(?:総額)?|合計(?:額)?)?|取得総額|買付け?(?:価[額格]の?)?総額|取得(?:し得る|しうる|する|した)" + KABU + r"の総額|取得に要した(?:金額|費用)(?:の総額)?)"
MEET = r"(?:(?:本|当)投資法人)?(?:取締役会|役員会|株主総会|書面決議|みなし決議)"
RANGE = D + r"[^\d]{0,14}?(?:から|より|~|-|ー|―|–|—|至)[^\d]{0,8}?" + D2


def jnum(s):
    """「1億4千3十万」「2億3,000万」「210百万」「1,500」を数に。"""
    s = s.rstrip(".,").replace(",", "")
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return int(round(float(s)))
    tot = 0
    for u, k in (("兆", 10**12), ("億", 10**8), ("万", 10**4), ("", 1)):
        if u:
            if u not in s:
                continue
            a, s = s.split(u, 1)
        else:
            a = s
        if not a:
            continue
        v = 0
        for m in re.finditer(r"(\d+(?:\.\d+)?)?(千|百|十)?", a):
            if m.group(0):
                v += float(m.group(1) or 1) * {None: 1, "千": 1000, "百": 100, "十": 10}[m.group(2)]
        tot += v * k
    return int(round(tot))


def ymd(m, i=1):
    return f"{m.group(i)}-{int(m.group(i + 1)):02d}-{int(m.group(i + 2)):02d}"


def flat(raw):
    # 注の番号（※1・*1・上付き数字）を先に落とす。残すと「※1 322,400株」が1322400株になる
    raw = re.sub(r"[※*＊][ \t]*[0-9０-９](?![0-9０-９]|[ \t]*[.．、:：)）])|[⁰¹²³⁴-⁹]", "", raw)
    t = norm(raw)
    t = re.sub(r"\n\s*[-―ー—]?\s*\d{1,2}\s*[-―ー—]?\s*(?=\n)", "\n", t)  # ページ番号だけの行
    t = re.sub(r"\s+", "", t)
    t = t.replace("〜", "~").replace("∼", "~").replace("⾃", "自").replace("−", "-").replace("(予定)", "")
    t = re.sub(r"(\d{4})年(\d{1,2})月末日?(?!\d)", lambda m: f"{m.group(1)}年{m.group(2)}月{calendar.monthrange(int(m.group(1)), int(m.group(2)))[1]}日" if 1 <= int(m.group(2)) <= 12 else m.group(0), t)
    t = re.sub(r"(?<=総数|期間|総額|割合)\(注\d*\)", "", t)
    return t


def kind_of(title):
    if re.match(r"自己株式の公開買付け?の?開始", title):
        return "買付"  # 枠は先に決議していて、公開買付けを始めたというお知らせ
    t = re.sub(r"\s", "", title).replace("定款の一部変更", "")
    if re.search(r"一部訂正|^[(（]訂正", t):
        return "訂正"
    if re.search(r"(?:取得|買付け?)[^」]{0,12}(?:中止|撤回|取りやめ|取止め)", t):
        return "中止"
    if re.search(r"^[(（]開示事項の経過", t) and re.search(r"事項の決定", t):
        return "期間確定"  # 売出しに合わせた取得で、売出価格が決まって取得期間が確定したお知らせ
    if re.search(r"事項の?(?:一部)?変更|取得[^、]{0,20}変更|一部変更|買付け?[^、]{0,30}変更", t) and not re.search(r"異動日の変更", t):
        return "変更"
    if re.search(r"取得(?:の)?(?:状況|結果)?(?:の|を)?(?:終了|完了)|状況(?:及び|および|並びに|ならびに)終了", t):
        return "終了"
    if re.search(r"取得状況|取得の状況|進捗|取得結果|買付け?の?結果", t):
        return "状況"
    if re.search(r"消却", t) and not re.search(r"取得", t):
        return "消却"
    if re.search(r"立会外|立会市場|市場買付", t) and not re.search(r"取得(?:及び|および|並びに|に係る|と)", t):
        return "買付"
    return "決議"


def to_range(m):
    y, a, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
    c, d = int(m.group(6)), int(m.group(7))
    y2 = int(m.group(4)) if m.group(4) else y + 1 if m.group(5) == "翌年" or (c, d) < (a, b) else y
    return f"{y}-{a:02d}-{b:02d}", f"{y2}-{c:02d}-{d:02d}"


def period(s):
    """取得期間の開始と終了。"""
    # 「取得期間 本売出しに係る売出価格等決定日（…のいずれかの日）に応じて定まる…から2027年1月29日まで」は初日が未定
    m = re.search(r"取得期間[^\d]{4,30}(.{0,330}?)から" + D + r"まで", s)
    if m and re.search(r"いずれかの日", m.group(1)):
        return None, ymd(m, 2)
    m = re.search(r"(?:取得(?:する|し得る)?(?:予定)?期間|取得する期間|取得の期間|取得の日程|取得した期間|買付け?等?の?期間|\(\d\)期間|取得日)[^\d]{0,24}?(?:\*\d)?" + RANGE, s)
    if m:
        return to_range(m)
    m = re.search(r"(?:取得(?:予定)?日|買付予定日|取得(?:予定)?期間|取得する日|取得完了日)[^\d]{0,14}" + D, s)
    if not m:
        return None, None
    # 「11月12日から、以下のいずれか早い方の日まで(1)2027年1月29日」は、書かれた日付を終わりとみる。無ければ終わりは不明
    if re.match(r"(?:から|より|~)", s[m.end():m.end() + 2]):
        e = re.search(D, s[m.end():m.end() + 60])
        return ymd(m), ymd(e) if e and ymd(e) > ymd(m) else None
    return ymd(m), ymd(m)


def method(s):
    out = []
    for name, p in (("公開買付け", r"公開買付"),
                    ("ToSTNeT-3", r"ToSTNeT-?3|(?:立会外買付|立会買付|立会外自己株式取得)取引|N-NET"),
                    ("ToSTNeT-2", r"ToSTNeT-?2|終値取引"),
                    ("市場買付け", r"市場(?:における|での|において)?(?:の)?(?:市場)?(?:買付|買い付|取引による買)|取引所における(?:買付|取引)|一任|委託契約|信託方式"),
                    ("相対取引", r"相対|特定の株主")):
        if re.search(p, s, re.I):
            # 「ToSTNeT-3による市場買付け」だけなら、立会市場での買付けは数えない
            if name == "市場買付け" and "ToSTNeT-3" in out and not re.search(r"含む|及び|および|または|又は|並びに|一任|委託契約|立会市場|2市場|\(2\)", s):
                continue
            out.append(name)
    return "・".join(out) or None


def how(s):
    """取得方法の欄（次の番号の見出しまで）。"""
    m = re.search(r"(?:取得|買付)の?方法[:：]?(.{0,170})", s)
    if not m:
        return None
    b = re.split(r"\(\d\)(?!市場|自己株式立会|取引一任)|\(注|\(参考|\(ご参考|<|なお|以上|\d\.(?!\d)|取得期間", m.group(1))[0]
    return method(b or m.group(1)[:60])


def limits(t):
    """枠（株数・割合・総額・期間・方法）を、書かれている順にすべて。"""
    ms = [m for m in re.finditer(LIMIT + r"(?:及び割合)?[^\d]{0,30}?" + SH, t)
          if not re.search(r"発行済|消却|取得した", m.group(0))]
    # 「取得株式の総数 100,000株（上限）」「取得した株式の総数75,000株（上限）」（見出しの書き誤り）
    ms += [m for m in re.finditer(r"(?:取得し?た?)" + WHAT + r"[^\d]{0,12}?" + SH + r"(?=\(上限\)|を上限)", t)]
    ms.sort(key=lambda m: m.start())
    out = []
    for i, m in enumerate(ms):
        end = min(ms[i + 1].start() if i + 1 < len(ms) else len(t), m.start() + 900)
        s = t[m.start():end]
        cut = re.search(DONE + r"[^\d]{0,24}?\d|累計", s[len(m.group(0)):])
        if cut:
            s = s[:len(m.group(0)) + cut.start()]
        x = {"株数": jnum(m.group(1)), "at": m.start()}
        r = re.search(r"(?:割合|比率)[^\d]{0,12}(\d+(?:\.\d+)?)%", s[:220])
        x["割合"] = float(r.group(1)) if r else None
        y = re.search(SUM + r"[^\d]{0,24}?" + YEN, s) or re.search(SUM + r"[^\d]{0,24}?" + YEN + r"(?:\(上限\)|を上限)", t[max(0, m.start() - 110):m.start()])
        x["総額"] = jnum(y.group(1)) if y else None
        x["開始"], x["終了"] = period(s)
        x["方法"] = how(s)
        out.append(x)
    return out


def dones(t, lim):
    """実績（株数・金額）を、書かれている順にすべて。枠の欄は除く。"""
    out = []
    for m in re.finditer(r"(?:" + DONE + r")[^\d]{0,24}?" + SH, t):
        if any(x["at"] == m.start() for x in lim) or re.match(r"\(上限\)|を上限", t[m.end():m.end() + 6]):
            continue
        y = re.search(SUM + r"[^\d]{0,24}?" + YEN, t[m.end():m.end() + 260]) or re.search(SUM + r"[^\d]{0,24}?" + YEN, t[max(0, m.start() - 80):m.start()])
        n, v = jnum(m.group(1)), jnum(y.group(1)) if y else None
        # 「取得価額 428円」と1株の値段だけが書かれているもの（市進HD）
        if n and v and n >= 100 and v < n:
            v = v * n
        out.append({"株数": n, "金額": v, "at": m.start()})
    return out


def changes(t):
    """変更前と変更後の枠。片方しか書かれていない項目（変更なし）は同じ値。"""
    i = t.find("変更前")
    if i < 0:
        return None
    # 「＜変更前＞（枠の全部）＜変更後＞（枠の全部）」と縦に並べて書くもの
    j = t.find("変更後", i)
    if j > 0:
        a, b = limits(t[i:j]), limits(t[j:j + 900])
        if a and b and a[0]["総額"] and b[0]["総額"]:
            keep = ("株数", "割合", "総額", "開始", "終了")
            return [{k: x[k] for k in keep if x[k] is not None} for x in (a[0], b[0])]
    s = t[i:i + 1500]
    out = [{}, {}]

    def put(k, v):
        if v:
            out[0][k], out[1][k] = v[0], v[1] if len(v) > 1 else v[0]
    a = re.search(LIMIT, s)
    b = re.search(SUM + r"[^\d]{0,24}?" + YEN, s)
    if a and (not b or b.start() > a.start()):
        seg = s[a.start():b.start() if b else a.start() + 260]
        put("株数", [jnum(x) for x in re.findall(SH + r"(?=\(上限\)|を上限)", seg)][:2])
        put("割合", [float(x) for x in re.findall(r"割合[^\d]{0,12}(\d+(?:\.\d+)?)%", seg)][:2])
    if b:
        put("総額", [jnum(x) for x in re.findall(YEN + r"(?=\(上限\)|を上限)", s[b.start():b.start() + 120])][:2])
    p = re.search(r"(?:取得|買付け?等?の?)(?:する)?期間", s)
    if p:
        r = [to_range(m) for m in re.finditer(RANGE, s[p.start():p.start() + 260])][:2]
        put("開始", [x[0] for x in r])
        put("終了", [x[1] for x in r])
    return out if out[0] else None


REASON = (("株主還元", r"還元"), ("資本効率の向上", r"資本効率|ROE|資本コスト|PBR"),
          ("機動的な資本政策", r"機動的"), ("株式報酬などに使う", r"(?:株式報酬|譲渡制限付株式|ストック・?オプション|インセンティブ)[^。]{0,40}(?:充当|交付|活用|備え|使用|ため)"),
          ("大株主の売却への対応", r"売却(?:する)?(?:の|に関する)?(?:意向|打診|検討|予定)|需給|政策保有"))


def parse(raw, title):
    t = flat(raw)
    d = {"種別": kind_of(title), "読めず": len(t) < 120 or not re.search(r"取得|株式|投資口", t)}
    d["取得期間"] = None
    if d["種別"] == "期間確定":
        m = re.search(r"取得期間" + RANGE, t)
        d["取得期間"] = to_range(m) if m else None
    m = re.search(D, t)
    d["お知らせ日"] = ymd(m) if m else None
    d["決議日候補"] = sorted(set(
        [ymd(m) for m in re.finditer(D + r"(?:付け?|に|の)?(?:で)?(?:\)|で)?(?:開催)?(?:の|した|された|いたしました)?(?:当社)?(?:の)?(?:臨時|定時)?" + MEET, t)]
        + [ymd(m) for m in re.finditer(MEET + r"(?:決議日?)?\(" + D, t)]
        + [ymd(m) for m in re.finditer(D + r"(?:に|付け?(?:け)?(?:で|の)?|付「[^」]{0,80}」(?:にて|で|において)?)(?:公表|お知らせ|開示)", t)]))
    # 「2026年5月14日および2026年11月12日開催の取締役会」…途中で枠を変えたもの。前の日付が元の決議日
    ch = [(ymd(m), ymd(m, 4)) for m in re.finditer(D + r"(?:付け?|の|開催の?)?(?:当社)?(?:取締役会)?(?:で?の?決議(?:内容)?)?(?:及び|および|並びに|、)" + D + r"(?:付け?|に|の)?(?:開催)?(?:の|した)?(?:当社)?(?:臨時|定時)?" + MEET, t)]
    ch = [x for x in ch if x[0] < x[1]]
    d["途中変更日"] = ch[0][1] if ch and d["種別"] in ("状況", "終了", "消却") else None
    # 「自己株式の取得に関する決議内容（2026年8月28日公表分）」「決議内容（2026年11月13日）」
    ref = [ymd(m) for m in re.finditer(r"決議(?:した)?(?:の)?(?:内容|事項)?\((?:変更後)?(\d{4})年(\d{1,2})月(\d{1,2})日?[^()\d]{0,24}\)", t)]
    d["決議日候補"] = sorted(set(d["決議日候補"]) | {x[0] for x in ch} | set(ref))
    L = limits(t)
    # 公開買付けの結果・変更のお知らせは、枠を「買付予定数」で書く
    if not L and "公開買付" in t:
        m = re.search(r"買付予定数[^\d]{0,40}" + SH, t)
        y = re.search(r"買付代金[^\d]{0,3}" + YEN, t)
        if m:
            s, e = period(t)
            L = [{"株数": jnum(m.group(1)), "割合": None, "総額": jnum(y.group(1)) if y else None, "開始": s, "終了": e, "方法": "公開買付け", "at": -1}]
    # 公開買付けの決議は、枠の期間を注に書く（買付け等の期間とは別）
    m = re.search(r"取得することができる期間は、?" + RANGE, t)
    if m and d["種別"] == "決議":
        for x in L:
            x["開始"], x["終了"] = to_range(m)
    # 効力の生じた株式分割で上限の株数が調整されたもの
    m = re.search(D + r"を効力発生日.{0,120}?調整され[^\d]{0,4}" + SH + r"\(上限\)", t)
    if m and d["お知らせ日"] and ymd(m) <= d["お知らせ日"]:
        for x in L:
            x["株数"] = jnum(m.group(4))
    # 前の枠を中止して新しい枠を決めるお知らせ（山九）
    if d["種別"] == "中止" and re.search(r"新規の?自己株|新たな自己株", title) and len(L) > 1:
        d["新しい枠"] = {k: v for k, v in L[-1].items() if k != "at"}
        L = L[:1]
    d["枠"] = [{k: v for k, v in x.items() if k != "at"} for x in L]
    d["変更"] = changes(t) if d["種別"] == "変更" else None
    if d["変更"] and re.search(r"新たな", title):
        i = t.find("新たな自己株式取得に係る事項の内容")
        d["新しい枠"] = next(({k: v for k, v in x.items() if k != "at"} for x in L if 0 < i < x["at"]), None)
    dn = dones(t, L)
    # 終わった取得の実績を「取得する株式の総数」の見出しで書き、後ろに決議の内容（上限）を並べるもの（シイエム・シイ）
    if d["種別"] == "終了" and not dn and len(L) > 1 and re.search(r"取得(?:完了)?日", t) and not re.match(r"[^)]{0,40}上限", t[L[0]["at"]:L[0]["at"] + 40]):
        dn = [{"株数": L[0]["株数"], "金額": L[0]["総額"], "at": L[0]["at"]}]
        d["枠"] = d["枠"][1:]
    d["今回"] = {k: dn[0][k] for k in ("株数", "金額")} if dn else None
    # 累計は「累計」の見出しの後にあるもの。無ければ、2つ以上書かれたうちの最も多いもの
    # 「2027年2月期に取得した累計」（年度の合計）は、この枠の累計ではない
    dn = [x for x in dn if not re.search(r"月期(?:中)?に取得し?た", t[max(0, x["at"] - 90):x["at"]])]
    c = [x for x in dn if re.search(r"累計|進捗状況|決議に基づ", t[max(0, x["at"] - 170):x["at"]]) and x is not dn[0]] or (dn[1:] if len(dn) > 1 else [])
    c = max(c, key=lambda x: x["株数"]) if c else None
    if not c and len(dn) == 1 and re.search(r"累計", t[max(0, dn[0]["at"] - 60):dn[0]["at"]]):
        c = dn[0]
    d["累計"] = {k: c[k] for k in ("株数", "金額")} if c and c["株数"] >= dn[0]["株数"] else None
    # 今回分の取得期間が枠の初日から始まっていれば、今回分がそのまま累計
    if dn and not d["累計"]:
        p = period(t[max(0, dn[0]["at"] - 90):dn[0]["at"] + 260])
        d["今回の初日"] = p[0]
        if p[0] and any(x["開始"] == p[0] for x in L):
            d["累計"] = d["今回"]
    d["終わり"] = d["種別"] == "終了" or bool(re.search(r"取得(?:は|を)、?(?:すべて|全て)?(?:終了|完了)(?:いた)?し", t)) and d["種別"] == "状況"
    # この開示で行った買付けの日（立会外の1日の買付け、公開買付け）
    d["取得日"] = None
    if d["種別"] in ("決議", "買付"):
        m = re.search(D + r"(?:の)?(?:午前[89]時\d*分?|午前[89]:\d\d)", t)
        d["取得日"] = ymd(m) if m else None
    elif dn:
        m = re.search(r"取得(?:完了)?日[^\d]{0,6}" + D, t[dn[0]["at"]:dn[0]["at"] + 300])
        d["取得日"] = ymd(m) if m else None
    if not any(x["方法"] for x in d["枠"]) or d["取得日"]:
        d["方法_本文"] = how(t) or (method(title) if re.search(r"ToSTNeT|立会外|公開買付|特定の株主", title.translate(str.maketrans("ＴｏＳＮｅ－３", "ToSNe-3"))) else None)
    # 累計がいつ時点か
    m = re.search(r"累計[^。]{0,16}?\(?" + D + r"(?:\)?時点|現在|まで)", t) or re.search(D + r"(?:まで|現在|時点)[^。]{0,40}(?:累計|進捗)", t)
    d["時点"] = ymd(m) if m else None
    # 株式分割で枠の株数を直した旨
    d["分割"] = bool(re.search(r"株式分割(?:後の|を(?:考慮|反映|実施|行))", t))
    # 訂正後の枠
    m = re.search(r"訂正後[^\d]{0,3}(?:.{0,60}?)" + SH + r"\(上限\)(?:\([^%]{0,60}?(\d+(?:\.\d+)?)%)?", t)
    d["訂正後"] = {"株数": jnum(m.group(1)), "割合": float(m.group(2)) if m.group(2) else None} if d["種別"] == "訂正" and m else None
    m = re.search(r"訂正後.{0,30}?取得期間" + RANGE, t)
    d["訂正後期間"] = to_range(m) if d["種別"] == "訂正" and m else None
    m = re.search(r"消却(?:する|予定|した)(?:当社)?(?:普通)?" + WHAT + r"[^\d。]{0,20}?" + SH, t)
    d["消却株数"] = jnum(m.group(1)) if m else None
    m = re.search(r"消却(?:の)?(?:実施|効力発生)?(?:予定)?日[^\d。]{0,8}" + D, t)
    d["消却日"] = ymd(m) if m else None
    d["消却"] = "消却" in title or bool(d["消却日"]) or bool(re.search(r"(?:全て|すべて|全部|全数|全株(?:式)?)[^。]{0,30}消却(?:する|を)|までに消却する予定", t))
    d["消却済"] = bool(re.search(r"消却(?:の)?(?:実施)?完了", title))
    m = re.search(r"理由(.{0,600})", t)
    d["理由"] = [n for n, p in REASON if m and re.search(p, m.group(1))] if d["種別"] in ("決議", "変更", "買付", "期間確定") else []
    return d
