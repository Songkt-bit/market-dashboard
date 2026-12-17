"""하락장(고점 → 저점 → 회복) 사이클 탐지 엔진 — Page 17 '하락장 비교'에서 사용.

Streamlit에 의존하지 않는 순수 pandas 코드라 따로 테스트할 수 있습니다.

규칙 (기본값: 최소 하락폭 20%, 저점 확정 최소 반등폭 80%)
---------------------------------------------------------------------------
상태 기계로 종가를 하루씩 훑습니다.

  [상승 국면]  지금까지의 최고 종가 P(고점 후보)를 따라갑니다.
               종가가 P × (1 − 20%) 이하로 내려오면 → P가 '고점'으로 확정되고 하락 국면 시작.
  [하락 국면]  최저 종가 T(저점 후보)를 따라갑니다. 다음 중 하나가 되면 T가 '저점'으로 확정:
                 (a) 종가가 T × (1 + 80%) 이상으로 반등
                 (b) 종가가 그때까지의 누적 최고 종가를 넘어섬(= 하락장이 완전히 끝남)
               확정되면 상승 국면으로 돌아가고, 저점 이후의 최고 종가를 새 고점 후보로 삼습니다.

(b)가 없으면 '-22% 후 +28%로 신고가 → 다시 -30%' 같은 경우 두 번째 하락을 놓치고,
반대로 '원래 고점 회복'을 (b) 대신 쓰면 반등 고점 회차(예: SOX 2010-04 고점)가 고점을
잠깐 넘었다는 이유만으로 확정돼 그 뒤의 자잘한 조정까지 별도 회차로 잡힙니다.
그래서 (b)는 '누적' 최고점을 넘었을 때만 적용합니다.

고점 유형
  - 누적 최고점: 자료 시작일부터 그 날까지 가장 높은 종가
  - 반등 고점:   직전 저점 이후 반등했지만 누적 최고점에는 못 미친 고점

회차별 수치
  - 직전 상승률/일수: 직전 '확정' 저점의 실제 저점일 종가 → 이번 고점 종가.
                      첫 회차만 자료 시작일 종가를 기준으로 합니다.
  - MDD/하락일:       고점 → 저점
  - 회복일:           저점 이후 처음으로 종가가 이번 고점 이상이 된 날
  - 반등일:           저점 → 회복일. 아직 회복 전이면 마지막 자료일까지(잠정, '*' 표시)
  - 일수는 모두 '달력 일수'입니다.
"""
from __future__ import annotations

import math

import pandas as pd
from dateutil.relativedelta import relativedelta

FORWARD_HORIZONS = [("1개월", 1), ("3개월", 3), ("6개월", 6), ("1년", 12), ("2년", 24)]
PEAK_ATH = "누적 최고점"
PEAK_REBOUND = "반등 고점"


# ---------------------------------------------------------------------------
# 기간 표기
# ---------------------------------------------------------------------------
def fmt_span(d0, d1) -> str:
    """두 날짜 사이를 'N년 M개월'로. 1개월이 안 되면 '1개월 미만'."""
    if d0 is None or d1 is None or pd.isna(d0) or pd.isna(d1):
        return "—"
    rd = relativedelta(pd.Timestamp(d1).to_pydatetime(), pd.Timestamp(d0).to_pydatetime())
    y, m = rd.years, rd.months
    if y <= 0 and m <= 0:
        return "1개월 미만"
    parts = []
    if y > 0:
        parts.append(f"{y}년")
    if m > 0:
        parts.append(f"{m}개월")
    return " ".join(parts)


def fmt_days(days) -> str:
    """평균·중앙값처럼 날짜 쌍이 없는 일수를 개월로 반올림해 'N년 M개월'로."""
    if days is None or (isinstance(days, float) and math.isnan(days)):
        return "—"
    months = int(round(float(days) / 30.4375))
    if months <= 0:
        return "1개월 미만"
    y, m = divmod(months, 12)
    return " ".join(p for p in [f"{y}년" if y else "", f"{m}개월" if m else ""] if p)


# ---------------------------------------------------------------------------
# 회차 탐지
# ---------------------------------------------------------------------------
def detect_episodes(close: pd.Series, drop: float = 0.20, rebound: float = 0.80) -> list[dict]:
    """종가 시계열에서 하락장 회차 목록을 돌려줍니다. drop·rebound는 비율(0.20 = 20%)."""
    s = close.dropna().astype(float)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    if len(s) < 2:
        return []
    dates = s.index
    vals = s.to_numpy()
    n = len(vals)

    episodes: list[dict] = []
    state = "rising"
    p_i = 0                      # 고점 후보 위치
    t_i = None                   # 저점 후보 위치
    ath = vals[0]                # 오늘 '이전'까지의 누적 최고 종가
    ath_at = [0.0] * n           # 각 날짜까지(그날 포함)의 누적 최고
    prev_trough_i = 0            # 직전 확정 저점(첫 회차는 자료 시작일)
    prev_trough_is_start = True
    cur = None                   # 진행 중인 회차

    for i in range(n):
        c = vals[i]
        ath_before = ath
        if c > ath:
            ath = c
        ath_at[i] = ath

        if state == "rising":
            if c > vals[p_i]:
                p_i = i
            if c <= vals[p_i] * (1 - drop):
                pv = vals[p_i]
                cur = {
                    "peak_i": p_i,
                    "peak_type": PEAK_ATH if pv >= ath_at[p_i] - 1e-9 else PEAK_REBOUND,
                    "prev_i": prev_trough_i,
                    "prev_is_start": prev_trough_is_start,
                }
                state = "falling"
                t_i = i
        else:  # falling
            if c < vals[t_i]:
                t_i = i
            elif c >= vals[t_i] * (1 + rebound) or c > ath_before:
                cur["trough_i"] = t_i
                cur["confirm_i"] = i
                cur["confirmed"] = True
                episodes.append(cur)
                prev_trough_i, prev_trough_is_start = t_i, False
                # 저점 이후 최고 종가가 새 고점 후보
                seg = vals[t_i + 1:i + 1]
                p_i = t_i + 1 + int(seg.argmax()) if len(seg) else i
                state = "rising"
                cur = None

    if cur is not None:          # 아직 저점이 확정되지 않은 진행 중 회차
        cur["trough_i"] = t_i
        cur["confirm_i"] = None
        cur["confirmed"] = False
        episodes.append(cur)

    last_date = dates[-1]
    out = []
    for k, e in enumerate(episodes, start=1):
        pi, ti, qi = e["peak_i"], e["trough_i"], e["prev_i"]
        peak_d, trough_d, prev_d = dates[pi], dates[ti], dates[qi]
        peak_v, trough_v, prev_v = vals[pi], vals[ti], vals[qi]
        after = s.iloc[ti + 1:]
        rec = after[after >= peak_v]
        rec_d = rec.index[0] if len(rec) else None
        rec_v = float(rec.iloc[0]) if len(rec) else None
        fwd = {}
        for label, months in FORWARD_HORIZONS:
            target = trough_d + pd.DateOffset(months=months)
            if not e["confirmed"] or target > last_date:
                fwd[label] = None
            else:
                v = s.loc[:target].iloc[-1]
                fwd[label] = (v / trough_v - 1) * 100
        out.append({
            "no": k,
            "peak_type": e["peak_type"],
            "peak_date": peak_d, "peak": peak_v,
            "prev_date": prev_d, "prev": prev_v, "prev_is_start": e["prev_is_start"],
            "rise_pct": (peak_v / prev_v - 1) * 100,
            "rise_days": (peak_d - prev_d).days,
            "trough_date": trough_d, "trough": trough_v,
            "trough_confirmed": e["confirmed"],
            "confirm_date": dates[e["confirm_i"]] if e["confirm_i"] is not None else None,
            "mdd": (trough_v / peak_v - 1) * 100,
            "fall_days": (trough_d - peak_d).days,
            "recovery_date": rec_d, "recovery": rec_v,
            "recovered": rec_d is not None,
            "rebound_days": ((rec_d if rec_d is not None else last_date) - trough_d).days,
            "total_days": (rec_d - peak_d).days if rec_d is not None else None,
            "fwd": fwd,
        })
    return out


# ---------------------------------------------------------------------------
# 표
# ---------------------------------------------------------------------------
def episode_label(e: dict) -> str:
    lab = f"{e['no']}회 · {e['peak_type']}"
    if not e["trough_confirmed"]:
        lab += " · 저점 잠정"
    return lab


def episodes_table(eps: list[dict]) -> pd.DataFrame:
    """'하락 반등' 보기용 표(숫자는 숫자 그대로, 기간만 문자열)."""
    rows = []
    for e in eps:
        rows.append({
            "회차 · 고점 유형": episode_label(e),
            "고점일": e["peak_date"].date(),
            "고점": e["peak"],
            "직전 상승률": e["rise_pct"],
            "직전 상승일수": e["rise_days"],
            "직전 상승 기간": fmt_span(e["prev_date"], e["peak_date"]),
            "저점일": e["trough_date"].date(),
            "저점": e["trough"],
            "MDD": e["mdd"],
            "하락일": e["fall_days"],
            "하락 기간": fmt_span(e["peak_date"], e["trough_date"]),
            "회복일": e["recovery_date"].date() if e["recovered"] else None,
            "회복 지수": e["recovery"],
            "반등일": e["rebound_days"],
            "반등 기간": (fmt_span(e["trough_date"], e["recovery_date"]) if e["recovered"]
                       else fmt_span(e["trough_date"], e["trough_date"] + pd.Timedelta(days=e["rebound_days"])) + "*"),
        })
    return pd.DataFrame(rows)


def returns_table(eps: list[dict]) -> pd.DataFrame:
    """'전체 기간·수익률' 보기용 표: 고점→회복 전체 기간과 저점 이후 수익률."""
    rows = []
    for e in eps:
        r = {
            "회차 · 고점 유형": episode_label(e),
            "고점일": e["peak_date"].date(),
            "저점일": e["trough_date"].date(),
            "회복일": e["recovery_date"].date() if e["recovered"] else None,
            "MDD": e["mdd"],
            "전체(일)": e["total_days"],
            "전체 기간": fmt_span(e["peak_date"], e["recovery_date"]) if e["recovered"] else "—",
        }
        for label, _ in FORWARD_HORIZONS:
            r[f"저점 후 {label}"] = e["fwd"][label]
        rows.append(r)
    return pd.DataFrame(rows)


def summary_rows(eps: list[dict]) -> pd.DataFrame:
    """평균·중앙값. 저점이 잠정인 회차는 제외하고, 반등 관련 값은 회복이 끝난 회차만 씁니다."""
    done = [e for e in eps if e["trough_confirmed"]]
    rec = [e for e in done if e["recovered"]]
    if not done:
        return pd.DataFrame()

    def agg(fn, values):
        v = pd.Series([x for x in values if x is not None], dtype=float)
        return float(fn(v)) if len(v) else None

    out = []
    for name, fn in [("평균", pd.Series.mean), ("중앙값", pd.Series.median)]:
        rise_d = agg(fn, [e["rise_days"] for e in done])
        fall_d = agg(fn, [e["fall_days"] for e in done])
        reb_d = agg(fn, [e["rebound_days"] for e in rec])
        tot_d = agg(fn, [e["total_days"] for e in rec])
        row = {
            "구분": name,
            "직전 상승률": agg(fn, [e["rise_pct"] for e in done]),
            "직전 상승일수": rise_d, "직전 상승 기간": fmt_days(rise_d),
            "MDD": agg(fn, [e["mdd"] for e in done]),
            "하락일": fall_d, "하락 기간": fmt_days(fall_d),
            "반등일": reb_d, "반등 기간": fmt_days(reb_d),
            "전체(일)": tot_d, "전체 기간": fmt_days(tot_d),
        }
        for label, _ in FORWARD_HORIZONS:
            row[f"저점 후 {label}"] = agg(fn, [e["fwd"][label] for e in done])
        out.append(row)
    return pd.DataFrame(out)


def forward_counts(eps: list[dict]) -> dict:
    return {label: sum(1 for e in eps if e["fwd"][label] is not None) for label, _ in FORWARD_HORIZONS}


def comparison_table(eps: list[dict], labels: dict | None = None, at_day: int | None = None,
                     close: pd.Series | None = None) -> pd.DataFrame:
    """선택한 회차를 열로 세운 세로 비교표(모든 값 문자열)."""
    labels = labels or {}
    cols = {}
    for e in eps:
        lab = labels.get(e["no"], f"{e['no']}회")
        rec = e["recovered"]
        col = {
            "회차 · 고점 유형": f"{e['no']}회 · {e['peak_type']}",
            "고점일": f"{e['peak_date']:%Y-%m-%d}",
            "고점": f"{e['peak']:,.2f}",
            "직전 상승률": f"{e['rise_pct']:+.1f}%",
            "직전 상승일수": f"{e['rise_days']:,}",
            "직전 상승 기간": fmt_span(e["prev_date"], e["peak_date"]),
            "저점일": f"{e['trough_date']:%Y-%m-%d}" + ("" if e["trough_confirmed"] else " (잠정)"),
            "저점": f"{e['trough']:,.2f}",
            "MDD": f"{e['mdd']:.1f}%",
            "하락일": f"{e['fall_days']:,}",
            "하락 기간": fmt_span(e["peak_date"], e["trough_date"]),
            "회복일": f"{e['recovery_date']:%Y-%m-%d}" if rec else "—",
            "회복 지수": f"{e['recovery']:,.2f}" if rec else "—",
            "반등일": f"{e['rebound_days']:,}" + ("" if rec else "*"),
            "반등 기간": (fmt_span(e["trough_date"], e["recovery_date"]) if rec
                       else fmt_span(e["trough_date"], e["trough_date"] + pd.Timedelta(days=e["rebound_days"])) + "*"),
            "전체(일)": f"{e['total_days']:,}" if rec else "—",
            "전체 기간": fmt_span(e["peak_date"], e["recovery_date"]) if rec else "—",
        }
        for label, _ in FORWARD_HORIZONS:
            v = e["fwd"][label]
            col[f"저점 후 {label}"] = f"{v:+.1f}%" if v is not None else "—"
        if at_day is not None and close is not None:
            p = peak_path(close, e["peak_date"], at_day)
            col[f"고점 후 {at_day}일 수준"] = (f"{p.iloc[at_day]:.2f}" if len(p) > at_day else "—")
        cols[lab] = col
    return pd.DataFrame(cols)


# ---------------------------------------------------------------------------
# 경로 비교 (고점 = 100, 달력일 기준)
# ---------------------------------------------------------------------------
def peak_path(close: pd.Series, peak_date, days: int) -> pd.Series:
    """고점일을 0일, 고점 종가를 100으로 맞춘 달력일 경로. 휴장일은 직전 거래일 종가.
    자료가 끝난 뒤의 날은 포함하지 않습니다."""
    s = close.dropna()
    peak_date = pd.Timestamp(peak_date)
    end = min(peak_date + pd.Timedelta(days=days), s.index[-1])
    seg = s.loc[peak_date:end]
    if seg.empty:
        return pd.Series(dtype=float)
    cal = pd.date_range(peak_date, end, freq="D")
    seg = seg.reindex(cal, method="ffill")
    out = seg / float(s.loc[peak_date]) * 100
    out.index = (out.index - peak_date).days
    return out


def worst_peak_in_window(close: pd.Series, start, end=None):
    """[start, end] 안의 날짜 중 '그 날 이후 최저 종가까지의 낙폭'이 가장 큰 날(=연중 고점 기준선).
    반환: (고점일, 이후 최대 낙폭 %)"""
    s = close.dropna()
    fut_min = s[::-1].cummin()[::-1]
    dd_after = fut_min / s - 1
    win = dd_after.loc[pd.Timestamp(start):(pd.Timestamp(end) if end is not None else None)]
    if win.empty:
        return None, None
    d = win.idxmin()
    return d, float(win.loc[d]) * 100


def path_similarity(close: pd.Series, eps: list[dict], ref_peak, horizons=(30, 91, 182, 365)) -> pd.DataFrame:
    """기준선(ref_peak 이후 오늘까지)과 각 과거 회차의 같은 구간 경로를 비교(RMSE, 고점=100 기준).
    같은 고점 회차와 비교 구간이 모자란 회차는 뺍니다. 각 회차가 그 뒤에 움직인 폭도 붙입니다."""
    s = close.dropna()
    ref_peak = pd.Timestamp(ref_peak)
    D = (s.index[-1] - ref_peak).days
    if D < 5:
        return pd.DataFrame()
    ref = peak_path(s, ref_peak, D)
    rows = []
    for e in eps:
        if e["peak_date"] == ref_peak:
            continue
        p = peak_path(s, e["peak_date"], D + max(horizons))
        if len(p) <= D:
            continue
        diff = (p.iloc[:D + 1].to_numpy() - ref.iloc[:D + 1].to_numpy())
        row = {
            "no": e["no"], "peak_date": e["peak_date"], "peak_type": e["peak_type"], "mdd": e["mdd"],
            "rmse": float((diff ** 2).mean() ** 0.5),
            "level_at_D": float(p.iloc[D]),
        }
        for h in horizons:
            row[f"next_{h}"] = (float(p.iloc[D + h]) / float(p.iloc[D]) - 1) * 100 if len(p) > D + h else None
        rows.append(row)
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values("rmse").reset_index(drop=True)


def drawdown_series(close: pd.Series) -> pd.Series:
    s = close.dropna()
    return (s / s.cummax() - 1) * 100
