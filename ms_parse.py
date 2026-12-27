#!/usr/bin/env python3
"""
ms_parse.py — 有価証券届出書の本文から、MSワラント（行使価額修正条項付新株予約権）の項目を読む

数字はAIに読ませず、届出書の決まった言い回しから拾う。拾えなかった項目は空欄（None）にし、
推測で埋めない。1つの届出書に第◯回・第◯回と複数の回号があるときは回号ごとに読む
（固定価額の回号や転換社債も同じ届出書に入ることがある。アンジェス2026-08）。

入力は ms_probe.to_text と同じ形の文字列（表のセルは「｜」で区切る）。
"""
import re
from datetime import date
import unicodedata


def norm(t):
    """全角数字・記号をならし、空行をつめる。「｜」はそのまま残す。"""
    t = unicodedata.normalize("NFKC", t or "").replace("｜", "\u0001")
    t = t.replace("|", "\u0001").replace("\u0001", "｜")
    t = re.sub(r"[ \t]*\n[\s\n]*", "\n", t)
    # 和暦（令和）は西暦に直す（アイビー化粧品は「令和8年8月5日」）
    t = re.sub(r"令和\s*(\d+|元)\s*年", lambda m: f"{2018 + (1 if m.group(1) == '元' else int(m.group(1)))}年", t)
    return t


def num(s):
    if s is None:
        return None
    s = str(s).replace(",", "").strip()
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return None


DATE = r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日"


def ymd(m, i=1):
    return f"{m.group(i)}-{int(m.group(i + 1)):02d}-{int(m.group(i + 2)):02d}"


def first(pattern, text, group=1, flags=0):
    m = re.search(pattern, text, flags)
    return m.group(group) if m else None


def earliest(patterns, text):
    """いくつかの書き方のうち、本文で最も前に出てくるものの値。
    書き方ごとに優先順を付けると、注記の中の別の回号の説明を先に拾ってしまう（シンバイオ第70回）。"""
    best = None
    for p in patterns:
        m = re.search(p, text)
        if m and (best is None or m.start() < best.start()):
            best = m
    return best.group(1) if best else None


def cell_after(label, text, span=1500):
    """「label｜値｜」の値。表のセルが複数に割れていても、次の「｜」までを返す。"""
    m = re.search(re.escape(label) + r"\s*｜\s*", text)
    if not m:
        return None
    rest = text[m.end():m.end() + span]
    return rest.split("｜", 1)[0].strip()


# ---- 回号ごとの区切り --------------------------------------------------------

TRANCHE = re.compile(r"\n\s*\d+\s*【新規発行(新株予約権証券|新株予約権付社債)[^】]*?第\s*(\d+)\s*回[^】]*】")
DEAL_END = re.compile(r"【新規発行による手取金の使途】|【新規発行による手取金の額】")


def tranches(text):
    """[(回号, 種類, 本文)]。種類は「新株予約権」か「新株予約権付社債」。"""
    heads = list(TRANCHE.finditer(text))
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        e2 = DEAL_END.search(text, m.end())
        if e2 and e2.start() < end:
            end = e2.start()
        kind = "新株予約権付社債" if m.group(1) == "新株予約権付社債" else "新株予約権"
        out.append((int(m.group(2)), kind, text[m.start():end]))
    return out


# ---- 回号の項目 --------------------------------------------------------------

def fraction_rule(s):
    """「0.1円未満の端数を切り上げ」→ "0.1円未満切り上げ"。"""
    m = re.search(r"(\d+(?:\.\d+)?円|\d+銭)未満の端数[^。]{0,25}?(切り?上げ|切り?捨て|四捨五入)", s)
    if not m:
        return None
    how = {"切上げ": "切り上げ", "切捨て": "切り捨て"}.get(m.group(2), m.group(2))
    return f"{m.group(1)}未満{how}"


def parse_tranche(no, kind, s):
    r = {"回号": no, "種類": kind}
    r["修正条項付"] = bool(re.search(r"(?:行使|転換)価額の修正基準|(?:行使|転換)価額の修正頻度|修正日価額", s))
    r["発行数_個"] = num(first(r"発行数\s*｜\s*([\d,]+)\s*個", s))
    r["1個当たり株数"] = num(first(r"新株予約権\s*1\s*個(?:当たり|につき)[^0-9｜]{0,20}?([\d,]+)\s*株", s))
    r["潜在株式数"] = num(first(r"(?:株式の種類及び総数は|総数は)[^。]{0,60}?([\d,]+)\s*株", s))
    if r["潜在株式数"] is None and r["発行数_個"] and r["1個当たり株数"]:
        r["潜在株式数"] = r["発行数_個"] * r["1個当たり株数"]
    r["払込金額_新株予約権"] = num(first(r"発行価額の総額\s*｜\s*([\d,]+)\s*円", s))
    if r["払込金額_新株予約権"] is None and kind == "新株予約権付社債":
        r["払込金額_新株予約権"] = num(first(r"発行価額の総額\s*(?:[(（]円[)）])?\s*｜[\s｜]*金?\s*([\d,]+)\s*円?", s))
    r["発行日"] = issue_date(s)
    price = cell_after("発行価格", s) or ""
    r["評価額_1株当たり"] = num(first(r"1\s*株(?:当たり|につき)\s*([\d,]+(?:\.\d+)?)\s*円", price))
    r["評価額_1個当たり"] = num(first(r"^(?:新株予約権\s*1\s*個につき)?\s*([\d,]+(?:\.\d+)?)\s*円", price))

    # 当初行使価額。「行使価額」という。)は、当初50.0円とする。下限の「当初25.0円」と取り違えない。
    # 書き方：「行使価額」という。)は、当初50.0円／といいます。)は、当初1,215円／当初、金63円／
    # 当初行使価額である72円／（MSCB）「転換価額」という。)は、当初、500円
    r["当初行使価額"] = num(earliest([
        r"「(?:行使|転換)価額」と(?:いう|いいます)。?[)）]?(?:は|を)?、?\s*当初\s*、?\s*金?\s*([\d,]+(?:\.\d+)?)\s*円",
        r"当初(?:行使|転換)価額(?:は|である)、?\s*(?:1株(?:当たり|につき))?\s*金?\s*([\d,]+(?:\.\d+)?)\s*円",
        r"「(?:行使|転換)価額」と(?:いう|いいます)。?[)）]?は、?\s*金?\s*([\d,]+(?:\.\d+)?)\s*円とする[(（][^)）]{0,30}「当初(?:行使|転換)価額」",
        r"(?<!下限)(?:行使|転換)価額は、?\s*当初\s*、?\s*金?\s*([\d,]+(?:\.\d+)?)\s*円"], s))
    if r["当初行使価額"] is None:
        # 「(以下「行使価額」という。)は、866円とする」「371(当該行使価額を…」「出資される財産の価額は、当初101円とする」
        r["当初行使価額"] = num(earliest([
            r"「(?:行使|転換)価額」と(?:いう|いいます)。?[)）]?は、?\s*(?:当初)?\s*、?\s*金?\s*([\d,]+(?:\.\d+)?)\s*(?:円|[(（]当該)",
            r"「(?:行使|転換)価額」と(?:いう|いいます)。?[)）]は、?\s*当初\s*、?\s*金?\s*([\d,]+(?:\.\d+)?)\s*円",
            r"1株(?:あたり|当たり)の出資される財産の価額は、?\s*(?:当初)?\s*、?\s*金?\s*([\d,]+(?:\.\d+)?)\s*円"], s))

    # 行使価額の修正：修正の基準（何％か）・頻度・端数
    mod = ""
    m = re.search(r"(?:行使|転換)価額の修正(?!頻度)", s)
    if m:
        mod = s[m.start():m.start() + 2500]
    r["修正_基準価格の何%"] = num(first(r"(\d+(?:\.\d+)?)\s*%\s*に相当する金額", mod))
    m = re.search(r"(?:行使|転換)価額の修正頻度[\s｜]*([^｜\n。]{1,80})", s)
    r["修正頻度"] = m.group(1).strip() if m else None
    r["修正の型"] = None
    if r["修正条項付"]:
        m6 = re.search(r"(\d+)\s*(?:か|ヶ|ケ|カ)月(?:ごと|毎)", mod)
        freq = r["修正頻度"] or ""
        # 修正頻度の欄の書き方を先に見る。注記に別の型の説明が出てくることがあるので、本文全体では決めない。
        r["修正の型"] = ("毎取引日" if re.search(r"1\s*取引日が経過する(?:毎|ごと)|毎取引日", freq + mod[:600])
                       else f"{m6.group(1)}か月ごと" if m6
                       else "行使の都度" if re.search(r"都度", freq)
                       else "会社の選択で修正" if re.search(r"修正選択決議|当社取締役会の決議により[^。]{0,40}修正", mod)
                       else "行使の都度" if re.search(r"行使請求の効力発生日|行使請求に係る通知|修正日」と", mod)
                       else None)
        # 会社の選択で修正する型でも、修正頻度の欄は「都度」と書かれることがある（直前の修正から6か月以上など）
        if r["修正の型"] == "行使の都度" and re.search(r"修正選択決議|当社取締役会の決議により[^。]{0,60}修正", mod):
            r["修正の型"] = "会社の選択で修正（行使の都度）"
    r["修正時の端数処理"] = fraction_rule(mod)

    # 上限・下限
    r["上限行使価額"] = "なし" if re.search(r"行使価額の上限\s*[:：]?\s*(?:なし|該当事項なし|ありません)", s) else \
        num(first(r"上限行使価額[^。\n]{0,20}?(?:は|:|：)\s*、?\s*(?:当初)?\s*([\d,]+(?:\.\d+)?)\s*円", s))
    r["下限行使価額"] = num(earliest([r"(?:行使|転換)価額の下限\s*[:：]\s*(?:当初)?\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"(?:行使|転換)価額の下限は、?\s*(?:当初)?\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"([\d,]+(?:\.\d+)?)\s*円\s*[(（](?:[^()（）]{0,80}[)）]\s*[(（])?以下[^)）]{0,80}?「下限(?:行使|転換)価額」",
                                     r"(?:行使|転換)価額の下限[\s｜]*当初\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"下限(?:行使|転換)価額は、[\s\S]{0,120}?に相当する\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"「下限(?:行使|転換)価額」とは、?\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"「下限(?:行使|転換)価額」という。?[)）]?は、?\s*当初\s*、?\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"下限(?:行使|転換)価額[^。\n]{0,30}?(?:は|:|：)\s*、?\s*(?:当初)?\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"(?:行使|転換)価額の下限[(（]以下[^)）]{0,80}[)）]は、?\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"(?:行使|転換)価額の下限[(（]以下[\s\S]{0,120}?「下限(?:行使|転換)価額」と(?:いう|いいます)。?[)）]は、?\s*([\d,]+(?:\.\d+)?)\s*円",
                                     r"(?:行使|転換)価額の下限[\s｜]*(?:行使|転換)価額は\s*([\d,]+(?:\.\d+)?)\s*円[^。]{0,120}?下回らない"], s))
    # 下限行使価額が当初行使価額を上回ることは無い。上回るなら別の金額（資金調達額の下限など）を拾っている。
    if r["下限行使価額"] is not None and r["当初行使価額"] is not None and r["下限行使価額"] > r["当初行使価額"]:
        r["下限行使価額"] = None
    if r["下限行使価額"] is not None and r["下限行使価額"] >= 1e6:
        r["下限行使価額"] = None
    r["下限_基準価格の何%"] = num(first(r"下限行使価額[^。]{0,160}?(\d+(?:\.\d+)?)\s*%\s*(?:に相当する|を乗じた)", s)
                              or first(r"行使価額の下限[^。]{0,160}?(\d+(?:\.\d+)?)\s*%\s*(?:に相当する|を乗じた)", s))
    # 下限行使価額そのものを後から修正（変更・引下げ）できるか。調整（株式分割など）とは別。
    r["下限行使価額の修正"] = "有" if re.search(
        r"下限行使価額を(?:修正|変更|引き?下げ)|下限行使価額の(?:修正|変更|引下げ|引き下げ)(?!.{0,5}調整)", s) else "無"

    # 行使期間
    per = cell_after("新株予約権の行使期間", s) or ""
    m = re.search(DATE + r"[\s\S]{0,40}?から[\s\S]{0,40}?" + DATE, per)
    r["行使開始日"], r["行使終了日"] = (ymd(m, 1), ymd(m, 4)) if m else (None, None)
    if not m:
        # 「割当日の翌銀行営業日(当日を含む。)から2028年10月5日まで」のように始まりが日付でない書き方
        m = re.search(r"((?:割当日|払込期日|発行日)(?:の翌[^(（から]{0,12})?)(?:[(（][^)）]*[)）])?\s*から[\s\S]{0,40}?" + DATE, per)
        if m:
            r["行使開始日"], r["行使終了日"] = m.group(1), ymd(m, 2)

    # 条件決定日（決議日の翌日以降に条件を決める型）
    cd = re.search(r"条件決定日", s)
    r["条件決定日の有無"] = "有" if cd else "無"
    m = re.search(DATE + r"[^。]{0,40}?「条件決定日」", s) or re.search(r"条件決定日[^。]{0,40}?" + DATE, s)
    r["条件決定日"] = ymd(m) if m else None

    r["修正条項の文"] = reset_text(s) if r["修正条項付"] else "なし（固定）"
    if r["評価額_1個当たり"] is None and kind == "新株予約権" and r["払込金額_新株予約権"] and r["発行数_個"]:
        r["評価額_1個当たり"] = round(r["払込金額_新株予約権"] / r["発行数_個"], 2)
    return r



# ---- 発行概要・会社概要のための項目（一覧の行をクリックしたときの表） ------------------

def flat(s):
    """改行とセルの区切りを取り、1つづきの文にする。"""
    return re.sub(r"\s*[｜\n]+\s*", "", s or "").strip()


def strip_notes(s):
    """「(以下「…」という。)」「(同日に終値がない場合…)」のような断り書きの括弧だけを外す。短い補足は残す。"""
    note = re.compile(r"以下|定義|終値がない|終値のない|含む|但し|ただし|調整|別記|記載")
    for _ in range(6):
        t = re.sub(r"[(（]([^()（）]*)[)）]", lambda m: "" if note.search(m.group(1)) or len(m.group(1)) > 40
                   else f"〔{m.group(1)}〕", s)
        if t == s:
            break
        s = t
    return s.replace("〔", "(").replace("〕", ")")


def reset_text(s):
    """行使価額修正条項の文（届出書の「行使価額の修正」の欄）。断り書きの括弧を外し、文の切れ目で止める。"""
    best = None
    for m in re.finditer(r"\n\s*(?:\(?\d+\)?|[(（]\d+[)）])?\s*[..、]?\s*(?:本新株予約権の|第\d+回新株予約権の)?"
                         r"(?:行使|転換)価額の修正(?:基準及び修正頻度|基準|条項|の基準)?(?!頻度|日)\s*(?:[:：｜\n]|(?=[(（]))", s):
        seg = s[m.end():m.end() + 4000]
        e = re.search(r"\n\s*(?:\(?\d+\)?)?\s*[..、]?\s*(?:本新株予約権の)?(?:(?:行使|転換)価額の(?:修正頻度|上限|下限|調整)|修正頻度|割当株式数の上限)", seg)
        body = strip_notes(flat(seg[:e.start()] if e else seg[:1500]))
        body = re.sub(r"^\s*(?:[(（]\d{1,2}[)）]|\d{1,2}\s*[.．、](?!\d)|\d{1,2}\s+(?!月|日|年))\s*", "", body)
        if re.search(r"行わない|該当事項", body[:60]):
            return "なし（固定）"
        if re.search(r"修正", body) and len(body) >= 40:
            best = body
            break
    if not best:
        return None
    best = re.sub(r"(?:以後)?下記「[^」]*」(?:欄(?:第\d+項)?)?に定める|欄外注\s*\d+[.．]?(?:\(\d+\))?に定める", "", best)
    out = ""
    for sent in re.findall(r"[^。]+。", best):
        if re.match(r"\s*(?:なお、)?「?(?:取引日|修正日|VWAP)」?とは", sent):
            continue
        if out and len(out) + len(sent) > 320:
            break
        out += sent
        if len(out) > 200:
            break
    return out or best[:300]


def issue_date(s):
    """発行日＝割当日（無ければ払込期日）。日付だけでない書き方はそのまま返す。"""
    for label in ("割当日", "払込期日", "新株予約権の割当日"):
        m = re.search(r"\n\s*" + label + r"\s*｜[\s｜]*([^｜]{4,200}?)\s*｜", s)
        if m:
            c = re.sub(r"\s+", " ", m.group(1)).strip()
            d = re.match(DATE + r"\s*(?:[(（][^)）]{1,3}[)）])?\s*(?:とする。?)?(.*)$", c)
            # 「2026年9月11日 本新株予約権付社債を割り当てる日は2026年9月11日とする。」も日付は1つ
            if d and (not d.group(4).strip() or len({ymd(x) for x in re.finditer(DATE, c)}) == 1 and "いずれか" not in c):
                return ymd(d)
            if re.search(DATE, c):
                return strip_notes(c)[:80]
    return None


PREV = r"(?:直前|前日|前取引日|前営業日|前の取引日|先立つ|前日付)"
YEN = r"([\d,]+(?:\.\d+)?)"


def base_price(body, init=None, day=None):
    """基準株価：発行決議日の直前取引日の終値（算定の基準日の株価を含む）。{"値", "日"}。
    「終値の50%(351円)」のように割合を掛けた後の金額や、期間の平均は拾わない。
    当初行使価額（init）とかけ離れた値は、別の金額を拾っているので捨てる。"""
    b = flat(body)
    pats = [
        r"決議[^。]{0,60}?" + PREV + r"[^。%]{0,110}?終値[^。%\d]{0,14}" + YEN + r"\s*円",
        PREV + r"(?:取引日|営業日)?\s*[(（]\d{4}年\s*\d{1,2}月\s*\d{1,2}日[^。%]{0,90}?終値[^。%\d]{0,14}" + YEN + r"\s*円",
        r"(?:評価|算定|価格算定)?基準日[^。%]{0,90}?(?:終値|株価)[^。%\d]{0,14}" + YEN + r"\s*円",
        r"決議日[^。%前]{0,60}?終値[^。%\d]{0,14}" + YEN + r"\s*円",
        r"決議[^。]{0,60}?" + PREV + r"[^。%]{0,110}?終値の100\s*%に相当する金額(?:である|\(|（)\s*" + YEN + r"\s*円",
        YEN + r"\s*円\s*[(（][^。%()（）]{0,60}?" + PREV + r"[^。%()（）]{0,60}?終値(?:と同額|と同値)?\s*[)）]",
        r"当社(?:普通株式)?の?株価\s*[(（:]?\s*(?:[(（][^)）%\d]{0,40}[)）])?\s*" + YEN + r"\s*円",
    ]
    for p in pats:
        for m in re.finditer(p, b):
            v, hit = num(m.group(1)), m.group(0)
            if re.search(r"平均|高値|安値", hit[-40:]) or re.match(r"[)）]?\s*の平均", b[m.end():m.end() + 6]):
                continue
            if not v or (init and not 0.35 <= v / init <= 2.6):
                continue
            days = list(re.finditer(DATE, hit))
            # 「前回の発行決議日の直前取引日（1年前）の終値」を拾わない
            if days and day and ymd(days[-1])[:7] < f"{int(day[:4]) - (int(day[5:7]) <= 2)}-{(int(day[5:7]) - 3) % 12 + 1:02d}":
                continue
            return {"値": v, "日": ymd(days[-1]) if days else None}
    if init:
        m = re.search(r"当初(?:行使|転換)価額(?:は|につきましては|については)[^。]{0,120}?" + PREV + r"[^。]{0,110}?"
                      r"終値(?:の100\s*%|と同額|と同値|に相当する金額)", b)
        if m:
            days = list(re.finditer(DATE, m.group(0)))
            return {"値": init, "日": ymd(days[-1]) if days else None}
    # 算定の前提として書かれた株価「当初株価(91円)」「当社株式の株価(625円)」、「直前営業日の…終値817円」
    for p in (r"(?:当初株価|当社(?:普通)?株式の株価)\s*[(（]\s*" + YEN + r"\s*円\s*[)）]",
              r"直前(?:営業日|取引日)の(?:東京証券取引所における)?当社普通株式の(?:普通取引の)?終値\s*" + YEN + r"\s*円"):
        m = re.search(p, b)
        if m and init and 0.35 <= num(m.group(1)) / init <= 2.6:
            return {"値": num(m.group(1)), "日": None}
    # 「47.0円(発行決議日の直前取引日の終値の50%…小数第2位まで算出」。小数まで出しているので割り戻しても誤差が出ない
    m = re.search(YEN + r"\s*円\s*[(（]発行決議日の直前取引日の[^。()（）]{0,20}?終値の50\s*%に相当する金額[^。()（）]{0,6}円位未満小数第2位まで算出", b)
    if m and init and 0.35 <= num(m.group(1)) * 2 / init <= 2.6:
        return {"値": num(m.group(1)) * 2, "日": None}
    return None


def pricing_day(body):
    """条件決定日。決まっていれば日付、まだ幅（◯日から◯日までのいずれかの日）なら「未定」、その型でなければ None。"""
    b = flat(body)
    m = (re.search(DATE + r"\s*(?:\([月火水木金]\))?\s*[(（]\s*以下、?\s*「条件決定日」", b)
         or re.search(DATE + r"\s*[)）]?\s*を条件決定日とし", b))
    if m:
        return ymd(m)
    return "未定" if re.search(r"条件を決定する日として[^。]{0,120}?「条件決定日」", b) else None


def pricing_price(body, day):
    """条件決定日の直前取引日の終値。{"値", "日"}。はっきり書かれているものだけ。"""
    b = flat(body)
    hits = [{"値": num(m.group(4)), "日": ymd(m)} for p in (
        r"評価基準日\s*[(（]" + DATE + r"[)）][^。]{0,120}?当社の株価\s*[(（]\s*" + YEN + r"\s*円",
        DATE + r"[^。\d]{0,60}?終値(?:である)?\s*" + YEN + r"\s*円") for m in re.finditer(p, b)]
    # 発行決議日の前日の株価も並べて書かれるので、条件決定日にいちばん近いものを選ぶ（連休をはさんでも5日以内）
    hits = [h for h in hits if 0 < (date.fromisoformat(day) - date.fromisoformat(h["日"])).days <= 5]
    if hits:
        return max(hits, key=lambda h: h["日"])
    m = re.search(r"株価\s*[(（]\s*発行決議日時点[:：]\s*[\d,.]+\s*円、\s*条件決定日時点[:：]\s*" + YEN + r"\s*円", b)
    return {"値": num(m.group(1)), "日": None} if m else None


def noparen(s):
    """括弧書きを（入れ子も）すべて外す。"""
    for _ in range(6):
        n = re.sub(r"\([^()]{0,400}\)", "", s)  # 閉じ忘れの括弧で本文まで消さないよう、長さに上限を置く
        if n == s:
            break
        s = n
    return s


def exercise_kind(body):
    """会社が行使を求める条項の強さ。努力（努力義務）／義務（行使する義務）／前倒し（行使の開始を早めるだけ）／不明。
    呼び方（行使要請・行使指示など）ではなく、割当先が負うものの書き方で分ける。"""
    b = noparen(flat(body))
    if re.search(r"行使するよう(?:最大限)?(?:努力|努め)", b):
        return "努力"
    if re.search(r"前倒し指示", b):
        return "前倒し"
    if (re.search(r"(?:数量?の?|全てにつき、|個数の)本?新株予約権を行使する義務を負|行使指示により、[^。]{0,60}?新株予約権を行使する義務を負", b)
            or re.search(r"指示を受けた場合、[^。]{0,200}?行使しなければな", b)
            or re.search(r"行使を請求した際には、[^。]{0,20}?拒否することができない", b)
            or re.search(r"行使指示を受けた割当予定先は、[^。]{0,60}?新株予約権を行使する", b)):
        return "義務"
    return "不明"


LEND = r"(?:貸株|借株|株[券式](?:消費)?貸借|借り受け|借入れ|借り入れ)"
PERSON = r"[一-龥々ヶぁ-んァ-ヴー]{1,5}\s?[一-龥々ぁ-んァ-ヴー]{1,5}"


def lender_name(name, b):
    """貸し手の名前。「氏」を取り、届出書の中だけの略称（Gファンドなど）は正式な名前に直す。"""
    name = re.sub(r"\s*氏$", "", re.sub(r"^以下、?", "", name.strip(" 、")))
    if len(name) <= 20 and not re.search(r"株式会社|有限会社|組合|LIMITED|LLC|Ltd|\d名$|株主$", name):
        q = re.escape(name)
        m = (re.search(r"「" + q + r"(?:氏)?」", b))
        if m:
            left = b[max(0, m.start() - 260):m.start()]
            f = re.search(r"([^。、()「」]{2,60}?)\((?:[^()]|\([^()]*\))*$", left)
            full = re.sub(r"^.*?(?:である|に関して|に対して|との|及び|並びに|は、|(?<=[ぁ-ん])と)\s*", "", f.group(1)).strip() if f else ""
            full = re.sub(r"^(?:.*である|以下、?)\s*", "", full)
            if full and 2 <= len(full) <= 40 and not re.search(r"新株予約権|割当|契約|当社", full):
                name = full
    return re.sub(r"(?<=[a-z])(?=Pte\.)", " ", name)


def stock_lender(body):
    """借株の貸し手（誰から借りるか）。「名前（役割）」を「、」でつなぐ。書かれていない・読み取れないときは None。"""
    b = flat(body)
    s0 = noparen(re.sub(r"(?<=[A-Za-z])\s*[,，]\s*(?=[A-Z])", ", ", b))
    S = [re.sub(r"^.*(?:取決めの内容|株券貸借に関する契約)\s*(?:該当事項(?:なし|はありません))?", "", x) for x in s0.split("。") if re.search(LEND, x)]
    S = [x for x in S if re.search(r"株", x) and re.search(r"予定|締結|行って|合意", x) and not re.search(r"金銭消費貸借", x)]
    W = r"((?:(?!行使に|目的|数量|範囲内|貴社|紹介|割当予定先である|行うために|当社は、|割当予定先は、|割当予定先が)[^。]){2,130}?)"
    HEAD = r"(?:の発行に伴い|割当に伴い|の要請を受けて|行うために|^|\)、|貸株を、?)\s*、?\s*"
    PS = [
        HEAD + W + r"(?:は|が)、?(?:割当予定先の要請を受けて、)?その保有する当社普通株式",
        r"(?:行うために|マッコーリーは|割当予定先は|EVO FUNDは|[Ff]undは)、?\s*" + W + r"(?:より|から)、?[^。]{0,60}?(?:当社普通株式|当社株式)[^。]{0,60}?" + LEND,
        r"(?:割当予定先は|EVO FUNDは|限り|社は|^)、\s*" + W + r"(?:との間で|と)、?[^。]{0,140}?" + LEND,
        HEAD + W + r"は、割当予定先との間で[^。]{0,260}?" + LEND,
        HEAD + W + r"及び(?:EVO FUND|割当予定先)は、?[^。]{0,140}?" + LEND,
        HEAD + r"(当社取引先である当社株主)との間で",
        r"(企業内容等の開示に関する[^。]{0,80}?該当する[^。、]{2,20}?氏)が、割当予定先",
    ]
    whos = []
    for p in PS:
        for x in S:
            if re.search(r"締結を行う予定は(?:ありません|ございません)|締結しておらず", x):
                continue
            whos = [m.group(1) for m in re.finditer(p, x)]
            if whos:
                break
        if whos:
            break
    if not whos:
        if re.search(r"貸株市場及び当社株主から借り入れ", s0):
            return "貸株市場、当社株主"
        return "市場" if re.search(r"貸株市場から借り入れ|市場から(?:の)?借株", s0) else None
    out, seen = [], set()
    for who in whos:
        who = re.sub(r"^.*(?:の発行に伴い|割当に伴い|該当する)、?\s*", "", who)
        who = re.sub(r"であり、かつ、?|であり、|であり(?=[^、]*である)", "＋", who)
        who = re.sub(r"が代表取締役＋", "が代表取締役＋", who)
        last = ""
        who = re.sub(r"との間で.*$", "", who)
        for x in re.split(r"及び|並びに|、", who):
            x = x.strip(" 、")
            m = re.match(r"(.*)である\s*(.+)$", x) or re.match(r"(.*(?:社長|会長|取締役|株主|役員))の\s*(.+)$", x)
            if not m:
                m = re.match(r"((?:当社)?(?:代表)?(?:取締役)?(?:社長|会長|取締役|株主))\s*(" + PERSON + r"\s?氏?)$", x)
            role, name = (m.group(1), m.group(2)) if m else ("", x)
            n = re.match(r"((?:当社)?代表取締役(?:社長|会長)?)\s*(.+)$", name)
            if n:
                role, name = role + "＋" + n.group(1), n.group(2)
            if not role and last and re.fullmatch(PERSON + r"\s?氏?", name) and not re.search(r"株主|従業員|社", name):
                role = last
            last = role
            name = lender_name(name, b)
            roles = [re.sub(r"^当社の?", "", r).strip(" 、・") for r in role.split("＋")]
            roles = [r for r in roles if r]
            key = re.sub(r"\s", "", name)
            if key and key not in seen:
                seen.add(key)
                out.append(f"{name}（{'・'.join(roles)}）" if roles else name)
    return "、".join(out) or None


def share_base(body):
    """希薄化率と時価総額の分母：(発行済株式総数, 議決権総数)。届出書の本文から。"""
    b = flat(body)
    issued = votes = None
    for m in re.finditer(r"発行済(?:普通)?株式(?:の)?(?:総数|数)[^。%個]{0,50}?([\d,]{6,})\s*株", b):
        if re.search(r"割当後|行使後|増加|合算|潜在|目的", m.group(0)):
            continue
        issued = num(m.group(1))
        break
    for m in re.finditer(r"(?:総議決権(?:の)?(?:総)?数?|議決権(?:の)?(?:総個数|総数|個数))[^。%株]{0,50}?([\d,]{4,})\s*個", b):
        if re.search(r"割当後|行使後|割当議決権|合算|増加", m.group(0) + b[max(0, m.start() - 12):m.start()]):
            continue
        v = num(m.group(1))
        # 議決権×100株が発行済株式数とかけ離れるものは、割当分などの別の個数
        if issued and not 0.6 <= v * 100 / issued <= 1.02:
            continue
        votes = v
        break
    return issued, votes


# ---- 届出書全体の項目 --------------------------------------------------------

# ---- 行使指定・停止指定・行使コミット・プットの条項 ------------------------------
# 呼び方は届出書ごとに違う（行使要請・行使指示、行使停止・不行使期間、買取請求など）。
# 定義の文を探し、そこから条項の終わりまでを原文として切り出す。要点は決まった言い回しからだけ拾う。

HOLDER = r"(?:割当予定先|割当先|引受人|買受人|新株予約権者|社債権者|EVO|EJS|マッコーリー|Long Corridor|LCAO|MAP246|CVI|証券|銀行|ファンド|キャピタル|組合|同社)"
CAN = r"(?:でき(?:る|ます)|可能|行った場合|した場合|受けた場合|受けて|義務)"
CLAUSE_SKIP = re.compile(r"ライツ|振替機関|貸出コミット|株価コミット|経営支援|組織再編行為をするため|当社に取得され|取得請求権付株式|"
                         r"設計とはして|期間が存在しない|条項がない|リスク・?プレミアム|他の資金調達|大規模な第三者割当|単元未満|種類株式の発行による|"
                         r"貴社|転換を制限|買取請求権\(取得条項\)|早期行使の要請")
CLAUSE_STOP = re.compile(r"ライツ|他の資金調達|大規模な第三者割当|貴社")
CLAUSES = {
    "行使指定": {
        "core": [r"当社による行使請求条項[^。]*当社が[^。]*行使を請求でき",
                 r"(?:当社|発行会社)[^。]*前倒し[^。]*指示[^。]*" + CAN,
                 r"当社[^。]*行使(?:す)?べき(?:旨|こと|本|数)[^。]*" + CAN,
                 r"当社[^。]*(?:行使指定|行使要請|行使指示|行使の(?:指示|要請|指定)|行使(?:する(?:よう|こと|旨))?を?(?:指示|要請)(?:する|し|を))[^。]*" + CAN],
        "skip": r"できない期間|停止|不行使",
        "word": r"当社による行使請求条項|前倒し(?:行使)?指示|行使指定|行使要請|行使指示|行使の指示|行使の要請|行使を要請|行使を指示|行使すべき旨",
        "names": ["行使請求条項", "行使前倒し指示", "前倒し指示", "前倒し行使指示", "行使指定", "行使要請", "行使指示"]},
    "停止指定": {
        "core": [r"当社[^。]*行使(?:する|を)?(?:こと)?(?:が|の)?でき(?:ない|ません)[^。]{0,3}期間[^。]*(?:指定|設定|通知|定め)",
                 r"当社[^。]*(?:不行使期間|行使停止期間|停止指定期間|停止指定|停止要請|行使停止)[^。]*" + CAN,
                 r"当社[^。]*行使(?:の|を)(?:一時的に|一時)?(?:停止|禁止)[^。]*(?:でき|可能)",
                 HOLDER + r"[^。]*行使許可[^。]*(?:行使|行う)[^。]{0,8}でき(?:ない|ません)",
                 r"当社[^。]*行使を行わないよう[^。]*(?:要請|請求|通知)"],
        "skip": r"(?:停止指定|行使停止|停止要請|通知)を[^。]{0,20}(?:撤回|取り消)|将来に向かって撤回|この場合は、行使を停止する期間|行使指定期間|制限超過|有価証券上場規程|公表しないこと",
        "word": r"行使許可を|停止指定|停止要請|行使停止|不行使期間|行使(?:の|を)(?:一時的に|一時)?停止|行使することができない期間",
        "names": ["停止指定", "停止要請", "不行使期間", "行使停止", "行使許可"]},
    "行使コミット": {
        "core": [r"[^。]*(?:全部コミット|前半コミット|行使コミット|コミット期間|コミットメント期間|コミット条項|コミットメント条項)[^。]*",
                 HOLDER + r"[^。]*(?:以内|まで)に[^。]*行使(?:する)?(?:こと)?(?:を|に)(?:約|コミット|誓約|合意)[^。]*",
                 HOLDER + r"[^。]*(?:以内|まで)に[^。]*行使する義務[^。]*"],
        "skip": r"行使指定|行使要請|行使指示|指示を受け|停止指定に|付されていない|定められておらず|既に割当数の|お知らせ」",
        "word": r"全部コミット|行使コミット|コミット(?:メント)?条項|コミット(?:メント)?期間",
        "names": ["全部コミット", "前半コミット", "行使コミット", "コミットメント条項", "コミット条項"]},
    "プット": {
        "core": [HOLDER + r"[^。]*(?:取得|買取り?|買い?取る|買い取り)(?:する)?(?:こと|よう|旨)?(?:を|に)?[^。]{0,14}?請求[^。]*(?:でき|有し|有する|した場合|場合に)",
                 r"取得請求権[^。]{0,12}当社は、[^。]*残存する[^。]*買い取り?ます",
                 r"当社は、[^。]*残存する[^。]*(?:割当予定先|割当先|引受人)[^。]{0,8}から買い取(?:ります|る)(?!こと)",
                 r"行使期間の末日に残存する[^。]*買い取る買戻し条項",
                 r"(?:取得請求|買取請求)[^。]{0,40}?" + HOLDER + r"[^。]*(?:でき|有し|有する|場合)"],
        "skip": r"取得条項付|調整後行使価額|種類株|優先株|議決権の数|議決権総数|総議決権|株主間契約|株式の処分",
        "word": r"買取請求|取得請求(?!権付|権を付与)|取得を請求|買い取ることを請求|買取を請求",
        "names": ["取得請求", "買取請求", "買戻"]},
}
HEADING = re.compile(r"^\s*(?:<[^>]{2,60}>|\(?\d{1,2}\)?[.)]?\s*(?:本?新株予約権の|割当予定先による|当社による|第\d+回)?[^、。]{0,24}?"
                     r"(?:停止|取得|譲渡|行使制限|制限超過|行使指定|行使要請|コミット|買取|ロックアップ|優先|不行使|先買|スキーム|理由|特徴|メリット|デメリット|留意|下限|修正))")


def past_only(x, year):
    """過去に出した回の説明（日付がすべて届出の年より前）なら True。"""
    ys = [int(y) for y in re.findall(r"(20\d\d)年\s*\d+月", x)]
    return bool(year and ys and max(ys) < year)


def clause_text(sents, key, body_year=None):
    """条項の原文。定義の文から、同じ条項の説明が続くところまで（最大900字ほど）。"""
    c = CLAUSES[key]
    cores = [re.compile(p) for p in c["core"]]
    word, skip = re.compile(c["word"]), re.compile(c["skip"])
    best = None
    for i, x in enumerate(sents):
        if key == "行使コミット" and (past_only(x, body_year) or (i and past_only(sents[i - 1], body_year))):
            continue
        if len(x) > 1200 or CLAUSE_SKIP.search(x):
            continue
        if not any(p.search(x) for p in cores) or skip.search(x):
            continue
        # 定義らしさ：「以下「…」という」、期間や通知の数字、後ろに同じ言葉の文が続くこと
        near = sum(bool(word.search(y)) for y in sents[i + 1:i + 5])
        sc = (4 if re.search(r"以下、?「[^」]*(?:停止|不行使|行使指|行使要|コミット|取得請|買取請)", x) else 0)
        sc += 2 if HEADING.search(x) and word.search(x[:60]) else 0
        sc += 0 + (2 if re.search(r"\d+\s*(?:連続)?(?:取引日|日|か月|ヶ月|回)", x) else 0) + near
        sc -= 3 if re.search(r"^\s*\(?i\)|^\s*・本|仮に|詳細|記載のとおり|ため、|により、?急激|柔軟|メリット|欄を参照", x) else 0
        if best is None or sc > best[0]:
            best = (sc, i)
    if best is None:
        return None
    i = best[1]
    out = sents[i]
    for y in sents[i + 1:i + 9]:
        if HEADING.search(y) or CLAUSE_STOP.search(y) or len(out) + len(y) > 1100:
            break
        out += y
    return out.strip()


def commit_facts(s, no=None):
    """行使コミットの要点。期限と数量は必ず同じ文の組で拾う（「7月末までに一部、9月末までに全部」を混ぜない）。"""
    sents = [x for x in s.split("。") if x.strip()]
    span = r"(\d+)\s*(計算対象日|価格算定日|取引日)(?:\([^)]*\))?(?:の期間|以内|目の日)"

    def limit(x):
        ds = re.findall(DATE + r"(?:\([^)]*\))*(?:までの|まで|を末日|に、原則として)", x)
        if len(ds) == 1:
            return f"{ds[0][0]}年{int(ds[0][1])}月{int(ds[0][2])}日まで"
        m = re.findall(span, x)
        if not ds and len(m) == 1:
            return f"{m[0][0]}{m[0][1]}以内"
        if not ds and re.search(r"行使期間の末日(?:\([^)]*\))?までの期間", x):
            return "行使期間の末日まで"
        return None
    defs = {}
    for x in sents:
        m = re.match(r"\s*(?:なお、)?「([^」]*コミット期間)」とは", x)
        if m:
            defs[m.group(1)] = limit(x)
    out, extra = [], []
    for x in sents:
        ns = set(re.findall(r"第(\d+)回新株予約権", x))
        if no and ns and str(no) not in ns:
            continue
        if re.match(r"\s*(?:なお、)?「", x) or re.search(r"免除|これにより|かかる|延長され|以上より", x):
            continue
        if not re.search(r"行使(?:する|の)?[^。]{0,24}(?:確約|約し|約する|ものとし|ものとする|設計|こととされ|をすること)|行使を行うもの", x):
            continue
        # 1文に組が2つあるもの（「全てを行使するものとし、そのうち…は」）は前半だけ
        x = x.split("そのうち")[0]
        cond = ""
        m = re.search(r"終値が、?(\d+)取引日連続して\s*([\d,]+)\s*円[^。]*?超え", x)
        if m:
            cond = f"終値が{m.group(1)}取引日連続で{m.group(2)}円を超えたら"
        m = re.search(r"行使価額の\s*(\d+)\s*%[^。]{0,20}?(?:超過|上回|超え)", x)
        if m and not cond:
            cond = f"終値が行使価額の{m.group(1)}%を超えたら"
        if re.search(r"行使価額修正選択決議がなされた", x):
            cond = "行使価額の修正を選んだら"
        lim = limit(x) or next((v for k, v in defs.items() if k in x and v), None)
        a = re.search(r"([\d,]{3,}\s*(?:株|個|円))\s*(?:\([^)]*\))?\s*(?:相当分|に相当する数|に対応する数)?\)?\s*以上", x) or \
            re.search(r"([\d,]{3,}\s*個)(?:\([^)]*\))?(?:を|の)行使", x)
        v = re.search(r"出来高の\s*(\d+)\s*%を上限", x)
        if a:
            amt = a.group(1).replace(" ", "") + ("分" if a.group(1)[-1] in "株円" else "") + ("以上" if "以上" in a.group(0) else "")
        elif v:
            amt = f"出来高の{v.group(1)}%を上限に"
        elif re.search(r"(?:全て|すべて|全部)(?:の本?新株予約権)?を?[^。]{0,8}行使", x):
            amt = "全部"
        else:
            continue
        t = cond + ("、" if cond and lim else "") + (lim.replace("まで", "までに").replace("以内", "以内に") if lim else "") + amt + ("" if amt.endswith("に") else "を") + "行使"
        if t not in out:
            out.append(t)
    key = lambda t: tuple(int(v) for v in re.match(r"(\d+)年(\d+)月(\d+)日", t).groups()) if re.match(r"\d+年\d+月\d+日", t) else (9999,)
    out.sort(key=key)
    if re.search(r"期間は[^。]{0,20}延長|延長され", s):
        extra.append("売買停止などで延長あり")
    if re.search(r"義務[^。]{0,20}(?:消滅|免除)|免除条件", s):
        extra.append("義務がなくなる条件あり")
    return out + extra


def short_facts(key, s, no=None):
    """要点。原文の決まった言い回しから拾えたものだけを並べる。拾えなければ空。"""
    f = []
    D = r"(\d+)\s*(連続)?(取引日|営業日|銀行営業日|暦日|日|か月|ヶ月|週間)"
    if key == "行使指定":
        if "前倒し" in s:
            return ["会社の指示で行使の開始を早められる"]
        m = re.search(r"行使価額を\s*(\d+)\s*%[^。]{0,12}超えて上回", s)
        if m:
            f.append(f"株価が行使価額を{m.group(1)}%超上回ったとき")
        m = re.search(r"平均出来高の一定割合\((\d+)%\)を上限", s)
        if m:
            f.append(f"1回の上限：平均出来高の{m.group(1)}%")
        m = re.search(r"(?:翌取引日|当日を含みます?|当該日を含みません|日)[^。]{0,20}?から(?:起算して)?\s*" + D + r"(?:後の日まで|以内|を経過する日まで)", s) or \
            re.search(D + r"(?:以内|後の日まで)[^。]{0,80}?行使", s)
        if m:
            f.append(f"指定から{m.group(1)}{m.group(3)}以内に行使")
        m = re.search(r"平均出来高[^。]{0,30}?に?\s*(\d+)\s*を乗じ", s) or re.search(r"平均出来高[^。]{0,20}?の\s*(\d+)\s*倍", s)
        m2 = re.search(r"(?:上場株式数|発行済株式総数|発行済普通株式総数)の\s*(\d+(?:\.\d+)?)\s*%", s)
        lim = ([f"平均出来高×{m.group(1)}"] if m else []) + ([f"{m2.group(0)}"] if m2 else [])
        if lim:
            f.append("1回の上限：" + ("と".join(lim) + "の小さい方" if len(lim) > 1 else lim[0]))
        m = re.search(r"(下限行使価額|当初行使価額|行使価額)の\s*(\d+)\s*%[^。]{0,40}?(下回っていない|以上|上回|超過)", s)
        if m:
            f.append(f"株価が{m.group(1)}の{m.group(2)}%{'以上' if m.group(3) in ('下回っていない', '以上') else '超'}のとき")
        m = re.search(r"出来高の\s*(\d+)\s*%", s)
        if m:
            f.append(f"上限は出来高の{m.group(1)}%")
        if not any("以内に行使" in x for x in f) and re.search(r"期間は当社の裁量", s):
            f.append("期間は会社が決める")
        if re.search(r"最大限努力", s):
            f.append("割当先は努力義務")
    elif key == "停止指定":
        if re.search(r"行使許可[^。]*(?:ない|ません)", s) and not re.search(r"停止|不行使", s.split("。")[0]):
            m = re.search(DATE + r"までの間", s)
            part = re.search(r"(半数|[\d,]+個)について", s)
            return [(f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日まで、" if m else "") + (f"{part.group(1)}は" if part else "") + "会社の許可がないと行使できない"]
        if re.search(r"任意の期間を指定", s):
            f.append("任意の期間を指定できる")
        elif re.search(r"いつでも", s):
            f.append("いつでも停止できる")
        m = re.search(r"(\d+)\s*(週間|日)前まで", s)
        if m:
            f.append(f"{m.group(1)}{m.group(2)}前までに通知")
        m = re.search(r"1年間[^。]{0,60}?累計\s*(\d+)\s*取引日", s)
        if m:
            f.append(f"1年に累計{m.group(1)}取引日まで")
        m = re.search(r"通知した日の\s*(\d+取引日後|翌々?取引日)から", s)
        if m:
            f.append(f"通知の{m.group(1)}から効力")
        if re.search(r"随時、?何(?:度|回)でも|何(?:度|回)でも", s):
            f.append("回数の制限なし")
        else:
            m = re.search(r"(?:最大|合計)\s*(\d+)\s*回|(\d+)\s*回(?:まで|に限り|を限度)", s)
            if m:
                f.append(f"{m.group(1) or m.group(2)}回まで")
        m = re.search(r"(?:1回(?:当たり|あたり)の[^。]{0,20}?期間は、?|連続する|期間は、?(?:最大|最長)?)\s*" + D + r"(?:間)?(?:以下|以内|を限度|まで|を超えない)", s)
        if m:
            f.append(f"1回{m.group(1)}{m.group(2) or ''}{m.group(3)}まで")
        m = re.search(r"払込期日(?:から|の)?\s*(\d+)\s*(か月|ヶ月|取引日)(?:を経過した日以降|後以降|後)", s)
        if m:
            f.append(f"払込期日の{m.group(1)}{m.group(2)}後から")
        m = re.search(r"(?:遡って|の)\s*(\d+)\s*(取引日|営業日)前(?:の日)?まで", s) or re.search(r"(?:少なくとも)?\s*(\d+)\s*(取引日|営業日)前まで", s)
        if m:
            f.append(f"{m.group(1)}{m.group(2)}前までに通知")
    elif key == "行使コミット":
        f = commit_facts(s, no)
    elif key == "プット":
        m = re.search(r"(?:いずれかの)?\s*(\d+)\s*連続取引日[^。]{0,160}?(下限(?:行使|転換)価額|\d[\d,.]*円)[^。]{0,90}?下回", s)
        if m:
            f.append(f"{m.group(1)}取引日連続で終値が{m.group(2)}を下回った場合")
        m = re.search(r"(\d+)\s*取引日連続して[^。]{0,40}?行使価額[^。]{0,90}?の\s*(\d+)\s*%[^。]{0,40}?下回", s)
        if m:
            f.append(f"{m.group(1)}取引日連続で終値が行使価額の{m.group(2)}%を下回った場合")
        elif not f and re.search(r"終値が[^。]{0,30}下限行使価額を下回", s):
            f.append("終値が下限行使価額を下回った場合")
        if re.search(r"残存する[^。]*買い取(?:ります|る)(?!こと)", s):
            f.append("期間末に残った分を会社が買い取る")
        if re.search(r"契約が解除", s):
            f.append("契約が解除された場合")
        m = re.search(r"行使(?:可能)?期間(?:の)?(?:満了|末日|最終日)の?[^。]{0,12}?(\d+)\s*(か月|ヶ月|取引日|日)前", s)
        if m:
            f.append(f"行使期間満了の{m.group(1)}{m.group(2)}前に残っている場合")
        if re.search(r"上場廃止|監理銘柄|整理銘柄", s):
            f.append("監理銘柄・上場廃止など")
        if re.search(r"虚偽|違反", s):
            f.append("表明保証・契約の違反")
        if re.search(r"売買代金|平均売買出来高", s):
            f.append("売買の急減")
        if re.search(r"払込金額(?:相当額|と同額|にて|で|と)|発行価額と同額|払込価額と同額", s):
            f.append("払込金額で取得")
    return f


def clauses(body, nos, year=None, cbs=()):
    """条項ごとに、回号ごとの {"有無", "呼称", "要点"} と原文。言葉だけ出て定義の文が無いものは「要確認」。
    原文が一部の回号だけを名指ししているときは、ほかの回号には、その回号を名指しした文があるときだけ付ける。"""
    b = flat(body).replace("。)", ")").replace("。）", "）")
    # 「…除きます)2 当社からの行使停止要請当社は、」のように、句点なしで次の見出しが続くところでも区切る
    cut = re.sub(r"\)(?=\s*\d{1,2}\s*[^\d\s、。()%円株個取年月日回][^、。()]{2,34}?(?:当社は|割当予定先は|割当先は|各割当予定先は|マッコーリーは)、)", ")\0", b)
    sents = [x for x in re.findall(r"[^。\0]*。|[^。\0]+(?=\0|$)", cut) if x.strip()]
    per, raws = {n: {} for n in nos}, []
    for key, c in CLAUSES.items():
        s = clause_text(sents, key, year)
        if not s:
            left = [x for x in sents if re.search(c["word"], x) and not CLAUSE_SKIP.search(x)
                    and not re.search(c["skip"], x) and not re.search(r"付され(?:て|)い?(?:ない|ません)|ありません|おりません|定めない", x)]
            for n in nos:
                per[n][key] = {"有無": "要確認" if left else "無"}
            if left:
                raws.append({"条項": key, "回号": [], "文": left[0][-500:]})
            continue
        cnt = {n: b.count(n) for n in c["names"]}

        def entry(t, n):
            name = next((n for n in c["names"] if n in t), None) or (max(cnt, key=cnt.get) if any(cnt.values()) else None)
            return {"有無": "有", "呼称": name, "要点": short_facts(key, t, n)}
        # どの回号の条項かは、定義の文（最初の1文）の名指しで決める。続きの文には別の回号の話が混ざる
        head = s.split("。")[0]
        named = {int(x) for x in re.findall(r"第(\d+)回(?:新株予約権|及び|、|乃至|ないし|から)", head)}
        for a, z in re.findall(r"第(\d+)回(?:新株予約権)?(?:乃至|ないし|から)第(\d+)回", head):
            named |= set(range(int(a), int(z) + 1))
        named &= set(nos)
        # 「3 新株予約権の買戻 第5回新株予約権の買取契約と同様の内容を定めます」：ほかの回号にも同じ条項がある
        if re.search(rf"(?:{c['word']}|{'買戻' if key == 'プット' else c['word']})[^。]{{0,6}}第\d+回新株予約権の[^。]{{0,12}}同様の内容", b):
            named = set()
        # 社債と新株予約権を同時に出す案件で、社債に触れていない条項は新株予約権だけのもの
        if not named and cbs and set(cbs) != set(nos) and not re.search(r"社債|転換|CB", s if key == "プット" else head):
            named = set(nos) - set(cbs)
        for n in nos:
            if not named or n in named:
                per[n][key] = entry(s, n)
                continue
            own = [x for x in sents if f"第{n}回" in x and not any(f"第{k}回" in x for k in named)]
            t = clause_text(own, key, year)
            per[n][key] = entry(t, n) if t else {"有無": "無"}
            if t:
                raws.append({"条項": key, "回号": [n], "文": t})
        raws.append({"条項": key, "回号": sorted(named), "文": s})
    return per, raws


def call_clause(s, body="", no=None):
    """コール（会社が新株予約権を取得できる条項）。回号ごとの「取得の事由及び取得の条件」の欄。"""
    m = re.search(r"新株予約権の取得の事由(?:及び|および)取得の条件\s*｜([\s\S]*?)｜\s*新株予約権の譲渡に関する事項\s*｜", s)
    t = flat(m.group(1)) if m else None
    if t is None:
        m = re.search(r"新株予約権の取得の事由(?:及び|および)取得の条件(?!」)(.*?)新株予約権の譲渡に関する事項(?!」)", flat(s))
        if not m:
            m = re.search(rf"[^。]*第{no}回新株予約権に(?:は|つき、?)取得条項は付され(?:て|)(?:おりません|いません|ていない)[^。]*。", flat(body)) if no else None
            return {"有無": "無", "原文": m.group(0).strip()} if m else {"有無": "要確認"}
        t = m.group(1)
    sents = [x + "。" for x in t.replace("。)", ")").split("。") if x.strip()]
    if re.match(r"\s*(?:該当事項|該当なし|なし)", t) or (re.search(r"取得を可能とする条項は付されていない", t) and not re.search(r"取得する。", t)):
        return {"有無": "無", "原文": t[:300]}
    opt = next((x for x in sents if re.search(r"取締役会|代表取締役|当社は", x) and re.search(r"でき(?:る|ます)", x)
                and not re.search(r"組織再編|消滅会社|完全子会社|合併|上場廃止|行使ができなくなった", x)), None) or \
        next((x for x in sents if re.search(r"当社取締役会が[^。]*(?:定めた|決議した)場合[^。]*取得する。", x)
              and not re.search(r"消滅会社|完全子会社|合併契約|上場廃止|承認決議", x)), None)
    f = []
    if opt and "決議することができる" in opt and sents.index(opt) + 1 < len(sents):
        opt += sents[sents.index(opt) + 1]  # 「取得を決議できる。…通知を20営業日前までに行うことにより…」と2文に分かれる型
    if opt:
        m = re.search(r"払込期日(?:の翌日|から\s*\d+\s*(?:か月|ヶ月)[^。、]{0,8}|の\s*\d+[^。、]{0,8})以降|割当日(?:の翌日|から[^。、]{0,16})?以降、?(?:いつでも)?", opt)
        if m:
            f.append(re.sub(r"、.*$", "", m.group(0)))
        m = re.search(r"(\d+)\s*(週間|取引日|営業日|暦日|日|か月|ヶ月)(?:以上)?前", opt)
        if m:
            f.append(f"{m.group(1)}{m.group(2)}前までに通知")
        f.append("全部又は一部" if re.search(r"全部(?:又は|または|若しくは)一部|一部を取得する場合", opt) else "全部" if re.search(r"全部|全て|すべて", opt) else "")
        m = re.search(r"1個(?:当たり|につき|あたり)\s*([\d,]+)\s*円", opt)
        f.append("払込金額で取得" if re.search(r"払込金額|発行価額|払込価額|発行価格", opt) else f"1個{m.group(1)}円で取得" if m else "")
    else:
        f.append("会社の任意の取得なし")
        if re.search(r"合併|組織再編|株式交換|上場廃止|監理銘柄", t):
            f.append("組織再編・上場廃止などのとき取得")
        m = re.search(r"当社は、?" + DATE + r"に、?[^。]*取得する。", t)
        if m:
            f.append(f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日に残り全部を取得")
        elif re.search(r"行使期間の(?:末日|満了|最終日)", t):
            f.append("期間末に残った分を取得")
    return {"有無": "有" if opt else "一部", "要点": [x for x in f if x], "原文": t[:2500]}


def reset_short(s, each_exercise=False):
    """行使価額修正条項を1行にする。いつ・何を基準に・何％か。読み取れないときは None（画面は全文を出す）。"""
    if not s:
        return None, None
    price = r"(?:終値|出来高加重平均価格|VWAP|売買高加重平均価格)"
    # 初回だけ別の決め方をする型は、2回目以降（最後に出てくる決め方）を見る
    tail = re.split(r"2回目以降の?(?:行使価額の)?修正(?:では|において)", s)[-1]
    tail = re.sub(r"^.*?当初(?:行使|転換)価額は、[^。]*?(?:取締役会|とし|とする|とします)[^。]*。", "", tail) or tail
    avg = "VWAP" if re.search(r"出来高加重平均価格|VWAP|売買高加重平均価格", tail) else "終値"
    bare = re.sub(r"(?:出来高|売買高)加重平均価格", "VWAP", tail)
    base = None
    # 何日分か。「うちの最も低い値」「最安値」は平均ではない
    kind = "の最安値" if re.search(r"最も(?:低い|安い)(?:値|価格)|最安値", bare) else "の平均" if "平均" in bare else ""
    m = re.search(r"(\d+)\s*(?:連続)?(取引日|営業日)(?:間|各日)?(?:の|に|における)", bare) if kind else None
    m1 = re.search(r"(\d+)\s*[かヶカ]月(?:間)?の", bare) if kind == "の平均" else None
    low = re.search(r"いずれか低い", bare)
    if low:
        return None, None  # 2つの基準の低いほう、のような型は短くせず全文を出す
    if re.search(r"前週の最終取引日", bare):
        base = f"前週最終取引日の{avg}"
    elif "30取引日の" in bare and "目に始まる" in bare:
        base = f"基準期間（30取引日）の{avg}{kind}"
    elif m:
        base = f"直前{m.group(1)}{m.group(2)}の{avg}{kind}"
    elif m1:
        base = f"直前{m1.group(1)}か月の{avg}の平均"
    elif re.search(r"直前の金曜日", bare):
        base = f"直前の金曜日の{avg}"
    elif kind:
        return None, None
    elif re.search(r"(?:直前の?|前)(?:取引日|営業日)", bare):
        base = f"直前取引日の{avg}"
    else:
        m = re.search(r"毎週([月火水木金])曜日の[^。]*?終値", bare)
        base = f"毎週{m.group(1)}曜日の終値" if m else None
    pcts = re.findall(price + r"[^。]{0,120}?(\d+(?:\.\d+)?)\s*%", tail)
    if not pcts and not re.search(r"平均値|終値が、|終値(?:に相当する金額)?に修正|終値と同額", tail):
        return None, None
    pct = pcts[-1] if pcts else "100"
    board = re.search(r"取締役会[^。]{0,30}(?:決議|決定)[^。]*(?:修正|行使価額)|修正[^。]{0,20}取締役会|修正選択|修正の決定", s)
    m = re.search(r"(\d+)\s*(取引日|営業日|計算対象日)(?:\([^)]*\))?が経過する(?:毎|ごと)", s)
    m2 = re.search(r"(\d+)\s*(週間|[かヶカ]月)(?:毎|ごと)", s)
    m3 = re.search(r"毎年((?:\d+月(?:\d+日|末日))(?:(?:及び|、)\d+月(?:\d+日|末日))*)", s)
    days = re.match(r"(?:(?:行使|転換)価額は、)?((?:20\d\d年\d+月\d+日(?:、|及び)?)+)(?:の各修正日)?(?:において|に、)", s)
    when = None
    if m:
        when = "毎取引日" if m.group(1) == "1" else f"{m.group(1)}{m.group(2)}ごと"
    elif re.search(r"毎取引日に修正", s):
        when = "毎取引日"
    elif m3:
        when = f"毎年{m3.group(1)}"
    elif m2:
        when = f"{m2.group(1)}{'か月' if '月' in m2.group(2) else m2.group(2)}ごと"
    elif re.search(r"毎週[月火水木金]曜日", s):
        when = "" if "毎週" in base else "毎週" if base else None
    elif re.search(r"その後1年毎", s):
        when = "1年ごと"
    elif days:
        ds = re.findall(DATE, days.group(1))
        first_day = f"{ds[0][0]}年{int(ds[0][1])}月{int(ds[0][2])}日"
        when = f"{first_day}に1回" if len(ds) == 1 else f"決まった日に計{len(ds)}回（{first_day}～{ds[-1][0]}年{int(ds[-1][1])}月{int(ds[-1][2])}日）"
    elif re.search(r"行使請求|効力発生日", s):
        when = "行使のたびに"
    elif re.search(r"各修正日|修正日の属する週|修正日に、修正日|修正日において", s) and not board and "転換" not in s:
        when = "行使のたびに" if each_exercise else None
    if base is None:
        return None, None
    # 会社の決議で1回だけ決め直す型（「決議日の直前取引日の終値の90%」）
    once = board and re.search(r"決議(?:日|が行われた日|を行った日)の直前(?:の)?取引日", s)
    if once:
        when, base = None, base.replace("直前取引日", "決議の直前取引日")
    # 下限価額の但し書き（「修正後の行使価額が下限行使価額を下回る場合」）と混ぜない
    down = re.search(r"有効な(?:行使|転換)価額を(?:[\d.]+円以上)?下回る場合", s) or re.search(r"下方修正のみ", s)
    t = ("会社が決議した場合、" if board else "") + (f"{when}{'' if when.endswith('に') else '、'}" if when else "") + f"{base}" + (f"×{pct}％" if pct != "100" else "") + "に修正"
    return t + ("（下方修正のみ）" if down else ""), when


def holders_of(body):
    """割当予定先の一覧（法人は名称、個人は氏名）。届出書に出てくる順。"""
    out = []
    for m in re.finditer(r"割当予定先の概要[\s\S]{0,150}?(名\s*称|氏\s*名)\s*｜\s*([^｜]+?)\s*｜", body):
        v = re.sub(r"\s+", " ", m.group(2)).strip()
        if "氏" in m.group(1):
            v = v if re.search(r"[A-Za-z]", v) else v.replace(" ", "")
            if re.search(r"代表|執行役|DIRECTOR|取締役社長|取締役会長", v) and not v.startswith("当社"):
                continue  # 法人の表の「代表者の役職・氏名」
            v = re.sub(r"(名)(?=当社)", r"\1、", v)
        if v not in out:
            out.append(v)
    return out


def split_holders(body, holders, trs):
    """回号 → 割当先。「割り当てようとする株式の数」の内訳から読み、回号ごとの合計が発行数と合うときだけ採用する。
    trs は [(回号, 発行数_個, 潜在株式数)]。合わなければ None。"""
    b = flat(body)
    m = re.search(r"割り?当てようとする[^。]{0,40}?数(?!量)", b)
    if not m or len(holders) < 2:
        return None
    sec = b[m.end():m.end() + 2600]
    k = re.search(r"株[券式]等の(?:継続)?保有方針", sec)
    policy = re.sub(r"\s", "", sec[k.start():]) if k else ""
    sec = re.sub(r"\s", "", sec[:k.start()] if k else sec)
    sec = re.sub(r"(第\d+回新株予約権)\(目的となる株式[\d,]+株\)", r"\1", sec)  # 見出しの合計は内訳に数えない
    alias = []
    for h in holders:
        core = re.sub(r"\s*[(（].*$", "", h).strip()
        short = re.sub(r"株式会社|合同会社|投資事業有限責任組合", "", core).strip()
        names = {core, core.replace(" ", ""), short, short.replace(" ", "")}
        w = core.split(" ")[0]
        if re.fullmatch(r"[A-Z][A-Za-z0-9]{3,}", w) and sum(x.startswith(w) for x in holders) == 1:
            names.add(w)
        # 「名前(住所…。以下「呼び名」といい…」。名前のすぐ後のかっこの中だけを見る
        for x in re.finditer(re.escape(core) + r"\s*(?:\([^()]*\)\s*)?\((?:[^()]{0,200}?[。、])?以下、?「([^」]{2,30})」", b):
            if not re.search(r"割当予定先|新株予約権|当社|^本", x.group(1)):
                names.add(x.group(1))
        if re.fullmatch(r"[^A-Za-z\s・、株式会社]{2,8}", core):
            names |= {core[:1] + "氏", core[:2] + "氏", core[:3] + "氏"}
        w = core.split(" ")
        if len(w) > 2 and re.fullmatch(r"[A-Za-z]+", w[0]):
            names.add(" ".join(w[:2]))
        if re.fullmatch(r"[A-Z]+(?: [A-Z]+)+", core):
            names.add(w[0] + "氏")
        alias += [(re.sub(r"\s", "", n), h) for n in names if len(n) > 1]
    # 2人に共通する呼び名は使わない
    alias = [(n, h) for n, h in set(alias) if len({q for m_, q in alias if m_ == n}) == 1]
    alias.sort(key=lambda x: (-len(x[0]), x[0]))
    look = dict(alias)
    who = "|".join(re.escape(n) for n, _ in alias)
    nos = [n for n, _, _ in trs]
    # 書き方1：第11回新株予約権(割当予定先:EVO FUND)
    got = {}
    for x in re.finditer(r"第(\d+)回新株予約権\(割当予定先[:：]([^)]*)\)", sec):
        got.setdefault(int(x.group(1)), []).extend(dict.fromkeys(look[y] for y in re.findall(who, x.group(2))))

    def full(r):
        """名前の読み落としを防ぐ：割当先の全員が、どれかの回号に出てくるときだけ採用する。
        （新株式だけの割当先がいる案件は、内訳の新株式の部分に名前があるので、それは除いて数える）"""
        used = {h for n in nos for h in r.get(n) or []}
        stock = {look[y] for x in re.finditer(r"本?新?株式[^第]*?(?=2\s*本新株予約権|第\d+回|$)", sec[:900]) for y in re.findall(who, x.group(0))}
        return {n: [h for h in holders if h in r[n]] for n in nos} if all(r.get(n) for n in nos) and set(holders) <= used | (stock if used else set()) else None
    if set(got) >= set(nos) and full(got):
        return full(got)
    # 書き方4：「SBI証券 1,550,000株(第22回新株予約権及び第23回新株予約権)」、保有方針の見出し「a.三田証券株式会社(本第5回新株予約権)」
    size = {n: s for n, _, s in trs}
    rows = {}
    for x in re.finditer(rf"({who})[:：]?([\d,]+)株\(((?:第\d+回新株予約権(?:及び|、)?)+)\)", sec):
        ns = [int(v) for v in re.findall(r"\d+", x.group(3))]
        if all(size.get(n) for n in ns) and sum(size[n] for n in ns) == num(x.group(2)):
            for n in ns:
                rows.setdefault(n, []).append(look[x.group(1)])
    if not rows:
        for x in re.finditer(rf"({who})\(本?第(\d+)回新株予約権\)", policy):
            rows.setdefault(int(x.group(2)), []).append(look[x.group(1)])
    if full(rows):
        return full(rows)
    x = re.search(rf"その全てが({who})に割り当て", sec)
    if x and full({n: [look[x.group(1)]] for n in nos}):
        return {n: [look[x.group(1)]] for n in nos}
    # 書き方3：回号ごとに、全員の株数が横に並ぶ表
    flat3 = {n: re.search(rf"第{n}回新株予約権((?:[\d,]+\s*株){{{len(holders)}}})", sec) for n in nos}
    if all(flat3.values()) and all(sum(num(v) for v in re.findall(r"[\d,]+", flat3[n].group(1))) == s for n, _, s in trs):
        return {n: list(holders) for n in nos}
    # 書き方2：割当先・回号・数量が並ぶ。数量ごとに、直前（または直後のかっこ）の回号と直前の割当先を組にする
    def tally(after):
        tot, rows, h, n = {}, {}, None, None
        for x in re.finditer(rf"(?P<w>{who})|第(?P<n>\d+)回|(?P<q>[\d,]+)\s*(?P<u>個|株)(?P<p>\(第(?P<a>\d+)回[^)]*\))?", sec):
            if x.group("w"):
                h = look[x.group("w")]
            elif x.group("n"):
                n = int(x.group("n"))
            else:
                k = int(x.group("a")) if after and x.group("a") else None if after else n
                if h and k in nos:
                    q = num(x.group("q"))
                    tot[(k, x.group("u"))] = tot.get((k, x.group("u")), 0) + (q or 0)
                    if h not in rows.setdefault(k, []):
                        rows[k].append(h)
        good = all((a and tot.get((k, "個")) == a) or (s and tot.get((k, "株")) == s) or (not a and any(q[0] == k for q in tot)) for k, a, s in trs)
        return full(rows) if good else None
    return tally(False) or tally(True)


def parse_deal(text):
    t = norm(text)
    i = t.find("第一部")
    body = t[i:] if i >= 0 else t
    d = {}
    d["ASR"] = bool(re.search(r"ファシリティ型自己株式取得|\(ASR\)|（ASR）", body))
    # 決議日は、募集の条件の注記（「(注)1.…の発行は、◯年◯月◯日開催の当社取締役会において決議…」）から取る。
    # 本文全体から探すと、過去の決議や更生手続の開始日を拾う（キャンバスで2023年、トーシンHDで更生手続の開始日）。
    # 書き方：2025年2月21日(金)(以下「発行決議日」という。)付の当社の取締役会決議／開催の取締役会にて
    RES = (DATE + r"(?:\([^)]*\)){0,2}\s*(?:に開催された|に開催した|開催の|付の|付|の)?\s*(?:当社の?)?(?:臨時)?"
           r"取締役会(?:\([^)]*\))?\s*(?:において|決議|の決議|で|にて)")
    # 最初の(注)が表の中の注記のこと（MSCB）があるので、前のほうの(注)を順に見る
    m = None
    for k in [x.start() for x in re.finditer(r"\(注\)", body[:60000])][:8]:
        m = re.search(RES, body[k:k + 3000])
        if m:
            break
    d["決議日"] = ymd(m) if m else None
    names = holders_of(body)
    d["割当予定先"] = "、".join(names) or None

    # 手取金：払込金額の総額・発行諸費用の概算額・差引手取概算額（見出しの3セルの後に数字が3つ）
    d["払込金額の総額"] = d["発行諸費用の概算額"] = d["差引手取概算額"] = None
    m = re.search(r"【新規発行による手取金の額】", body)
    if m:
        seg = body[m.end():m.end() + 1500]
        nums = [num(x) for x in re.findall(r"｜\s*([\d,]{4,})\s*(?=｜|\n)", "｜" + seg)]
        nums = [x for x in nums if x is not None][:3]
        if len(nums) == 3:
            d["払込金額の総額"], d["発行諸費用の概算額"], d["差引手取概算額"] = nums
        d["発行諸費用の内訳"] = first(r"発行諸費用の概算額(?:の内訳)?は、([^。]{5,400}?)(?:の合計額|です|であります|となります)", seg)
    else:
        d["発行諸費用の内訳"] = None
    d["発行諸費用率"] = (round(d["発行諸費用の概算額"] / d["払込金額の総額"], 4)
                     if d["発行諸費用の概算額"] and d["払込金額の総額"] else None)

    # 手取金の使途：具体的な使途｜金額｜支出予定時期 の行
    d["資金使途"] = []
    m = re.search(r"【手取金の使途】", body)
    if m:
        seg = body[m.end():m.end() + 4000]
        h = re.search(r"支出予定時期\s*｜", seg) or re.search(r"(?:支出|充当)予定(?:時期|期間|年月)\s*｜", seg)
        if h:
            cells = [c.strip() for c in seg[h.end():].split("｜")]
            row = []
            for c in cells:
                # 見出しが2段の表（本新株式｜本新株予約権｜合計）は、2段目を読み飛ばす
                if c == "合計" and not d["資金使途"] and row and not any(re.search(r"\d", x) for x in row):
                    row = []
                    continue
                if c.startswith("(注)") or re.match(r"^(合計|計|合\s*計)$", c):
                    break
                if not c:
                    continue
                row.append(c)
                # 時期のセル（2026年9月~2028年4月、2026年8月 など）で1行が終わる
                if re.search(r"\d{4}年\s*\d{1,2}月|以降|随時", c) and len(row) >= 2:
                    amt = next((x for x in reversed(row[:-1]) if re.fullmatch(r"[\d,]+(?:\.\d+)?\s*(?:百万円|千円|円|億円)?", x)), None)
                    what = " ".join(x for n, x in enumerate(row[:-1]) if x is not amt and not (n and re.fullmatch(r"[\d,]+(?:\.\d+)?|[-―—–]", x)))
                    d["資金使途"].append({"使途": re.sub(r"\s+", " ", what), "金額": amt, "支出予定時期": row[-1]})
                    row = []
        d["使途の単位"] = first(r"金額\s*[(（]([^)）]+)[)）]", seg) if m else None

    # 希薄化率
    # 希薄化率（議決権ベースを優先）。「希薄化率(…。以下同じです。)は45.88%」のように括弧の中に句点が入る。
    d["希薄化率"] = num(first(r"希薄化率[\s\S]{0,300}?は\s*(\d+(?:\.\d+)?)\s*%", body)
                     or first(r"議決権(?:の)?総数[^。]{0,40}?に対し(?:て)?\s*(\d+(?:\.\d+)?)\s*%", body)
                     or first(r"総議決権数の\s*(\d+(?:\.\d+)?)\s*%", body)
                     or first(r"(\d+(?:\.\d+)?)\s*%[^。]{0,40}?(?:の希薄化|希薄化が生じ)", body))
    # 貸株（割当予定先が株を借りるか）。割当予定先ごとに書かれることがあるので、文ごとに見る。
    # 「貸株を利用する予定」「貸株を継続する予定」「株券貸借契約を締結しております」→ 有、
    # 「締結する予定はありません」だけ → 無。
    sents = [x + "。" for x in re.split(r"。", body) if re.search(r"貸株|株券貸借|借株", x)]
    pos = [x for x in sents if re.search(r"(?:貸株|株券貸借|借株)[^。]{0,80}?(?:利用する予定|継続する予定|締結する予定であり|締結する予定です|締結しております|締結しました|締結します|を行う予定)", x)
           and not re.search(r"(?:貸株|株券貸借)[^。]{0,40}?予定はありません", x)]
    neg = [x for x in sents if re.search(r"予定はありません|締結しておりません|行っておりません|該当事項はありません", x)]
    d["貸株"] = "有" if pos else "無" if neg else ("記載あり" if sents else None)
    d["貸株の内容"] = (re.sub(r"\s+", " ", re.sub(r"^[\s\S]*?(?:取決めの内容|株券貸借に関する契約)\s*", "", pos[0])).strip()[:200]
                     if pos else None)
    if d["貸株"] in (None, "記載あり"):
        # 「…株券の貸借に関する事項について…取決めの内容 該当事項なし」「契約を締結しておらず、またその予定もありません」→ 無。
        # 「貸株契約を締結予定です」「貸株を（条件）行う予定です」「株式貸借契約を締結する予定です」→ 有。
        fb = flat(body)
        lend = [x + "。" for x in fb.split("。") if re.search(r"(?:貸株|株[券式]貸借|借株)", x)
                and re.search(r"締結(?:する)?予定です|締結(?:する)?予定であり|行う予定です|貸株契約の条件に基づき", x) and "空売りを目的として" not in x]
        head = re.search(r"株券の貸借に関する事項[^。]{0,90}?取決めの内容\s*(?:該当事項はございません|該当事項は?(?:なし|ありません)|該当なし|なし)", fb)
        none = re.search(r"株券(?:の)?貸借に関する契約を締結しておらず、またその予定もありません", fb)
        if lend:
            d["貸株"], d["貸株の内容"] = "有", lend[0].strip()[-200:]
        elif head or none:
            d["貸株"] = "無"
    d["貸株の相手"] = stock_lender(body) if d["貸株"] in ("有", "記載あり") else None
    if d["貸株"] == "記載あり" and d["貸株の相手"]:
        d["貸株"] = "有"
    trs = tranches(body)
    d["回号"] = [parse_tranche(no, kind, s) for no, kind, s in trs]
    # 条項（行使指定・停止指定・行使コミット・コール・プット）は注記にまとめて書かれるので、本文全体から読む
    per, raws = clauses(body, list(dict.fromkeys(no for no, _, _ in trs)), int(d["決議日"][:4]) if d["決議日"] else None,
                        [no for no, kind, _ in trs if kind != "新株予約権"])
    strength = exercise_kind(body)
    for x, (no, kind, s) in zip(d["回号"], trs):
        c = {k: dict(v) for k, v in per[no].items()}
        if (c.get("行使指定") or {}).get("有無") == "有":
            c["行使指定"]["強さ"] = strength
        c["コール"] = call_clause(s, body, no)
        raw = c["コール"].pop("原文", None)
        same = next((r for r in raws if r["条項"] == "コール" and r["文"] == raw), None)
        if same:
            same["回号"].append(no)
        elif raw:
            raws.append({"条項": "コール", "回号": [no], "文": raw})
        x["条項"] = c
        x["プット"], x["停止指定"] = c["プット"]["有無"], c["停止指定"]["有無"]
        full = x.get("修正条項の文")
        if x["修正条項付"] and full:
            x["修正条項の要約"], _ = reset_short(full, bool(re.search(r"行使(?:の際|請求)|都度", x.get("修正頻度") or "")))
            if x["修正条項の要約"]:
                same = next((r for r in raws if r["条項"] == "行使価額修正条項" and r["文"] == full), None)
                if same:
                    same["回号"].append(no)
                else:
                    raws.append({"条項": "行使価額修正条項", "回号": [no], "文": full})
        if x["種類"] == "新株予約権" and not x.get("1個当たり株数") and x.get("発行数_個") and x.get("潜在株式数") \
                and x["潜在株式数"] % x["発行数_個"] == 0:
            x["1個当たり株数"] = x["潜在株式数"] // x["発行数_個"]
    d["条項の原文"] = raws
    if len(d["回号"]) > 1:
        by = split_holders(body, names, [(x["回号"], x.get("発行数_個"), x.get("潜在株式数")) for x in d["回号"]])
        for x in d["回号"]:
            x["割当先"] = "、".join(by[x["回号"]]) if by else None
    # 発行概要・会社概要の表のための項目
    init = next((x["当初行使価額"] for x in d["回号"] if x["修正条項付"] and x["当初行使価額"]),
                next((x["当初行使価額"] for x in d["回号"] if x["当初行使価額"]), None))
    d["基準株価"] = base_price(body, init, d["決議日"])
    # 条件決定日がある案件は、条件決定日の前日の株価で条件が決まる。発行決議日の前日の株価は使わない
    d["条件決定日"] = pricing_day(body)
    if d["条件決定日"] and d["条件決定日"] != "未定":
        got = d["基準株価"]
        near = got and got["日"] and 0 < (date.fromisoformat(d["条件決定日"]) - date.fromisoformat(got["日"])).days <= 5
        d["基準株価"] = pricing_price(body, d["条件決定日"]) or (got if near else None)
    d["発行済株式総数"], d["議決権総数"] = share_base(body)
    if d["決議日"] is None:
        # 「本新株予約権の発行は、2025年12月3日付で会社法第370条…に基づく取締役会決議に代わる書面決議」
        m = re.search(r"発行(?:について)?は、?\s*" + DATE + r"[^。]{0,60}?取締役会決議", flat(body)[:60000])
        d["決議日"] = ymd(m) if m else None
    d["本店"] = re.split(r"\s*[(（](?:注|上記|同所|[^()（）]*(?:登記上|移転))", flat(first(r"【本店の所在の場所】[\s｜]*([^｜]+?)\s*｜", t)) or "")[0].strip() or None
    m = re.search(r"東京証券取引所[\s(（]*(プライム|スタンダード|グロース)|(名古屋|札幌|福岡)証券取引所", body)
    d["市場_届出書"] = (m.group(1) or f"{m.group(2)}証券取引所") if m else None
    d["複数回号"] = "有" if len([x for x in d["回号"] if x["種類"] == "新株予約権"]) > 1 else "無"
    return d
