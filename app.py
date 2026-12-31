import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import datetime
import math
import requests
import io
import json
import os
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
import bear_market as bm   # Page 17 하락장 비교 엔진(순수 pandas)

# ---------------------------------------------------------------------------
# KRX 로그인 자격증명 주입 — 반드시 pykrx 임포트 "앞"에 있어야 합니다
# ---------------------------------------------------------------------------
# 한국거래소 정보데이터시스템(data.krx.co.kr)이 2025-12-27부터 회원제
# 'KRX Data Marketplace'로 전환되면서 데이터 조회에 로그인이 필수가 됐습니다.
# (조회 자체는 여전히 무료. AI 봇 스크래핑으로 인한 서버 부하가 이유라고 밝힘)
# 비로그인 요청은 빈 응답이 오는데, pykrx 내부의 dataframe_empty_handler가 예외를
# 삼키고 빈 DataFrame을 돌려주기 때문에 "휴장일"과 "로그인 실패"가 구분되지 않고,
# 결국 get_nearest_business_day_in_a_week()의 df.index[-1]에서
# `IndexError: index -1 is out of bounds for axis 0 with size 0` 로 터집니다.
#
# pykrx 1.2.9는 환경변수 KRX_ID / KRX_PW로 로그인하는데, 이 로그인은
# pykrx.website.comm.webio 모듈이 임포트되는 그 순간 단 한 번 수행됩니다.
# 그래서 아래 주입 코드가 `from pykrx import ...` 보다 반드시 위에 와야 합니다.
#
# 설정 방법 (ECOS_API_KEY와 동일):
#   로컬  → .streamlit/secrets.toml 에
#             KRX_ID = "아이디"
#             KRX_PW = "비밀번호"
#   배포  → 앱 Settings → Secrets 에 같은 두 줄 추가
# ※ 네이버/카카오 간편가입 계정은 여기 쓸 비밀번호가 없습니다.
#    data.krx.co.kr 에서 ID/비밀번호를 직접 쓰는 일반 회원가입으로 만들어주세요.
def _inject_krx_credentials() -> bool:
    try:
        krx_id = st.secrets.get("KRX_ID", "")
        krx_pw = st.secrets.get("KRX_PW", "")
    except Exception:
        krx_id = krx_pw = ""
    krx_id = krx_id or os.environ.get("KRX_ID", "")
    krx_pw = krx_pw or os.environ.get("KRX_PW", "")
    if krx_id and krx_pw:
        os.environ["KRX_ID"] = krx_id
        os.environ["KRX_PW"] = krx_pw
        return True
    return False


KRX_LOGIN_CONFIGURED = _inject_krx_credentials()

# pykrx는 코스피 종목 리스트/시세 조회(Page 10)에만 필요한 선택적 의존성입니다.
# requirements.txt에 pykrx가 없거나 설치가 실패하면 여기서 조용히 꺼두고, 해당 탭에서만
# 안내 메시지를 띄웁니다. (ImportError뿐 아니라 pykrx 내부 의존성 문제로 다른 종류의
# 예외가 날 수도 있어서 넓게 잡아, 전체 앱이 죽지 않고 이 기능만 비활성화되게 합니다)
try:
    from pykrx import stock as pykrx_stock
    PYKRX_AVAILABLE = True
    PYKRX_IMPORT_ERROR = None
except Exception as e:
    PYKRX_AVAILABLE = False
    PYKRX_IMPORT_ERROR = f"{type(e).__name__}: {e}"

# 1. 웹페이지 기본 설정
st.set_page_config(page_title="잡동사니 모음집", layout="wide")
st.title("잡동사니 모음집")

# 모든 Plotly 차트에 📋 복사 / 💾 저장 버튼 (마우스를 올리면 나오는 우상단 도구막대 맨 앞에 표시)
# components.html은 같은 출처의 iframe이라 부모 문서에 <script>를 심어 부모 쪽에서 실행되게 합니다
# (iframe 안에서 만든 함수는 Streamlit 재실행으로 iframe이 바뀌면 끊길 수 있음).
# 이미지는 Plotly.toImage(2배 해상도) → 앱 배경색 위에 합성해 투명 배경이 카톡 등에서 검게 보이지 않게 함.
_CAPTURE_JS = r"""
(() => {
  if (window.__chartCapture) return; window.__chartCapture = true;
  const css = document.createElement('style');
  css.textContent = `
    .modebar-group.cap-bar{display:inline-flex;gap:3px;padding-right:6px!important}
    .cap-bar button{font:11px sans-serif;padding:1px 6px;border:1px solid rgba(128,128,128,.4);border-radius:5px;
      background:var(--cap-bg,#fff);color:#555;cursor:pointer;line-height:18px}
    .cap-bar button:hover{filter:brightness(.93)}
    .cap-toast{position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#222;color:#fff;
      padding:8px 14px;border-radius:8px;font:13px sans-serif;z-index:99999}`;
  document.head.appendChild(css);
  const toast = (m) => { const t = document.createElement('div'); t.className = 'cap-toast'; t.textContent = m;
    document.body.appendChild(t); setTimeout(() => t.remove(), 2500); };
  const bg = () => getComputedStyle(document.querySelector('.stApp') || document.body).backgroundColor || '#fff';
  const name = (gd) => ((gd._fullLayout.title && gd._fullLayout.title.text) || 'chart')
      .replace(/<[^>]+>/g, '').replace(/[\\/:*?"<>|]/g, '').replace(/\s+/g, ' ').trim().slice(0, 60) || 'chart';
  async function shot(gd) {
    const L = gd._fullLayout, s = 2;
    const url = await Plotly.toImage(gd, {format: 'png', scale: s, width: L.width, height: L.height});
    const img = new Image(); img.src = url; await img.decode();
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height;
    const x = c.getContext('2d'); x.fillStyle = bg(); x.fillRect(0, 0, c.width, c.height); x.drawImage(img, 0, 0);
    return new Promise(r => c.toBlob(r, 'image/png'));
  }
  async function copy(gd) {   // 클릭 직후 동기적으로 write를 호출해야 권한 유지 → 이미지는 Promise로 넘김
    try { await navigator.clipboard.write([new ClipboardItem({'image/png': shot(gd)})]);
          toast('차트 이미지가 복사됐습니다 — 붙여넣기(Ctrl+V)'); }
    catch (e) { toast('복사 실패 — 💾 저장을 이용하세요 (' + e.name + ')'); }
  }
  async function save(gd) {
    const b = await shot(gd), a = document.createElement('a'), d = new Date();
    a.href = URL.createObjectURL(b);
    a.download = `${name(gd)}_${d.getFullYear()}${String(d.getMonth()+1).padStart(2,'0')}${String(d.getDate()).padStart(2,'0')}.png`;
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  function add() {   // 도구막대는 Plotly가 다시 그리면 사라지므로 DOM 변화마다 없는 곳에만 다시 붙임
    document.querySelectorAll('.js-plotly-plot .modebar').forEach(mb => {
      if (mb.querySelector('.cap-bar')) return;
      const gd = mb.closest('.js-plotly-plot');
      gd.style.setProperty('--cap-bg', bg());
      const bar = document.createElement('div'); bar.className = 'modebar-group cap-bar';
      [['📋 복사', copy], ['💾 저장', save]].forEach(([t, f]) => {
        const b = document.createElement('button'); b.textContent = t; b.title = '차트 캡처';
        b.onclick = (e) => { e.stopPropagation(); f(gd); }; bar.appendChild(b); });
      mb.prepend(bar);
    });
  }
  new MutationObserver(add).observe(document.body, {childList: true, subtree: true}); add();
})();
"""
components.html(
    "<script>const d = window.parent.document; if (!d.getElementById('chart-capture')) {"
    " const s = d.createElement('script'); s.id = 'chart-capture'; s.textContent = " + json.dumps(_CAPTURE_JS) + ";"
    " d.head.appendChild(s); }</script>",
    height=0,
)

# 탭이 12개(+Page 8 내부 2개)로 늘어나면서 한 줄에 다 안 들어가 가로 스크롤이 생기는
# 문제를 CSS로 줄바꿈(wrap) 처리해 해결. 스크롤 대신 탭이 2~3줄로 나뉘어 표시됨.
# (Streamlit 최신 버전은 탭을 BaseWeb이 아니라 react-aria 기반 [role="tablist"]로
# 렌더링하므로 data-baseweb 셀렉터가 아니라 이 쪽을 타겟해야 함)
st.markdown(
    """
    <style>
    div[data-testid="stTabs"] [role="tablist"] {
        flex-wrap: wrap !important;
        overflow-x: visible !important;
        row-gap: 4px;
    }
    div[data-testid="stTabs"] [data-testid="stTab"] {
        white-space: nowrap;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# 2. 데이터 대상 정의
INDICES = {
    "코스피": "^KS11", "코스닥": "^KQ11", "S&P 500": "^GSPC",
    "나스닥 종합": "^IXIC", "다우존스 산업": "^DJI",
    "러셀 2000": "^RUT", "필라델피아 반도체": "^SOX"
}

FX_TICKERS = {
    "미국 달러 (USD/KRW)": "KRW=X", "일본 엔 100 (JPY/KRW)": "JPYKRW=X",
    "유럽연합 유로 (EUR/KRW)": "EURKRW=X", "중국 위안 (CNY/KRW)": "SYNTHETIC_CNYKRW",
    "달러/일본 엔 (USD/JPY)": "JPY=X", "유로/달러 (EUR/USD)": "EURUSD=X",
    "영국 파운드/달러 (GBP/USD)": "GBPUSD=X", "달러 인덱스 (DXY)": "DX-Y.NYB",
    "WTI 원유 ($/배럴)": "CL=F"
}

# ECOS(한국은행 경제통계시스템) Open API 설정
# 키는 코드에 직접 쓰지 않고 st.secrets로 읽습니다.
# 로컬: 프로젝트 루트에 .streamlit/secrets.toml 파일을 만들고
#   ECOS_API_KEY = "발급받은_인증키"
# 한 줄만 넣으면 됩니다. (.gitignore에 반드시 추가)
# Streamlit Community Cloud 배포 시에는 앱 Settings → Secrets에 동일하게 추가합니다.
ECOS_API_KEY = st.secrets.get("ECOS_API_KEY", "")
ECOS_BASE = "https://ecos.bok.or.kr/api"

# 기간 선택에 따른 시작일 계산 헬퍼 함수
def get_start_date(period_option):
    today = datetime.date.today()
    if period_option == "YTD":
        return datetime.date(today.year, 1, 1)
    elif period_option == "1년":
        return today - datetime.timedelta(days=365)
    elif period_option == "3년":
        return today - datetime.timedelta(days=365 * 3)
    elif period_option == "5년":
        return today - datetime.timedelta(days=365 * 5)
    elif period_option == "10년":
        return today - datetime.timedelta(days=365 * 10)
    elif period_option == "20년":
        return today - datetime.timedelta(days=365 * 20)
    else: # Max
        return datetime.date(2000, 1, 1)


# ===========================================================================
# 차트 Y축 배치 헬퍼 — 가격(지수)선과 MDD선을 위/아래로 확실히 갈라놓기
# ===========================================================================
# 예전엔 가격축은 plotly 자동에 맡기고 DD축만 [-65, 2] 같은 임의값으로 고정했는데,
# 두 가지 문제가 있었습니다.
#   (1) 기간 버튼(1년/3년/5년...)이나 종목에 따라 DD축 스케일이 제각각이라, 차트끼리
#       나란히 놓고 봐도 "이 회색선이 지금 몇 % 빠진 건지"가 눈으로 비교가 안 됨.
#   (2) 지수가 직전 최고점 근처에 있으면 가격선이 플롯 맨 위까지 올라가는데, DD도
#       그 시점엔 0% 부근(=역시 맨 위)이라 두 선이 겹쳐서 아무것도 안 보임.
#
# 그래서 엑셀로 그리던 참고 차트(로그 가격축 + 0~-200% MDD축)와 같은 방식으로 바꿉니다.
#   · DD축은 항상 [-100%, +2%] 고정  → 기간/종목이 뭐든 회색선의 높이 의미가 동일
#   · 가격축은 "데이터 최고점이 플롯 높이의 60% 지점에 오도록" 위쪽에 여백을 만듦
#     → 가격선은 아래 60%, DD선은 위 40%를 쓰게 되어 최고점 부근에서도 겹치지 않음
# 로그축일 때 plotly는 range를 log10 값으로 받으므로, 로그 공간에서 계산해 돌려줍니다.
DD_AXIS_MIN = -100.0    # MDD 축 하단(요청하신 "최대치 -100%")
DD_AXIS_MAX = 2.0       # 0% 선이 축 맨 끝에 붙어 잘리지 않도록 살짝 여유
DD_AXIS_DTICK = 20      # MDD 축 눈금 간격 (0, -20, -40, ... -100)
PRICE_BAND_TOP = 0.60   # 가격/지수선이 차지할 플롯 높이 비율 (아래에서부터)

# Page 6 괴리율선을 올려놓을 상단 띠 (0=플롯 바닥, 1=플롯 천장)
DISPARITY_BAND = (0.66, 0.97)


def band_axis_range(dmin, dmax, bottom_frac=0.0, top_frac=0.60,
                    pad_ratio=0.04, log=False):
    """데이터 구간 [dmin, dmax]가 플롯 높이의 [bottom_frac, top_frac] 띠 안에 딱 들어가도록
    축의 (min, max)를 역산합니다. 반환값을 plotly yaxis의 range에 그대로 넣으면 됩니다.
    log=True면 log10 공간에서 계산해 log10 값 쌍을 돌려줍니다(plotly 로그축 규격)."""
    try:
        dmin, dmax = float(dmin), float(dmax)
    except (TypeError, ValueError):
        return None
    if not (pd.notna(dmin) and pd.notna(dmax)):
        return None
    if log:
        if dmin <= 0 or dmax <= 0:
            return None
        dmin, dmax = math.log10(dmin), math.log10(dmax)
    if dmax <= dmin:
        dmax = dmin + (abs(dmin) * 0.01 + 0.01)
    pad = (dmax - dmin) * pad_ratio
    lo, hi = dmin - pad, dmax + pad
    frac = max(top_frac - bottom_frac, 0.05)
    span = (hi - lo) / frac
    axis_min = lo - bottom_frac * span
    return [axis_min, axis_min + span]


def price_axis_range(series, log=False, top_frac=PRICE_BAND_TOP):
    """가격/지수 시리즈를 플롯 하단 top_frac 비율 안으로 눌러 담는 축 범위.
    (여러 시리즈를 한 축에 그릴 땐 pd.concat 해서 넘기면 됩니다)"""
    s = pd.Series(series).dropna()
    if s.empty:
        return None
    return band_axis_range(s.min(), s.max(), 0.0, top_frac, log=log)


def apply_dd_axis(fig, title_text="DD (%)"):
    """보조 y축(오른쪽)을 MDD 전용 고정 축으로 세팅 + 0% 기준선"""
    fig.update_yaxes(
        title_text=title_text, range=[DD_AXIS_MIN, DD_AXIS_MAX],
        dtick=DD_AXIS_DTICK, ticksuffix="%", secondary_y=True,
    )
    fig.add_hline(y=0, line_dash="dot", line_color="rgba(120,120,120,0.45)",
                  line_width=1, secondary_y=True)
    return fig


# ---------------------------------------------------------------------------
# 제목 + 가로 범례 배치 (글자 겹침 방지)
# ---------------------------------------------------------------------------
# plotly는 제목과 legend(orientation="h", y=1.02)를 둘 다 플롯 위쪽 margin 영역에
# 그립니다. 그런데 기본으로 쓰던 margin(t=40~50)은 둘 중 하나가 겨우 들어갈 높이라,
# 제목이 길어지면 범례 글자와 같은 줄에서 포개져 보입니다.
# 그래서 상단 여백을 충분히 주고, 제목은 figure 최상단에(yref="container" 기준),
# 범례는 플롯 바로 위에 붙여 두 줄로 확실히 분리합니다.
TITLE_TOP_MARGIN = 92    # 제목과 범례를 함께 올릴 때
LEGEND_TOP_MARGIN = 56   # 범례만 있을 때


def apply_title_and_legend(fig, title_text=None, height=420,
                           l=20, r=20, b=20,
                           legend_x=0.5, legend_xanchor="center", title_size=15):
    """제목과 가로 범례가 겹치지 않도록 상단 여백·위치를 한 번에 잡아줍니다."""
    fig.update_layout(
        height=height,
        margin=dict(l=l, r=r, t=(TITLE_TOP_MARGIN if title_text else LEGEND_TOP_MARGIN), b=b),
        legend=dict(orientation="h", yanchor="bottom", y=1.02,
                    xanchor=legend_xanchor, x=legend_x),
    )
    if title_text:
        fig.update_layout(title=dict(
            text=title_text, x=0.01, xanchor="left", y=0.985, yanchor="top",
            font=dict(size=title_size),
        ))
    return fig


# 3. 데이터 수집 엔진
@st.cache_data(ttl=3600)
def get_summary_table_data():
    summary_tickers = {
        "코스피": "^KS11", "코스닥": "^KQ11", "S&P 500": "^GSPC",
        "나스닥 종합": "^IXIC", "다우존스 산업": "^DJI", "항셍": "^HSI",
        "니케이 225": "^N225", "미국 국채 5년": "^FVX",
        "미국 국채 10년": "^TNX", "미국 국채 30년": "^TYX", "달러/원": "KRW=X"
    }
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    results = []
    for name, ticker in summary_tickers.items():
        df = yf.download(ticker, start="2023-01-01", progress=False)
        if df.empty: continue
        close = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
        close = close.iloc[:, 0]

        yearly = close.groupby(close.index.year).last()
        val_23 = yearly.get(2023, None)
        val_24 = yearly.get(2024, None)
        val_25 = yearly.get(2025, None)
        val_today = close.iloc[-1]

        ytd = ((val_today / val_25) - 1) * 100 if pd.notna(val_25) and val_25 != 0 else 0
        results.append({
            "최근": name, "2023 종가": val_23, "2024 종가": val_24,
            "2025 종가": val_25, today_str: val_today, "YTD": ytd
        })
    return pd.DataFrame(results), today_str

@st.cache_data(ttl=3600)
def get_kospi_heatmap_data():
    df = yf.download("^KS11", start="1996-12-01", progress=False)
    if df.empty: return pd.DataFrame()

    close = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
    close = close.iloc[:, 0]

    monthly_close = close.resample('ME').last()
    monthly_ret = monthly_close.pct_change() * 100

    yearly_close = close.resample('YE').last()
    yearly_ret = yearly_close.pct_change() * 100
    yearly_ret.index = yearly_ret.index.year

    df_ret = pd.DataFrame({'Return': monthly_ret})
    df_ret['Year'] = df_ret.index.year
    df_ret['Month'] = df_ret.index.month

    pivot = df_ret.pivot(index='Year', columns='Month', values='Return')
    cols = list(range(1, 13))
    pivot = pivot.reindex(columns=cols)
    pivot['연간수익'] = yearly_ret
    pivot = pivot[pivot.index >= 1997]

    avg_all = pivot.mean()
    avg_2000 = pivot[pivot.index >= 2000].mean()
    avg_2010 = pivot[pivot.index >= 2010].mean()
    avg_2020 = pivot[pivot.index >= 2020].mean()

    win_rate = ((pivot > 0).sum() / pivot.notna().sum()) * 100

    summary = pd.DataFrame([
        avg_all, avg_2000, avg_2010, avg_2020, win_rate
    ], index=['average', '2000년이후', '2010년이후', '2020년이후', '상승확률'])

    full_df = pd.concat([pivot, summary])
    full_df.columns = [f"{c}월" for c in range(1, 13)] + ['연간수익']
    return full_df

@st.cache_data(ttl=3600)
def get_market_data(start_date_str):
    data = {}
    for name, ticker in INDICES.items():
        df = yf.download(ticker, start=start_date_str, progress=False)
        if not df.empty:
            df = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
            close = df.iloc[:, 0].dropna()
            if len(close) > 0:
                dd = ((close / close.cummax()) - 1) * 100
                data[name] = pd.DataFrame({'Close': close, 'DD': dd})
    return data


USD_INDICES = {"코스피": "^KS11", "코스닥": "^KQ11"}


@st.cache_data(ttl=3600)
def get_usd_index_data(start_date_str):
    """코스피·코스닥을 원/달러 환율(KRW=X)로 나눠 달러 기준으로 환산(= 외국인이 보는 지수).
    시작일을 100으로 맞춘 원화·달러 지수와 각각의 낙폭(DD)을 돌려줍니다.
    반환: ({이름: DataFrame[KRW, USD, FX, DD_KRW, DD_USD]}, 오류 메시지)"""
    try:
        fx_raw = yf.download("KRW=X", start=start_date_str, progress=False)
    except Exception as e:
        return {}, f"환율 조회 실패: {type(e).__name__}: {e}"
    if fx_raw is None or fx_raw.empty:
        return {}, "원/달러 환율(KRW=X)을 불러오지 못했습니다."
    fx = fx_raw["Close"]
    fx = (fx.iloc[:, 0] if isinstance(fx, pd.DataFrame) else fx).dropna()
    out = {}
    for name, ticker in USD_INDICES.items():
        raw = yf.download(ticker, start=start_date_str, progress=False)
        if raw is None or raw.empty:
            continue
        px = raw["Close"]
        px = (px.iloc[:, 0] if isinstance(px, pd.DataFrame) else px).dropna()
        # 한국 휴장일과 환율 거래일이 다를 수 있어 지수 거래일 기준으로 직전 환율을 가져온다
        fx_aligned = fx.reindex(px.index, method="ffill").dropna()
        px = px.loc[fx_aligned.index]
        if len(px) < 2:
            continue
        krw = px / px.iloc[0] * 100
        usd_raw = px / fx_aligned
        usd = usd_raw / usd_raw.iloc[0] * 100
        out[name] = pd.DataFrame({
            "KRW": krw, "USD": usd, "FX": fx_aligned,
            "DD_KRW": (krw / krw.cummax() - 1) * 100,
            "DD_USD": (usd / usd.cummax() - 1) * 100,
        })
    return out, ("" if out else "지수 데이터를 불러오지 못했습니다.")


# ---------------------------------------------------------------------------
# Page 1 부가 기능 — 지수별 하락 빈도(몇 년에 한 번씩 -X% 낙폭이 오는지)
# ---------------------------------------------------------------------------
# "N년당 1회" 계산 방식: 전고점(사상 최고 종가) 갱신 시점을 기준으로 데이터를
# 구간(episode)으로 나눕니다 — 한 구간은 "어느 전고점"부터 "그 다음 새 전고점을
# 찍기 직전"까지입니다. 각 구간에서 도달한 최대 낙폭(trough)이 기준선(-10%~-30%)을
# 넘었으면 그 구간을 1회로 집계합니다.
# 이렇게 구간 단위로 세는 이유: 하나의 긴 하락장(예: 2008년 금융위기) 동안 지수가
# -10%, -15%, -20% 선을 오르내리며 여러 번 넘나들 수 있는데, 이를 매번 별도
# 사건으로 세면(=일별 교차 카운트) 같은 하락장이 수십 번으로 중복 집계되어
# "몇 년에 한 번"이라는 체감과 맞지 않게 됩니다. 전고점 경신 전까지는 아직
# 같은 하락 국면이 이어지는 것으로 보고 하나로 묶습니다.
# 전체 데이터 기간(년) ÷ 발생 횟수 = 평균 몇 년에 한 번 오는지.
DD_FREQ_TICKERS = {"S&P 500": "^GSPC", "코스피": "^KS11"}
DD_FREQ_THRESHOLDS = [10, 15, 20, 25, 30]
DD_FREQ_START = "1990-01-01"  # 야후 파이낸스가 제공하는 최대한 이른 시점부터 조회


@st.cache_data(ttl=3600)
def get_drawdown_frequency_data():
    """지수별로 [10,15,20,25,30]% 낙폭 발생 횟수 및 평균 주기(년)를 계산합니다."""
    rows = []
    for name, ticker in DD_FREQ_TICKERS.items():
        df = yf.download(ticker, start=DD_FREQ_START, progress=False)
        if df.empty:
            continue
        close = df['Close'] if not isinstance(df.columns, pd.MultiIndex) else df['Close'].iloc[:, 0]
        close = close.dropna()
        if len(close) < 2:
            continue
        dd = (close / close.cummax() - 1) * 100
        n_years = (close.index[-1] - close.index[0]).days / 365.25

        # 전고점 경신일(=사상 최고 종가를 새로 찍은 날)마다 새 구간을 시작
        is_new_high = (close >= close.cummax())
        episode_id = is_new_high.cumsum()
        trough_per_episode = dd.groupby(episode_id).min()

        row = {
            "지수": name,
            "데이터 시작일": close.index[0].strftime("%Y-%m-%d"),
            "기간(년)": n_years,
        }
        for th in DD_FREQ_THRESHOLDS:
            events = int((trough_per_episode <= -th).sum())
            row[f"_{th}_count"] = events
        rows.append(row)
    return pd.DataFrame(rows)


@st.cache_data(ttl=3600)
def get_fx_long_data(tickers_dict, start_date_str):
    data = {}
    for name, ticker in tickers_dict.items():
        if ticker == "SYNTHETIC_CNYKRW":
            df_krw = yf.download("KRW=X", start=start_date_str, progress=False)
            df_cny = yf.download("CNY=X", start=start_date_str, progress=False)
            close_krw = df_krw['Close'].iloc[:, 0] if isinstance(df_krw.columns, pd.MultiIndex) else df_krw['Close']
            close_cny = df_cny['Close'].iloc[:, 0] if isinstance(df_cny.columns, pd.MultiIndex) else df_cny['Close']
            close = (close_krw / close_cny).dropna()
        else:
            df = yf.download(ticker, start=start_date_str, progress=False)
            if df.empty: continue
            df = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
            close = df.iloc[:, 0]
            if ticker == "JPYKRW=X": close = close * 100
        if len(close) > 0:
            close = close.dropna()
            dd = ((close / close.cummax()) - 1) * 100
            data[name] = pd.DataFrame({'Close': close, 'DD': dd})
    return data

@st.cache_data(ttl=3600)
def get_macro_correlation_data(start_date_str):
    df_kospi = yf.download("^KS11", start=start_date_str, progress=False)
    df_tnx = yf.download("^TNX", start=start_date_str, progress=False)
    close_kospi = df_kospi['Close'].iloc[:, 0] if isinstance(df_kospi.columns, pd.MultiIndex) else df_kospi['Close']
    close_tnx = df_tnx['Close'].iloc[:, 0] if isinstance(df_tnx.columns, pd.MultiIndex) else df_tnx['Close']
    return pd.DataFrame({'KOSPI': close_kospi, 'US10Y': close_tnx}).dropna()

@st.cache_data(ttl=3600)
def get_kospi_monthly_data():
    df = yf.download("^KS11", start="2000-01-01", progress=False)
    if df.empty:
        return pd.DataFrame()
    close = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
    close = close.iloc[:, 0]
    monthly = close.resample('ME').last()
    result = pd.DataFrame({'KOSPI': monthly})
    result['YearMonth'] = result.index.strftime('%Y-%m')
    return result.reset_index(drop=True)

@st.cache_data(ttl=3600)
def get_us_bonds_data():
    bond_tickers = {"10년물": "^TNX", "30년물": "^TYX"}
    start_long = "2000-01-01"
    data = {}
    for name, ticker in bond_tickers.items():
        df = yf.download(ticker, start=start_long, progress=False)
        if not df.empty:
            df = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
            data[name] = df.iloc[:, 0]

    # 2년물: yfinance에 티커가 없어, 장단기 금리차(10Y-2Y) 계산에 이미 쓰는 재무부
    # 공식 일별 금리 곡선(get_treasury_curve_data)의 2Y 열을 그대로 재사용합니다.
    df_curve, _ = get_treasury_curve_data()
    if not df_curve.empty and "2Y" in df_curve.columns:
        s2 = df_curve["2Y"].dropna()
        s2 = s2[s2.index >= pd.to_datetime(start_long)]
        if not s2.empty:
            data["2년물"] = s2

    # 만기 짧은 순으로 정렬(2·5·10·30년)
    order = ["2년물", "10년물", "30년물"]
    data = {k: data[k] for k in order if k in data}
    return data

# ---------------------------------------------------------------------------
# Page 4 — 미국 재무부 공식 일별 금리 곡선 (2년물이 필요한 10Y-2Y 스프레드용)
# ---------------------------------------------------------------------------
# yfinance에는 2년물 금리 지수가 없습니다(^FVX 5년·^TNX 10년·^TYX 30년뿐).
# FRED의 T10Y2Y를 쓰려 했으나 이 환경에서 fred.stlouisfed.org 접속이 막혀 있어,
# FRED가 T10Y2Y를 산출하는 원천인 재무부 일별 금리 곡선을 직접 받아 씁니다.
# 전체 기간 일괄 조회 엔드포인트는 403이라 연도별로 1회씩 받아야 해서 병렬로 처리합니다.
TREASURY_CURVE_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
    "&field_tdr_date_value={year}&page&_format=csv"
)
TREASURY_CURVE_START_YEAR = 1990  # 재무부가 2년물을 제공하기 시작하는 시점


@st.cache_data(ttl=86400, show_spinner="미국 재무부 일별 금리 곡선을 불러오는 중입니다...")
def get_treasury_curve_data():
    """재무부 공식 일별 금리 곡선에서 2년물·10년물을 뽑아옵니다. 반환: (DataFrame, error)"""
    years = list(range(TREASURY_CURVE_START_YEAR, datetime.date.today().year + 1))
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                             "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

    def fetch_year(year):
        try:
            res = requests.get(TREASURY_CURVE_URL.format(year=year), headers=headers, timeout=30)
            res.raise_for_status()
            return pd.read_csv(io.StringIO(res.text))
        except Exception:
            # 특정 연도만 실패해도 나머지로 그릴 수 있게 조용히 건너뜀
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        frames = [f for f in pool.map(fetch_year, years) if f is not None and {"2 Yr", "10 Yr"}.issubset(f.columns)]

    if not frames:
        return pd.DataFrame(), "재무부 금리 곡선을 한 해도 받지 못했습니다."

    df = pd.concat(frames, ignore_index=True)
    df["Date"] = pd.to_datetime(df["Date"], format="%m/%d/%Y", errors="coerce")
    df = df[["Date", "2 Yr", "10 Yr"]].dropna().set_index("Date").sort_index()
    return df.rename(columns={"2 Yr": "2Y", "10 Yr": "10Y"}), None


# ---------------------------------------------------------------------------
# Page 4 — 헤지펀드의 미국 10년물 국채 선물 순포지션 (CFTC COT, 주간)
# ---------------------------------------------------------------------------
# CFTC 'Traders in Financial Futures(선물 전용)' 보고서의 Leveraged Funds(=헤지펀드)
# 순포지션(롱-숏). 공개 Socrata API로 무료 조회, 2006-06부터 매주 화요일 기준.
# 10년물 T-Note 계약 코드는 043602. '시장 대비'는 순포지션 / 전체 미결제약정.
CFTC_TFF_URL = "https://publicreporting.cftc.gov/resource/gpe5-46if.json"


@st.cache_data(ttl=43200, show_spinner="CFTC 헤지펀드 포지션을 불러오는 중입니다...")
def get_cftc_10y_lev_funds():
    """반환: (DataFrame[net, oi, pct], error). net은 계약 수, pct는 미결제약정 대비 %."""
    params = {
        "$select": "report_date_as_yyyy_mm_dd,open_interest_all,lev_money_positions_long,lev_money_positions_short",
        "$where": "cftc_contract_market_code='043602'",
        "$order": "report_date_as_yyyy_mm_dd",
        "$limit": 5000,
    }
    try:
        res = requests.get(CFTC_TFF_URL, params=params, timeout=30)
        res.raise_for_status()
        df = pd.DataFrame(res.json())
    except Exception as e:
        return pd.DataFrame(), f"{type(e).__name__}: {e}"
    if df.empty:
        return df, "CFTC 응답이 비어 있습니다."
    df["Date"] = pd.to_datetime(df["report_date_as_yyyy_mm_dd"])
    num = df[["open_interest_all", "lev_money_positions_long", "lev_money_positions_short"]].astype(float)
    out = pd.DataFrame({
        "net": num["lev_money_positions_long"] - num["lev_money_positions_short"],
        "oi": num["open_interest_all"],
    })
    out.index = df["Date"]
    out["pct"] = out["net"] / out["oi"] * 100
    return out.sort_index(), None


@st.cache_data(ttl=3600)
def get_dram_csv_data():
    csv_url = "https://docs.google.com/spreadsheets/d/e/2PACX-1vRyxRDpITzRJmbQ1XPnJHazHIq0IIr1DpeetgocahZipL64gDJYM_0H3JjFNv91C21t17TdCG9H-AHd/pub?gid=746668639&single=true&output=csv"
    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        response = requests.get(csv_url, headers=headers)
        if response.status_code == 200:
            return pd.read_csv(io.StringIO(response.text))
        return pd.DataFrame()
    except:
        return pd.DataFrame()

# ---------------------------------------------------------------------------
# Page 5 — D램 현물가(spot) 장기 시계열
# ---------------------------------------------------------------------------
# 공개 무료 소스로는 칩 단위 현물가의 긴 과거 시계열을 구할 수 없었습니다
# (DRAMeXchange/TrendForce는 유료 구독 전용이고, 무료로 긴 차트를 보여주는 집계
# 사이트들은 과거 구간을 'cycle shape 기반 재구성'이거나 실제 날짜가 10개도 안
# 되는 합성 차트였습니다). 대신 사용자가 TNBfolio 텔레그램 채널
# (https://t.me/TNBfolio) 운영자가 매일 올린 스프레드시트 스크린샷 20장을 직접
# 제공해, 그 안의 실제 값을 옮겨 적어 dram_price_history.csv로 번들했습니다.
#
# 각 값은 스크린샷을 3배 확대한 크롭으로 재확인하고, 표 끝의 '전일비 증감률'과
# 직접 계산한 변화율을 대조해 검증했습니다(불일치 0건). 중복 촬영된 날짜는 값이
# 서로 일치하는지 확인 후 하나만 남겼고, 2023-09-20처럼 소스 스프레드시트 자체가
# 날짜를 잘못 찍은 경우(주말 날짜였음)는 이후 스크린샷에서 정정된 라벨로 바꿨습니다.
#
# DDR3만은 2025-11-13부터 값을 교체했습니다. TNBfolio 스프레드시트의 'DDR3 4G 512M' 열이
# 그날부터 실제 DDR3(512x8-1600/1866)가 아니라 DDR4 1Gx8 eTT 값을 담고 있었기 때문입니다
# (DRAMeXchange 일일 속보 824일치와 대조: 2023-03~2025-11-12는 637일이 소수점까지 일치,
# 11-13~는 eTT와 일치). 그 이후 구간은 같은 속보(https://www.dramexchange.com 의 Daily
# Express)가 공개하는 DDR3 평균가로 바꿨고, 속보가 없는 휴장일 4일은 비워뒀습니다.
# 현재 2023-03-31~2026-09-22가 이어져 있습니다. DDR5 16Gb는 2025-03-07 이전 스크린샷에 컬럼 자체가 없어(당시 DDR5가 주력이
# 아니었음) 그 이전 구간은 비어 있습니다.
DRAM_PRICE_HISTORY_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dram_price_history.csv")
DRAM_PRICE_HISTORY_COLS = {
    "DDR5_16G": "DDR5 16Gb", "DDR4_16G": "DDR4 16Gb",
    "DDR4_8G": "DDR4 8Gb", "DDR3_4G_512M": "DDR3 4Gb",
}


@st.cache_data(ttl=3600)
def get_dram_price_history_csv(file_mtime=0.0):
    """번들된 텔레그램 채널 스크린샷 기반 일별 현물가. 반환: (DataFrame, error)
    file_mtime 은 CSV 를 갱신하면 캐시가 무효화되도록 하는 캐시 키(함수 본문 밖에서 넘긴다)."""
    try:
        df = pd.read_csv(DRAM_PRICE_HISTORY_CSV, parse_dates=["Date"]).set_index("Date")
    except Exception as e:
        return pd.DataFrame(), f"{type(e).__name__}: {e}"
    return df.rename(columns=DRAM_PRICE_HISTORY_COLS).sort_index(), None


@st.cache_data(ttl=3600)
def get_dram_sheet_daily():
    """구글 시트(Session Average)를 위 CSV와 같은 컬럼의 일별 표로 바꿉니다.

    시트가 매일 한 줄씩 쌓이므로, CSV가 끝난 이후 구간이 이 표로 자동 이어집니다.
    시트 원본의 사정에 맞춰 세 가지를 정리합니다: (1) 주말 행은 직전 값을 그대로 반복한
    것이라 제외, (2) 같은 날짜가 두 번 나오면(시작 첫날에 있었음) 마지막 값만 사용,
    (3) 'eTT'(미검증 다이) 품목은 대표 SKU가 아니므로 제외.

    네 제품 모두 CSV와 겹치는 날짜 값이 정확히 일치합니다(DDR3는 CSV를 DRAMeXchange 실제값으로
    바로잡은 뒤에 일치 — 아래 CSV 설명 참고)."""
    df = get_dram_csv_data()
    if df.empty or not {"Date", "Item", "Session Average"}.issubset(df.columns):
        return pd.DataFrame()
    df = df.assign(Date=pd.to_datetime(df["Date"], errors="coerce"),
                   **{"Session Average": pd.to_numeric(df["Session Average"], errors="coerce")})
    df = df.dropna(subset=["Date", "Session Average"])
    items = df["Item"].dropna().unique().tolist()
    cols = {}
    for label in ["DDR5 16Gb", "DDR4 16Gb", "DDR4 8Gb", "DDR3 4Gb"]:
        match = next((i for i in items if i.startswith(label) and "eTT" not in i), None)
        if not match:
            continue
        s = df[df["Item"] == match].set_index("Date")["Session Average"].sort_index()
        s = s[s.index.weekday < 5]
        cols[label] = s[~s.index.duplicated(keep="last")]
    return pd.DataFrame(cols).sort_index()


DRAM_SPOT_HISTORY_URL = "https://moneyland.co.kr/moneyweb/api/dram_dashboard.json"

# 시트의 대표 SKU와 같은 품목만 사용 (표기가 미세하게 달라질 수 있어 접두어로 매칭)
DRAM_SPOT_HISTORY_SKUS = {
    "DDR5 16Gb": "DDR5 16Gb (2Gx8) 4800/5600",
    "DDR4 8Gb": "DDR4 8Gb (1Gx8) 3200",
}


@st.cache_data(ttl=3600)
def get_dram_spot_history():
    """D램 칩 현물가(spot) 일별 시계열. 반환: (DataFrame, error_message)

    DataFrame은 날짜 인덱스 + SKU별 컬럼. 실패 시 빈 DataFrame과 사유를 돌려주고,
    호출부에서 기존 구글 시트 차트만 그리도록 합니다."""
    try:
        res = requests.get(DRAM_SPOT_HISTORY_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        res.raise_for_status()
        payload = res.json()
    except Exception as e:
        return pd.DataFrame(), f"{type(e).__name__}: {e}"

    cols = {}
    for series in (payload.get("series") or {}).values():
        name = str(series.get("name", ""))
        for label, prefix in DRAM_SPOT_HISTORY_SKUS.items():
            if name.startswith(prefix):
                s = pd.Series(series.get("v", []), index=pd.to_datetime(series.get("d", [])))
                s = pd.to_numeric(s, errors="coerce").dropna()
                # 제공처 데이터에 2026-06-18이 두 번 들어 있어(중복 라벨은 reindex를 깨뜨림) 마지막 값만 유지
                cols[label] = s[~s.index.duplicated(keep="last")]
    if not cols:
        return pd.DataFrame(), "응답에서 대상 SKU 계열을 찾지 못했습니다 (제공처 스키마 변경 가능성)."
    return pd.DataFrame(cols).sort_index(), None


# ---------------------------------------------------------------------------
# Page 5 — 반도체(SOX) vs 은광주 선행 관계 ("Ready for Lift-Off?")
# ---------------------------------------------------------------------------
# Morgan Stanley 리서치 Exhibit 15: 은광주 지수(Solactive Global Silver Miners, SOLGLOSI)를
# 4개월 앞으로 밀어서 그리면 필라델피아 반도체지수(SOX)와 거의 겹친다 → 은광주가 반도체를
# 약 4개월 선행한다는 주장. SOLGLOSI 자체는 yfinance에 없어서, 이 지수를 그대로 추종하는
# Global X Silver Miners ETF(SIL, 2010-04 상장)를 대신 씁니다(추종 오차는 수수료 수준).
# 이 관계가 계속 유지되는지 추적하려고 (1) 선행 개월수별 상관계수 스캔, (2) 선택한 선행
# 개월수의 롤링 상관계수를 함께 계산합니다. 수준(level) 상관은 둘 다 추세가 있으면 저절로
# 높게 나오므로, 판단은 '13주 등락률' 상관을 기준으로 봅니다.
SEMI_SILVER_TICKERS = {"SOX": "^SOX", "SIL": "SIL"}
SEMI_SILVER_CHG_WEEKS = 13     # 등락률 상관에 쓰는 구간(≈3개월)
SEMI_SILVER_ROLL_WEEKS = 52    # 롤링 상관 창(1년)


@st.cache_data(ttl=3600)
def get_semis_silver_data():
    """^SOX와 SIL의 일별 종가(2010~). 반환: (DataFrame[SOX, SIL], 오류 메시지 또는 None)"""
    try:
        raw = yf.download(list(SEMI_SILVER_TICKERS.values()), start="2010-01-01", progress=False)
    except Exception as e:
        return pd.DataFrame(), f"{type(e).__name__}: {e}"
    if raw is None or raw.empty:
        return pd.DataFrame(), "야후 파이낸스에서 ^SOX / SIL 시세를 받지 못했습니다."
    close = raw["Close"]
    if isinstance(close, pd.Series):
        close = close.to_frame()
    out = {name: close[t] for name, t in SEMI_SILVER_TICKERS.items() if t in close.columns}
    missing = [n for n in SEMI_SILVER_TICKERS if n not in out or out[n].dropna().empty]
    if missing:
        return pd.DataFrame(), f"{', '.join(missing)} 시세가 비어 있습니다."
    df = pd.DataFrame(out).dropna(how="all")
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df, None


def shift_forward_months(s, months):
    """시계열을 날짜축에서 N개월 '앞으로' 민 사본(값은 그대로, 날짜만 +N개월)."""
    s = s.dropna()
    if months == 0:
        return s.copy()
    shifted = s.copy()
    shifted.index = s.index + pd.DateOffset(months=months)
    return shifted


def semis_silver_lead_scan(df_daily, start, max_months=9,
                           chg_weeks=SEMI_SILVER_CHG_WEEKS, roll_weeks=SEMI_SILVER_ROLL_WEEKS):
    """주간 종가 기준으로 '은광주를 k개월 앞으로 민 것'과 SOX의 상관을 k=0..max_months 로 스캔.
    shift/등락률은 전체 이력으로 계산한 뒤 start 이후만 잘라 상관을 냄(구간 앞쪽이 비지 않게).
    반환: (scan DataFrame[lead_m, chg, lvl], 주간 DataFrame[SOX, SIL], 등락률 DataFrame)"""
    w = df_daily[["SOX", "SIL"]].resample("W-FRI").last().dropna()
    chg = w.pct_change(chg_weeks)
    start = pd.Timestamp(start)
    rows = []
    for m in range(0, max_months + 1):
        k = round(m * 52 / 12)
        sil_chg_k = chg["SIL"].shift(k)
        sil_lvl_k = w["SIL"].shift(k)
        mask = chg.index >= start
        rows.append({
            "lead_m": m,
            "chg": chg["SOX"][mask].corr(sil_chg_k[mask]),
            "lvl": w["SOX"][mask].corr(sil_lvl_k[mask]),
        })
    return pd.DataFrame(rows), w, chg


def semis_silver_rolling_corr(chg, lead_months, roll_weeks=SEMI_SILVER_ROLL_WEEKS):
    """선택한 선행 개월수에서 SOX 13주 등락률 vs (k주 전) 은광주 13주 등락률의 롤링 상관."""
    k = round(lead_months * 52 / 12)
    return chg["SOX"].rolling(roll_weeks, min_periods=roll_weeks // 2).corr(chg["SIL"].shift(k))


@st.cache_data(ttl=3600)
def get_samsung_disparity_data(start_date_str):
    df = yf.download(["005930.KS", "005935.KS"], start=start_date_str, progress=False)
    if df.empty: return pd.DataFrame()
    close_df = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
    common = close_df['005930.KS'] if '005930.KS' in close_df.columns else close_df.iloc[:, 0]
    pref = close_df['005935.KS'] if '005935.KS' in close_df.columns else close_df.iloc[:, 1]
    res_df = pd.DataFrame({'Common': common, 'Preferred': pref}).dropna()
    res_df['Disparity'] = ((res_df['Common'] - res_df['Preferred']) / res_df['Common']) * 100
    return res_df

# ===========================================================================
# ECOS(한국은행 경제통계시스템) Open API 연동 함수
# ===========================================================================

def _ecos_get(url: str) -> dict:
    """ECOS API 공통 호출 + 에러 응답(RESULT.CODE) 처리. 호출부에서 실패 사유를
    바로 화면에 보여줄 수 있도록 항상 구체적인 _error 문자열을 남긴다."""
    try:
        res = requests.get(url, timeout=15)
    except Exception as e:
        return {"_error": f"요청 실패: {type(e).__name__}: {e}"}
    if res.status_code != 200:
        return {"_error": f"HTTP {res.status_code}: {res.text[:200]}"}
    try:
        data = res.json()
    except Exception as e:
        return {"_error": f"응답 파싱 실패: {type(e).__name__}: {e} (본문: {res.text[:200]})"}
    if "RESULT" in data:
        # 인증키 오류(ERROR-1xx), 데이터 없음(INFO-200) 등
        msg = data["RESULT"].get("MESSAGE", "알 수 없는 오류")
        code = data["RESULT"].get("CODE", "")
        return {"_error": f"[{code}] {msg}"}
    return data


@st.cache_data(ttl=3600)
def get_ecos_key_statistics() -> tuple[pd.DataFrame, str]:
    """
    100대 통계지표(KeyStatisticList) — 금리·환율·물가·경기·고용·국제수지 등
    '주요 카테고리 전체'를 통계표코드 하나하나 몰라도 한 번에 받아오는 API.
    한국은행이 분류해 둔 그룹(CLASS_NAME) 그대로 반환하므로, butler.works 대시보드의
    "그룹별 보기"와 거의 동일한 구조로 바로 붙일 수 있음. 반환: (DataFrame, 오류 메시지)
    """
    if not ECOS_API_KEY:
        return pd.DataFrame(), "ECOS_API_KEY가 비어 있습니다."
    url = f"{ECOS_BASE}/KeyStatisticList/{ECOS_API_KEY}/json/kr/1/100"
    data = _ecos_get(url)
    if "_error" in data:
        return pd.DataFrame(), data["_error"]
    if "KeyStatisticList" not in data:
        return pd.DataFrame(), f"예상치 못한 응답 형식: {str(data)[:200]}"
    rows = data["KeyStatisticList"]["row"]
    df = pd.DataFrame(rows).rename(columns={
        "CLASS_NAME": "그룹", "KEYSTAT_NAME": "지표명",
        "DATA_VALUE": "값", "CYCLE": "시점", "UNIT_NAME": "단위",
    })
    df["값"] = pd.to_numeric(df["값"], errors="coerce")
    return df, ""


@st.cache_data(ttl=86400)
def search_ecos_stat_table(keyword: str) -> tuple[pd.DataFrame, str]:
    """
    통계표코드 검색(StatisticTableList) — 전체 통계표 목록(약 1,000여 개)을 받아
    이름에 keyword가 들어간 것만 걸러줌. 100대 지표에 없는 세부 지표(예: 선행지수
    순환변동치의 원계열, 특정 만기 국고채 등)를 찾을 때 사용.
    SRCH_YN == 'Y' 인 것만 남기는데, 이게 실제로 StatisticSearch로 시계열을
    조회할 수 있는 '말단' 통계표라는 뜻. 반환: (DataFrame, 오류 메시지)
    """
    if not ECOS_API_KEY or not keyword:
        return pd.DataFrame(), "ECOS_API_KEY가 비어 있습니다." if not ECOS_API_KEY else ""
    url = f"{ECOS_BASE}/StatisticTableList/{ECOS_API_KEY}/json/kr/1/3000"
    data = _ecos_get(url)
    if "_error" in data:
        return pd.DataFrame(), data["_error"]
    if "StatisticTableList" not in data:
        return pd.DataFrame(), f"예상치 못한 응답 형식: {str(data)[:200]}"
    df = pd.DataFrame(data["StatisticTableList"]["row"])
    if df.empty or "STAT_NAME" not in df.columns:
        return pd.DataFrame(), ""
    df = df[df["STAT_NAME"].str.contains(keyword, na=False, regex=False)]
    if "SRCH_YN" in df.columns:
        df = df[df["SRCH_YN"] == "Y"]
    return df[["STAT_CODE", "STAT_NAME", "CYCLE", "ORG_NAME"]].reset_index(drop=True), ""


@st.cache_data(ttl=86400)
def get_ecos_item_list(stat_code: str) -> tuple[pd.DataFrame, str]:
    """통계 세부항목 목록(StatisticItemList) — 특정 통계표코드 안의 세부 항목들. 반환: (DataFrame, 오류 메시지)"""
    if not ECOS_API_KEY or not stat_code:
        return pd.DataFrame(), ""
    url = f"{ECOS_BASE}/StatisticItemList/{ECOS_API_KEY}/json/kr/1/1000/{stat_code}"
    data = _ecos_get(url)
    if "_error" in data:
        return pd.DataFrame(), data["_error"]
    if "StatisticItemList" not in data:
        return pd.DataFrame(), f"예상치 못한 응답 형식: {str(data)[:200]}"
    return pd.DataFrame(data["StatisticItemList"]["row"]), ""


def _fmt_ecos_date(d: datetime.date, cycle: str) -> str:
    """date 객체를 주기(cycle)에 맞는 ECOS 날짜 문자열로 변환"""
    if cycle == "A":
        return f"{d.year}"
    if cycle == "Q":
        return f"{d.year}Q{(d.month - 1)//3 + 1}"
    if cycle == "M":
        return f"{d.year}{d.month:02d}"
    if cycle == "D":
        return f"{d.year}{d.month:02d}{d.day:02d}"
    return f"{d.year}{d.month:02d}"  # 기본값(월)


@st.cache_data(ttl=3600)
def get_ecos_series(stat_code: str, cycle: str, start: str, end: str,
                     item_code1: str = "", item_code2: str = "") -> tuple[pd.DataFrame, str]:
    """
    통계 조회(StatisticSearch) — 실제 시계열 데이터.
    start/end는 이미 주기에 맞게 포맷된 문자열(예: "20200101", "202501", "2025Q1")이어야 함.
    반환: (DataFrame, 오류 메시지)
    """
    if not ECOS_API_KEY or not stat_code:
        return pd.DataFrame(), ""
    parts = [ECOS_BASE, "StatisticSearch", ECOS_API_KEY, "json", "kr",
              "1", "100000", stat_code, cycle, start, end]
    if item_code1:
        parts.append(item_code1)
    if item_code2:
        parts.append(item_code2)
    url = "/".join(parts)
    data = _ecos_get(url)
    if "_error" in data:
        return pd.DataFrame(), data["_error"]
    if "StatisticSearch" not in data:
        return pd.DataFrame(), f"예상치 못한 응답 형식: {str(data)[:200]}"
    df = pd.DataFrame(data["StatisticSearch"]["row"])
    if df.empty:
        return df, ""
    df["DATA_VALUE"] = pd.to_numeric(df["DATA_VALUE"], errors="coerce")
    return df, ""


# ---------------------------------------------------------------------------
# ECOS 즐겨찾기 (지금 주목에 표시할 지표 최대 10개)
# ---------------------------------------------------------------------------
# 처음엔 즐겨찾기한 지표마다 통계표코드를 직접 매핑해서 우리 차트에 스파크라인을
# 그리려 했는데, 지표 하나하나 검색→선택→확인하는 과정이 너무 번거로웠음.
# 대신 한국은행이 이미 만들어둔 '금융·경제 스냅샷'(snapshot.bok.or.kr) 공식
# 차트로 바로 연결하는 쪽으로 바꿈. snapshot.bok.or.kr/search/<검색어>가 실제로
# 동작하는 딥링크임을 확인해서(새 탭에 그 URL만 직접 열어도 검색 결과가 바로 뜸),
# 지표명을 URL 인코딩해 그 검색 결과 페이지로 바로 연결한다. 이러면 통계표코드를
# 몰라도 되고, 우리가 관리해야 할 매핑도 없어서 훨씬 가볍고 안정적임.
# 또한 이 즐겨찾기 섹션은 ECOS Open API(KeyStatisticList 등)와 완전히 무관하게
# 동작한다 — snapshot.bok.or.kr은 API 키도, ECOS Open API 호출도 필요 없는 별개의
# 공개 웹사이트라서, ECOS Open API가 네트워크 차단 등으로 실패해도(Streamlit Cloud
# 서버에서 ecos.bok.or.kr로의 접속이 막히는 사례가 있었음) 이 섹션은 항상 쓸 수 있다.
# 즐겨찾기 자체는 로컬 JSON 파일에 지표명만 저장 — 앱을 재배포하면 초기화될 수 있음.
ECOS_FAVORITES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ecos_favorites.json")
ECOS_FAVORITES_MAX = 10


def ecos_snapshot_search_url(keyword: str) -> str:
    """snapshot.bok.or.kr의 검색 결과 페이지로 바로 연결되는 딥링크."""
    return f"https://snapshot.bok.or.kr/search/{urllib.parse.quote(keyword.strip())}"


def load_ecos_favorites() -> list:
    """즐겨찾기한 지표명 리스트. (예전 버전엔 통계표코드 매핑 dict를 저장했었는데,
    그 키만 그대로 가져와서 이름 리스트로 마이그레이션함)"""
    if os.path.exists(ECOS_FAVORITES_FILE):
        try:
            with open(ECOS_FAVORITES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return list(data.keys())
            if isinstance(data, list):
                return data
        except Exception:
            return []
    return []


def save_ecos_favorites(favs: list):
    try:
        with open(ECOS_FAVORITES_FILE, "w", encoding="utf-8") as f:
            json.dump(favs, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def guess_ecos_cycle_label(time_str) -> str:
    """KeyStatisticList의 '시점' 문자열(예: 20230315, 202003, 2023Q1, 2023)로 주기 뱃지 추정"""
    s = str(time_str).upper()
    if "Q" in s:
        return "분기"
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) >= 8:
        return "일"
    if len(digits) == 6:
        return "월"
    if len(digits) == 4:
        return "년"
    return "-"


# ===========================================================================
# CNN Fear & Greed Index 연동 함수
# ===========================================================================
# CNN이 공식적으로 공개한 API는 아니고, cnn.com/markets/fear-and-greed 페이지가
# 내부적으로 호출하는 엔드포인트를 그대로 쓰는 방식입니다. (다수의 오픈소스
# 트래커/패키지가 동일하게 사용 중인, 잘 알려진 방식이지만 CNN이 구조를 바꾸면
# 예고 없이 깨질 수 있다는 점은 감안해주세요.)
#
# 이 엔드포인트는 현재 스코어뿐 아니라 "전일/1주일 전/1개월 전/1년 전" 값과
# 2011년부터의 일별 히스토리를 한 번에 돌려주기 때문에, 우리가 매일 따로
# 값을 수집/저장하지 않아도 히스토리 추적이 가능합니다.
FNG_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
FNG_EARLIEST_DATE = "2011-01-03"  # CNN이 제공하는 히스토리 시작 시점

FNG_RATING_KR = {
    "extreme fear": "극단적 공포", "fear": "공포", "neutral": "중립",
    "greed": "탐욕", "extreme greed": "극단적 탐욕",
}
FNG_RATING_COLOR = {
    "extreme fear": "#b23b3b", "fear": "#e07b39", "neutral": "#e8c547",
    "greed": "#93c47d", "extreme greed": "#3f9142",
}


def _fng_score_to_rating(score):
    """previous_close 등에는 등급 문자열이 따로 없어서, 점수 구간으로 역산"""
    if score is None or pd.isna(score):
        return None, "#999"
    if score < 25: return "extreme fear", FNG_RATING_COLOR["extreme fear"]
    if score < 45: return "fear", FNG_RATING_COLOR["fear"]
    if score < 55: return "neutral", FNG_RATING_COLOR["neutral"]
    if score < 75: return "greed", FNG_RATING_COLOR["greed"]
    return "extreme greed", FNG_RATING_COLOR["extreme greed"]


FNG_CHUNK_YEARS = 3  # 한 번의 호출에 너무 오래된 시작일(예: 2011년)을 넣으면 CNN이
# 조용히 실패하거나 최근 구간만 담아 응답하는 것으로 보여서(다른 오픈소스 트래커들은
# 4년 안팎의 단일 호출은 문제없이 받아온다고 보고함), 그보다 짧게 몇 년 단위로 나눠
# 여러 번 호출한 뒤 하나로 합치는 방식으로 커버리지를 최대한 확보합니다.


def _fng_fetch_one(url: str, headers: dict):
    try:
        res = requests.get(url, headers=headers, timeout=15)
        res.raise_for_status()
        return res.json(), None
    except Exception as e:
        return None, str(e)


@st.cache_data(ttl=3600)
def get_fear_greed_data(earliest_date_str: str = FNG_EARLIEST_DATE):
    """
    CNN Fear & Greed Index 현재값 + 일별 히스토리를 가져옵니다.
    반환값: (current_dict, history_df, diagnostics_dict)
    diagnostics_dict = {"error": str|None, "chunks_ok": int, "chunks_total": int}
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.cnn.com/markets/fear-and-greed",
        "Origin": "https://www.cnn.com",
    }

    today = datetime.date.today()
    earliest = datetime.date.fromisoformat(earliest_date_str)

    # earliest_date_str부터 오늘까지 FNG_CHUNK_YEARS 단위로 시작일을 잘라 목록 생성
    chunk_starts = []
    cursor = earliest
    while cursor < today:
        chunk_starts.append(cursor)
        cursor = cursor + datetime.timedelta(days=365 * FNG_CHUNK_YEARS)
    # 날짜 없이 호출하는 기본 경로도 마지막에 하나 추가 — 가장 최신 값/최근 데이터를 보장
    urls = [f"{FNG_URL}/{d.strftime('%Y-%m-%d')}" for d in chunk_starts] + [FNG_URL]

    all_points = []
    current = {}
    chunks_ok = 0
    last_err = None

    for url in urls:
        payload, err = _fng_fetch_one(url, headers)
        if payload is None:
            last_err = err
            continue
        chunks_ok += 1
        # 매 호출의 fear_and_greed(현재값)는 항상 "오늘" 기준값이라, 성공한 것 중
        # 가장 마지막(=가장 최신 구간) 응답 값으로 덮어써도 무방합니다.
        if payload.get("fear_and_greed"):
            current = payload["fear_and_greed"]
        pts = (payload.get("fear_and_greed_historical", {}) or {}).get("data", [])
        all_points.extend(pts)

    diagnostics = {
        "error": None if chunks_ok else last_err,
        "chunks_ok": chunks_ok,
        "chunks_total": len(urls),
    }

    if not all_points:
        return (current or None), pd.DataFrame(), diagnostics

    df_hist = pd.DataFrame(all_points).rename(columns={"x": "Timestamp", "y": "Score", "rating": "Rating"})
    df_hist["Date"] = pd.to_datetime(df_hist["Timestamp"], unit="ms").dt.normalize()
    df_hist = df_hist[["Date", "Score", "Rating"]].dropna(subset=["Score"])
    # 여러 구간을 이어붙이면서 겹치는 날짜가 생길 수 있어 중복 제거
    df_hist = df_hist.drop_duplicates(subset="Date").sort_values("Date").set_index("Date")
    return (current or None), df_hist, diagnostics


def render_fng_gauge(score: float):
    """CNN 사이트의 반원형 게이지를 Plotly Indicator로 재현"""
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=score,
        number={'font': {'size': 44}, 'valueformat': '.0f'},
        gauge={
            'axis': {'range': [0, 100], 'tickwidth': 1, 'tickvals': [0, 25, 45, 55, 75, 100]},
            'bar': {'color': "rgba(0,0,0,0)"},
            'bgcolor': "white",
            'borderwidth': 0,
            'steps': [
                {'range': [0, 25], 'color': FNG_RATING_COLOR["extreme fear"]},
                {'range': [25, 45], 'color': FNG_RATING_COLOR["fear"]},
                {'range': [45, 55], 'color': FNG_RATING_COLOR["neutral"]},
                {'range': [55, 75], 'color': FNG_RATING_COLOR["greed"]},
                {'range': [75, 100], 'color': FNG_RATING_COLOR["extreme greed"]},
            ],
            'threshold': {'line': {'color': "black", 'width': 5}, 'thickness': 0.85, 'value': score}
        }
    ))
    fig.update_layout(height=300, margin=dict(l=30, r=30, t=30, b=10))
    return fig


def _fng_panel_row(label: str, value):
    """오른쪽 패널의 '전일 종가 / 1주일 전 / 1개월 전 / 1년 전' 한 줄"""
    if value is None or pd.isna(value):
        return f"""<div style="display:flex; justify-content:space-between; padding:10px 0;
                    border-bottom:1px solid #eee; color:#aaa;">
                    <span>{label}</span><span>N/A</span></div>"""
    rating, color = _fng_score_to_rating(value)
    rating_kr = FNG_RATING_KR.get(rating, rating or "-")
    return f"""
    <div style="display:flex; justify-content:space-between; align-items:center;
                padding:10px 0; border-bottom:1px solid #eee;">
        <span style="color:#666; font-size:14px;">{label}</span>
        <span style="display:flex; align-items:center; gap:8px;">
            <span style="color:{color}; font-weight:600; font-size:14px;">{rating_kr}</span>
            <span style="background:{color}; color:white; border-radius:50%;
                         display:inline-block; width:30px; height:30px; line-height:30px;
                         text-align:center; font-weight:700; font-size:13px;">{value:.0f}</span>
        </span>
    </div>"""


# ---------------------------------------------------------------------------
# 홈 화면 메모장 (생각날 때마다 하나씩 적어두는 용도)
# ---------------------------------------------------------------------------
# ECOS 즐겨찾기와 같은 방식으로 로컬 JSON 파일에 저장합니다. 앱이 켜져 있는 동안은
# 유지되지만, Streamlit Cloud는 코드를 새로 배포하면 파일시스템이 초기화되니
# 오래 보관해야 할 메모는 가끔 내용을 따로 복사해두는 걸 권장합니다.
MEMO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "home_memos.json")


def load_memos() -> list:
    if os.path.exists(MEMO_FILE):
        try:
            with open(MEMO_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
        except Exception:
            return []
    return []


def save_memos(memos: list):
    try:
        with open(MEMO_FILE, "w", encoding="utf-8") as f:
            json.dump(memos, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ===========================================================================
# Page 10: 50일 이동평균선 상회 종목 비율 (Market Breadth)
# ===========================================================================
# "전체 종목 중 종가가 50일 이동평균선 위에 있는 종목의 비율" — 시장 과매수/과매도를
# 가늠하는 대표적인 breadth(시장 호흡) 지표입니다 (스크린샷의 $NYA50R과 같은 개념).
# - S&P500: 위키피디아의 현재 편입종목 리스트 + yfinance 일괄 다운로드로 계산
# - 코스피: pykrx로 코스피200 구성종목 시세를 받아 계산 (전체 코스피보다 가벼움)
# * "현재" 편입종목 리스트를 과거 전체 기간에 그대로 적용하기 때문에 생존편향
#   (survivorship bias)이 있는 단순화된 지표입니다 — 실무에서도 보통 감안하고 씁니다.
# * 500~200개 종목 x 수년치 일별 데이터를 받아오는 작업이라 최초 로딩이 오래 걸릴 수
#   있어서(수십 초~수 분) 하루 단위(ttl=86400)로 캐싱하고, 조회 기간은 최대 10년으로
#   제한해 최초 백필 비용을 억제합니다.
BREADTH_MAX_YEARS = 10
BREADTH_SMA_WINDOW = 50


@st.cache_data(ttl=86400)
def get_sp500_tickers():
    """
    S&P500 편입종목 리스트. 야후 파이낸스 형식에 맞춰 '.'을 '-'로 치환(예: BRK.B -> BRK-B).
    반환: (tickers, error_message)
    1순위로 datahub의 CSV(순수 requests+pandas.read_csv만 필요, lxml/html5lib 같은 별도
    HTML 파서 의존성이 없음)를 쓰고, 실패하면 위키피디아 표를 pd.read_html로 긁는 방식을
    보조로 시도합니다. (pd.read_html은 lxml 또는 html5lib이 설치돼 있어야 동작하는데,
    이게 requirements.txt에 없으면 조용히 실패하는 경우가 많아서 기본 경로에서 뺐습니다.)
    """
    csv_urls = [
        "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv",
        "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/master/data/constituents.csv",
        "https://datahub.io/core/s-and-p-500-companies/_r/-/data/constituents.csv",
    ]
    csv_errs = []
    for csv_url in csv_urls:
        try:
            res = requests.get(csv_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            res.raise_for_status()
            df = pd.read_csv(io.StringIO(res.text))
            symbol_col = "Symbol" if "Symbol" in df.columns else df.columns[0]
            tickers = df[symbol_col].astype(str).str.strip().str.replace(".", "-", regex=False).tolist()
            tickers = sorted(set(t for t in tickers if t and t.lower() != "nan"))
            if tickers:
                return tickers, None
            csv_errs.append(f"{csv_url}: 빈 목록")
        except Exception as e:
            csv_errs.append(f"{csv_url}: {type(e).__name__}: {e}")
    csv_err = " | ".join(csv_errs)

    try:
        tables = pd.read_html("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
        df = tables[0]
        tickers = df["Symbol"].astype(str).str.replace(".", "-", regex=False).tolist()
        tickers = sorted(set(tickers))
        if tickers:
            return tickers, None
        return [], f"CSV 실패({csv_err}) / 위키피디아도 빈 목록"
    except Exception as e:
        return [], f"CSV 실패({csv_err}) / 위키피디아도 실패({type(e).__name__}: {e})"


KRX_LOGIN_HELP = (
    "KRX 로그인 정보가 없습니다. 한국거래소 정보데이터시스템이 2025-12-27부터 회원제로 "
    "전환되어 로그인 없이는 조회가 불가합니다. data.krx.co.kr에서 ID/비밀번호 방식으로 "
    "회원가입(조회는 무료)한 뒤, Secrets에 KRX_ID / KRX_PW를 추가해주세요."
)


@st.cache_data(ttl=86400)
def get_kospi200_tickers():
    """코스피200 구성종목 코드 리스트 (pykrx, 6자리 코드). 반환: (codes, error_message)

    예전엔 (오늘 날짜, 날짜 없음) 두 번만 시도했는데, 날짜 없이 부르면 pykrx가
    내부적으로 get_nearest_business_day_in_a_week()를 호출하고 그게 또 KRX를 찔러서
    빈 응답이 오면 df.index[-1]에서 IndexError로 죽습니다. 그래서 그 함수를 쓰지 않고
    최근 영업일을 직접 최대 10일까지 거슬러 올라가며 시도합니다.
    """
    if not PYKRX_AVAILABLE:
        return [], f"pykrx 임포트 실패: {PYKRX_IMPORT_ERROR}"
    if not KRX_LOGIN_CONFIGURED:
        return [], KRX_LOGIN_HELP

    last_err = None
    day = datetime.date.today()
    tried = 0
    while tried < 10:
        if day.weekday() < 5:  # 주말은 건너뜀 (공휴일은 빈 응답으로 걸러짐)
            tried += 1
            try:
                codes = pykrx_stock.get_index_portfolio_deposit_file(
                    "1028", day.strftime("%Y%m%d")
                )
                if codes:
                    return sorted(set(codes)), None
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
        day -= datetime.timedelta(days=1)

    if last_err:
        return [], last_err
    return [], (
        "최근 10영업일 모두 빈 응답이었습니다. KRX 계정(KRX_ID/KRX_PW)이 올바른지, "
        "혹은 거래소 쪽에서 이 서버의 요청을 막고 있지 않은지 확인해주세요."
    )


@st.cache_data(ttl=86400, show_spinner="S&P500 약 500개 종목 데이터를 불러오는 중입니다 (최초 로딩은 1~2분 정도 걸릴 수 있어요)...")
def get_sp500_breadth_data(years: int = BREADTH_MAX_YEARS):
    """
    S&P500 종목별 종가를 받아 50일선 상회 비율(%)의 일별 시계열을 계산합니다.
    반환: (breadth_series, coverage_dict)
    coverage_dict = {"ok": 성공 종목 수, "total": 전체 종목 수, "error": 실패 사유 or None}
    """
    tickers, tick_err = get_sp500_tickers()
    if not tickers:
        return pd.Series(dtype=float), {"ok": 0, "total": 0, "error": f"종목 리스트 확보 실패 — {tick_err}"}

    start = datetime.date.today() - datetime.timedelta(days=365 * years + 90)
    try:
        raw = yf.download(tickers, start=start.strftime("%Y-%m-%d"), progress=False,
                           group_by="ticker", threads=True)
    except Exception as e:
        return pd.Series(dtype=float), {"ok": 0, "total": len(tickers),
                                         "error": f"yfinance 일괄 다운로드 실패 — {type(e).__name__}: {e}"}

    above_frames = []
    ok = 0
    for t in tickers:
        try:
            close = raw[t]["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw["Close"]
        except Exception:
            continue
        close = close.dropna()
        if len(close) < BREADTH_SMA_WINDOW + 5:
            continue
        sma50 = close.rolling(BREADTH_SMA_WINDOW).mean()
        # sma50이 NaN인 구간(워밍업 기간)은 "50일선 아래"가 아니라 "판단 불가"이므로
        # False가 아닌 NaN으로 남겨서 평균 계산(skipna) 시 그 날짜의 분모에서 빠지게 함
        above = (close > sma50).where(sma50.notna())
        above_frames.append(above.rename(t))
        ok += 1

    if not above_frames:
        return pd.Series(dtype=float), {"ok": 0, "total": len(tickers),
                                         "error": "종목별 종가 데이터를 하나도 얻지 못했습니다 (yfinance 응답 구조 문제 가능성)"}

    above_df = pd.concat(above_frames, axis=1)
    breadth = (above_df.mean(axis=1, skipna=True) * 100).dropna()
    breadth.index = pd.to_datetime(breadth.index)
    return breadth, {"ok": ok, "total": len(tickers), "error": None}


@st.cache_data(ttl=86400, show_spinner="코스피200 종목 데이터를 불러오는 중입니다...")
def get_kospi200_breadth_data(years: int = BREADTH_MAX_YEARS):
    """코스피200 종목별 종가로 50일선 상회 비율(%)의 일별 시계열을 계산합니다.

    구성종목 리스트는 KRX(pykrx)에서 받아옵니다 — 코스피200은 리밸런싱이 잦아서
    하드코딩해두면 금방 실제와 어긋나기 때문입니다.
    시세는 기본적으로 yfinance 일괄 다운로드를 씁니다. pykrx의 get_market_ohlcv는
    종목당 HTTP 요청 1회라 200종목이면 200번 순차 호출이 되어 최초 로딩이 수 분
    걸리는데, yfinance는 한 번의 배치 요청으로 끝나 수 초 수준입니다.
    yfinance가 비어 오면 pykrx 경로로 자동 폴백합니다.
    """
    codes, code_err = get_kospi200_tickers()
    if not codes:
        return pd.Series(dtype=float), {"ok": 0, "total": 0, "error": f"코스피200 종목 리스트 확보 실패 — {code_err}"}

    start = datetime.date.today() - datetime.timedelta(days=365 * years + 90)
    above_frames = []
    ok = 0
    last_fetch_err = None
    source_used = None

    def _accumulate(close, label):
        """종가 시리즈 하나를 받아 50일선 상회 여부 시리즈로 변환해 담기"""
        nonlocal ok
        close = pd.Series(close).astype(float)
        close = close[close > 0].dropna()
        if len(close) < BREADTH_SMA_WINDOW + 5:
            return
        sma50 = close.rolling(BREADTH_SMA_WINDOW).mean()
        # sma50이 NaN인 워밍업 구간은 "50일선 아래"가 아니라 "판단 불가"이므로
        # False가 아닌 NaN으로 남겨 그 날짜의 분모에서 빠지게 함
        above_frames.append((close > sma50).where(sma50.notna()).rename(label))
        ok += 1

    # --- 1순위: yfinance 배치 (코스피 종목은 '{6자리}.KS') ---
    yf_tickers = [f"{c}.KS" for c in codes]
    try:
        raw = yf.download(yf_tickers, start=start.strftime("%Y-%m-%d"), progress=False,
                          group_by="ticker", threads=True)
    except Exception as e:
        raw = None
        last_fetch_err = f"yfinance 일괄 다운로드 실패 — {type(e).__name__}: {e}"
    if raw is not None and not raw.empty:
        for code, t in zip(codes, yf_tickers):
            try:
                close = raw[t]["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw["Close"]
            except Exception:
                continue
            _accumulate(close, code)
        if above_frames:
            source_used = "yfinance"

    # --- 2순위: pykrx 폴백 (느리지만 KRX 원본) ---
    if not above_frames and PYKRX_AVAILABLE:
        start_str = start.strftime("%Y%m%d")
        end_str = datetime.date.today().strftime("%Y%m%d")
        for code in codes:
            try:
                df = pykrx_stock.get_market_ohlcv(start_str, end_str, code)
            except Exception as e:
                last_fetch_err = f"pykrx 시세 조회 실패 — {type(e).__name__}: {e}"
                continue
            if df is None or df.empty or "종가" not in df.columns:
                continue
            _accumulate(df["종가"], code)
        if above_frames:
            source_used = "pykrx"

    if not above_frames:
        err_msg = "종목 리스트는 받았지만 시세 데이터를 하나도 얻지 못했습니다"
        if last_fetch_err:
            err_msg += f" ({last_fetch_err})"
        return pd.Series(dtype=float), {"ok": 0, "total": len(codes), "error": err_msg}

    above_df = pd.concat(above_frames, axis=1)
    breadth = (above_df.mean(axis=1, skipna=True) * 100).dropna()
    breadth.index = pd.to_datetime(breadth.index)
    return breadth, {"ok": ok, "total": len(codes), "error": None, "source": source_used}


# ---------------------------------------------------------------------------
# VKOSPI (코스피200 변동성지수) — Page 9
# ---------------------------------------------------------------------------
# 야후 파이낸스에는 VKOSPI가 없고(^VKOSPI 등 어떤 표기로도 빈 응답), 네이버·stooq도
# 막혀 있어 KRX가 유일한 공개 경로입니다.
#
# VKOSPI는 KRX의 '주가지수'가 아니라 파생상품지수입니다. 그래서 pykrx의 지수 조회
# (get_index_ohlcv)로는 닿지 않습니다 — KRX 지수 검색(finder_equidx)이 돌려주는
# 171개 목록을 mktsel 전 범위로 뒤져도 이름에 '변동성'이 들어간 지수가 없습니다.
#
# 대신 KRX가 공식 제공하는 Data Marketplace OPEN API의 '파생상품지수 시세정보'
# (drvprod_dd_trd)를 씁니다. 2010-01-04치부터 제공되고, 하루치 요청이 그날의
# 파생상품지수 전체를 돌려주므로 그 안에서 VKOSPI를 골라냅니다.
#
# 준비물: openapi.krx.co.kr에서 'API 이용신청' 후 발급받는 인증키를
#        Secrets에 KRX_OPENAPI_KEY로 추가. (data.krx.co.kr 로그인용
#        KRX_ID/KRX_PW와는 별개입니다)
KRX_OPENAPI_URL = "https://data-dbg.krx.co.kr/svc/apis/idx/drvprod_dd_trd"
# KRX OPEN API는 승인이 두 번 필요합니다 — (1) 인증키 신청 후 관리자 승인,
# (2) 쓰려는 API별 '활용신청' 후 관리자 승인. 둘 중 하나라도 안 끝나면 401이
# 돌아오고, 본문은 어느 쪽이 문제인지 구분해주지 않습니다({"respMsg":"Unauthorized Key"}).
KRX_OPENAPI_HELP = (
    "KRX OPEN API 인증키가 없습니다. openapi.krx.co.kr에서 인증키를 발급받아(무료) "
    "Secrets에 KRX_OPENAPI_KEY를 추가하고, '파생상품지수 시세정보' API에 대해 "
    "활용신청까지 마쳐주세요. data.krx.co.kr 로그인용 KRX_ID/KRX_PW와는 별개의 키입니다."
)
KRX_OPENAPI_401_HELP = (
    "KRX가 인증키를 거부했습니다(401). 인증키 신청과 '파생상품지수 시세정보' API "
    "활용신청이 **둘 다 관리자 승인**까지 끝나야 조회됩니다 — openapi.krx.co.kr의 "
    "마이페이지에서 승인 상태를 확인해주세요. (키 오타일 수도 있습니다)"
)
KRX_OPENAPI_403_HELP = (
    "KRX 방화벽이 요청을 차단했습니다(403). 하루치씩만 조회되는 API라 요청 수가 많아 "
    "생기는 현상으로, 잠시 후 다시 열면 재시도합니다. 계속 반복되면 조회 기간을 "
    "줄여야 합니다."
)
VKOSPI_DATA_START = datetime.date(2010, 1, 4)  # KRX 공식 문서 기준 제공 시작일
# KRX 앞단은 순간 속도가 아니라 '총 요청량'을 막습니다 — 8병렬로 260건을 한꺼번에
# 쏴도, 2병렬 + 요청당 0.3초로 3분에 걸쳐 260건을 보내도 똑같이 403이 떨어진 반면
# 주 1회 표본(1년 ≈ 53건)은 통과했습니다. 정확한 한도는 공개돼 있지 않으니, 기간
# 버튼(1년~Max)을 다른 차트처럼 그대로 쓰되 요청 수는 이 안전선 아래로 고정하고
# 대신 기간이 길어질수록 표본 간격을 넓혀서 늘어난 기간을 커버합니다.
KRX_OPENAPI_WORKERS = 2
KRX_OPENAPI_DELAY = 0.3
VKOSPI_REQUEST_BUDGET = 55


def _pick_vkospi_name(names):
    """파생상품지수 이름들 중 VKOSPI를 고릅니다.

    단순히 '변동성'을 포함하는 첫 지수를 고르면 안 됩니다 — KRX에는
    'KRX 최소변동성지수'처럼 저변동성 팩터로 만든 '주가지수'가 따로 있고,
    이건 값이 800~1000대(지수 포인트)라 10~50 범위인 변동성지수와 전혀 다릅니다.
    실제로 그걸 잡아서 엉뚱한 차트가 그려진 적이 있어 우선순위를 둡니다.
    """
    flat = {str(n): str(n).upper().replace("-", "").replace(" ", "") for n in names if n}
    for n, f in flat.items():                       # 1순위: V-KOSPI 표기
        if "VKOSPI" in f:
            return n
    # 2순위: 이름이 '변동성지수'로 끝나는 것. 부분 문자열로 찾으면
    # '코스피200변동성추세추종양매도지수'(양매도 전략지수)까지 걸리므로 끝을 봅니다.
    for n, f in flat.items():
        if f.endswith("변동성지수") and "최소변동성" not in f:
            return n
    return None


def _krx_openapi_key() -> str:
    try:
        key = st.secrets.get("KRX_OPENAPI_KEY", "")
    except Exception:
        key = ""
    return (key or os.environ.get("KRX_OPENAPI_KEY", "")).strip()


def _secret_key_names() -> str:
    """Secrets에 들어있는 '키 이름'만 나열합니다 (값은 절대 읽지 않습니다).
    키를 못 찾을 때 이름 오타/중첩 섹션을 구분하기 위한 진단용입니다."""
    try:
        names = list(st.secrets.keys())
    except Exception as e:
        return f"(secrets 읽기 실패: {type(e).__name__})"
    if not names:
        return "(secrets가 비어 있음)"
    return ", ".join(sorted(str(n) for n in names))


def get_vkospi_data(start_date_str: str):
    """VKOSPI 표본 종가(기간에 따라 표본 간격 자동 조정). 반환: (Series, 선택된 지수명, 조회된 지수명 전체, error)

    인증키 검사는 캐시 밖에서 합니다 — 캐시 안에 두면 키를 나중에 넣어도
    실패 결과가 캐시 수명(하루) 동안 그대로 남습니다."""
    key = _krx_openapi_key()
    if not key:
        return pd.Series(dtype=float), None, [], (
            f"{KRX_OPENAPI_HELP} — 현재 이 앱이 인식한 Secrets 키: {_secret_key_names()}"
        )
    try:
        return _fetch_vkospi(start_date_str, key)
    except RuntimeError as e:
        # 실패는 예외로 빠져나옵니다 — st.cache_data는 예외를 캐시하지 않으므로
        # 승인이 나면 다음 조회에서 바로 다시 시도됩니다.
        return pd.Series(dtype=float), None, [], str(e)


@st.cache_data(ttl=86400, show_spinner="VKOSPI(파생상품지수)를 불러오는 중입니다...")
def _fetch_vkospi(start_date_str: str, key: str):
    today = datetime.date.today()
    start = max(pd.to_datetime(start_date_str).date(), VKOSPI_DATA_START)
    bdays = pd.bdate_range(start, today)
    # 요청 수를 예산(VKOSPI_REQUEST_BUDGET) 아래로 맞추도록 표본 간격을 늘립니다.
    # 짧은 기간(영업일 수가 예산보다 적은 경우)은 그대로 일별로 조회됩니다.
    step = max(1, -(-len(bdays) // VKOSPI_REQUEST_BUDGET))  # ceil division
    days = bdays[::step]
    headers = {
        "AUTH_KEY": key,
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
        "Accept": "application/json",
    }

    def fetch_day(day):
        # KRX 앞단 방화벽이 짧은 시간의 요청 폭주를 403으로 끊습니다. 하루치씩만
        # 조회되는 API라 요청 수 자체는 줄일 수 없어, 속도를 낮춰서 통과시킵니다.
        time.sleep(KRX_OPENAPI_DELAY)
        try:
            res = requests.get(KRX_OPENAPI_URL, params={"basDd": day.strftime("%Y%m%d")},
                               headers=headers, timeout=20)
            if res.status_code == 401:
                return day, None, KRX_OPENAPI_401_HELP
            if res.status_code == 403:
                return day, None, KRX_OPENAPI_403_HELP
            if res.status_code != 200:
                return day, None, f"HTTP {res.status_code}: {res.text[:150]}"
            rows = res.json().get("OutBlock_1") or []
        except Exception as e:
            return day, None, f"{type(e).__name__}: {e}"
        return day, rows, None

    daily_rows, names, errors = {}, set(), []
    with ThreadPoolExecutor(max_workers=KRX_OPENAPI_WORKERS) as pool:
        for day, rows, err in pool.map(fetch_day, days):
            if err:
                errors.append(err)
                continue
            daily_rows[pd.Timestamp(day)] = rows
            names.update(str(r.get("IDX_NM", "")) for r in rows)

    target = _pick_vkospi_name(names)
    values = {}
    if target:
        for day, rows in daily_rows.items():
            for row in rows:
                if str(row.get("IDX_NM", "")) == target:
                    close = pd.to_numeric(str(row.get("CLSPRC_IDX", "")).replace(",", ""),
                                          errors="coerce")
                    if pd.notna(close) and close > 0:
                        values[day] = float(close)

    if values:
        series = pd.Series(values).sort_index()
        # 이름만 믿지 않고 값 범위로 한 번 더 거릅니다. 변동성지수는 통상 10~50이고
        # 위기 때도 100을 넘지 않는 반면, 이름이 비슷한 전략·팩터 지수는 1000 기준으로
        # 만들어져 수백~수천입니다. 예전에 '최소변동성지수'(≈850)를 잡아 그린 적이 있습니다.
        median = float(series.median())
        if not (1 <= median <= 200):
            raise RuntimeError(
                f"'{target}'를 골랐지만 값이 변동성지수 범위가 아닙니다(중앙값 {median:,.1f}). "
                "전략·팩터 지수를 잘못 잡은 것으로 보입니다. 조회된 지수: "
                + ", ".join(sorted(names))
            )
        return series, target, sorted(names), None
    if names:
        raise RuntimeError(
            "파생상품지수 응답에서 변동성지수를 찾지 못했습니다. 조회된 지수: "
            + ", ".join(sorted(names))
        )
    raise RuntimeError(errors[0] if errors else "응답이 비어 있습니다.")


def get_single_index_close(ticker: str, start_date_str: str):
    """오버레이용 단일 지수 종가 (S&P500/코스피 자체 지수)"""
    df = yf.download(ticker, start=start_date_str, progress=False)
    if df.empty:
        return pd.Series(dtype=float)
    close = df['Close'] if isinstance(df.columns, pd.MultiIndex) else df[['Close']]
    return close.iloc[:, 0]


# ---------------------------------------------------------------------------
# Page 11 — 종목별 연도별 수익률(YTD) 가로 막대
# ---------------------------------------------------------------------------
def _ytd_symbol_candidates(raw):
    """입력 티커 → yfinance 후보 심볼들. 숫자로 시작하는 6자리 코드는 한국 종목(코스피 .KS → 코스닥 .KQ 순)."""
    t = raw.strip().upper()
    if not t:
        return []
    if "." in t or t.startswith("^"):
        return [t]
    if len(t) == 6 and t[0].isdigit():
        return [t + ".KS", t + ".KQ"]
    return [t]


@st.cache_data(ttl=6 * 3600)
def get_yearly_returns(raw_ticker):
    """캘린더 연도별 수익률(전년 말 종가 대비, 올해는 YTD). 배당·분할 반영 종가 기준.
    첫 해는 상장(데이터 시작) 이후 구간이라 partial=True. 반환: (DataFrame, 심볼, 이름) 또는 (None, None, 오류)."""
    for sym in _ytd_symbol_candidates(raw_ticker):
        # 야후는 틀린 접미사(.KS/.KQ)에도 같은 코드의 가짜 뮤추얼펀드 시세를 돌려주므로 종목 유형으로 거른다
        try:
            info = yf.Ticker(sym).info
        except Exception:
            info = {}
        if info.get("quoteType") == "MUTUALFUND" and sym.endswith((".KS", ".KQ")):
            continue
        try:
            df = yf.download(sym, period="max", auto_adjust=True, progress=False)
        except Exception:
            continue
        if df is None or df.empty:
            continue
        close = df["Close"]
        if isinstance(close, pd.DataFrame):
            close = close.iloc[:, 0]
        close = close.dropna()
        if len(close) < 2:
            continue
        year_end = close.groupby(close.index.year).last()
        first_year = int(close.index[0].year)
        rows = []
        for y in year_end.index:
            if y == first_year:
                base, partial = float(close.iloc[0]), True
            else:
                base, partial = float(year_end[y - 1]), False
            rows.append({"year": int(y), "ret": (float(year_end[y]) / base - 1) * 100, "partial": partial})
        return pd.DataFrame(rows), sym, info.get("shortName") or sym
    return None, None, f"'{raw_ticker.strip()}' 시세를 찾지 못했습니다"


# ---------------------------------------------------------------------------
# Page 12 — 미국 국채 입찰 결과 (응찰배율 · 간접입찰 비중)
# ---------------------------------------------------------------------------
# 재무부 Fiscal Data API(무료, 키 불필요)의 auctions_query를 씁니다.
# Treasury 발표 기준인 '경쟁입찰(comp)' 값으로 계산합니다. total_* 값은 연준(SOMA)의
# 만기 재투자 물량이 섞여 있어 발표 수치와 달라집니다.
#   응찰배율 = comp_tendered / comp_accepted,  간접입찰 비중 = indirect_bidder_accepted / comp_accepted
# 간접입찰 통계는 2008년 4월부터만 존재합니다(그 이전은 null).
AUCTION_API = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query"
AUCTION_TERMS = ["2-Year", "3-Year", "5-Year", "7-Year", "10-Year", "20-Year", "30-Year"]
AUCTION_FIELDS = ("auction_date,security_type,security_term,original_security_term,reopening,offering_amt,comp_tendered,comp_accepted,"
                  "indirect_bidder_accepted,direct_bidder_accepted,primary_dealer_accepted,high_yield")


@st.cache_data(ttl=6 * 3600, show_spinner="미국 국채 입찰 결과를 불러오는 중입니다...")
def get_auction_data():
    """Note/Bond 입찰 전체(2000~)를 받아 응찰배율·응찰자별 비중을 계산합니다. 반환: (DataFrame, error)"""
    try:
        rows, page = [], 1
        while True:
            res = requests.get(AUCTION_API, params={
                "fields": AUCTION_FIELDS, "sort": "auction_date", "page[size]": 10000, "page[number]": page,
                "filter": "security_type:in:(Note,Bond),auction_date:gte:2000-01-01"}, timeout=30)
            res.raise_for_status()
            data = res.json()["data"]
            rows += data
            if len(data) < 10000:
                break
            page += 1
    except Exception as e:
        return pd.DataFrame(), f"재무부 입찰 데이터를 받지 못했습니다: {e}"

    df = pd.DataFrame(rows).replace("null", pd.NA)
    df["auction_date"] = pd.to_datetime(df["auction_date"])
    # 재발행(reopening) 입찰은 security_term이 남은 만기("9-Year 10-Month")로 찍혀 있어 원래 만기로 묶습니다
    df["security_term"] = df["original_security_term"]
    for c in ["offering_amt", "comp_tendered", "comp_accepted", "indirect_bidder_accepted",
              "direct_bidder_accepted", "primary_dealer_accepted", "high_yield"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[df["security_term"].isin(AUCTION_TERMS) & (df["comp_accepted"] > 0) & df["comp_tendered"].notna()].copy()
    df["btc"] = df["comp_tendered"] / df["comp_accepted"]
    for k, c in [("indirect", "indirect_bidder_accepted"), ("direct", "direct_bidder_accepted"),
                 ("dealer", "primary_dealer_accepted")]:
        df[k] = df[c] / df["comp_accepted"] * 100
    return df.sort_values("auction_date").reset_index(drop=True), None


def auction_percentile(hist, value):
    """hist 중 value보다 낮은 값의 비율(%). 표본이 없으면 None."""
    hist = hist.dropna()
    return float((hist < value).sum() / len(hist) * 100) if len(hist) else None


def auction_verdict(p):
    return "-" if p is None else "저조" if p < 20 else "강함" if p > 80 else "보통"


def auction_dealer_verdict(p):
    """딜러 비중은 낮을수록 수요가 강하므로 판정이 거꾸로입니다."""
    return "-" if p is None else "낮음" if p < 20 else "높음" if p > 80 else "보통"


# ---------------------------------------------------------------------------
# Page 11 하위 탭(시장 수급) — 코스피·코스닥 투자자별 일별 순매수 (Daum 금융 → 실패 시 네이버, 로그인 불필요)
# ---------------------------------------------------------------------------
# KRX는 로그인이 필요해 포털 API를 씁니다. Daum은 500일씩 페이지로 주고 연기금·금융투자 등
# 세부 주체까지 나옵니다(원 단위 → 억원 환산). Daum이 막히면 네이버(하루 1건, 개인·외국인·기관만)로 대체.
INV_MARKETS = {"코스피": ("KOSPI", "^KS11"), "코스닥": ("KOSDAQ", "^KQ11")}
INV_DAUM = {"INDIVIDUAL": "개인", "FOREIGN": "외국인", "FINANCIAL_INVESTOR": "금융투자",
            "PENSION_FUND": "연기금", "ETC_CORPORATION": "기타법인"}
INV_ALL = ["개인", "외국인", "기관", "금융투자", "연기금", "기타법인"]
INV_COLORS = {"개인": "#f4a261", "외국인": "#e63946", "기관": "#1d4e89",
              "금융투자": "#8e6cc7", "연기금": "#2a9d8f", "기타법인": "#8d8d8d"}
INV_PERIODS = {"1개월": 31, "3개월": 92, "6개월": 183, "YTD": None, "1년": 365, "3년": 1096, "5년": 1827}
_NAVER_COLS = {"personalValue": "개인", "foreignValue": "외국인", "institutionalValue": "기관"}


def _eok(v):
    """억원 → 1조 이상은 조 단위 표기 (칸이 좁아 잘리지 않게)"""
    return f"{v / 1e4:+,.1f}조" if abs(v) >= 1e4 else f"{v:+,.0f}억"


def _daum_investor_flows(market: str, start: pd.Timestamp):
    rows, page = [], 1
    while True:
        r = requests.get(f"https://finance.daum.net/api/investor/{market}/days",
                         params={"page": page, "perPage": 500, "pagination": "true", "details": "true"},
                         headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.daum.net/domestic/investors"},
                         timeout=15)
        r.raise_for_status()
        j = r.json()
        for x in j["data"]:
            det = x.get("details") or {}
            row = {v: det.get(k) for k, v in INV_DAUM.items()}
            row.update({"date": pd.Timestamp(x["date"][:10]), "기관": x.get("institutionStraightPurchasePrice"),
                        "개인": x.get("individualStraightPurchasePrice"), "외국인": x.get("foreignStraightPurchasePrice")})
            rows.append(row)
        if not j["data"] or rows[-1]["date"] < start or page >= j.get("totalPages", page):
            break
        page += 1
    df = pd.DataFrame(rows).set_index("date").sort_index()
    return df[INV_ALL].astype(float) / 1e8


def _naver_investor_day(market: str, day: str):
    r = requests.get(f"https://m.stock.naver.com/api/index/{market}/trend", params={"bizdate": day},
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
    r.raise_for_status()
    j = r.json()
    return {"date": day, **{v: int(str(j.get(k, "0")).replace(",", "").replace("+", "") or 0) for k, v in _NAVER_COLS.items()}}


@st.cache_data(ttl=1800, show_spinner=False)
def get_investor_flows(market: str, start: str, end: str):
    """(DataFrame[INV_ALL] 억원·일자 인덱스, 출처). 네이버로 대체되면 세부 주체 열은 NaN."""
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    try:
        df = _daum_investor_flows(market, s)
        df = df[(df.index >= s) & (df.index <= e)]
        if not df.empty:
            return df[(df.fillna(0) != 0).any(axis=1)], "Daum 금융"
    except Exception:
        pass

    def one(d):
        try:
            return _naver_investor_day(market, d)
        except Exception:
            return None
    with ThreadPoolExecutor(max_workers=16) as ex:
        rows = [r for r in ex.map(one, [d.strftime("%Y%m%d") for d in pd.bdate_range(s, e)]) if r]
    if not rows:
        return pd.DataFrame(columns=INV_ALL, dtype=float), "-"
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index().reindex(columns=INV_ALL).astype(float)
    return df[(df.fillna(0) != 0).any(axis=1)], "네이버 증권(개인·외국인·기관만)"


# ---------------------------------------------------------------------------
# Page 11 시장 수급 — 외국인 순매수를 '시장 크기'로 나눈 비율
# ---------------------------------------------------------------------------
# 외국인 매도 '금액'은 시장이 커질수록 커지기 마련이라, 2026년의 수십조 매도와 2008년의 매도를
# 금액으로 바로 비교하면 과장됩니다. 그래서 같은 기간 평균 시가총액으로 나눠 비율(%)로 봅니다.
#   연간 비율 = 그해 외국인 순매수 합계 ÷ 그해 일평균 시가총액 × 100
#   롤링 비율 = 최근 N거래일 외국인 순매수 합계 ÷ 같은 N거래일 평균 시가총액 × 100
# 시가총액은 금융투자협회 FreeSIS(get_credit_deposit, 1999~ 일별), 외국인 순매수는 두 곳을 잇습니다.
#   · 2016-05-13 ~ 오늘: Daum 금융 API(이 날짜 이전 이력은 주지 않음)
#   · 그 이전: foreign_flow_history.csv — 네이버 증권 일별 API(m.stock.naver.com …/trend)를 한 번 받아
#     저장소에 넣은 값(네이버 자료가 시작하는 2004년 말부터). 과거 값은 바뀌지 않으므로 매번 받지 않습니다.
#   겹치는 날은 Daum 값을 씁니다. 둘 다 한국거래소 집계이며 로그인이 필요 없습니다.
FMC_MARKETS = {"코스피": ("KOSPI", "시총_코스피"), "코스닥": ("KOSDAQ", "시총_코스닥")}
FMC_ROLL = {"1개월": 21, "3개월": 63, "6개월": 126, "12개월": 252}
FOREIGN_FLOW_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "foreign_flow_history.csv")


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def get_foreign_flow_history(market: str):
    """외국인 일별 순매수 전체 이력(억원) = 번들 CSV(과거) + Daum(최근). 반환: (Series, 오류 메시지 또는 None)"""
    old = pd.Series(dtype=float)
    try:
        csv = pd.read_csv(FOREIGN_FLOW_CSV, index_col="date", parse_dates=["date"])
        if market in csv:
            old = csv[market].dropna()
    except Exception:
        pass
    err = None
    try:
        new = _daum_investor_flows(market, pd.Timestamp("1990-01-01"))["외국인"].dropna()
    except Exception as e:
        new, err = pd.Series(dtype=float), f"Daum 최근 자료 실패({type(e).__name__}) — 번들 CSV 구간만 표시"
    s = pd.concat([old[old.index < new.index.min()] if len(new) else old, new]).sort_index()
    if s.empty:
        return s, err or "외국인 순매수 자료가 없습니다."
    return s, err


def foreign_mcap_frame(flow_eok: pd.Series, mcap_jo: pd.Series) -> pd.DataFrame:
    """일별 외국인 순매수(조원)와 시가총액(조원)을 순매수 거래일 기준으로 맞춤.
    휴장·미집계로 시가총액이 빈 날은 직전 값(최대 5일)으로 채웁니다."""
    flow = flow_eok.dropna() / 1e4
    mc = mcap_jo.dropna()
    if flow.empty or mc.empty:
        return pd.DataFrame(columns=["flow", "mcap"])
    mc = mc.reindex(mc.index.union(flow.index)).ffill(limit=5).reindex(flow.index)
    df = pd.DataFrame({"flow": flow, "mcap": mc}).dropna()
    return df[df.index >= mcap_jo.dropna().index.min()]


def foreign_mcap_yearly(df: pd.DataFrame) -> pd.DataFrame:
    """연도별 순매수 합계(조원) · 일평균 시총(조원) · 비율(%) · 거래일 수 · 부분연도 여부."""
    if df.empty:
        return pd.DataFrame()
    g = df.groupby(df.index.year)
    y = pd.DataFrame({"순매수": g["flow"].sum(), "평균시총": g["mcap"].mean(), "거래일": g["flow"].size(),
                      "첫날": g.apply(lambda x: x.index.min()), "끝날": g.apply(lambda x: x.index.max())})
    y["비율"] = y["순매수"] / y["평균시총"] * 100
    # 첫 해가 1월 중순 이후 시작하거나 마지막 해가 12월 20일 전에 끝나면 부분 연도
    y["부분"] = [(r.첫날 > pd.Timestamp(yr, 1, 15)) or (r.끝날 < pd.Timestamp(yr, 12, 20)) for yr, r in y.iterrows()]
    y.index.name = "연도"
    return y


def foreign_mcap_rolling(df: pd.DataFrame, window: int) -> pd.Series:
    """최근 window거래일 순매수 합계 ÷ 같은 기간 평균 시총 × 100 (%)."""
    if len(df) < window:
        return pd.Series(dtype=float)
    return (df["flow"].rolling(window).sum() / df["mcap"].rolling(window).mean() * 100).dropna()


@st.cache_data(ttl=3600, show_spinner=False)
def get_usdkrw(start_date_str: str):
    df = yf.download("KRW=X", start=start_date_str, progress=False)
    if df.empty:
        return pd.Series(dtype=float)
    close = df["Close"] if isinstance(df.columns, pd.MultiIndex) else df[["Close"]]
    return close.iloc[:, 0].dropna()


def flow_xrange(idx):
    """수급 차트들의 공통 x축 범위 — 막대 여백·누적선 끝 라벨 공간을 같게 둬서 위아래 차트 날짜가 맞도록."""
    span = idx.max() - idx.min()
    return [idx.min() - pd.Timedelta(days=1), idx.max() + max(pd.Timedelta(days=2), span * 0.08)]


def flow_align(fig, xr):
    """x축 범위 + 좌우 여백 고정 — 축 숫자 길이가 달라도 위아래 차트의 그림 영역이 정확히 겹치게."""
    fig.update_yaxes(automargin=False)
    fig.update_layout(xaxis_range=xr, margin_l=90, margin_r=80, hovermode="x unified")


def render_flow_charts(d, cum, sel, px_s, px_name, key, title, cum_label, px_fmt="%{y:,.0f}", px_log=False):
    """투자자별 요약표 + 일별 순매수 막대 + 누적 꺾은선(가격은 우측 축) + 일별 표. d·cum 단위 억원."""
    px_type = "log" if px_log else "linear"
    last = d.index.max()
    xr = flow_xrange(d.index)
    summ = pd.DataFrame({f"누적 ({cum_label})": cum[sel].iloc[-1], f"{last:%m/%d}": d[sel].iloc[-1]}).T
    st.dataframe(summ.style.format(_eok).map(lambda v: f"color: {'#d62828' if v > 0 else '#1d4e89' if v < 0 else 'inherit'}"),
                 use_container_width=True)

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    for inv in sel:
        fig.add_bar(x=d.index, y=d[inv], name=inv, marker_color=INV_COLORS[inv],
                    hovertemplate="%{y:+,.0f}억<extra>" + inv + "</extra>", secondary_y=False)
    fig.add_scatter(x=px_s.index, y=px_s.values, name=px_name, line=dict(color="#9aa3af", width=1.5),
                    hovertemplate=px_fmt + "<extra>" + px_name + "</extra>", secondary_y=True)
    fig.update_layout(barmode="group", bargap=0.15)
    fig.update_yaxes(title_text="일별 순매수(억원)", secondary_y=False, zeroline=True, zerolinecolor="#888", tickformat=",")
    fig.update_yaxes(secondary_y=True, showgrid=False, tickformat=",.0f", type=px_type)
    apply_title_and_legend(fig, f"{title} 일별 순매수", height=380)
    flow_align(fig, xr)
    st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": False}, key=f"flow_d_{key}")

    jo = cum[sel].abs().values.max() >= 1e5   # 누적 10조 넘으면 조 단위 축
    cy, unit, hfmt = (cum / 1e4, "조원", "%{y:+,.2f}조") if jo else (cum, "억원", "%{y:+,.0f}억")
    fig2 = make_subplots(specs=[[{"secondary_y": True}]])
    for inv in sel:
        fig2.add_scatter(x=cy.index, y=cy[inv], name=inv, legendgroup=inv, line=dict(color=INV_COLORS[inv], width=2.2),
                         hovertemplate=hfmt + "<extra>" + inv + "</extra>", secondary_y=False)
        # 끝값 라벨은 annotation이 아니라 같은 legendgroup의 텍스트 트레이스 — 범례로 선을 끄면 라벨도 함께 사라짐
        fig2.add_scatter(x=[cy.index[-1]], y=[cy[inv].iloc[-1]], text=[" " + _eok(cum[inv].iloc[-1])], mode="text",
                         textposition="middle right", textfont=dict(color=INV_COLORS[inv], size=11),
                         legendgroup=inv, showlegend=False, hoverinfo="skip", secondary_y=False)
    fig2.add_scatter(x=px_s.index, y=px_s.values, name=px_name, line=dict(color="#9aa3af", width=1.5, dash="dot"),
                     hovertemplate=px_fmt + "<extra>" + px_name + "</extra>", secondary_y=True)
    fig2.update_yaxes(title_text=f"누적 순매수({unit})", secondary_y=False, zeroline=True, zerolinecolor="#888", tickformat=",")
    fig2.update_yaxes(secondary_y=True, showgrid=False, tickformat=",.0f", type=px_type)
    apply_title_and_legend(fig2, f"{title} 누적 순매수 ({cum_label})", height=380)
    flow_align(fig2, xr)
    st.plotly_chart(fig2, use_container_width=True, config={"scrollZoom": False}, key=f"flow_c_{key}")

    with st.expander(f"{title} 일별 표"):
        t = d[sel].join(cum[sel].add_suffix(" 누적")).sort_index(ascending=False)
        t.index = t.index.strftime("%Y-%m-%d")
        st.dataframe(t.style.format("{:+,.0f}", na_rep="-"), use_container_width=True)


# --- 지수 기술적 차트 (캔들 + 이동평균 + 매물대 + RSI) -------------------------
TECH_MAS = {5: "#f4a261", 20: "#e63946", 60: "#2a9d8f", 120: "#8e6cc7", 200: "#1d4e89"}
TECH_WARMUP_DAYS = 300   # 200일선·RSI 워밍업용으로 기간 시작보다 앞서 받는 달력일


@st.cache_data(ttl=1800, show_spinner=False)
def get_index_ohlcv(ticker: str, start_date_str: str):
    df = yf.download(ticker, start=start_date_str, progress=False)
    if df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])


def rsi_wilder(close, n=14):
    delta = close.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def volume_profile(df, bins=40, log=False):
    """(가격구간 중앙값, 구간별 거래량). 하루 거래량을 그날 대표가 (H+L+C)/3 구간에 전부 배정."""
    # ponytail: 일봉 근사 — 하루 거래량을 고가~저가에 나눠 싣지 않음. 분봉 데이터가 생기면 교체.
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    lo, hi = df["Low"].min(), df["High"].max()
    edges = (pd.Series(range(bins + 1)) / bins)
    edges = (lo * (hi / lo) ** edges) if log else (lo + (hi - lo) * edges)   # 로그축이면 로그 등간격 구간
    cut = pd.cut(tp, edges.values, include_lowest=True)
    vol = df["Volume"].groupby(cut, observed=False).sum()
    mids = [(iv.left * iv.right) ** 0.5 if log else (iv.left + iv.right) / 2 for iv in vol.index]
    return mids, vol.values


def render_index_tech(ohlc, start, name, key, mas, log, show_vp, show_rsi):
    """캔들 + 이동평균(좌) · 매물대 가로막대(우, 같은 가격축) · RSI(아래). ohlc는 워밍업 포함, start 이후만 그림."""
    full = ohlc.copy()
    for n in mas:
        full[f"MA{n}"] = full["Close"].rolling(n).mean()
    full["RSI"] = rsi_wilder(full["Close"])
    df = full[full.index >= pd.Timestamp(start)]
    if df.empty:
        st.warning(f"{name} 지수 데이터가 없습니다.")
        return
    rows = 2 if show_rsi else 1
    fig = make_subplots(rows=rows, cols=2, shared_yaxes=True, shared_xaxes=True,
                        column_widths=[0.82, 0.18] if show_vp else [1, 0.0001], horizontal_spacing=0.01,
                        row_heights=[0.75, 0.25] if show_rsi else [1], vertical_spacing=0.04,
                        specs=[[{}, {}]] + ([[{}, None]] if show_rsi else []))
    fig.add_candlestick(x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"], name=name,
                        increasing_line_color="#d62828", decreasing_line_color="#1d4e89", row=1, col=1)
    for n in mas:
        fig.add_scatter(x=df.index, y=df[f"MA{n}"], name=f"{n}일선", line=dict(color=TECH_MAS[n], width=1.3),
                        hovertemplate="%{y:,.2f}<extra>" + f"{n}일선</extra>", row=1, col=1)
    if show_vp:
        mids, vol = volume_profile(df, log=log)
        poc = mids[int(vol.argmax())]
        fig.add_bar(x=vol, y=mids, orientation="h", name="매물대", marker_color="rgba(154,163,175,.55)",
                    hovertemplate="%{y:,.0f} 부근<extra>매물대</extra>", showlegend=False, row=1, col=2)
        fig.add_hline(y=poc, line=dict(color="#9aa3af", dash="dash", width=1), row=1, col="all",
                      annotation_text=f"최대 매물대 {poc:,.0f}", annotation_position="top left", annotation_font_size=10)
        fig.update_xaxes(showticklabels=False, showgrid=False, row=1, col=2)
    fig.update_yaxes(type="log" if log else "linear", tickformat=",.0f", row=1, col=1)
    if show_rsi:
        fig.add_scatter(x=df.index, y=df["RSI"], name="RSI(14)", line=dict(color="#8e6cc7", width=1.3),
                        hovertemplate="%{y:.1f}<extra>RSI</extra>", showlegend=False, row=2, col=1)
        for lvl, c in ((70, "#d62828"), (30, "#1d4e89")):
            fig.add_hline(y=lvl, line=dict(color=c, dash="dot", width=1), row=2, col=1)
        fig.update_yaxes(range=[0, 100], tickvals=[30, 50, 70], title_text=f"RSI {df['RSI'].iloc[-1]:.0f}", row=2, col=1)
    fig.update_xaxes(rangeslider_visible=False, rangebreaks=[dict(bounds=["sat", "mon"])], row=1, col=1)
    apply_title_and_legend(fig, f"{name} {df['Close'].iloc[-1]:,.2f} ({'로그' if log else '선형'}축)",
                           height=560 if show_rsi else 440)
    fig.update_layout(hovermode="x unified")
    st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": False}, key=f"tech_{key}")


# --- 종목별 투자자 순매수 -----------------------------------------------------
# 1순위 KRX(pykrx, 로그인 계정이 Secrets에 있을 때): 금액(원) 정확값 + 연기금·금융투자 세부.
# 2순위 네이버: 개인·외국인·기관 순매수 '수량'만 줘서 수량 × 그날 종가로 금액을 근사합니다.
#   한 번에 60일씩, bizdate=X 를 주면 X 이전 60일을 돌려줘서 날짜를 거슬러 올라가며 이어 받습니다.
_STK_NAVER = {"individualPureBuyQuant": "개인", "foreignerPureBuyQuant": "외국인", "organPureBuyQuant": "기관"}
_KRX_INST = ["금융투자", "보험", "투신", "사모", "은행", "기타금융", "연기금"]


def _num(s):
    s = str(s).replace(",", "").replace("+", "").replace("%", "").strip()
    return float(s) if s not in ("", "-") else float("nan")


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def get_stock_name(code: str):
    try:
        r = requests.get(f"https://m.stock.naver.com/api/stock/{code}/basic", headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        return r.json().get("stockName") or code
    except Exception:
        return code


@st.cache_data(ttl=1800, show_spinner=False)
def get_stock_flows(code: str, start: str):
    """(DataFrame[INV_ALL(억원) + 종가 + 외국인보유율(%)], 출처). 실패 시 빈 DataFrame."""
    s = pd.Timestamp(start)
    rows, cursor = [], None
    for _ in range(60):                                    # 60일 × 60회 ≈ 14년이면 충분
        params = {"pageSize": 60, **({"bizdate": cursor} if cursor else {})}
        try:
            r = requests.get(f"https://m.stock.naver.com/api/stock/{code}/trend", params=params,
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            page = r.json() if r.status_code == 200 else []
        except Exception:
            page = []
        if not isinstance(page, list) or not page:
            break
        rows += page
        cursor = page[-1]["bizdate"]
        if pd.Timestamp(cursor) < s:
            break
    if not rows:
        return pd.DataFrame(), "-"
    nv = pd.DataFrame({"date": pd.to_datetime([x["bizdate"] for x in rows]),
                       "종가": [_num(x.get("closePrice")) for x in rows],
                       "외국인보유율": [_num(x.get("foreignerHoldRatio")) for x in rows],
                       **{v: [_num(x.get(k)) for x in rows] for k, v in _STK_NAVER.items()}})
    nv = nv.drop_duplicates("date").set_index("date").sort_index()
    nv = nv[nv.index >= s]
    out = pd.DataFrame(index=nv.index, columns=INV_ALL, dtype=float)
    for c in _STK_NAVER.values():
        out[c] = nv[c] * nv["종가"] / 1e8
    src = "네이버 증권(순매수 수량 × 종가로 금액 근사, 개인·외국인·기관만)"

    if PYKRX_AVAILABLE and KRX_LOGIN_CONFIGURED and not nv.empty:
        try:
            v = pykrx_stock.get_market_trading_value_by_date(nv.index.min().strftime("%Y%m%d"),
                                                             nv.index.max().strftime("%Y%m%d"), code, detail=True)
            if v is not None and not v.empty and "연기금" in v.columns:
                v = v.astype(float) / 1e8
                v.index = pd.to_datetime(v.index)
                krx = pd.DataFrame({"개인": v["개인"], "외국인": v["외국인"], "기관": v[_KRX_INST].sum(axis=1),
                                    "금융투자": v["금융투자"], "연기금": v["연기금"], "기타법인": v["기타법인"]})
                out = krx.reindex(nv.index)[INV_ALL]
                src = "KRX 정보데이터시스템(금액 정확값)"
        except Exception:
            pass
    out["종가"], out["외국인보유율"] = nv["종가"], nv["외국인보유율"]
    return out, src


# ---------------------------------------------------------------------------
# Page 10 — 단기자금시장 (SOFR 스프레드 · 연준 레포 · 재무부 TGA)
# ---------------------------------------------------------------------------
# FRED는 배포 환경에서 막혀 있어(Page 4 주석 참고) 원천을 직접 받습니다.
#   · SOFR(분위수 포함)·EFFR·FF 목표범위: 뉴욕연준 Markets API
#   · 연준 레포 낙찰액(상설레포 SRF 포함): 뉴욕연준 Markets API. 이 엔드포인트의 search는
#     400을 돌려줘서 last/999(약 2년 반, 하루 1~2회 실시)로 받습니다.
#   · TGA 잔고: 재무부 Fiscal Data의 Daily Treasury Statement
# IORB는 API에 없어 FF 목표범위 상단 − 10bp로 계산합니다(2021-07 도입 이후 줄곧 이 관계).
NYFED_API = "https://markets.newyorkfed.org/api"
FISCAL_DTS_URL = ("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/"
                  "accounting/dts/operating_cash_balance")
FUNDING_START = "2022-01-01"
IORB_OFFSET = 0.10  # ponytail: 연준이 IORB를 목표범위 상단-10bp에서 바꾸면 이 값만 고치면 됨
TGA_YE_TARGET_BN = 850  # 재무부 분기 차입계획의 연말 TGA 목표(8,500억 달러)


@st.cache_data(ttl=21600, show_spinner="뉴욕연준 단기금리를 불러오는 중입니다...")
def get_funding_rates():
    """SOFR·EFFR·목표범위·IORB와 스프레드(bp). 반환: (DataFrame, error)"""
    end = datetime.date.today().isoformat()
    raw = {}
    try:
        for kind, path in [("SOFR", "secured/sofr"), ("EFFR", "unsecured/effr")]:
            res = requests.get(f"{NYFED_API}/rates/{path}/search.json",
                               params={"startDate": FUNDING_START, "endDate": end}, timeout=30)
            res.raise_for_status()
            raw[kind] = pd.DataFrame(res.json()["refRates"]).set_index("effectiveDate")
    except Exception as e:
        return pd.DataFrame(), f"뉴욕연준 API 오류: {e}"
    s, f = raw["SOFR"], raw["EFFR"]
    df = pd.DataFrame({
        "SOFR": s["percentRate"], "SOFR_p99": s["percentPercentile99"],
        "EFFR": f["percentRate"], "lo": f["targetRateFrom"], "hi": f["targetRateTo"],
    }).apply(pd.to_numeric, errors="coerce")
    df.index = pd.to_datetime(df.index)
    df = df.sort_index()
    # SOFR만 발표되고 EFFR이 빠진 날(휴일 차이)은 직전 값으로 메움
    df[["EFFR", "lo", "hi"]] = df[["EFFR", "lo", "hi"]].ffill()
    df["IORB"] = df["hi"] - IORB_OFFSET
    df["SOFR_IORB"] = ((df["SOFR"] - df["IORB"]) * 100).round(1)
    df["SOFR_EFFR"] = ((df["SOFR"] - df["EFFR"]) * 100).round(1)
    df["P99_IORB"] = ((df["SOFR_p99"] - df["IORB"]) * 100).round(1)
    return df.dropna(subset=["SOFR", "IORB"]), None


@st.cache_data(ttl=21600, show_spinner="연준 레포 낙찰액을 불러오는 중입니다...")
def get_fed_repo_usage():
    """일별 연준 레포 낙찰 합계($bn). 반환: (Series, error)"""
    try:
        res = requests.get(f"{NYFED_API}/rp/repo/all/results/last/999.json", timeout=60)
        res.raise_for_status()
        ops = pd.DataFrame(res.json()["repo"]["operations"])
    except Exception as e:
        return pd.Series(dtype=float), f"뉴욕연준 API 오류: {e}"
    ops["operationDate"] = pd.to_datetime(ops["operationDate"])
    daily = ops.groupby("operationDate")["totalAmtAccepted"].sum() / 1e9
    return daily.sort_index(), None


@st.cache_data(ttl=21600, show_spinner="재무부 TGA 잔고를 불러오는 중입니다...")
def get_tga_balance():
    """TGA 마감 잔고($bn). 반환: (Series, error)"""
    params = {
        "filter": ("account_type:eq:Treasury General Account (TGA) Closing Balance,"
                   f"record_date:gte:{FUNDING_START}"),
        "fields": "record_date,open_today_bal", "page[size]": 10000,
    }
    try:
        res = requests.get(FISCAL_DTS_URL, params=params, timeout=60)
        res.raise_for_status()
        df = pd.DataFrame(res.json()["data"])
    except Exception as e:
        return pd.Series(dtype=float), f"재무부 Fiscal Data 오류: {e}"
    # DTS는 'Closing Balance' 행의 값을 open_today_bal 칸에 싣습니다(close_today_bal은 null). 단위 백만 달러.
    s = pd.Series(pd.to_numeric(df["open_today_bal"], errors="coerce").values / 1000,
                  index=pd.to_datetime(df["record_date"]))
    return s.sort_index().dropna(), None


# ---------------------------------------------------------------------------
# Page 17 — 하락장 비교 (고점 → 저점 → 회복 사이클)
# ---------------------------------------------------------------------------
# 회차 탐지 규칙과 표의 정의는 bear_market.py 맨 위 설명 참고. 여기서는 시세만 받습니다.
# 종가는 auto_adjust=False의 'Close'(액면분할은 반영, 배당은 미반영)라 지수·종목 모두
# 차트에서 흔히 보는 가격과 같습니다.
BEAR_ASSETS = {
    "KOSPI": "^KS11", "KOSDAQ": "^KQ11", "삼성전자": "005930.KS", "SK하이닉스": "000660.KS",
    "S&P 500": "^GSPC", "NASDAQ": "^IXIC", "NASDAQ100": "^NDX", "SOX": "^SOX",
}
BEAR_KR = ["KOSPI", "KOSDAQ", "삼성전자", "SK하이닉스"]
BEAR_PERIODS = {"전체": None, "50년": 50, "40년": 40, "30년": 30, "25년": 25,
                "20년": 20, "10년": 10, "5년": 5, "1년": 1}
BM_PRICE_C, BM_PEAK_C, BM_TROUGH_C = "#1b2a41", "#e03131", "#0f9d7a"
BM_DD_C, BM_REF_C = "#1f5f8b", "#e03131"
BM_EP_COLORS = ["#4e79a7", "#a0785a", "#2a9d8f", "#9c6ade", "#e8a33d", "#59a14f", "#b07aa1",
                "#76b7b2", "#d37295", "#8c8c3a", "#3d5a80", "#c06c84", "#6a994e", "#bc6c25"]


@st.cache_data(ttl=3600, show_spinner=False)
def get_bear_price(ticker):
    """야후 전체 기간 일별 종가. 반환: (Series, 받은 시각 문자열, 오류 메시지 또는 None)"""
    try:
        raw = yf.download(ticker, period="max", progress=False, auto_adjust=False)
    except Exception as e:
        return pd.Series(dtype=float), "", f"{type(e).__name__}: {e}"
    if raw is None or raw.empty or "Close" not in raw:
        return pd.Series(dtype=float), "", f"{ticker} 시세를 받지 못했습니다(티커 확인)."
    c = raw["Close"]
    if isinstance(c, pd.DataFrame):
        c = c.iloc[:, 0]
    c = pd.to_numeric(c, errors="coerce").dropna()
    c = c[c > 0]
    c.index = pd.to_datetime(c.index)
    if c.index.tz is not None:
        c.index = c.index.tz_localize(None)
    c = c[~c.index.duplicated(keep="last")].sort_index()
    c.name = ticker
    if len(c) < 30:
        return pd.Series(dtype=float), "", f"{ticker} 시세가 너무 짧습니다({len(c)}일)."
    return c, datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), None


@st.cache_data(ttl=3600, show_spinner=False)
def get_bear_episodes(ticker, drop_pct, rebound_pct):
    s, _, _ = get_bear_price(ticker)
    return bm.detect_episodes(s, drop_pct / 100, rebound_pct / 100) if not s.empty else []


def bear_current_state(s, eps, drop_pct, rebound_pct):
    """오늘이 어떤 국면인지: 진행 중 회차(저점 잠정) / 저점 확정 후 회복 중 / 상승 국면."""
    last_d, last_v = s.index[-1], float(s.iloc[-1])
    ath = float(s.max())
    st_ = {"last_d": last_d, "last": last_v, "ath": ath, "ath_d": s.idxmax(),
           "dd_ath": (last_v / ath - 1) * 100}
    if eps and not eps[-1]["trough_confirmed"]:
        e = eps[-1]
        st_.update(mode="falling", ep=e,
                   dd_peak=(last_v / e["peak"] - 1) * 100,
                   from_trough=(last_v / e["trough"] - 1) * 100,
                   to_recover=(e["peak"] / last_v - 1) * 100,
                   confirm_level=min(e["trough"] * (1 + rebound_pct / 100), ath * 1.000001),
                   days_peak=(last_d - e["peak_date"]).days,
                   days_trough=(last_d - e["trough_date"]).days)
        return st_
    since = eps[-1]["trough_date"] if eps else s.index[0]
    seg = s.loc[since:]
    p_d = seg.idxmax()
    p_v = float(seg.max())
    st_.update(mode="rising", cand_d=p_d, cand=p_v,
               dd_cand=(last_v / p_v - 1) * 100,
               trigger=p_v * (1 - drop_pct / 100),
               unrecovered=[e for e in eps if not e["recovered"]])
    return st_


# 4. 탭 화면 구성
tab_home, tab1, tab2, tab3, tab4, tab5, tab6, tab7, tab8, tab9, tab10, tab11, tab12, tab13, tab15, tab16, tab17 = st.tabs([
    "🏠 Home", "📈 Page 1: 주가지수", "💱 Page 2: 환율 & 원자재",
    "Page 3: 상관관계", "Page 4: 미국 국채", "📊 Page 5: 반도체(D램)",
    "📉 Page 6: 삼성전자 괴리율", "🚢 Page 7: 한국 수출데이터",
    "🏦 Page 8: ECOS 매크로 지표", "⚠️ Page 9: 리스크 관리", "💧 Page 10: 단기자금시장", "🏆 Page 11: 종목·수급",
    "🏛️ Page 12: 미국 국채 입찰", "🌏 Page 13: 외국인 증권투자",
    "🛡️ Page 15: 환헤지 타당성", "📰 Page 16: 뉴스 검색", "🐻 Page 17: 하락장 비교"
])

# Page 9 리스크 관리 = 공포탐욕지수 · 이평선 상회 비율 · 풋콜 레이티오 · 예탁금·신용잔고.
# 각 화면 코드는 원래 자리(아래 [Page 9]/[Page 10]/[Page 14])에 그대로 두고 하위 탭 컨테이너에 그립니다.
with tab9:
    sub_fng, sub_breadth, sub_pc, sub_credit = st.tabs(["😨 공포탐욕지수", "📶 이평선 상회 비율", "⚖️ 풋콜 레이티오",
                                                        "💳 예탁금·신용잔고"])

# ==========================================
# [Home] 시장 요약 & 코스피 계절성 히트맵
# ==========================================
with tab_home:
    col_left, col_right = st.columns([1, 1.2])

    with col_left:
        st.subheader("최근 3년 & YTD 글로벌 시장 요약")
        df_summary, today_col = get_summary_table_data()
        def highlight_ytd(val):
            color = '#ffcccc' if val < 0 else '#ccffcc'
            return f'background-color: {color}'
        formatted_df = df_summary.style.format({
            "2023 종가": "{:,.2f}", "2024 종가": "{:,.2f}", "2025 종가": "{:,.2f}",
            today_col: "{:,.2f}", "YTD": "{:+.2f}%"
        }).map(highlight_ytd, subset=['YTD'])
        st.dataframe(formatted_df, use_container_width=True, hide_index=True)

    with col_right:
        st.subheader("🔥 코스피 월별/연간 수익률 히트맵 (1997~현재)")
        full_df = get_kospi_heatmap_data()
        formatted_str_df = pd.DataFrame('', index=full_df.index, columns=full_df.columns)
        styles_df = pd.DataFrame('', index=full_df.index, columns=full_df.columns)
        max_annual_abs = full_df['연간수익'].drop(['average', '2000년이후', '2010년이후', '2020년이후', '상승확률'], errors='ignore').abs().max()
        if pd.isna(max_annual_abs) or max_annual_abs == 0: max_annual_abs = 40.0

        for row in full_df.index:
            for col in full_df.columns:
                val = full_df.loc[row, col]
                if pd.isna(val): continue
                formatted_str_df.loc[row, col] = f"{val:.1f}%"
                bg_color = ""
                if row == '상승확률':
                    intensity = min(abs(val - 50) / 50.0, 1.0) if pd.notna(val) else 0
                    bg_color = f'background-color: rgba(255, 99, 71, {intensity}); color: #000;' if val > 50 else f'background-color: rgba(100, 149, 237, {intensity}); color: #000;'
                else:
                    intensity = min(abs(val) / max_annual_abs if col == '연간수익' else abs(val) / 12.0, 1.0)
                    bg_color = f'background-color: rgba(255, 99, 71, {intensity}); color: #000;' if val > 0 else f'background-color: rgba(100, 149, 237, {intensity}); color: #000;'
                if row == 'average': bg_color += ' border-top: 3px solid #666 !important;'
                styles_df.loc[row, col] = bg_color

        html_table = formatted_str_df.style.apply(lambda _: styles_df, axis=None).to_html()
        target_snippet = ">average<"
        if target_snippet in html_table:
            idx_pos = html_table.find(target_snippet)
            tr_start = html_table.rfind("<tr", 0, idx_pos)
            if tr_start != -1:
                thead_start = html_table.find("<thead>")
                thead_end = html_table.find("</thead>")
                if thead_start != -1 and thead_end != -1:
                    header_content = html_table[thead_start:thead_end+8]
                    header_tr_html = header_content.replace("<thead>", "<tr style='background-color: #f0f2f6; font-weight: bold;'>").replace("</thead>", "</tr>").replace("th>", "td>")
                    html_table = html_table[:tr_start] + header_tr_html + html_table[tr_start:]

        final_custom_css = f"""<style>
.heatmap-container {{ width: 100%; max-height: 700px; overflow-y: auto; overflow-x: auto; border: 1px solid #ddd; border-radius: 5px; }}
.heatmap-container table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; text-align: center; }}
.heatmap-container th, .heatmap-container td {{ padding: 4px 2px !important; border: 1px solid #e0e0e0; white-space: nowrap; }}
.heatmap-container th {{ font-weight: bold; }}
.heatmap-container th:first-child, .heatmap-container td:first-child {{ border-right: 3px solid #666 !important; }}
.heatmap-container th:nth-last-child(2), .heatmap-container td:nth-last-child(2) {{ border-right: 3px solid #666 !important; }}
.heatmap-container th:first-child {{ min-width: 90px !important; text-align: left; padding-left: 8px !important; }}
.heatmap-container thead th {{ position: sticky; top: 0; background-color: #f0f2f6; z-index: 1; }}
@media (prefers-color-scheme: dark) {{ .heatmap-container thead th {{ background-color: #0e1117; }} }}
</style>
<div class="heatmap-container">{html_table}</div>"""
        st.markdown(final_custom_css, unsafe_allow_html=True)

    st.divider()
    st.subheader("📝 메모장")
    st.caption("생각날 때마다 가볍게 적어두는 공간입니다. (서버가 재배포되면 초기화될 수 있어요)")

    memos = load_memos()

    with st.form("memo_add_form", clear_on_submit=True):
        new_memo = st.text_area(
            "새 메모", placeholder="예: D램 가격 페이지에 낸드도 추가하기",
            height=80, label_visibility="collapsed"
        )
        submitted = st.form_submit_button("➕ 메모 추가")
        if submitted and new_memo.strip():
            memos.insert(0, {
                "text": new_memo.strip(),
                "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            })
            save_memos(memos)
            st.rerun()

    if not memos:
        st.caption("아직 메모가 없습니다. 위에 적고 '메모 추가'를 눌러보세요.")
    else:
        for i, memo in enumerate(memos):
            with st.container(border=True):
                col_txt, col_del = st.columns([10, 1])
                with col_txt:
                    st.caption(memo.get("created_at", ""))
                    st.text(memo.get("text", ""))
                with col_del:
                    if st.button("🗑️", key=f"memo_del_{i}", help="삭제"):
                        memos.pop(i)
                        save_memos(memos)
                        st.rerun()

# ==========================================
# [Page 1] 주가지수 화면
# ==========================================
with tab1:
    with st.expander("📈 글로벌 주요 주가지수 일반 지수 & MDD 추이", expanded=True):
        st.caption(
            "📐 축 읽는 법 — 오른쪽 **MDD 축은 기간 버튼과 무관하게 항상 0% ~ -100%로 고정**되어 있어, "
            "어떤 기간·어떤 지수를 봐도 회색선의 높이가 같은 낙폭을 의미합니다. "
            "왼쪽 지수 축은 위쪽에 여백을 둬서 지수선이 플롯 아래 60% 안에서만 움직이도록 했습니다 — "
            "지수가 직전 최고점에 있어도 0% 근처의 MDD선과 겹치지 않게 하기 위함입니다."
        )
        col_p1, col_s1 = st.columns([2, 1])
        with col_p1:
            period_option_1 = st.radio("조회 기간을 선택하세요:", ["1년", "3년", "5년", "10년", "20년", "Max", "YTD"], index=0, horizontal=True, key="m_p1")
        with col_s1:
            scale_option_1 = st.radio("차트 축 스케일 선택:", ["선형 축 (Linear)", "로그 축 (Log)"], index=0, horizontal=True, key="m_s1")

        start_date_1 = get_start_date(period_option_1)
        market_data = get_market_data(start_date_1.strftime("%Y-%m-%d"))
        is_log_scale = "로그" in scale_option_1

        cols1 = st.columns(2)
        for idx, (name, df_m) in enumerate(market_data.items()):
            with cols1[idx % 2]:
                fig = make_subplots(specs=[[{"secondary_y": True}]])
                fig.add_trace(go.Scatter(x=df_m.index, y=df_m['Close'], name="지수", line=dict(width=2)), secondary_y=False)
                fig.add_trace(go.Scatter(x=df_m.index, y=df_m['DD'], name="Drawdown %", line=dict(color='gray', width=1)), secondary_y=True)
                latest_close = df_m['Close'].iloc[-1]
                latest_dd = df_m['DD'].iloc[-1]
                ytd_title_part = ""
                if period_option_1 == "YTD":
                    ytd_val = ((latest_close / df_m['Close'].iloc[0]) - 1) * 100
                    c_name = "red" if ytd_val >= 0 else "blue"
                    ytd_title_part = f" | YTD: <span style='color:{c_name};'>{ytd_val:+.2f}%</span>"
                fig.update_layout(title=f"<b>{name}</b> ({latest_close:,.2f}) | DD: {latest_dd:+.2f}%{ytd_title_part}", margin=dict(l=20, r=20, t=40, b=20), height=340, showlegend=False)
                # 지수 축: 최고점이 플롯 높이 60% 지점에 오도록 위쪽 여백 확보 (MDD선과 분리)
                fig.update_yaxes(
                    title_text="지수 (pt)",
                    type="log" if is_log_scale else "linear",
                    range=price_axis_range(df_m['Close'], log=is_log_scale),
                    secondary_y=False,
                )
                # MDD 축: 항상 0% ~ -100% 고정
                apply_dd_axis(fig)
                st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})

    with st.expander("💵 코스피·코스닥 달러 기준 (외국인이 보는 지수)", expanded=True):
        st.caption(
            "달러 환산 지수 = 지수 ÷ 원/달러 환율(야후 KRW=X). 원화로는 크게 빠져도 원화가 약해졌다면 "
            "달러로 본 낙폭은 더 작아집니다 — 외국인 입장의 체감 수익률에 가까운 근사치입니다(배당·환헤지 제외). "
            "두 선 모두 조회 시작일을 100으로 맞춰 비교하며, 오른쪽 MDD 축은 0% ~ -100%로 고정입니다."
        )
        period_usd = st.radio("조회 기간을 선택하세요:", ["1년", "3년", "5년", "10년", "20년", "Max", "YTD"],
                              index=2, horizontal=True, key="m_p1_usd")
        usd_data, usd_err = get_usd_index_data(get_start_date(period_usd).strftime("%Y-%m-%d"))
        if usd_err:
            st.warning(usd_err)
        else:
            USD_UP, USD_DOWN = "#e03131", "#1c7ed6"

            def _pct_html(v):
                c = USD_UP if v > 0 else USD_DOWN if v < 0 else "#868e96"
                return f'<span style="color:{c};font-weight:700;">{v:+.1f}%</span>'

            rows_html = ""
            for name, d in usd_data.items():
                ret_k, ret_u = d["KRW"].iloc[-1] - 100, d["USD"].iloc[-1] - 100
                fx_chg = (d["FX"].iloc[-1] / d["FX"].iloc[0] - 1) * 100
                rows_html += (
                    f'<tr><td style="padding:6px 10px;font-weight:600;">{name}</td>'
                    f'<td style="padding:6px 10px;text-align:right;">{_pct_html(ret_k)}</td>'
                    f'<td style="padding:6px 10px;text-align:right;">{_pct_html(ret_u)}</td>'
                    f'<td style="padding:6px 10px;text-align:right;">{_pct_html(fx_chg)}</td>'
                    f'<td style="padding:6px 10px;text-align:right;">{d["DD_KRW"].iloc[-1]:+.1f}% / {d["DD_USD"].iloc[-1]:+.1f}%</td>'
                    f'<td style="padding:6px 10px;text-align:right;">{d["DD_KRW"].min():+.1f}% / {d["DD_USD"].min():+.1f}%</td></tr>'
                )
            st.markdown(
                '<table style="width:100%;border-collapse:collapse;font-size:14px;"><thead>'
                '<tr style="border-bottom:1px solid rgba(128,128,128,.4);">'
                '<th style="padding:6px 10px;text-align:left;">지수</th>'
                '<th style="padding:6px 10px;text-align:right;">원화 수익률</th>'
                '<th style="padding:6px 10px;text-align:right;">달러 수익률</th>'
                '<th style="padding:6px 10px;text-align:right;">원/달러 변화</th>'
                '<th style="padding:6px 10px;text-align:right;">현재 낙폭 (원화 / 달러)</th>'
                '<th style="padding:6px 10px;text-align:right;">기간 최대낙폭 (원화 / 달러)</th>'
                f'</tr></thead><tbody>{rows_html}</tbody></table>', unsafe_allow_html=True)

            cols_usd = st.columns(2)
            for col, (name, d) in zip(cols_usd, usd_data.items()):
                with col:
                    fig_u = make_subplots(specs=[[{"secondary_y": True}]])
                    fig_u.add_trace(go.Scatter(x=d.index, y=d["KRW"], name="원화 지수", line=dict(color="#94a3b8", width=1.5)),
                                    secondary_y=False)
                    fig_u.add_trace(go.Scatter(x=d.index, y=d["USD"], name="달러 환산 지수", line=dict(color="#e8590c", width=2.2)),
                                    secondary_y=False)
                    fig_u.add_trace(go.Scatter(x=d.index, y=d["DD_KRW"], name="MDD 원화", line=dict(color="rgba(148,163,184,.9)", width=1, dash="dot")),
                                    secondary_y=True)
                    fig_u.add_trace(go.Scatter(x=d.index, y=d["DD_USD"], name="MDD 달러", line=dict(color="gray", width=1)),
                                    secondary_y=True)
                    apply_title_and_legend(
                        fig_u,
                        f"<b>{name}</b> 원화 {d['KRW'].iloc[-1]:.0f} · 달러 {d['USD'].iloc[-1]:.0f} (시작=100) | "
                        f"DD 원화 {d['DD_KRW'].iloc[-1]:+.1f}% / 달러 {d['DD_USD'].iloc[-1]:+.1f}%",
                        height=380, title_size=13,
                    )
                    fig_u.update_yaxes(title_text="지수 (시작=100)",
                                       range=price_axis_range(pd.concat([d["KRW"], d["USD"]])), secondary_y=False)
                    apply_dd_axis(fig_u)
                    st.plotly_chart(fig_u, use_container_width=True, config={'scrollZoom': False})

    with st.expander("📉 지수별 하락 빈도 (S&P 500 · 코스피)", expanded=False):
        st.caption(
            "전고점 대비 낙폭이 각 기준선(-10%~-30%)을 처음 아래로 뚫는 시점만 1회로 집계합니다. "
            "같은 하락 국면에서 낙폭이 기준선 근처를 오르내려도 중복으로 세지 않고, "
            "더 깊어져 다음 기준선을 새로 뚫으면 그건 별도로 셉니다. "
            f"(데이터 시작: {DD_FREQ_START} ~ 현재, 야후 파이낸스 기준)"
        )
        df_freq = get_drawdown_frequency_data()
        if df_freq.empty:
            st.warning("하락 빈도 데이터를 불러오지 못했습니다.")
        else:
            display_rows = []
            for _, r in df_freq.iterrows():
                n_years = r["기간(년)"]
                row = {
                    "지수": r["지수"],
                    "데이터 기간": f"{r['데이터 시작일']} ~ 현재 (약 {n_years:.1f}년)",
                }
                for th in DD_FREQ_THRESHOLDS:
                    cnt = int(r[f"_{th}_count"])
                    if cnt > 0:
                        years_per_event = n_years / cnt
                        row[f"-{th}% 이상"] = f"{cnt}회 · 약 {years_per_event:.1f}년마다"
                    else:
                        row[f"-{th}% 이상"] = "발생 없음"
                display_rows.append(row)
            st.dataframe(pd.DataFrame(display_rows), use_container_width=True, hide_index=True)

# ==========================================
# [Page 2] 환율 & 원자재 화면
# ==========================================
with tab2:
    st.subheader("주요 통화 환율, 달러 인덱스 및 WTI 원유 추이")
    st.caption(
        "📐 Page 1과 동일한 축 규칙 — 오른쪽 MDD 축은 항상 0% ~ -100% 고정, "
        "왼쪽 가격 축은 상단 여백을 둬 가격선을 플롯 아래 60%에 배치합니다."
    )
    period_option_2 = st.radio("조회 기간을 선택하세요:", ["1년", "3년", "5년", "10년", "20년", "Max", "YTD"], index=5, horizontal=True, key="fx_p2")
    start_date_2 = get_start_date(period_option_2)
    fx_data_dict = get_fx_long_data(FX_TICKERS, start_date_2.strftime("%Y-%m-%d"))

    cols2 = st.columns(2)
    for idx, (name, df_fx) in enumerate(fx_data_dict.items()):
        with cols2[idx % 2]:
            fig = make_subplots(specs=[[{"secondary_y": True}]])
            line_color = '#b22222' if "WTI" in name else 'royalblue'
            fig.add_trace(go.Scatter(x=df_fx.index, y=df_fx['Close'], name="가격", line=dict(color=line_color, width=2)), secondary_y=False)
            fig.add_trace(go.Scatter(x=df_fx.index, y=df_fx['DD'], name="Drawdown %", line=dict(color='gray', width=1)), secondary_y=True)
            latest_val = df_fx['Close'].iloc[-1]
            latest_dd = df_fx['DD'].iloc[-1]
            ytd_title_part = ""
            if period_option_2 == "YTD":
                ytd_val = ((latest_val / df_fx['Close'].iloc[0]) - 1) * 100
                c_name = "red" if ytd_val >= 0 else "blue"
                ytd_title_part = f" | YTD: <span style='color:{c_name};'>{ytd_val:+.2f}%</span>"
            fig.update_layout(title=f"<b>{name}</b> ({latest_val:,.2f}) | DD: {latest_dd:+.2f}%{ytd_title_part}", margin=dict(l=20, r=20, t=40, b=20), height=360, showlegend=False)
            fig.update_yaxes(
                title_text="가격 / 지수",
                range=price_axis_range(df_fx['Close']),
                secondary_y=False,
            )
            apply_dd_axis(fig)
            st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})

# ==========================================
# [Page 3] 매크로 상관관계
# ==========================================
with tab3:
    st.subheader("금리와 코스피 장기 추이")
    period_option_3 = st.radio("조회 기간을 선택하세요:", ["1년", "3년", "5년", "10년", "20년", "Max", "YTD"], index=5, horizontal=True, key="macro_p3")
    start_date_3 = get_start_date(period_option_3)
    df_macro = get_macro_correlation_data(start_date_3.strftime("%Y-%m-%d"))

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Scatter(x=df_macro.index, y=df_macro['US10Y'], name="미국 국채 10년(좌)", line=dict(color='#1f77b4', width=2)), secondary_y=False)
    fig.add_trace(go.Scatter(x=df_macro.index, y=df_macro['KOSPI'], name="코스피(우)", line=dict(color='black', width=2)), secondary_y=True)
    apply_title_and_legend(fig, None, height=600)
    fig.update_yaxes(title_text="미국 국채 10년 (%)", secondary_y=False)
    fig.update_yaxes(title_text="코스피 (pt)", secondary_y=True)
    st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})

# ==========================================
# [Page 4] 미국 국채 장기 추이
# ==========================================
with tab4:
    st.subheader("미국 국채 만기별 장기 추이 (2000년 ~ 현재)")
    bonds_data = get_us_bonds_data()
    BOND_COLORS = {"2년물": "#9467bd", "10년물": "#ff7f0e", "30년물": "#2ca02c"}

    BOND_PERIODS = {"전체": None, "20년": pd.DateOffset(years=20), "10년": pd.DateOffset(years=10),
                    "5년": pd.DateOffset(years=5), "3년": pd.DateOffset(years=3),
                    "1년": pd.DateOffset(years=1), "6개월": pd.DateOffset(months=6),
                    "3개월": pd.DateOffset(months=3), "1개월": pd.DateOffset(months=1)}
    period_option_4 = st.radio("조회 기간을 선택하세요:", list(BOND_PERIODS), index=0,
                               horizontal=True, key="bond_period")

    def _bond_window(series, period):
        """기간 시작일 이후 구간(시작일 이전 마지막 값은 포함하지 않고 첫 거래일부터)."""
        offset = BOND_PERIODS[period]
        if offset is None:
            return series
        return series[series.index >= series.index[-1] - offset]

    def _bond_change(series, period):
        w = _bond_window(series, period)
        start, end = float(w.iloc[0]), float(series.iloc[-1])
        return start, end, end - start, (end / start - 1) * 100 if start else float("nan")

    UP_COLOR, DOWN_COLOR = "#e03131", "#1c7ed6"  # 한국식 관례: 상승 빨강 / 하락 파랑

    def _chg_color(v):
        return UP_COLOR if v > 0 else DOWN_COLOR if v < 0 else "#868e96"

    # 차트는 화면의 1/3 폭, 나머지 2/3에 변화율 카드·기간별 표를 배치
    col_bond_chart, col_bond_stats = st.columns([1, 2])

    with col_bond_chart:
        fig = go.Figure()
        latest_parts = []
        for name, series in bonds_data.items():
            w = _bond_window(series, period_option_4)
            fig.add_trace(go.Scatter(x=w.index, y=w.values, name=name, line=dict(color=BOND_COLORS.get(name), width=2)))
            latest_parts.append(f"{name} {series.iloc[-1]:.2f}%")
        apply_title_and_legend(fig, "<b>미국 국채 금리</b> (" + " · ".join(latest_parts) + ")",
                               height=460, title_size=12)
        fig.update_yaxes(title_text="수익률 (%)")
        # x축 범위를 데이터 구간으로 고정: 자동 범위에 맡기면 짧은 기간 선택 시 오른쪽이 수년치 빈 공간으로 늘어남
        _wins = [_bond_window(sr, period_option_4) for sr in bonds_data.values()]
        fig.update_xaxes(autorange=False, range=[min(w.index[0] for w in _wins), max(w.index[-1] for w in _wins)])
        st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})

    with col_bond_stats:
        col_bond_cards, col_bond_table = st.columns([1, 2])

        with col_bond_cards:
            # 선택 기간의 변화: 금리 변화폭(%p)과 시작 금리 대비 상대 변화율(%). 왼쪽에 세로로 쌓아
            # 정보 밀도를 높이고, 오른쪽 표에 가로 공간을 더 내준다.
            st.markdown(f"**{period_option_4} 변화**")
            for name, series in bonds_data.items():
                start, end, diff, rel = _bond_change(series, period_option_4)
                c = _chg_color(diff)
                arrow = "▲" if diff > 0 else "▼" if diff < 0 else "―"
                st.markdown(
                    f'<div style="border:1px solid rgba(128,128,128,.35);'
                    f'border-left:6px solid {BOND_COLORS.get(name)};border-radius:10px;'
                    f'padding:10px 12px;margin-bottom:10px;">'
                    f'<div style="font-size:13px;opacity:.75;">{name}</div>'
                    f'<div style="font-size:22px;font-weight:700;">{end:.3f}%</div>'
                    f'<div style="font-size:18px;font-weight:800;color:{c};">{arrow} {rel:+.1f}%</div>'
                    f'<div style="font-size:13px;font-weight:600;color:{c};">{diff:+.3f}%p</div>'
                    f'<div style="font-size:11px;opacity:.65;margin-top:2px;">시작 {start:.3f}% → 현재 {end:.3f}%</div>'
                    f'</div>', unsafe_allow_html=True,
                )

        with col_bond_table:
            # 모든 기간 한눈에 보기 (상승 빨강 / 하락 파랑)
            st.markdown("**기간별 변화율 한눈에 보기**")
            head = "".join(f'<th style="padding:6px 10px;text-align:right;">{n}</th>' for n in bonds_data)
            body = ""
            for period in BOND_PERIODS:
                if period == "전체":
                    continue
                tds = ""
                for name, series in bonds_data.items():
                    _, _, diff, rel = _bond_change(series, period)
                    tds += (f'<td style="padding:6px 10px;text-align:right;color:{_chg_color(diff)};font-weight:600;">'
                            f'{rel:+.1f}% <span style="font-weight:400;opacity:.85;">({diff:+.2f}%p)</span></td>')
                hl = "background:rgba(128,128,128,.15);" if period == period_option_4 else ""
                body += (f'<tr style="{hl}"><td style="padding:6px 10px;font-weight:600;">{period}</td>{tds}</tr>')
            st.markdown(
                '<div style="font-size:14px;"><table style="width:100%;border-collapse:collapse;">'
                f'<thead><tr style="border-bottom:1px solid rgba(128,128,128,.4);"><th style="padding:6px 10px;text-align:left;">기간</th>{head}</tr></thead>'
                f'<tbody>{body}</tbody></table></div>', unsafe_allow_html=True)
            st.caption("변화율 = 현재 금리 / 기간 시작 금리 − 1, 괄호는 금리 변화폭(%p). 상승 빨강 · 하락 파랑.")

    # 장단기 금리차(10Y-2Y) — FRED의 T10Y2Y와 같은 정의. 단기물이 정책금리에 민감하게
    # 움직이는 반면 장기물은 장기 성장·물가 기대치를 반영해 완만하다는 비대칭을
    # 숫자화한 지표로, 0% 아래(역전)는 흔히 경기침체 선행 신호로 해석됨.
    df_curve, curve_err = get_treasury_curve_data()
    if df_curve.empty:
        st.warning(f"장단기 금리차를 불러오지 못했습니다 — {curve_err}")
    else:
        spread = (df_curve["10Y"] - df_curve["2Y"]).dropna()
        latest_spread = spread.iloc[-1]
        inverted_note = " ⚠️ 역전 중" if latest_spread < 0 else ""

        st.caption(
            "📐 장단기 금리차(10년물 - 2년물) — FRED의 **T10Y2Y**와 같은 정의입니다. "
            "단기물은 연준 정책금리에 민감하게 반응해 변동폭이 크고, 장기물은 장기 성장·물가 기대를 "
            "반영해 상대적으로 완만하게 움직입니다. 0% 아래로 내려가면(장단기 역전) 통상 경기침체 "
            "선행 신호로 해석됩니다. (2년물은 yfinance에 없어 FRED가 T10Y2Y를 산출하는 원천인 "
            "[미국 재무부 일별 금리 곡선](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            "TextView?type=daily_treasury_yield_curve)을 직접 사용, 1990년~현재)"
        )
        fig_spread = go.Figure()
        fig_spread.add_trace(go.Scatter(
            x=spread.index, y=spread.values, name="10Y - 2Y",
            line=dict(color="#7f3fbf", width=2),
            fill="tozeroy", fillcolor="rgba(127,63,191,0.12)",
        ))
        fig_spread.add_hline(y=0, line_dash="dot", line_color="rgba(200,50,50,0.6)", line_width=1.5)
        apply_title_and_legend(
            fig_spread,
            f"<b>장단기 금리차 (10Y - 2Y)</b> (현재: {latest_spread:+.2f}%p{inverted_note})",
            height=320,
        )
        fig_spread.update_yaxes(title_text="스프레드 (%p)")
        fig_spread.update_xaxes(title_text="연도")
        st.plotly_chart(fig_spread, use_container_width=True, config={'scrollZoom': False})

    # 헤지펀드의 미국 10년물 국채 선물 순포지션 (CFTC COT, Leveraged Funds)
    df_cot, cot_err = get_cftc_10y_lev_funds()
    if df_cot.empty:
        st.warning(f"CFTC 헤지펀드 포지션을 불러오지 못했습니다 — {cot_err}")
    else:
        net_m = df_cot["net"] / 1e6  # 백만 계약
        COT_RED = "#9b1c1c"
        fig_cot = go.Figure()
        # 0 아래 구간만 음영: 양수는 0으로 잘라낸 보조 시계열을 tozeroy로 채움
        fig_cot.add_trace(go.Scatter(
            x=net_m.index, y=net_m.clip(upper=0), mode="lines", line=dict(width=0),
            fill="tozeroy", fillcolor="rgba(200,60,60,0.25)", hoverinfo="skip", showlegend=False,
        ))
        fig_cot.add_trace(go.Scatter(
            x=net_m.index, y=net_m.values, name="순포지션", line=dict(color=COT_RED, width=1.6),
            customdata=df_cot["pct"].values,
            hovertemplate="%{x|%Y-%m-%d}<br>%{y:.2f}백만 계약<br>시장 대비 %{customdata:.0f}%<extra></extra>",
            showlegend=False,
        ))
        fig_cot.add_hline(y=0, line_color="rgba(128,128,128,0.8)", line_width=1)
        fig_cot.add_hline(y=-1, line_dash="dash", line_color="rgba(128,128,128,0.7)", line_width=1)
        fig_cot.add_annotation(x=net_m.index[0], y=-1, xanchor="left", yanchor="bottom", showarrow=False,
                               text="순매도 100만 계약 — 2023년 이전에는 거의 넘지 않던 수준",
                               font=dict(size=11, color="gray"))

        def _cot_label(d, title, ax, ay):
            fig_cot.add_annotation(
                x=d, y=net_m[d], ax=ax, ay=ay, showarrow=True, arrowcolor=COT_RED, arrowwidth=1,
                text=f"<b>{title}</b><br>{-df_cot.at[d, 'net'] / 1e4:,.0f}만 계약 순매도<br>"
                     f"시장 대비 {df_cot.at[d, 'pct']:.0f}%<br>{d.year}년 {d.month}월 {d.day}일",
                align="left", font=dict(size=11, color=COT_RED),
                bgcolor="rgba(255,255,255,0.85)", bordercolor=COT_RED, borderwidth=1,
            )

        # 주요 국면의 저점은 데이터에서 직접 찾음(주간 데이터가 갱신돼도 자동으로 맞춰짐)
        for title, s, e, ax, ay in [("금융위기 이후 저점", "2008-01-01", "2010-12-31", 0, -70),
                                    ("2022년 채권 매도세", "2022-01-01", "2022-12-31", 70, -60)]:
            win = net_m[s:e]
            if not win.empty and win.min() < 0:
                _cot_label(win.idxmin(), title, ax, ay)
        _cot_label(net_m.idxmin(), "역대 최대", -60, 60)
        if net_m.index[-1] != net_m.idxmin():
            _cot_label(net_m.index[-1], "최신치", -90, -70)

        latest_d = net_m.index[-1]
        apply_title_and_legend(
            fig_cot,
            f"<b>헤지펀드의 미국 10년물 국채 선물 순포지션</b> "
            f"(최신 {latest_d:%Y-%m-%d}: {net_m.iloc[-1]:+.2f}백만 계약, 시장 대비 {df_cot['pct'].iloc[-1]:.0f}%)",
            height=520,
        )
        fig_cot.update_yaxes(title_text="순매도 ← 계약 수(백만 계약) → 순매수", zeroline=False)
        fig_cot.update_xaxes(title_text="연도")
        st.plotly_chart(fig_cot, use_container_width=True, config={'scrollZoom': False})
        st.caption(
            "출처: CFTC Commitments of Traders — Traders in Financial Futures(선물 전용), "
            "UST 10Y Note(CBOT, 코드 043602)의 **Leveraged Funds**(헤지펀드) 롱 − 숏. "
            "'시장 대비'는 순포지션 ÷ 전체 미결제약정. 매주 화요일 기준, 금요일 공표(2006-06~현재). "
            "헤지펀드의 대규모 순매도는 상당 부분 현물 국채 매수와 짝을 이루는 베이시스 트레이드로 해석됩니다."
        )

# ==========================================
# [Page 10] 단기자금시장 — SOFR 스프레드 · 연준 레포 · TGA
# ==========================================
with tab10:
    st.subheader("단기자금시장 — 지급준비금이 빠듯해지는지 보는 화면")
    st.caption(
        "레포 금리(SOFR)가 지준부리(IORB) 위로 올라가고 연준 레포 창구 이용이 늘면, 은행 지급준비금이 "
        "부족해지고 있다는 경색 신호입니다. 재무부 TGA에 현금이 쌓이면 지준이 빠지고, 재정지출로 풀리면 "
        "지준이 늘어납니다. 유동성에 민감한 고밸류 증시일수록 이 흐름에 크게 반응합니다."
    )
    FUND_PERIODS = {"3개월": pd.DateOffset(months=3), "6개월": pd.DateOffset(months=6),
                    "1년": pd.DateOffset(years=1), "2년": pd.DateOffset(years=2), "전체": None}
    fund_period = st.radio("조회 기간을 선택하세요:", list(FUND_PERIODS), index=2,
                           horizontal=True, key="fund_period")

    def _fund_win(obj):
        offset = FUND_PERIODS[fund_period]
        if offset is None or obj.empty:
            return obj
        return obj[obj.index >= pd.Timestamp.today().normalize() - offset]

    rates, rates_err = get_funding_rates()
    repo, repo_err = get_fed_repo_usage()
    tga, tga_err = get_tga_balance()
    FUND_RED, FUND_GRAY = "#e03131", "rgba(128,128,128,.55)"

    # 요약 카드: 값 + 한 줄 맥락. 경색 신호(SOFR가 IORB 위)만 빨간 테두리로 강조.
    cards = []
    if not rates.empty:
        lr, ld = rates.iloc[-1], rates.index[-1]
        avg20 = rates["SOFR_IORB"].tail(20).mean()
        cards.append(("SOFR − IORB", f"{lr['SOFR_IORB']:+.0f}bp",
                      f"20영업일 평균 {avg20:+.1f}bp · {ld:%m-%d}",
                      FUND_RED if lr["SOFR_IORB"] > 0 else FUND_GRAY))
        cards.append(("SOFR − EFFR", f"{lr['SOFR_EFFR']:+.0f}bp",
                      f"SOFR {lr['SOFR']:.2f}% · EFFR {lr['EFFR']:.2f}%", FUND_GRAY))
        cards.append(("SOFR 99분위 − IORB", f"{lr['P99_IORB']:+.0f}bp", "레포 시장 상단 꼬리",
                      FUND_RED if lr["P99_IORB"] > 0 else FUND_GRAY))
    if not repo.empty:
        r30 = repo[repo.index >= repo.index[-1] - pd.Timedelta(days=30)]
        cards.append(("연준 레포 낙찰", f"${repo.iloc[-1]:,.1f}bn",
                      f"최근 30일 최대 ${r30.max():,.1f}bn ({r30.idxmax():%m-%d})", FUND_GRAY))
    if not tga.empty:
        cards.append(("TGA 잔고", f"${tga.iloc[-1]:,.0f}bn",
                      f"연말 목표 ${TGA_YE_TARGET_BN}bn 대비 {tga.iloc[-1] - TGA_YE_TARGET_BN:+,.0f}bn · {tga.index[-1]:%m-%d}",
                      FUND_GRAY))
    if cards:
        for col, (label, value, sub, border) in zip(st.columns(len(cards)), cards):
            col.markdown(
                f'<div style="border:1px solid rgba(128,128,128,.35);border-left:6px solid {border};'
                f'border-radius:10px;padding:10px 12px;">'
                f'<div style="font-size:13px;opacity:.75;">{label}</div>'
                f'<div style="font-size:22px;font-weight:700;">{value}</div>'
                f'<div style="font-size:11px;opacity:.7;margin-top:2px;">{sub}</div></div>',
                unsafe_allow_html=True)

    col_f1, col_f2 = st.columns(2)
    with col_f1:
        if rates.empty:
            st.warning(f"단기금리를 불러오지 못했습니다 — {rates_err}")
        else:
            w = _fund_win(rates)
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=w.index, y=w["P99_IORB"], name="SOFR 99분위 − IORB",
                                     line=dict(color="rgba(224,49,49,0.35)", width=1, dash="dot")))
            fig.add_trace(go.Scatter(x=w.index, y=w["SOFR_IORB"], name="SOFR − IORB",
                                     line=dict(color=FUND_RED, width=2)))
            fig.add_trace(go.Scatter(x=w.index, y=w["SOFR_EFFR"], name="SOFR − EFFR",
                                     line=dict(color="#1c7ed6", width=1.5)))
            fig.add_hline(y=0, line_dash="dot", line_color="rgba(120,120,120,0.7)", line_width=1)
            apply_title_and_legend(fig, f"<b>레포 금리 스프레드</b> (SOFR − IORB {w['SOFR_IORB'].iloc[-1]:+.0f}bp)",
                                   height=400, title_size=13)
            fig.update_yaxes(title_text="bp")
            fig.update_traces(hovertemplate="%{x|%Y-%m-%d} %{y:+.0f}bp")
            st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})
            st.caption("0 위로 올라갈수록 은행이 지준부리보다 비싼 값에 레포 자금을 빌린다는 뜻 → 지준 부족. "
                       "월말·분기말에 튀는 것은 계절성이므로, 월중에도 0 위에 머무는지가 관건입니다.")

    with col_f2:
        if not rates.empty:
            w = _fund_win(rates)
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=w.index, y=w["lo"], line=dict(width=0, shape="hv"),
                                     hoverinfo="skip", showlegend=False))
            fig.add_trace(go.Scatter(x=w.index, y=w["hi"], name="FF 목표범위", line=dict(width=0, shape="hv"),
                                     fill="tonexty", fillcolor="rgba(128,128,128,0.18)", hoverinfo="skip"))
            fig.add_trace(go.Scatter(x=w.index, y=w["IORB"], name="IORB",
                                     line=dict(color="#495057", width=1.5, dash="dash", shape="hv")))
            fig.add_trace(go.Scatter(x=w.index, y=w["EFFR"], name="EFFR", line=dict(color="#1c7ed6", width=1.5)))
            fig.add_trace(go.Scatter(x=w.index, y=w["SOFR"], name="SOFR", line=dict(color=FUND_RED, width=1.5)))
            apply_title_and_legend(fig, f"<b>정책금리 범위와 단기금리</b> (목표 {w['lo'].iloc[-1]:.2f}~{w['hi'].iloc[-1]:.2f}%)",
                                   height=400, title_size=13)
            fig.update_yaxes(title_text="%")
            st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})
            st.caption(f"IORB는 목표범위 상단 − {IORB_OFFSET * 100:.0f}bp로 계산(뉴욕연준 API에 없음).")

    col_f3, col_f4 = st.columns(2)
    with col_f3:
        if repo.empty:
            st.warning(f"연준 레포 낙찰액을 불러오지 못했습니다 — {repo_err}")
        else:
            w = _fund_win(repo)
            fig = go.Figure(go.Bar(x=w.index, y=w.values, name="낙찰액", marker_color="#f08c00",
                                   hovertemplate="%{x|%Y-%m-%d} $%{y:,.1f}bn<extra></extra>"))
            apply_title_and_legend(fig, f"<b>연준 레포 창구 차입</b> (최근 ${repo.iloc[-1]:,.1f}bn, {repo.index[-1]:%m-%d})",
                                   height=360, title_size=13)
            fig.update_yaxes(title_text="$bn")
            st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})
            st.caption(f"상설레포(SRF) 포함 일별 낙찰 합계. 조회 가능 범위: {repo.index[0]:%Y-%m-%d}~ "
                       "(API가 최근 999회 운영분만 제공).")

    with col_f4:
        if tga.empty:
            st.warning(f"TGA 잔고를 불러오지 못했습니다 — {tga_err}")
        else:
            w = _fund_win(tga)
            fig = go.Figure(go.Scatter(x=w.index, y=w.values, name="TGA", line=dict(color="#2f9e44", width=2),
                                       hovertemplate="%{x|%Y-%m-%d} $%{y:,.0f}bn<extra></extra>"))
            fig.add_hline(y=TGA_YE_TARGET_BN, line_dash="dash", line_color="rgba(120,120,120,0.8)",
                          annotation_text=f"연말 목표 ${TGA_YE_TARGET_BN}bn", annotation_position="bottom left")
            apply_title_and_legend(fig, f"<b>재무부 TGA 잔고</b> (${tga.iloc[-1]:,.0f}bn, {tga.index[-1]:%m-%d})",
                                   height=360, title_size=13)
            fig.update_yaxes(title_text="$bn")
            st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})
            st.caption("목표보다 많은 현금은 재정지출로 풀리며 지준 감소 압력을 덜어줄 수 있지만, 효과는 일시적입니다.")

    st.caption("출처: 뉴욕연준 Markets API(SOFR·EFFR·목표범위·레포 운영), 미 재무부 Fiscal Data "
               "Daily Treasury Statement(TGA). 6시간마다 새로 받습니다.")

# ==========================================
# [Page 5] 반도체(D램) 가격 추이
# ==========================================
with tab5:
    with st.expander("📅 D램 현물가(spot) 장기 추이 — 제품별 일별", expanded=True):
        try:
            _csv_mtime = os.path.getmtime(DRAM_PRICE_HISTORY_CSV)
        except OSError:
            _csv_mtime = 0.0
        df_hist, hist_err = get_dram_price_history_csv(_csv_mtime)
        if df_hist.empty:
            st.warning(f"현물가 장기 시계열을 불러오지 못했습니다 — {hist_err}")
        else:
            # CSV에 없는 날짜는 우선순위대로 채웁니다: 구글 시트(4개 제품, 매일 누적) →
            # moneyland 일별 API(DDR5·DDR4 8Gb만, 시트가 끊겼을 때의 예비). 이미 있는 값은
            # 덮어쓰지 않습니다(combine_first).
            df_sheet = get_dram_sheet_daily()
            if not df_sheet.empty:
                df_hist = df_hist.combine_first(df_sheet)
            df_live, _ = get_dram_spot_history()
            if not df_live.empty:
                df_hist = df_hist.combine_first(df_live)

            st.caption(
                "TNBfolio 텔레그램 채널([t.me/TNBfolio](https://t.me/TNBfolio)) 운영자가 올린 스프레드시트 "
                "스크린샷을 직접 옮겨 적은 일별 현물가입니다. 값마다 이미지를 확대해 재확인하고 표의 "
                "'전일비 증감률'과 계산값을 대조해 검증했습니다. 2023-03-31부터 현재까지 이어지며, "
                "DDR5 16Gb는 2025-03-07부터 값이 있습니다(그 이전 스크린샷에는 컬럼이 없음). "
                "스크린샷이 끝난 이후는 구글 시트의 일별 세션 평균가가 자동으로 이어 붙어, 시트에 "
                "하루가 쌓일 때마다 이 차트에도 한 점씩 늘어납니다(주말 반복 행은 제외). 단, TNBfolio의 "
                "'DDR3' 열이 2025-11-13부터 DDR4 eTT 값을 담고 있어, 그 이후 DDR3는 DRAMeXchange 일일 속보의 "
                "실제 DDR3 평균가로 교체했습니다."
            )

            period_option_5 = st.radio(
                "조회 기간을 선택하세요:", ["전체", "10년", "5년", "3년", "1년"],
                index=0, horizontal=True, key="dram_hist_period",
            )
            skus = [c for c in ["DDR5 16Gb", "DDR4 16Gb", "DDR4 8Gb", "DDR3 4Gb"] if c in df_hist.columns]

            # YoY = 오늘 값 / 정확히 1년 전 값 - 1. 1년 전 날짜가 휴장이면 그 이전 가장 가까운
            # 값(최대 10일 전)을 씁니다. 기간 필터 "전에" 계산해야 1년 전 값이 잘리지 않습니다.
            yoy = pd.DataFrame(index=df_hist.index)
            for c in skus:
                s = df_hist[c].dropna()
                prior = s.reindex(s.index - pd.DateOffset(years=1), method="ffill",
                                  tolerance=pd.Timedelta(days=10))
                prior.index = s.index
                yoy[c] = (s / prior - 1) * 100

            if period_option_5 != "전체":
                start_5 = pd.to_datetime(get_start_date(period_option_5))
                df_hist = df_hist[df_hist.index >= start_5]
                yoy = yoy[yoy.index >= start_5]

            palette_hist = {
                "DDR5 16Gb": "#4f46e5", "DDR4 16Gb": "#0ea5e9",
                "DDR4 8Gb": "#ff7f0e", "DDR3 4Gb": "#16a34a",
            }
            latest_date = df_hist.index.max()
            st.caption(
                f"최신 {latest_date.strftime('%Y-%m-%d')} · "
                + " · ".join(f"{c} \\${df_hist[c].dropna().iloc[-1]:,.2f}" for c in skus)  # \$: 마크다운 수식 방지
            )

            # 카드뉴스: 최신가가 얼마나 유의미한지 — 전주/전월/전분기 대비 변화율과 이 데이터 구간
            # (2023-03-31~) 내 최고가 대비 위치. 기간 라디오와 무관하게 항상 df_hist(필터 전) 기준으로
            # 계산해야 "1년" 등 짧은 기간을 선택해도 전월 비교가 잘리지 않음.
            def _lookback_change(s, days, tol_days=12):
                target = latest_date - pd.Timedelta(days=days)
                prior_idx = s.index[s.index <= target]
                if prior_idx.empty or (target - prior_idx[-1]).days > tol_days:
                    return None
                base = float(s.loc[prior_idx[-1]])
                return (float(s.iloc[-1]) / base - 1) * 100 if base else None

            UP_C5, DOWN_C5 = "#e03131", "#1c7ed6"
            HORIZONS_5 = [("1주", 7), ("1개월", 30), ("3개월", 91)]

            momentum = {}
            for c in skus:
                s = df_hist[c].dropna()
                chips = [(label, _lookback_change(s, days)) for label, days in HORIZONS_5]
                peak = s.max()
                latest_val = float(s.iloc[-1])
                off_peak = (latest_val / peak - 1) * 100 if peak else None
                momentum[c] = {"chips": chips, "off_peak": off_peak, "is_peak": latest_val >= peak}

            x_range_5 = [df_hist.index.min(), latest_date]  # 두 차트의 x축을 맞춤

            col_price, col_yoy, col_card = st.columns([5, 5, 4])
            with col_price:
                fig_hist = go.Figure()
                for c in skus:
                    s = df_hist[c].dropna()
                    if not s.empty:
                        fig_hist.add_trace(go.Scatter(
                            x=s.index, y=s.values, name=c, mode="lines",
                            line=dict(color=palette_hist.get(c), width=2), connectgaps=True,
                        ))
                apply_title_and_legend(fig_hist, "<b>현물가 (일별, 로그축)</b>", height=460)
                fig_hist.update_yaxes(title_text="현물가 ($/칩)", type="log")
                # Plotly 로그축 기본 눈금은 소수(10~100 구간)를 "2,3,4…9"처럼 자릿수만 줄여 표시해
                # 실제로 20/30/…/90인지 헷갈립니다. 각 자리(1~9 × 10^n)에 전체 숫자를 직접 붙입니다.
                _all_vals = pd.concat([df_hist[c].dropna() for c in skus]) if skus else pd.Series(dtype=float)
                if not _all_vals.empty:
                    _p_lo = math.floor(math.log10(_all_vals.min()))
                    _p_hi = math.ceil(math.log10(_all_vals.max()))
                    _tickvals = [d * 10 ** p for p in range(_p_lo, _p_hi + 1) for d in range(1, 10)]
                    fig_hist.update_yaxes(
                        tickmode="array", tickvals=_tickvals,
                        ticktext=[f"{v:,.0f}" if v >= 1 else f"{v:g}" for v in _tickvals],
                    )
                fig_hist.update_xaxes(range=x_range_5)
                st.plotly_chart(fig_hist, use_container_width=True, config={'scrollZoom': False})

            with col_yoy:
                fig_yoy = go.Figure()
                for c in skus:
                    s = yoy[c].dropna()
                    if not s.empty:
                        fig_yoy.add_trace(go.Scatter(
                            x=s.index, y=s.values, name=c, mode="lines",
                            line=dict(color=palette_hist.get(c), width=2), connectgaps=True,
                        ))
                fig_yoy.add_hline(y=0, line_dash="dot", line_color="gray", opacity=0.6)
                apply_title_and_legend(fig_yoy, "<b>전년 동기 대비 (YoY %)</b>", height=460)
                fig_yoy.update_yaxes(title_text="YoY (%)", ticksuffix="%")
                fig_yoy.update_xaxes(range=x_range_5)
                st.plotly_chart(fig_yoy, use_container_width=True, config={'scrollZoom': False})

            with col_card:
                st.markdown("**📰 최신가 카드뉴스**")
                mom_1m = {c: m["chips"][1][1] for c, m in momentum.items() if m["chips"][1][1] is not None}
                if mom_1m:
                    top_c = max(mom_1m, key=mom_1m.get)
                    st.info(
                        f"최근 1개월간 **{top_c}**가 {mom_1m[top_c]:+.1f}%로 4개 제품 중 가장 크게 움직였습니다.",
                        icon="💡",
                    )
                for c in skus:
                    m = momentum[c]
                    latest_val = df_hist[c].dropna().iloc[-1]
                    chip_html = "".join(
                        f'<span style="margin-right:10px;">{label} '
                        f'<b style="color:{UP_C5 if v is not None and v > 0 else DOWN_C5 if v is not None and v < 0 else "#868e96"};">'
                        f'{f"{v:+.1f}%" if v is not None else "n/a"}</b></span>'
                        for label, v in m["chips"]
                    )
                    peak_note = (
                        '<span style="color:#e03131;font-weight:600;">2023년 이후 최고가 경신 중</span>'
                        if m["is_peak"] else
                        (f'2023년 이후 최고가 대비 {m["off_peak"]:+.1f}%' if m["off_peak"] is not None else "")
                    )
                    st.markdown(
                        f'<div style="border:1px solid rgba(128,128,128,.35);border-left:6px solid '
                        f'{palette_hist.get(c)};border-radius:10px;padding:10px 12px;margin-bottom:10px;">'
                        f'<div style="font-size:13px;opacity:.75;">{c}</div>'
                        f'<div style="font-size:20px;font-weight:700;">${latest_val:,.2f}</div>'
                        f'<div style="font-size:13px;margin:4px 0;">{chip_html}</div>'
                        f'<div style="font-size:12px;opacity:.8;">{peak_note}</div>'
                        f'</div>', unsafe_allow_html=True,
                    )
                st.caption("전주·전월·전분기 대비는 정확히 그 날짜의 값이 없으면 가장 가까운 이전 거래일(최대 12일 전)로 대체합니다.")

            with st.expander("일별 원본 값 보기 (CSV 다운로드)"):
                table_hist = df_hist.round(3).copy()
                table_hist.index = table_hist.index.strftime("%Y-%m-%d")
                st.dataframe(table_hist, use_container_width=True)
                st.download_button(
                    "CSV로 다운로드", df_hist.round(4).to_csv().encode("utf-8"),
                    file_name="dram_price_history.csv", mime="text/csv",
                )

    # -----------------------------------------------------------------------
    # 반도체(SOX) vs 은광주(SIL) — 은광주를 N개월 앞으로 밀어 겹쳐 보는 선행 추적
    # -----------------------------------------------------------------------
    with st.expander("🥈 반도체(SOX) vs 은광주 — 은광주가 반도체를 4개월 선행? (Morgan Stanley 'Ready for Lift-Off?')",
                     expanded=True):
        df_ss, ss_err = get_semis_silver_data()
        if df_ss.empty:
            st.warning(f"SOX / 은광주 시세를 불러오지 못했습니다 — {ss_err}")
        else:
            st.caption(
                "Morgan Stanley 리서치(Exhibit 15)는 은광주 지수(Solactive Global Silver Miners, SOLGLOSI)를 "
                "**4개월 앞으로 밀어 그리면** 필라델피아 반도체지수(SOX)와 거의 겹친다며, 은광주가 반도체를 "
                "약 4개월 선행한다고 봤습니다. SOLGLOSI는 야후에 없어 이 지수를 추종하는 **SIL(Global X Silver "
                "Miners ETF)** 로 대신합니다. 금색선은 실제 날짜보다 N개월 뒤에 찍히므로, **오늘 이후로 뻗어 나간 "
                "금색 구간이 '관계가 유지된다면' SOX의 향후 N개월 경로**를 시사합니다."
            )

            ss_c1, ss_c2, ss_c3 = st.columns([4, 3, 1.4])
            with ss_c1:
                period_ss = st.radio("조회 기간", ["1년", "2년", "3년", "5년", "10년", "전체"],
                                     index=2, horizontal=True, key="ss_period")
            with ss_c2:
                lead_ss = st.slider("은광주 선행 개월수 (앞으로 밀기)", 0, 9, 4, key="ss_lead")
            with ss_c3:
                log_ss = st.checkbox("로그축", value=False, key="ss_log")

            latest_ss = df_ss.dropna().index.max()
            _years_ss = {"1년": 1, "2년": 2, "3년": 3, "5년": 5, "10년": 10}.get(period_ss)
            start_ss = (latest_ss - pd.DateOffset(years=_years_ss)) if _years_ss else df_ss.index.min()
            end_ss = latest_ss + pd.DateOffset(months=lead_ss)

            sox_s = df_ss["SOX"].dropna()
            sil_s = df_ss["SIL"].dropna()
            sil_shift = shift_forward_months(sil_s, lead_ss)
            sox_win = sox_s[sox_s.index >= start_ss]
            sil_shift_win = sil_shift[(sil_shift.index >= start_ss) & (sil_shift.index <= end_ss)]
            sil_raw_win = sil_s[sil_s.index >= start_ss]

            scan_ss, _w_ss, chg_ss = semis_silver_lead_scan(df_ss, start_ss)
            roll_ss = semis_silver_rolling_corr(chg_ss, lead_ss)
            roll_ss_win = roll_ss[roll_ss.index >= start_ss].dropna()
            best_row = scan_ss.loc[scan_ss["chg"].idxmax()] if scan_ss["chg"].notna().any() else None
            cur_row = scan_ss[scan_ss["lead_m"] == lead_ss].iloc[0]

            def _chg_since(s, months):
                target = s.index.max() - pd.DateOffset(months=months)
                prior = s[s.index <= target]
                return (float(s.iloc[-1]) / float(prior.iloc[-1]) - 1) * 100 if not prior.empty else None

            # 금색선의 '오늘 이후' 구간 = 은광주의 최근 N개월 실제 경로. 시작점(오늘 시점의 값) 대비로 본다.
            fut = sil_shift[sil_shift.index > latest_ss]
            base_now = sil_shift[sil_shift.index <= latest_ss]
            fut_info = None
            if lead_ss > 0 and not fut.empty and not base_now.empty:
                b = float(base_now.iloc[-1])
                fut_info = {
                    "end": (float(fut.iloc[-1]) / b - 1) * 100,
                    "hi_d": fut.idxmax(), "hi": (float(fut.max()) / b - 1) * 100,
                    "lo_d": fut.idxmin(), "lo": (float(fut.min()) / b - 1) * 100,
                }

            # ── 지표 카드 ─────────────────────────────────────────────
            m1, m2, m3, m4 = st.columns(4)
            sox_1m, sil_1m = _chg_since(sox_s, 1), _chg_since(sil_s, 1)
            m1.metric(f"SOX ({sox_s.index.max():%Y-%m-%d})", f"{sox_s.iloc[-1]:,.1f}",
                      f"{sox_1m:+.1f}% (1개월)" if sox_1m is not None else None, delta_color="off")
            m2.metric(f"은광주 SIL ({sil_s.index.max():%Y-%m-%d})", f"${sil_s.iloc[-1]:,.2f}",
                      f"{sil_1m:+.1f}% (1개월)" if sil_1m is not None else None, delta_color="off")
            if fut_info is not None:
                _dir = "상승" if fut_info["end"] > 0 else "하락"
                m3.metric(f"선행 신호: SOX 향후 {lead_ss}개월", f"{_dir} 시사",
                          f"{fut_info['end']:+.1f}% (고점 {fut_info['hi']:+.1f} / 저점 {fut_info['lo']:+.1f})",
                          delta_color="off",
                          help="은광주의 최근 N개월 등락률 = 앞으로 민 금색선이 오늘부터 끝까지 움직이는 폭. "
                               "관계가 유지된다는 가정 하의 방향 신호일 뿐, 예측치가 아닙니다.")
            else:
                m3.metric("선행 신호", "—", "선행 개월수를 1 이상으로", delta_color="off")
            _roll_now = roll_ss.dropna()
            m4.metric(f"관계 유효성 ({lead_ss}개월 선행)",
                      f"{_roll_now.iloc[-1]:+.2f}" if not _roll_now.empty else "—",
                      (f"{cur_row['chg']:+.2f} 기간 전체 · 최적 {int(best_row['lead_m'])}개월"
                       if best_row is not None and pd.notna(cur_row["chg"]) else None),
                      delta_color="off",
                      help=f"큰 숫자 = 최근 {SEMI_SILVER_ROLL_WEEKS}주 롤링 상관, 아래 = 선택 기간 전체 상관과 "
                           f"그 기간에서 상관이 가장 높은 선행 개월수. 모두 {SEMI_SILVER_CHG_WEEKS}주 등락률 기준.")

            # ── 메인 차트: SOX(왼쪽) vs N개월 앞으로 민 은광주(오른쪽) ─────────────
            SOX_C, SIL_C = "#1f4e9c", "#d4a106"
            fig_ss = make_subplots(specs=[[{"secondary_y": True}]])
            fig_ss.add_trace(go.Scatter(
                x=sox_win.index, y=sox_win.values, name="반도체 (SOX, 왼쪽)", mode="lines",
                line=dict(color=SOX_C, width=2),
            ), secondary_y=False)
            fig_ss.add_trace(go.Scatter(
                x=sil_shift_win.index, y=sil_shift_win.values,
                name=f"은광주 SIL, {lead_ss}개월 앞으로 (오른쪽)" if lead_ss else "은광주 SIL (오른쪽)",
                mode="lines", line=dict(color=SIL_C, width=2),
                customdata=(sil_shift_win.index - pd.DateOffset(months=lead_ss)).strftime("%Y-%m-%d"),
                hovertemplate="표시일 %{x|%Y-%m-%d}<br>실제일 %{customdata}<br>SIL $%{y:,.2f}<extra></extra>",
            ), secondary_y=True)
            if lead_ss:
                fig_ss.add_trace(go.Scatter(
                    x=sil_raw_win.index, y=sil_raw_win.values, name="은광주 SIL (실제 날짜)",
                    mode="lines", line=dict(color=SIL_C, width=1, dash="dot"), opacity=0.45,
                    visible="legendonly",
                ), secondary_y=True)
                fig_ss.add_vrect(x0=latest_ss, x1=end_ss, fillcolor=SIL_C, opacity=0.08, line_width=0)
                fig_ss.add_annotation(
                    x=latest_ss + (end_ss - latest_ss) / 2, y=0.01, yref="paper", yanchor="bottom",
                    text=f"선행 구간<br>(SOX 향후 {lead_ss}개월)", showarrow=False,
                    font=dict(size=11, color=SIL_C),
                )
            # add_vline(annotation_text=...)은 날짜축에서 오류가 나는 plotly 버전이 있어 선만 긋는다
            fig_ss.add_vline(x=latest_ss, line_dash="dot", line_color="gray", opacity=0.7)
            apply_title_and_legend(
                fig_ss, f"<b>반도체(SOX) vs 은광주(SIL) — 은광주 {lead_ss}개월 선행 오버레이</b>", height=520)
            fig_ss.update_xaxes(range=[start_ss, end_ss])
            fig_ss.update_yaxes(title_text="SOX", type="log" if log_ss else "linear",
                                color=SOX_C, secondary_y=False)
            fig_ss.update_yaxes(title_text="SIL ($)", type="log" if log_ss else "linear",
                                color=SIL_C, showgrid=False, secondary_y=True)
            st.plotly_chart(fig_ss, use_container_width=True, config={'scrollZoom': False})

            if fut_info is not None:
                st.caption(
                    f"금색선의 오늘 이후 구간(= 은광주의 최근 {lead_ss}개월 실제 움직임)을 SOX에 대입하면: "
                    f"고점 {fut_info['hi_d']:%Y-%m-%d} 부근({fut_info['hi']:+.1f}%), "
                    f"저점 {fut_info['lo_d']:%Y-%m-%d} 부근({fut_info['lo']:+.1f}%), "
                    f"{end_ss:%Y-%m-%d}까지 {fut_info['end']:+.1f}%. "
                    "※ 두 지수의 변동성이 달라 '방향과 시점'만 참고하세요."
                )

            # ── 관계 추적: 선행 개월수 스캔 + 롤링 상관 ─────────────────────
            col_scan, col_roll = st.columns(2)
            with col_scan:
                fig_scan = go.Figure()
                fig_scan.add_trace(go.Bar(
                    x=scan_ss["lead_m"], y=scan_ss["chg"], name=f"{SEMI_SILVER_CHG_WEEKS}주 등락률 상관",
                    marker_color=[SIL_C if m == lead_ss else "rgba(212,161,6,0.35)" for m in scan_ss["lead_m"]],
                    hovertemplate="선행 %{x}개월<br>상관 %{y:+.2f}<extra></extra>",
                ))
                fig_scan.add_trace(go.Scatter(
                    x=scan_ss["lead_m"], y=scan_ss["lvl"], name="수준(level) 상관", mode="lines+markers",
                    line=dict(color=SOX_C, width=1.5, dash="dot"),
                    hovertemplate="선행 %{x}개월<br>수준 상관 %{y:+.2f}<extra></extra>",
                ))
                fig_scan.add_hline(y=0, line_color="gray", opacity=0.5)
                apply_title_and_legend(fig_scan, f"<b>선행 개월수별 상관 ({period_ss})</b>", height=380)
                fig_scan.update_xaxes(title_text="은광주를 앞으로 민 개월수", dtick=1)
                fig_scan.update_yaxes(range=[-1, 1], title_text="상관계수")
                st.plotly_chart(fig_scan, use_container_width=True, config={'scrollZoom': False})
            with col_roll:
                fig_roll = go.Figure()
                if not roll_ss_win.empty:
                    fig_roll.add_trace(go.Scatter(
                        x=roll_ss_win.index, y=roll_ss_win.values, mode="lines",
                        name=f"롤링 {SEMI_SILVER_ROLL_WEEKS}주 상관 (선행 {lead_ss}개월)",
                        line=dict(color=SIL_C, width=2), fill="tozeroy", fillcolor="rgba(212,161,6,0.12)",
                    ))
                fig_roll.add_hline(y=0, line_color="gray", opacity=0.5)
                fig_roll.add_hline(y=0.5, line_dash="dot", line_color=SOX_C, opacity=0.5)
                apply_title_and_legend(fig_roll, "<b>관계가 아직 유효한가? — 롤링 상관</b>", height=380)
                fig_roll.update_yaxes(range=[-1, 1], title_text="상관계수")
                st.plotly_chart(fig_roll, use_container_width=True, config={'scrollZoom': False})
            st.caption(
                f"상관은 주간 종가의 {SEMI_SILVER_CHG_WEEKS}주(≈3개월) 등락률로 계산합니다. 막대가 가장 높은 개월수가 "
                "그 기간의 '실제 선행 시차'이고, 롤링 상관이 0.5(파란 점선) 위에 머무르면 선행 관계가 아직 살아 있다고 "
                "볼 수 있습니다. 수준(level) 상관은 두 지수가 함께 오르기만 해도 높게 나오므로 참고용입니다. "
                "출처: Yahoo Finance(^SOX, SIL), 아이디어: Morgan Stanley Research."
            )

# ==========================================
# [Page 6] 삼성전자 주가 & 괴리율 통합 차트 (음영 오버레이 완벽 복원)
# ==========================================
with tab6:
    st.subheader("📉 삼성전자 보통주 vs 우선주 주가 및 괴리율 통합 차트")
    st.markdown("월평균 괴리율 = (보통주 − 우선주) / 보통주 × 100. 차트 배경 음영은 괴리율이 3%p 이상 좁혀진 주요 구간을 나타냅니다.")
    st.caption(
        "📐 축 읽는 법 — Page 1·2의 MDD 차트와 같은 방식으로, **괴리율선(점선)은 차트 상단 띠에, "
        "주가선 2개는 하단 60%에** 각각 몰아 배치했습니다. 두 계열이 겹치지 않으므로 "
        "주가가 신고가 부근이어도 괴리율 흐름을 그대로 읽을 수 있습니다. "
        "오른쪽 괴리율 축의 눈금 간격은 그대로이고 위치만 위로 올라간 것이라, 기울기·변동폭 해석은 동일합니다."
    )

    period_option_6 = st.radio("조회 기간을 선택하세요:", ["1년", "3년", "5년", "10년", "20년", "Max", "YTD"], index=3, horizontal=True, key="samsung_p6")
    start_date_6 = get_start_date(period_option_6)
    df_samsung = get_samsung_disparity_data(start_date_6.strftime("%Y-%m-%d"))

    if not df_samsung.empty:
        # 공통 음영 구간 정의 (HTML 소스 기반)
        episodes = [
            {"start": "2017-04-01", "end": "2018-02-28", "color": "rgba(34,197,94,0.25)"},   # rally (동반상승)
            {"start": "2018-05-01", "end": "2019-01-31", "color": "rgba(249,115,22,0.25)"},  # decline (동반하락)
            {"start": "2019-03-01", "end": "2020-06-30", "color": "rgba(34,197,94,0.25)"},   # rally
            {"start": "2020-09-01", "end": "2020-12-31", "color": "rgba(34,197,94,0.25)"},   # rally
            {"start": "2021-01-01", "end": "2021-08-31", "color": "rgba(249,115,22,0.25)"},  # decline
            {"start": "2023-11-01", "end": "2024-03-31", "color": "rgba(34,197,94,0.25)"},   # rally
            {"start": "2024-07-01", "end": "2024-11-30", "color": "rgba(249,115,22,0.25)"},  # decline
            {"start": "2026-03-01", "end": "2026-04-30", "color": "rgba(34,197,94,0.25)"},   # rally
            {"start": "2026-05-01", "end": "2026-09-30", "color": "rgba(249,115,22,0.25)"}    # decline
        ]

        # 단일 차트에 주가(좌측 축)와 괴리율(우측 축) 통합 오버레이 (xref="x", yref="paper" 적용으로 음영 정상 출력)
        fig = make_subplots(specs=[[{"secondary_y": True}]])

        for ep in episodes:
            fig.add_vrect(
                x0=ep["start"], x1=ep["end"],
                fillcolor=ep["color"], opacity=1.0,
                layer="below", line_width=0,
                xref="x", yref="paper", y0=0, y1=1
            )

        fig.add_trace(go.Scatter(x=df_samsung.index, y=df_samsung['Common'], name="보통주 (본주)", line=dict(color='#1f77b4', width=2)), secondary_y=False)
        fig.add_trace(go.Scatter(x=df_samsung.index, y=df_samsung['Preferred'], name="우선주", line=dict(color='#ff7f0e', width=2)), secondary_y=False)
        fig.add_trace(go.Scatter(x=df_samsung.index, y=df_samsung['Disparity'], name="괴리율 (%)", line=dict(color='#4f46e5', width=1.5, dash='dot')), secondary_y=True)

        latest_common = df_samsung['Common'].iloc[-1]
        latest_pref = df_samsung['Preferred'].iloc[-1]
        latest_disp = df_samsung['Disparity'].iloc[-1]

        apply_title_and_legend(
            fig,
            f"<b>삼성전자 주가 및 괴리율 통합 추이</b> | 보통주: {latest_common:,.0f}원 "
            f"| 우선주: {latest_pref:,.0f}원 | 괴리율: {latest_disp:+.2f}%",
            height=580,
        )
        fig.update_xaxes(matches='x')
        # 주가 2종은 하단 60%에, 괴리율은 상단 띠(DISPARITY_BAND)에 배치
        fig.update_yaxes(
            title_text="주가 (원)",
            range=price_axis_range(pd.concat([df_samsung['Common'], df_samsung['Preferred']])),
            secondary_y=False,
        )
        disp_lo = float(df_samsung['Disparity'].min())
        disp_hi = float(df_samsung['Disparity'].max())
        disp_range = band_axis_range(
            disp_lo, disp_hi,
            bottom_frac=DISPARITY_BAND[0], top_frac=DISPARITY_BAND[1], pad_ratio=0.08,
        )
        # 괴리율 축을 위로 밀어 올리면 축 아래쪽엔 실제로는 나오지 않는 값(음수 괴리율 등)이
        # 눈금으로 찍혀 지저분해집니다. 그래서 데이터가 실제로 존재하는 구간에만 눈금을 찍습니다.
        disp_ticks = None
        if disp_range:
            step = max(round((disp_hi - disp_lo) / 4 / 5) * 5, 5)
            t = math.floor(disp_lo / step) * step
            disp_ticks = []
            while t <= disp_hi + step:
                if disp_range[0] <= t <= disp_range[1]:
                    disp_ticks.append(round(t, 2))
                t += step
        fig.update_yaxes(
            title_text="괴리율 (%)", ticksuffix="%",
            range=disp_range, tickvals=(disp_ticks or None), secondary_y=True,
        )
        st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})

        # 범례 설명 표시
        st.markdown("""
        <div style="display: flex; gap: 20px; font-size: 13px; margin-bottom: 20px; flex-wrap: wrap;">
          <div><span style="display:inline-block; width:14px; height:14px; background:rgba(34,197,94,0.35); border:1px solid rgba(21,128,61,0.5); border-radius:3px; vertical-align:middle; margin-right:6px;"></span><b>동반상승</b> — 우선주가 더 가파르게 상승하여 괴리율 축소</div>
          <div><span style="display:inline-block; width:14px; height:14px; background:rgba(249,115,22,0.35); border:1px solid rgba(194,65,12,0.5); border-radius:3px; vertical-align:middle; margin-right:6px;"></span><b>동반하락</b> — 보통주가 더 가파르게 하락하여 괴리율 축소</div>
        </div>
        """, unsafe_allow_html=True)

        # 괴리율 좁혀지는 구간대 분석 표 추가
        st.markdown("### 📋 괴리율 좁혀짐 구간 상세 표")
        st.markdown("""
        <style>
          .gap-table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; background: white; border-radius: 8px; overflow: hidden; border: 1px solid #e7e5e4; }
          .gap-table th, .gap-table td { padding: 9px 12px; text-align: right; border-bottom: 1px solid #f0efed; }
          .gap-table th:first-child, .gap-table td:first-child { text-align: left; }
          .gap-table th { color: #78716c; font-weight: 600; font-size: 12px; background: #fafaf9; }
          .gap-table .up { color: #16a34a; font-weight: 600; }
          .gap-table .down { color: #ea580c; font-weight: 600; }
          .gap-table .tag { font-size: 11px; padding: 2px 8px; border-radius: 999px; font-weight: 600; display: inline-block; }
          .gap-table .tag-rally { background: #dcfce7; color: #15803d; }
          .gap-table .tag-decline { background: #ffedd5; color: #c2410c; }
        </style>
        <table class="gap-table">
          <thead>
            <tr><th>구간</th><th>괴리율</th><th>보통주</th><th>우선주</th><th>유형</th></tr>
          </thead>
          <tbody>
            <tr><td>2017.04 → 2018.02</td><td>27.0%→19.6%</td><td class="up">+13.3%</td><td class="up">+24.8%</td><td><span class="tag tag-rally">동반상승·우선주 급등</span></td></tr>
            <tr><td>2018.05 → 2019.01</td><td>24.3%→18.9%</td><td class="down">-16.0%</td><td class="down">-10.0%</td><td><span class="tag tag-decline">동반하락·보통주 급락</span></td></tr>
            <tr><td>2019.03 → 2020.06</td><td>22.7%→13.3%</td><td class="up">+25.1%</td><td class="up">+40.4%</td><td><span class="tag tag-rally">동반상승·우선주 급등</span></td></tr>
            <tr><td>2020.09 → 2020.12</td><td>16.3%→8.1%</td><td class="up">+24.1%</td><td class="up">+36.3%</td><td><span class="tag tag-rally">동반상승·우선주 급등</span></td></tr>
            <tr><td>2021.01 → 2021.08</td><td>13.6%→8.3%</td><td class="down">-16.0%</td><td class="down">-10.9%</td><td><span class="tag tag-decline">동반하락·보통주 급락</span></td></tr>
            <tr><td>2023.11 → 2024.03</td><td>21.2%→15.0%</td><td class="up">+2.7%</td><td class="up">+10.8%</td><td><span class="tag tag-rally">동반상승·우선주 급등</span></td></tr>
            <tr><td>2024.07 → 2024.11</td><td>22.3%→15.1%</td><td class="down">-30.3%</td><td class="down">-23.8%</td><td><span class="tag tag-decline">동반하락·보통주 급락</span></td></tr>
            <tr><td>2026.03 → 2026.04</td><td>33.9%→28.0%</td><td class="up">+14.0%</td><td class="up">+24.2%</td><td><span class="tag tag-rally">동반상승·우선주 급등</span></td></tr>
            <tr><td>2026.05 → 2026.09*</td><td>36.2%→26.4%</td><td class="down">-14.9%</td><td class="down">-1.9%</td><td><span class="tag tag-decline">동반하락·보통주 급락</span></td></tr>
          </tbody>
        </table>
        <div style="font-size: 12px; color: #78716c; margin-top: 10px; line-height: 1.6; margin-bottom: 30px;">
          * 두 유형 모두 "괴리율 축소 = 우선주의 상대적 강세" 공통점이 있지만, 초록(동반상승)은 둘 다 오르는 국면에서 우선주가 더 빠르게 따라붙은 경우이고, 주황(동반하락)은 둘 다 빠지는 국면에서 보통주가 더 크게 무너진 경우입니다.
        </div>
        """, unsafe_allow_html=True)

        # 괴리율 기간별 평균 ([ 괴리율 X년 평균 ] 형태 적용)
        st.markdown("### 📈 괴리율 기간별 평균 추이")
        latest_idx = df_samsung.index[-1]

        avg_1y = df_samsung.loc[df_samsung.index >= latest_idx - pd.DateOffset(years=1), 'Disparity'].mean()
        avg_3y = df_samsung.loc[df_samsung.index >= latest_idx - pd.DateOffset(years=3), 'Disparity'].mean()
        avg_5y = df_samsung.loc[df_samsung.index >= latest_idx - pd.DateOffset(years=5), 'Disparity'].mean()
        avg_10y = df_samsung.loc[df_samsung.index >= latest_idx - pd.DateOffset(years=10), 'Disparity'].mean()
        avg_20y = df_samsung.loc[df_samsung.index >= latest_idx - pd.DateOffset(years=20), 'Disparity'].mean()

        col_m1, col_m2, col_m3, col_m4, col_m5 = st.columns(5)
        col_m1.metric("괴리율 1년 평균", f"{avg_1y:.2f}%" if pd.notna(avg_1y) else "N/A")
        col_m2.metric("괴리율 3년 평균", f"{avg_3y:.2f}%" if pd.notna(avg_3y) else "N/A")
        col_m3.metric("괴리율 5년 평균", f"{avg_5y:.2f}%" if pd.notna(avg_5y) else "N/A")
        col_m4.metric("괴리율 10년 평균", f"{avg_10y:.2f}%" if pd.notna(avg_10y) else "N/A")
        col_m5.metric("괴리율 20년 평균", f"{avg_20y:.2f}%" if pd.notna(avg_20y) else "N/A")

    else:
        st.warning("삼성전자 주가 데이터를 불러오지 못했습니다.")

# ==========================================
# [Page 7] 한국 수출입 데이터 (구글 시트 연동)
# ==========================================
with tab7:
    st.subheader("🚢 대한민국 수출입 데이터 시각화 (2000년 ~ 현재)")
    st.info("💡 구글 시트에 연동된 한국은행 ECOS 실시간 데이터를 바탕으로 수출 명목금액 및 전년 동월 대비 증가율(YoY)을 조회합니다.")

    csv_url = "https://docs.google.com/spreadsheets/d/e/2PACX-1vT0NA7he4fhkC6nqjWqV5U6ls9Upj96NT_zYOlXeaHtJMifAJ39-T5lnZ8IPD2_WTYhrIP7iUrkhK7T/pub?gid=0&single=true&output=csv"

    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        response = requests.get(csv_url, headers=headers)
        if response.status_code == 200:
            df_export = pd.read_csv(io.StringIO(response.text))
        else:
            df_export = pd.DataFrame()
    except:
        df_export = pd.DataFrame()

    def parse_yy_mm(d):
        yy, mm = str(d).strip('.').split('.')
        return f"{2000 + int(yy)}-{int(mm):02d}"

    if not df_export.empty:
        df_export['수출액'] = pd.to_numeric(df_export['수출액'], errors='coerce')
        df_export['YoY(%)'] = pd.to_numeric(df_export['YoY(%)'], errors='coerce')

        view_mode = st.radio(
            "조회 지표를 선택하세요:",
            ["전년 동월 대비 증가율 (YoY %)", "수출 명목금액"],
            horizontal=True,
            key="export_view_mode"
        )

        if 'Date' in df_export.columns:
            if view_mode == "전년 동월 대비 증가율 (YoY %)":
                df_chart = df_export.dropna(subset=['YoY(%)']).copy()
                df_chart['YearMonth'] = df_chart['Date'].apply(parse_yy_mm)

                kospi_df = get_kospi_monthly_data()
                merged = pd.merge(df_chart, kospi_df, on='YearMonth', how='inner')

                colors = ['#1f77b4' if v >= 0 else '#ff7f0e' for v in merged['YoY(%)']]
                fig = make_subplots(specs=[[{"secondary_y": True}]])
                fig.add_trace(go.Bar(
                    x=merged['Date'], y=merged['YoY(%)'], name='수출 YoY (%)',
                    marker_color=colors
                ), secondary_y=False)
                fig.add_trace(go.Scatter(
                    x=merged['Date'], y=merged['KOSPI'], name='코스피 지수',
                    line=dict(color='black', width=2)
                ), secondary_y=True)

                fig.update_layout(xaxis_title="기간 (YY.MM)", bargap=0.1)
                apply_title_and_legend(
                    fig, "<b>대한민국 월별 수출 증가율(YoY %) vs 코스피 지수</b>", height=470
                )
                fig.update_yaxes(title_text="수출 증가율 (%)", secondary_y=False)
                fig.update_yaxes(title_text="코스피 (pt)", tickformat=",", secondary_y=True)
                st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})

            else:
                df_chart = df_export
                fig = go.Figure(data=[go.Bar(
                    x=df_chart['Date'],
                    y=df_chart['수출액'],
                    marker_color='#1f77b4',
                    hovertemplate="%{x}<br>수출액: %{y:,.0f} 천불<extra></extra>"
                )])
                fig.update_layout(
                    title="<b>대한민국 월별 수출 명목금액 (천불) - 2000년 이후</b>",
                    xaxis_title="기간 (YY.MM)",
                    yaxis_title="금액 (천불)",
                    height=450,
                    margin=dict(l=20, r=20, t=40, b=20),
                    bargap=0.1,
                )
                fig.update_yaxes(tickformat=",")
                st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})
    else:
        st.warning("구글 시트 수출 데이터를 불러오지 못했습니다. '파일 -> 공유 -> 웹에 게시(CSV)' 링크를 확인해주세요.")

# ==========================================
# [Page 8] ECOS 매크로 지표 (한국은행 Open API)
# ==========================================
with tab8:
    st.subheader("🏦 ECOS 매크로 지표 (한국은행 Open API)")

    # -----------------------------------------------------------------
    # 관심 지표 스냅샷 바로가기 — ECOS Open API와 완전히 무관하게 항상 동작.
    # 한국은행 공식 '금융·경제 스냅샷'(snapshot.bok.or.kr) 검색 결과 페이지로 바로
    # 연결하며, API 키도 API 호출도 필요 없다. 아래 ECOS Open API가 막히거나
    # 실패해도 이 섹션만은 항상 쓸 수 있다.
    # -----------------------------------------------------------------
    favorites = load_ecos_favorites()
    st.markdown(f"#### ⭐ 관심 지표 스냅샷 바로가기 ({len(favorites)}/{ECOS_FAVORITES_MAX})")
    st.caption(
        "한국은행 공식 '금융·경제 스냅샷' 사이트 검색 결과로 바로 연결됩니다 — ECOS Open API 없이도 "
        "항상 동작해요. 지표 이름을 자유롭게 입력해 추가하세요(예: 기준금리, 소비자물가지수, 가계신용)."
    )
    col_fav_add1, col_fav_add2 = st.columns([3, 1])
    new_fav_name = col_fav_add1.text_input(
        "지표 이름 추가", key="ecos_fav_new", label_visibility="collapsed",
        placeholder="지표 이름 입력 후 추가 (예: 기준금리)",
    )
    if col_fav_add2.button("➕ 즐겨찾기 추가", use_container_width=True):
        name = new_fav_name.strip()
        if not name:
            st.warning("지표 이름을 입력해주세요.")
        elif name in favorites:
            st.info("이미 즐겨찾기에 있습니다.")
        elif len(favorites) >= ECOS_FAVORITES_MAX:
            st.warning(f"즐겨찾기는 최대 {ECOS_FAVORITES_MAX}개까지예요. 먼저 하나를 해제해주세요.")
        else:
            favorites.append(name)
            save_ecos_favorites(favorites)
            st.rerun()

    if not favorites:
        st.caption("아직 즐겨찾기한 지표가 없습니다.")
    else:
        cols_fav = st.columns(5)
        for i, name in enumerate(favorites[:ECOS_FAVORITES_MAX]):
            with cols_fav[i % 5]:
                st.caption(name)
                st.link_button("🔗 스냅샷에서 보기", ecos_snapshot_search_url(name), use_container_width=True)
                if st.button("즐겨찾기 해제", key=f"ecos_unfav_{name}", use_container_width=True):
                    favorites.remove(name)
                    save_ecos_favorites(favorites)
                    st.rerun()
    st.divider()

    if not ECOS_API_KEY:
        st.error(
            "ECOS_API_KEY가 설정되어 있지 않습니다. "
            ".streamlit/secrets.toml (로컬) 또는 앱 Settings → Secrets(클라우드 배포 시)에 "
            'ECOS_API_KEY = "발급받은 키" 를 추가해주세요.'
        )
    else:
        sub_summary, sub_explorer = st.tabs(["📋 100대 통계지표 요약", "🔍 지표 탐색기 (임의 통계표 조회)"])

        # -----------------------------------------------------------------
        # 100대 통계지표 요약 — butler.works의 "지금 주목" + "그룹별 보기"에 대응
        # -----------------------------------------------------------------
        with sub_summary:
            df_key, key_err = get_ecos_key_statistics()
            if df_key.empty:
                st.warning(f"데이터를 불러오지 못했습니다 — {key_err or '알 수 없는 오류'}")
                if key_err.startswith("[") or "인증" in key_err:
                    st.caption("[]로 시작하는 오류는 ECOS가 보낸 응답입니다. 인증키 오류라면 발급받은 키가 "
                               "Streamlit Cloud의 Settings → Secrets에 정확히 등록돼 있는지, 활용신청이 "
                               "승인됐는지 확인해주세요.")
            else:
                st.caption(f"한국은행 ECOS '100대 통계지표' 기준 · 총 {len(df_key)}개 항목 · "
                           "⭐ 즐겨찾기는 위쪽 '관심 지표 스냅샷 바로가기'에서 관리합니다.")

                favorites = load_ecos_favorites()

                st.markdown("#### 그룹별 보기")
                for grp, sub in df_key.groupby("그룹"):
                    with st.expander(f"{grp} ({len(sub)}종)"):
                        disp_df = pd.DataFrame({
                            "즐겨찾기": [name in favorites for name in sub["지표명"]],
                            "지표": sub["지표명"],
                            "최신값": sub["값"],
                            "단위": sub["단위"],
                            "기준시점": sub["시점"],
                            "주기": [guess_ecos_cycle_label(t) for t in sub["시점"]],
                        })

                        edited = st.data_editor(
                            disp_df,
                            column_config={
                                "즐겨찾기": st.column_config.CheckboxColumn("⭐"),
                                "최신값": st.column_config.NumberColumn("최신값", format="%.2f"),
                            },
                            disabled=["지표", "최신값", "단위", "기준시점", "주기"],
                            hide_index=True, use_container_width=True, key=f"ecos_group_{grp}",
                        )

                        changed = False
                        for _, er in edited.iterrows():
                            name = er["지표"]
                            was_fav = name in favorites
                            now_fav = bool(er["즐겨찾기"])
                            if now_fav and not was_fav:
                                if len(favorites) >= ECOS_FAVORITES_MAX:
                                    st.warning(f"즐겨찾기는 최대 {ECOS_FAVORITES_MAX}개까지예요. 먼저 하나를 해제해주세요.")
                                else:
                                    favorites.append(name)
                                    changed = True
                            elif not now_fav and was_fav:
                                favorites.remove(name)
                                changed = True
                        if changed:
                            save_ecos_favorites(favorites)
                            st.rerun()

        # -----------------------------------------------------------------
        # 지표 탐색기 — 100대 지표에 없는 세부 시계열을 직접 찾아 차트로
        # -----------------------------------------------------------------
        with sub_explorer:
            st.markdown("이름으로 통계표를 검색하고, 원하는 항목의 과거 시계열을 바로 차트로 확인합니다.")
            keyword = st.text_input("통계표 이름 검색 (예: 국고채, 소비자심리, 선행지수, 가계신용)", "")

            if keyword:
                df_tables, search_err = search_ecos_stat_table(keyword)
                if df_tables.empty:
                    if search_err:
                        st.warning(f"통계표 목록을 불러오지 못했습니다 — {search_err}")
                    else:
                        st.info("검색 결과가 없습니다. 다른 키워드로 시도해보세요.")
                else:
                    table_label = df_tables.apply(
                        lambda r: f"[{r['STAT_CODE']}] {r['STAT_NAME']} ({r['CYCLE']}, {r['ORG_NAME']})", axis=1
                    )
                    sel_idx = st.selectbox(
                        "통계표 선택:", options=range(len(df_tables)),
                        format_func=lambda i: table_label.iloc[i],
                    )
                    stat_code = df_tables.iloc[sel_idx]["STAT_CODE"]

                    df_items, item_err = get_ecos_item_list(stat_code)
                    if item_err:
                        st.warning(f"세부 항목을 불러오지 못했습니다 — {item_err}")
                    item_code1 = ""
                    cycle = df_tables.iloc[sel_idx]["CYCLE"]
                    if not df_items.empty and "ITEM_CODE" in df_items.columns:
                        item_label = df_items.apply(
                            lambda r: f"{r['ITEM_NAME']} ({r.get('START_TIME','')}~{r.get('END_TIME','')})", axis=1
                        )
                        item_idx = st.selectbox(
                            "세부 항목 선택:", options=range(len(df_items)),
                            format_func=lambda i: item_label.iloc[i],
                        )
                        item_code1 = df_items.iloc[item_idx]["ITEM_CODE"]
                        cycle = df_items.iloc[item_idx].get("CYCLE", cycle)

                    col_d1, col_d2 = st.columns(2)
                    with col_d1:
                        start_date = st.date_input("시작일", datetime.date(2015, 1, 1), key="ecos_start")
                    with col_d2:
                        end_date = st.date_input("종료일", datetime.date.today(), key="ecos_end")

                    if st.button("조회하기", type="primary"):
                        start_str = _fmt_ecos_date(start_date, cycle)
                        end_str = _fmt_ecos_date(end_date, cycle)
                        df_series, series_err = get_ecos_series(stat_code, cycle, start_str, end_str, item_code1)

                        if df_series.empty:
                            if series_err:
                                st.warning(f"조회 실패 — {series_err}")
                            else:
                                st.warning("조회된 데이터가 없습니다. 기간이나 항목을 다시 확인해주세요.")
                        else:
                            latest = df_series.iloc[-1]
                            unit_val = df_series["UNIT_NAME"].iloc[0] if "UNIT_NAME" in df_series.columns else ""
                            st.metric(
                                df_series["STAT_NAME"].iloc[0] if "STAT_NAME" in df_series.columns else stat_code,
                                f"{latest['DATA_VALUE']:,.2f} {unit_val}",
                                help=f"시점: {latest['TIME']}",
                            )
                            fig = go.Figure()
                            fig.add_trace(go.Scatter(
                                x=df_series["TIME"], y=df_series["DATA_VALUE"],
                                mode="lines", line=dict(color="#4f46e5", width=2),
                            ))
                            fig.update_layout(height=420, margin=dict(l=20, r=20, t=30, b=20))
                            st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})
                            st.dataframe(df_series[["TIME", "DATA_VALUE"]], use_container_width=True, hide_index=True)

# ==========================================
# [Page 9 리스크 관리 > 공포탐욕지수] CNN Fear & Greed Index
# ==========================================
with sub_fng:      # Page 9 리스크 관리 > 공포탐욕지수
    st.subheader("😨 CNN Fear & Greed Index")
    st.caption(
        "CNN이 7개 하위 지표(시장 모멘텀, 변동성(VIX), 풋/콜 옵션 비율, 정크본드 수요, "
        "안전자산 수요, 주가 강도/폭 등)를 합성해 매일 발표하는 시장 심리 지수입니다. "
        "0에 가까울수록 극단적 공포(Extreme Fear), 100에 가까울수록 극단적 탐욕(Extreme Greed)을 의미합니다."
    )

    current, df_fng_hist, fng_diag = get_fear_greed_data()

    if not current or current.get("score") is None:
        st.error(f"CNN Fear & Greed 데이터를 불러오지 못했습니다: {fng_diag.get('error') or '알 수 없는 오류'}")
        st.caption("CNN이 페이지 구조를 바꿨거나, 네트워크에서 해당 주소로의 접근이 막혀 있을 수 있습니다.")
    else:
        score = current.get("score")
        rating_raw = (current.get("rating") or "").lower()
        if not rating_raw:
            rating_raw, _ = _fng_score_to_rating(score)
        rating_kr = FNG_RATING_KR.get(rating_raw, rating_raw)
        rating_color = FNG_RATING_COLOR.get(rating_raw, "#333")

        col_gauge, col_panel = st.columns([1.3, 1])

        with col_gauge:
            st.plotly_chart(render_fng_gauge(score), use_container_width=True, config={'scrollZoom': False})
            st.markdown(
                f"<div style='text-align:center; margin-top:-15px;'>"
                f"<span style='font-size:22px; font-weight:700; color:{rating_color};'>{rating_kr.upper()}</span>"
                f"</div>",
                unsafe_allow_html=True
            )
            ts = current.get("timestamp")
            if ts:
                try:
                    ts_fmt = pd.to_datetime(ts).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    ts_fmt = str(ts)
                st.caption(f"마지막 업데이트: {ts_fmt} (UTC)")

        with col_panel:
            st.markdown("<div style='padding-top:10px;'>", unsafe_allow_html=True)
            st.markdown(_fng_panel_row("전일 종가 (Previous close)", current.get("previous_close")), unsafe_allow_html=True)
            st.markdown(_fng_panel_row("1주일 전 (1 week ago)", current.get("previous_1_week")), unsafe_allow_html=True)
            st.markdown(_fng_panel_row("1개월 전 (1 month ago)", current.get("previous_1_month")), unsafe_allow_html=True)
            st.markdown(_fng_panel_row("1년 전 (1 year ago)", current.get("previous_1_year")), unsafe_allow_html=True)
            st.markdown("</div>", unsafe_allow_html=True)

        st.divider()

        # ---- 일별 추이 히스토리 ----
        st.markdown("### 📈 일별 Fear & Greed 추이")
        if df_fng_hist.empty:
            st.warning("과거 히스토리 데이터를 불러오지 못했습니다.")
        else:
            hist_start = df_fng_hist.index.min().strftime("%Y-%m-%d")
            hist_end = df_fng_hist.index.max().strftime("%Y-%m-%d")
            st.caption(
                f"확보된 히스토리 범위: {hist_start} ~ {hist_end} "
                f"({fng_diag.get('chunks_ok')}/{fng_diag.get('chunks_total')} 구간 요청 성공) · "
                "기간 버튼은 이 범위 안에서 필터링됩니다. 범위가 예상보다 짧다면 CNN 쪽에서 "
                "일부 구간 요청이 막혔을 가능성이 있습니다."
            )
            col_p9, col_o9 = st.columns([3, 1])
            with col_p9:
                period_option_9 = st.radio(
                    "조회 기간을 선택하세요:", ["1년", "3년", "5년", "10년", "Max", "YTD"],
                    index=0, horizontal=True, key="fng_p9"
                )
            with col_o9:
                overlay_indices_9 = st.multiselect(
                    "주가지수와 함께 보기", ["코스피", "S&P500", "나스닥"],
                    default=[], key="fng_index_overlay",
                    help="선택한 지수를 '기간 시작=100' 기준으로 정규화해 우측 축에 함께 표시합니다."
                )

            start_date_9 = get_start_date(period_option_9)
            df_plot9 = df_fng_hist[df_fng_hist.index >= pd.to_datetime(start_date_9)]

            # 아래 F&G 차트와 VIX 차트를 마우스 스크롤로 오르내리며 같은 시점을 눈으로
            # 대조할 수 있도록, x축 범위와 좌우 여백(margin)을 두 차트에 동일하게 고정합니다.
            # (차트마다 y축 눈금 자릿수가 달라 자동 여백 계산에 맡기면 플롯 영역의 좌우
            # 시작 위치가 미세하게 어긋날 수 있어서, l/r을 고정값으로 못박아 맞춥니다)
            x_range_9 = [pd.to_datetime(start_date_9), pd.to_datetime(datetime.date.today())]
            # 좌우 여백만 고정하면 두 차트의 플롯 시작/끝 x좌표가 맞습니다.
            # 상단 여백은 제목 유무에 따라 apply_title_and_legend가 알아서 다르게 잡습니다.
            CHART9_SIDE = dict(l=60, r=60, b=30)

            fig9 = make_subplots(specs=[[{"secondary_y": True}]])
            fig9.add_trace(
                go.Scatter(x=df_plot9.index, y=df_plot9['Score'], name="Fear & Greed",
                           line=dict(color="#4f46e5", width=1.6)),
                secondary_y=False
            )
            # 극단적 공포 / 극단적 탐욕 구간 배경 음영
            fig9.add_hrect(y0=0, y1=25, fillcolor="rgba(178,59,59,0.10)", line_width=0)
            fig9.add_hrect(y0=75, y1=100, fillcolor="rgba(63,145,66,0.10)", line_width=0)

            INDEX_TICKERS_9 = {"코스피": "^KS11", "S&P500": "^GSPC", "나스닥": "^IXIC"}
            INDEX_COLORS_9 = {"코스피": "#111111", "S&P500": "#2563eb", "나스닥": "#d97706"}

            if overlay_indices_9:
                for idx_name_9 in overlay_indices_9:
                    idx_series_9 = get_single_index_close(
                        INDEX_TICKERS_9[idx_name_9], start_date_9.strftime("%Y-%m-%d")
                    )
                    if not idx_series_9.empty:
                        idx_norm_9 = idx_series_9 / idx_series_9.iloc[0] * 100
                        fig9.add_trace(
                            go.Scatter(x=idx_norm_9.index, y=idx_norm_9.values, name=idx_name_9,
                                       line=dict(color=INDEX_COLORS_9.get(idx_name_9), width=1.3)),
                            secondary_y=True
                        )
                fig9.update_yaxes(title_text="주가지수 (기간 시작=100)", secondary_y=True)

            apply_title_and_legend(fig9, None, height=420, **CHART9_SIDE)
            fig9.update_yaxes(title_text="Fear & Greed Score", range=[0, 100], secondary_y=False)
            fig9.update_xaxes(range=x_range_9)
            st.plotly_chart(fig9, use_container_width=True, config={'scrollZoom': False})

            # 선택 구간 요약 통계 (투자 참고용)
            if len(df_plot9) > 0:
                col_a9, col_b9, col_c9, col_d9 = st.columns(4)
                col_a9.metric("선택 구간 평균", f"{df_plot9['Score'].mean():.1f}")
                col_b9.metric("선택 구간 최저", f"{df_plot9['Score'].min():.1f}")
                col_c9.metric("선택 구간 최고", f"{df_plot9['Score'].max():.1f}")
                extreme_fear_days = int((df_plot9['Score'] < 25).sum())
                extreme_fear_pct = extreme_fear_days / len(df_plot9) * 100
                col_d9.metric("극단적 공포 일수", f"{extreme_fear_days}일 ({extreme_fear_pct:.1f}%)")

            with st.expander("일별 원본 데이터 보기 (CSV 다운로드)"):
                st.dataframe(df_fng_hist.sort_index(ascending=False), use_container_width=True)
                csv_bytes = df_fng_hist.to_csv().encode("utf-8-sig")
                st.download_button(
                    "CSV로 다운로드", data=csv_bytes,
                    file_name="cnn_fear_greed_history.csv", mime="text/csv"
                )

            st.divider()

            # ---- VIX 지수(변동성지수) 히스토리 ----
            # F&G와 같은 기간 선택(period_option_9/start_date_9/x_range_9)과 같은 좌우 여백을
            # 그대로 재사용해서, 위 F&G 차트와 스크롤로 오르내리며 같은 시점을 바로 대조할 수
            # 있게 했습니다.
            st.markdown("### 😱 VIX 지수(변동성지수) 추이")
            st.caption(
                "VIX는 S&P500 옵션 가격에서 역산한 향후 30일 예상 변동성 지수로, 시장의 "
                "'공포 게이지'로도 불립니다. 통상 20 이상이면 변동성이 커진 구간, 30 이상이면 "
                "위기성 구간으로 해석합니다. Fear & Greed 지수를 우측 축에 함께 표시해 서로 "
                "대조해볼 수 있습니다."
            )

            df_vix = get_single_index_close("^VIX", start_date_9.strftime("%Y-%m-%d"))
            if df_vix.empty:
                st.warning("VIX 데이터를 불러오지 못했습니다.")
            else:
                latest_vix = df_vix.iloc[-1]
                fig_vix = make_subplots(specs=[[{"secondary_y": True}]])
                fig_vix.add_hrect(y0=30, y1=max(float(df_vix.max()), 30) + 5,
                                   fillcolor="rgba(178,59,59,0.10)", line_width=0)
                fig_vix.add_hrect(y0=0, y1=15, fillcolor="rgba(63,145,66,0.10)", line_width=0)
                fig_vix.add_hline(y=20, line_dash="dot", line_color="gray", opacity=0.6)
                fig_vix.add_hline(y=30, line_dash="dot", line_color="gray", opacity=0.6)
                fig_vix.add_trace(
                    go.Scatter(x=df_vix.index, y=df_vix.values, name="VIX",
                               line=dict(color="#c0392b", width=1.6)),
                    secondary_y=False
                )
                fig_vix.add_trace(
                    go.Scatter(x=df_plot9.index, y=df_plot9['Score'], name="Fear & Greed",
                               line=dict(color="#4f46e5", width=1.3)),
                    secondary_y=True
                )
                apply_title_and_legend(
                    fig_vix, f"<b>VIX 지수</b> | 현재: {latest_vix:.1f}",
                    height=440, **CHART9_SIDE
                )
                fig_vix.update_yaxes(title_text="VIX", secondary_y=False)
                fig_vix.update_yaxes(title_text="Fear & Greed Score", range=[0, 100], secondary_y=True)
                fig_vix.update_xaxes(range=x_range_9)
                st.plotly_chart(fig_vix, use_container_width=True, config={'scrollZoom': False})

                col_v1, col_v2, col_v3 = st.columns(3)
                col_v1.metric("현재 VIX", f"{latest_vix:.1f}")
                col_v2.metric("선택 구간 평균", f"{df_vix.mean():.1f}")
                col_v3.metric("선택 구간 최고", f"{df_vix.max():.1f}")

            st.divider()

            # ---- VKOSPI(코스피200 변동성지수) + 코스피 오버레이 ----
            # 위 F&G·VIX 차트와 같은 기간 선택(period_option_9)을 그대로 씁니다. KRX가
            # 총 요청량을 제한해 일별 조회는 못 쓰므로, 기간이 길어질수록 표본 간격을
            # 넓혀 요청 수를 일정하게 유지합니다(자세한 수치는 차트 아래에 표시).
            st.markdown("### 🇰🇷 VKOSPI(코스피200 변동성지수) 추이")
            st.caption(
                "VKOSPI는 코스피200 옵션 가격에서 역산한 변동성 지수로, 한국판 VIX입니다. "
                "코스피 지수를 우측 축에 겹쳐 그렸습니다 — **범례를 클릭하면 해당 선을 숨기거나 다시 표시**할 수 있습니다. "
                "변동성지수는 지수가 급락할 때 치솟는 역상관 관계를 보이는 것이 일반적입니다. "
                "(KRX OPEN API는 하루치씩만 조회되는 데다 총 요청량 제한이 있어, 기간이 길수록 표본 간격을 넓혀 조회합니다 — 1년은 주 단위, Max는 분기 단위 수준)"
            )

            vkospi, vkospi_name, vkospi_all_names, vkospi_err = get_vkospi_data(
                start_date_9.strftime("%Y-%m-%d"))
            if vkospi.empty:
                st.warning(f"VKOSPI 데이터를 불러오지 못했습니다 — {vkospi_err}")
            else:
                latest_vk = vkospi.iloc[-1]
                # 코스피도 VKOSPI가 실제로 덮는 구간으로 맞춰야 두 선을 겹쳐 읽을 수 있습니다.
                kospi9 = get_single_index_close("^KS11", vkospi.index[0].strftime("%Y-%m-%d"))

                fig_vk = make_subplots(specs=[[{"secondary_y": True}]])
                fig_vk.add_hrect(y0=30, y1=max(float(vkospi.max()), 30) + 5,
                                 fillcolor="rgba(178,59,59,0.10)", line_width=0)
                fig_vk.add_hrect(y0=0, y1=15, fillcolor="rgba(63,145,66,0.10)", line_width=0)
                fig_vk.add_hline(y=20, line_dash="dot", line_color="gray", opacity=0.6)
                fig_vk.add_hline(y=30, line_dash="dot", line_color="gray", opacity=0.6)
                fig_vk.add_trace(
                    go.Scatter(x=vkospi.index, y=vkospi.values, name="VKOSPI",
                               line=dict(color="#c0392b", width=1.6)),
                    secondary_y=False
                )
                if not kospi9.empty:
                    fig_vk.add_trace(
                        go.Scatter(x=kospi9.index, y=kospi9.values, name="코스피",
                                   line=dict(color="#1f77b4", width=1.3)),
                        secondary_y=True
                    )
                apply_title_and_legend(
                    fig_vk, f"<b>{vkospi_name or 'VKOSPI'}</b> | 현재: {latest_vk:.1f}",
                    height=440, **CHART9_SIDE
                )
                fig_vk.update_yaxes(title_text="VKOSPI", secondary_y=False)
                fig_vk.update_yaxes(title_text="코스피 (pt)", secondary_y=True)
                fig_vk.update_xaxes(range=x_range_9)
                st.plotly_chart(fig_vk, use_container_width=True, config={'scrollZoom': False})

                col_k1, col_k2, col_k3 = st.columns(3)
                col_k1.metric("현재 VKOSPI", f"{latest_vk:.1f}")
                col_k2.metric("선택 구간 평균", f"{vkospi.mean():.1f}")
                col_k3.metric("선택 구간 최고", f"{vkospi.max():.1f}")

                # VKOSPI = 향후 30일 코스피200 변동성을 연율화한 내재변동성(%). 일일 1σ ≈ VKOSPI / √252.
                # 정규분포 가정이라 1σ = 약 68%, 2σ = 약 95% 확률로 그 안에 머문다는 뜻입니다.
                day_1s = latest_vk / math.sqrt(252)
                day_1s_avg = float(vkospi.mean()) / math.sqrt(252)
                col_e1, col_e2, col_e3 = st.columns(3)
                col_e1.metric("일일 예상 변동폭 (1σ · 약 68%)", f"±{day_1s:.2f}%",
                              f"구간 평균 대비 {day_1s - day_1s_avg:+.2f}%p", delta_color="off")
                col_e2.metric("일일 예상 변동폭 (2σ · 약 95%)", f"±{2 * day_1s:.2f}%")
                if not kospi9.empty:
                    kospi_last = float(kospi9.iloc[-1])
                    col_e3.metric(
                        f"코스피 {kospi_last:,.0f} 기준 1σ 범위",
                        f"{kospi_last * (1 - day_1s / 100):,.0f} ~ {kospi_last * (1 + day_1s / 100):,.0f}",
                        f"±{kospi_last * day_1s / 100:,.0f}pt", delta_color="off",
                    )
                st.caption(
                    "일일 예상 변동폭 = 현재 VKOSPI ÷ √252 (VKOSPI는 향후 30일 변동성을 연율화한 값). "
                    "정규분포를 가정한 통계적 범위일 뿐 방향은 알려주지 않으며, 실제 시장은 극단값이 더 자주 나옵니다."
                )

                avg_gap = ((vkospi.index[-1] - vkospi.index[0]).days / max(len(vkospi) - 1, 1))
                clamp_note = (
                    f" (VKOSPI는 {VKOSPI_DATA_START.strftime('%Y-%m-%d')}부터 제공되어 그 이전은 조회되지 않습니다)"
                    if pd.to_datetime(start_date_9) < pd.Timestamp(VKOSPI_DATA_START) else ""
                )
                st.caption(
                    f"실제 조회 구간: {vkospi.index[0].strftime('%Y-%m-%d')} ~ {vkospi.index[-1].strftime('%Y-%m-%d')} · "
                    f"표본 {len(vkospi)}개 · 평균 간격 약 {avg_gap:.0f}일{clamp_note}"
                )

                # KRX에는 이름에 '변동성'이 들어간 주가지수(최소변동성지수 등)가 따로 있어
                # 엉뚱한 지수를 잡은 적이 있습니다. 어떤 지수를 골랐는지 검증할 수 있게 남겨둡니다.
                with st.expander(f"이 차트가 사용한 지수: {vkospi_name} — 조회된 파생상품지수 전체 보기"):
                    st.code("\n".join(vkospi_all_names), language=None)

# ==========================================
# [Page 9 리스크 관리 > 이평선 상회 비율] 50일 이동평균선 상회 종목 비율 (Market Breadth)
# ==========================================
with sub_breadth:  # Page 9 리스크 관리 > 이평선 상회 비율
    st.subheader("📶 50일 이동평균선 상회 종목 비율 — 시장 호흡(Breadth) 지표")
    st.caption(
        "전체 종목 중 종가가 50일 이동평균선 위에 있는 종목의 비율(%)입니다. 통상 30% 아래로 "
        "떨어지면 시장이 과매도 국면에 가깝고, 70~80% 이상이면 과매수 국면으로 해석합니다. "
        "S&P500은 편입종목 CSV + yfinance, 코스피는 KRX(pykrx)에서 받은 코스피200 "
        "구성종목 리스트에 yfinance 시세를 붙여 계산합니다."
    )
    st.caption(
        "⚠️ '현재' 편입종목 리스트를 과거 전체 기간에 그대로 적용하는 방식이라 생존편향이 있는 "
        "단순화된 지표입니다. 또한 종목 수가 많아 최초 로딩이 오래 걸릴 수 있어 하루 단위로 캐싱됩니다."
    )

    if not PYKRX_AVAILABLE:
        st.warning(
            "코스피 데이터를 받아오려면 `pykrx` 패키지가 필요합니다. requirements.txt에 "
            "`pykrx>=1.2.9`를 추가하고 재배포해주세요. (S&P500은 pykrx 없이도 조회됩니다.)\n\n"
            f"현재 임포트 실패 사유: `{PYKRX_IMPORT_ERROR}`"
        )
    elif not KRX_LOGIN_CONFIGURED:
        st.warning(
            "**KRX 로그인 정보가 설정되지 않았습니다.** 한국거래소 정보데이터시스템이 "
            "2025년 12월 27일부터 회원제(KRX Data Marketplace)로 전환되어, 로그인 없이는 "
            "구성종목·시세 조회가 되지 않습니다. 조회 자체는 무료입니다.\n\n"
            "1. data.krx.co.kr 에서 **ID/비밀번호 방식**으로 회원가입 "
            "(네이버·카카오 간편가입은 여기 쓸 비밀번호가 없어 사용할 수 없습니다)\n"
            "2. 앱 Settings → Secrets 에 아래 두 줄 추가 후 재시작\n"
            "```\nKRX_ID = \"아이디\"\nKRX_PW = \"비밀번호\"\n```"
        )

    period_option_10 = st.radio(
        "조회 기간을 선택하세요:", ["1년", "3년", "5년", "10년", "YTD"],
        index=0, horizontal=True, key="breadth_p10"
    )
    start_date_10 = get_start_date(period_option_10)

    sp500_breadth, sp500_cov = get_sp500_breadth_data()
    if PYKRX_AVAILABLE and KRX_LOGIN_CONFIGURED:
        kospi_breadth, kospi_cov = get_kospi200_breadth_data()
    elif not PYKRX_AVAILABLE:
        kospi_breadth, kospi_cov = pd.Series(dtype=float), {
            "ok": 0, "total": 0, "error": f"pykrx 임포트 실패 — {PYKRX_IMPORT_ERROR}"
        }
    else:
        kospi_breadth, kospi_cov = pd.Series(dtype=float), {
            "ok": 0, "total": 0, "error": KRX_LOGIN_HELP
        }

    def _render_breadth_chart(col, title, breadth_series, coverage, index_ticker, line_color):
        with col:
            if breadth_series.empty:
                st.error(f"{title} 데이터를 불러오지 못했습니다.")
                if coverage.get("error"):
                    st.caption(f"실패 사유: {coverage['error']}")
                return
            plot_series = breadth_series[breadth_series.index >= pd.to_datetime(start_date_10)]
            if plot_series.empty:
                st.warning(f"{title}: 선택한 기간에 해당하는 데이터가 없습니다.")
                return

            latest_val = plot_series.iloc[-1]
            fig = make_subplots(specs=[[{"secondary_y": True}]])
            fig.add_trace(go.Scatter(
                x=plot_series.index, y=plot_series.values, name="50일선 상회 비율(%)",
                line=dict(color=line_color, width=1.8)
            ), secondary_y=False)
            fig.add_hline(y=30, line_dash="dot", line_color="gray", opacity=0.6, secondary_y=False)
            fig.add_hline(y=70, line_dash="dot", line_color="gray", opacity=0.6, secondary_y=False)

            idx_close = get_single_index_close(index_ticker, start_date_10.strftime("%Y-%m-%d"))
            if len(idx_close) > 0:
                fig.add_trace(go.Scatter(
                    x=idx_close.index, y=idx_close.values, name="지수(우)",
                    line=dict(color="black", width=1.3)
                ), secondary_y=True)
            fig.update_yaxes(title_text="지수", secondary_y=True)

            src_tag = f" · {coverage['source']}" if coverage.get("source") else ""
            # 2단 컬럼이라 폭이 좁으므로 제목 글자를 한 단계 줄여 한 줄에 들어가게 함
            apply_title_and_legend(
                fig,
                f"<b>{title}</b> ({coverage['ok']}/{coverage['total']}종목 반영{src_tag}) "
                f"| 현재: {latest_val:.1f}%",
                height=440, title_size=13,
            )
            fig.update_yaxes(title_text="50일선 상회 비율 (%)", range=[0, 100], secondary_y=False)
            st.plotly_chart(fig, use_container_width=True, config={'scrollZoom': False})

            col_m1, col_m2, col_m3 = st.columns(3)
            col_m1.metric("현재", f"{latest_val:.1f}%")
            col_m2.metric("선택 구간 최저", f"{plot_series.min():.1f}%")
            col_m3.metric("선택 구간 최고", f"{plot_series.max():.1f}%")

    col10a, col10b = st.columns(2)
    _render_breadth_chart(col10a, "S&P 500", sp500_breadth, sp500_cov, "^GSPC", "#1f77b4")
    _render_breadth_chart(col10b, "코스피 200", kospi_breadth, kospi_cov, "^KS11", "#c0392b")


# ==========================================
# [Page 11] 종목 연도별 수익률 (YTD) 가로 막대
# ==========================================
with tab11:
    sub_stock, sub_market = st.tabs(["🏆 종목 (연도별 수익률 · 투자자 수급)", "🧭 시장 수급 (코스피·코스닥)"])
    with sub_stock:
        col_ytd, col_ytd_spare = st.columns([1, 1])
    with col_ytd:
        st.subheader("종목 연도별 수익률 (YTD)")
        st.caption(
            "미국·코스피·코스닥 티커를 입력하면 연도별 수익률을 가로 막대로 보여줍니다. 미국은 `AAPL`, 한국은 "
            "6자리 종목코드 `005930`(코스피는 .KS, 코스닥은 .KQ 자동 판별)을 넣으세요. 쉼표로 여러 종목 비교 가능. "
            "수익률은 전년 말 종가 대비이며 올해는 YTD, 배당·분할을 반영한 종가 기준입니다."
        )
        col_in, col_rng = st.columns([2, 1])
        ticker_text = col_in.text_input("티커 (쉼표로 구분, 최대 6개)", value="AAPL, 005930", key="ytd_tickers")
        range_opt = col_rng.radio("기간", ["전체", "20년", "10년", "5년"], horizontal=True, key="ytd_range")

        raw_list = []
        for t in ticker_text.replace("，", ",").split(","):
            if t.strip() and t.strip().upper() not in [r.upper() for r in raw_list]:
                raw_list.append(t.strip())
        raw_list = raw_list[:6]

        results = []
        for raw in raw_list:
            with st.spinner(f"{raw} 불러오는 중…"):
                dfy, sym, name = get_yearly_returns(raw)
            if dfy is None:
                st.warning(name)
            else:
                results.append((sym, name, dfy))

        if results:
            this_year = pd.Timestamp.today().year
            n_years = {"전체": None, "20년": 20, "10년": 10, "5년": 5}[range_opt]
            min_year = this_year - n_years + 1 if n_years else 0
            SERIES_COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#9467bd", "#8c564b", "#17becf"]
            UP_C, DOWN_C = "#e03131", "#1c7ed6"

            def _ytd_label(y):
                return f"{y} YTD" if y == this_year else str(y)

            def _darken(hex_or_rgb, factor=0.6):
                """막대 끝에 붙일 입체(엣지) 색 — 같은 색을 어둡게."""
                h = hex_or_rgb.lstrip("#")
                r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
                return f"rgb({int(r * factor)},{int(g * factor)},{int(b * factor)})"

            fig_ytd = go.Figure()
            all_years, partial_years = set(), set()

            # 막대 입체감을 "끝부분"이 아니라 "아랫부분"에 주기 위해, 자동 그룹 배치 대신
            # 막대 위치·두께를 직접 계산해 각 막대의 바닥 가장자리에 짙은 색 그림자 띠를 붙인다.
            BAR_GAP, GROUP_GAP = 0.25, 0.15
            n_series = len(results)
            usable = 1 - BAR_GAP
            per_group_w = usable / n_series
            bar_w = per_group_w * (1 - GROUP_GAP)
            shadow_w = bar_w * 0.16

            for i, (sym, name, dfy) in enumerate(results):
                d = dfy[dfy["year"] >= min_year]
                all_years.update(d["year"])
                labels = [f"{y} YTD" if y == this_year else f"{y}*" if p else str(y)
                          for y, p in zip(d["year"], d["partial"])]
                partial_years.update(y for y, p in zip(d["year"], d["partial"]) if p)
                colors = ([UP_C if r >= 0 else DOWN_C for r in d["ret"]] if len(results) == 1
                          else [SERIES_COLORS[i % len(SERIES_COLORS)]] * len(d))
                edge_colors = [_darken(c) for c in colors]
                y_labels = [_ytd_label(y) for y in d["year"]]
                bar_offset = -usable / 2 + i * per_group_w + (per_group_w - bar_w) / 2
                fig_ytd.add_trace(go.Bar(
                    x=d["ret"], y=y_labels, orientation="h", name=f"{name} ({sym})",
                    width=bar_w, offset=bar_offset,
                    marker=dict(color=colors, line=dict(color=edge_colors, width=1.5)),
                    text=[f"<b>{r:+.1f}%</b>" for r in d["ret"]], textposition="outside",
                    textfont=dict(size=14, color="#1a1a1a"),
                    cliponaxis=False, customdata=labels,
                    hovertemplate="%{customdata}: %{x:+.1f}%<extra>" + f"{name}</extra>",
                ))
                # 막대 바닥 가장자리 — 짙은 색 얇은 띠로 그림자를 표현(입체감)
                fig_ytd.add_trace(go.Bar(
                    x=d["ret"], y=y_labels, orientation="h",
                    width=shadow_w, offset=bar_offset,
                    marker=dict(color=edge_colors, line=dict(width=0)),
                    showlegend=False, hoverinfo="skip",
                ))
            order = [_ytd_label(y) for y in sorted(all_years)]  # 가로 막대는 첫 범주가 아래 → 최신 연도가 위
            fig_ytd.update_yaxes(type="category", categoryorder="array", categoryarray=order,
                                 title_text=None, tickfont=dict(size=14))
            fig_ytd.update_xaxes(title_text="수익률 (%)", zeroline=True, zerolinecolor="rgba(128,128,128,.6)",
                                 tickfont=dict(size=13), title_font=dict(size=14))
            fig_ytd.update_layout(
                barmode="group", bargap=0.25, height=max(360, 34 * len(order) * len(results) ** 0.8 + 120),
                margin=dict(l=20, r=60, t=50, b=30),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5, font=dict(size=13)),
            )
            st.plotly_chart(fig_ytd, use_container_width=True, config={'scrollZoom': False})
            if partial_years:
                st.caption("상장(데이터 시작) 첫 해(" + ", ".join(str(y) for y in sorted(partial_years))
                           + ")는 상장 이후 구간만의 수익률이라 해당 연도 전체 수익률이 아닙니다.")

            # 표: 연도 × 종목 (상승 빨강 / 하락 파랑)
            pivot = pd.DataFrame({f"{name} ({sym})": dfy.set_index("year")["ret"] for sym, name, dfy in results})
            pivot = pivot[pivot.index >= min_year].sort_index(ascending=False)
            with st.expander("연도별 수익률 표 보기"):
                st.dataframe(
                    pivot.style.format("{:+.1f}%", na_rep="-")
                         .map(lambda v: "" if pd.isna(v) else f"color: {UP_C if v >= 0 else DOWN_C}; font-weight: 600"),
                    use_container_width=True,
                )

    with col_ytd_spare:
        st.subheader("종목 투자자별 순매수")
        kr_codes = [t.strip() for t in raw_list if len(t.strip()) == 6 and t.strip()[0].isdigit()]
        s1, s2 = st.columns([1, 3])
        stk_code = s1.text_input("종목코드 (6자리)", value=kr_codes[0] if kr_codes else "005930", key="stk_code").strip().upper()
        stk_per = s2.radio("기간", list(INV_PERIODS), index=2, horizontal=True, key="stk_per")
        if len(stk_code) != 6:
            st.info("한국 종목코드 6자리를 입력하세요. (예: 005930 삼성전자, 069500 KODEX 200)")
        else:
            s_today = datetime.date.today()
            s_start = datetime.date(s_today.year, 1, 1) if INV_PERIODS[stk_per] is None else s_today - datetime.timedelta(days=INV_PERIODS[stk_per])
            with st.spinner(f"{stk_code} 투자자별 매매동향 수집 중…"):
                sdf, s_src = get_stock_flows(stk_code, s_start.strftime("%Y-%m-%d"))
            if sdf.empty:
                st.warning(f"'{stk_code}' 투자자별 매매동향을 찾지 못했습니다. 종목코드를 확인해주세요.")
            else:
                s_name = get_stock_name(stk_code)
                avail = [c for c in INV_ALL if sdf[c].notna().any()]
                stk_sel = st.multiselect("투자자", avail, default=[c for c in ["개인", "외국인", "기관", "금융투자", "연기금"] if c in avail],
                                         key=f"stk_sel_{len(avail)}")
                if not stk_sel:
                    st.info("표시할 투자자를 선택해주세요.")
                else:
                    sd = sdf[INV_ALL]
                    render_flow_charts(sd, sd.cumsum(), stk_sel, sdf["종가"], f"{s_name} 주가", key=f"stk_{stk_code}",
                                       title=f"{s_name}({stk_code})", cum_label=f"{sd.index.min():%Y-%m-%d}부터", px_fmt="%{y:,.0f}원")

                    hold = sdf["외국인보유율"].dropna()
                    if not hold.empty:
                        fig_h = make_subplots(specs=[[{"secondary_y": True}]])
                        fig_h.add_scatter(x=hold.index, y=hold.values, name="외국인 보유율", line=dict(color=INV_COLORS["외국인"], width=2.2),
                                          hovertemplate="%{y:.2f}%<extra>외국인 보유율</extra>", secondary_y=False)
                        fig_h.add_scatter(x=sdf.index, y=sdf["종가"], name=f"{s_name} 주가", line=dict(color="#9aa3af", width=1.5, dash="dot"),
                                          hovertemplate="%{y:,.0f}원<extra>주가</extra>", secondary_y=True)
                        fig_h.update_yaxes(title_text="외국인 보유율(%)", secondary_y=False, ticksuffix="%")
                        fig_h.update_yaxes(secondary_y=True, showgrid=False, tickformat=",.0f")
                        chg = hold.iloc[-1] - hold.iloc[0]
                        apply_title_and_legend(fig_h, f"외국인 보유율 {hold.iloc[-1]:.2f}% (기간 {chg:+.2f}%p)", height=340)
                        flow_align(fig_h, flow_xrange(sdf.index))
                        st.plotly_chart(fig_h, use_container_width=True, config={"scrollZoom": False}, key=f"stk_h_{stk_code}")
                st.caption(f"출처: {s_src} · 단위 억원 · 당일 값은 장 마감 후 반영 · 외국인 보유율은 누적 순매수보다 "
                           "지분 변화를 직접 보여줘 장기 외국인 수급 판단에 유용합니다.")

    # --- 특정 연도 종목별 수익률 비교 (세로 막대) -------------------------------
    with sub_stock:
        st.divider()
        st.subheader("연도별 종목 수익률 비교")
        cy_now = datetime.date.today().year
        c_y, c_t = st.columns([1, 5])
        cmp_year = c_y.selectbox("연도", list(range(cy_now, 1999, -1)), key="cmp_year")
        cmp_text = c_t.text_input("티커 (쉼표로 구분, 최대 20개 · 한국은 6자리 코드)",
                                  value="005930, 000660, 214450, 214150, AAPL, NVDA", key="cmp_tickers")
        cmp_list = list(dict.fromkeys(t.strip() for t in cmp_text.replace("，", ",").split(",") if t.strip()))[:20]
        if cmp_list:
            with st.spinner("종목별 수익률 계산 중…"), ThreadPoolExecutor(max_workers=8) as ex:
                got = list(ex.map(get_yearly_returns, cmp_list))
            rows, miss = [], []
            for raw, (dfy, sym, name) in zip(cmp_list, got):
                r = None if dfy is None else dfy[dfy["year"] == cmp_year]
                if r is None or r.empty:
                    miss.append(raw if dfy is None else f"{raw}({cmp_year}년 시세 없음)")
                    continue
                code = raw.strip().upper()
                if len(code) == 6 and code[0].isdigit():
                    name = get_stock_name(code)      # 야후 영문 약칭 대신 한글 종목명
                rows.append({"label": f"{name}<br>({sym})", "ret": float(r["ret"].iloc[0]), "partial": bool(r["partial"].iloc[0])})
            if rows:
                cdf = pd.DataFrame(rows).sort_values("ret", ascending=False)
                fig_cmp = go.Figure(go.Bar(
                    x=cdf["label"], y=cdf["ret"],
                    marker_color=["#e03131" if v >= 0 else "#1c7ed6" for v in cdf["ret"]],
                    text=[f"<b>{v:+.1f}%</b>" + ("*" if p else "") for v, p in zip(cdf["ret"], cdf["partial"])],
                    textposition="outside", cliponaxis=False, textfont=dict(size=13),
                    hovertemplate="%{x}: %{y:+.1f}%<extra></extra>"))
                fig_cmp.update_yaxes(title_text="수익률 (%)", ticksuffix="%", zeroline=True, zerolinecolor="rgba(128,128,128,.6)")
                fig_cmp.update_xaxes(tickfont=dict(size=12))
                period = f"{cmp_year} YTD (~{datetime.date.today():%m/%d})" if cmp_year == cy_now else f"{cmp_year}년"
                apply_title_and_legend(fig_cmp, f"종목별 수익률 · {period}", height=460)
                fig_cmp.update_layout(showlegend=False, margin=dict(t=70))
                st.plotly_chart(fig_cmp, use_container_width=True, config={"scrollZoom": False}, key="cmp_bar")
                notes = ["전년 말 종가 대비, 배당·분할 반영 종가 기준"]
                if cdf["partial"].any():
                    notes.append("* 그해 상장(데이터 시작) 종목은 상장 이후 구간 수익률")
                st.caption(" · ".join(notes))
            if miss:
                st.warning("제외: " + ", ".join(miss))


# ==========================================
# [Page 12] 미국 국채 입찰 결과 (응찰배율 · 간접입찰 · 프라이머리딜러 비중)
# ==========================================
with tab12:
    st.subheader("미국 국채 입찰 결과 — 수요 강도")
    st.caption(
        "재무부 공식 데이터(Note·Bond, 경쟁입찰 기준 = Treasury 발표 수치와 동일). "
        "응찰배율 = 사겠다는 주문 ÷ 낙찰액, 간접입찰·딜러 비중 = 각 낙찰액 ÷ 전체 낙찰액."
    )
    auc, auc_err = get_auction_data()
    if auc_err or auc.empty:
        st.error(auc_err or "입찰 데이터가 없습니다.")
    else:
        with st.expander("지표 읽는 법 · '3년'과 '장기'가 뜻하는 것", expanded=False):
            st.markdown(
                "**지표**\n"
                "- **응찰배율**: 사겠다는 주문 ÷ 낙찰액. 높을수록 수요가 강합니다. 만기마다 평소 수준이 달라 **같은 만기끼리** 비교합니다.\n"
                "- **간접입찰 비중**: 뉴욕연준을 통한 외국 중앙은행·해외 투자자·자산운용사 등의 낙찰 비중. 높을수록 딜러 밖 실수요가 많다는 뜻입니다"
                "(‘간접 = 외국인’은 아닙니다).\n"
                "- **프라이머리딜러 비중**: 입찰에서 팔리지 않은 물량을 최후에 떠안는 곳이 프라이머리딜러입니다. "
                "**낮을수록** 실수요가 알아서 소화했다는 뜻(수요 강함), **높을수록** 딜러가 떠안은 물량이 많다는 뜻(수요 약함)입니다.\n\n"
                "**'3년'과 '장기' = 이번 값이 과거 같은 만기 입찰 중 어디쯤인지(백분위, 0~100)**\n"
                "- **100** = 비교 기간 중 가장 높았음 · **50** = 중간 · **0** = 가장 낮았음.\n"
                "- **3년**: 최근 3년 같은 만기 입찰들과 비교(요즘 분위기 대비). "
                "**장기**: 응찰배율은 2000년~, 간접입찰·딜러 비중은 2008년 4월~ 전체와 비교(역사적 대비).\n"
                "- 예) 5년물 응찰배율 '3년 2' = 최근 3년 입찰 100번 중 이번보다 낮았던 건 2번뿐(거의 가장 약한 수준). "
                "'장기 6' = 2000년 이후로 봐도 하위 6%.\n"
                "- 판정: 응찰배율·간접입찰은 20 미만 **저조**, 80 초과 **강함**. 딜러 비중은 거꾸로 20 미만 **낮음(수요 강함)**, 80 초과 **높음(수요 약함)**.\n"
                "- 3년과 장기 판정이 다르면 괄호로 장기 판정을 병기합니다."
            )

        # ── 만기별 최신 입찰 요약 ──
        PCT_LABELS = {"btc": "응찰배율", "indirect": "간접입찰(%)", "dealer": "딜러(%)"}
        summary, notes = [], []
        for term in AUCTION_TERMS:
            d = auc[auc["security_term"] == term]
            if d.empty:
                continue
            last = d.iloc[-1]
            hist = d.iloc[:-1]
            h3 = hist[hist["auction_date"] >= last["auction_date"] - pd.DateOffset(years=3)]
            row = {"만기": term, "입찰일": last["auction_date"].strftime("%Y-%m-%d"),
                   "발행액($B)": last["offering_amt"] / 1e9 if pd.notna(last["offering_amt"]) else None,
                   "낙찰금리(%)": last["high_yield"]}
            pcts = {}
            for key, label in PCT_LABELS.items():
                v = last[key]
                row[label] = v
                if pd.isna(v):
                    row[label + " 3년"], row[label + " 장기"], row[label + " 판정"] = None, None, "-"
                    continue
                p3, pl = auction_percentile(h3[key], v), auction_percentile(hist[key], v)
                vf = auction_dealer_verdict if key == "dealer" else auction_verdict
                v3, vl = vf(p3), vf(pl)
                row[label + " 3년"], row[label + " 장기"] = p3, pl
                row[label + " 판정"] = v3 if v3 == vl else f"{v3} (장기 {vl})"
                pcts[key] = (v, p3, pl)
            row["직접(%)"] = last["direct"]
            summary.append(row)
            notes.append((term, last, pcts))
        sdf = pd.DataFrame(summary)

        AUC_WEAK_C, AUC_STRONG_C = "#1c7ed6", "#e03131"

        def _verdict_style(v):
            if not isinstance(v, str):
                return ""
            if v.startswith(("저조", "높음")):
                return f"color: {AUC_WEAK_C}; font-weight: 700"
            if v.startswith(("강함", "낮음")):
                return f"color: {AUC_STRONG_C}; font-weight: 700"
            return ""

        tip3 = "최근 3년 같은 만기 입찰 중 이번 값보다 낮았던 비율(0~100). 100=3년 중 최고, 0=3년 중 최저"
        tipL = "전체 기간(응찰배율 2000년~, 간접·딜러 2008년 4월~) 같은 만기 입찰 중 이번 값보다 낮았던 비율(0~100)"
        cfg = {}
        for label in PCT_LABELS.values():
            cfg[label + " 3년"] = st.column_config.NumberColumn("3년 위치", help=tip3, format="%.0f")
            cfg[label + " 장기"] = st.column_config.NumberColumn("장기 위치", help=tipL, format="%.0f")
            cfg[label + " 판정"] = st.column_config.TextColumn("판정")
        cfg["응찰배율"] = st.column_config.NumberColumn("응찰배율(배)", format="%.2f")
        cfg["간접입찰(%)"] = st.column_config.NumberColumn("간접입찰(%)", format="%.1f")
        cfg["딜러(%)"] = st.column_config.NumberColumn("딜러(%)", help="낮을수록 실수요가 소화한 입찰(수요 강함)", format="%.1f")
        cfg["직접(%)"] = st.column_config.NumberColumn("직접(%)", format="%.1f")
        cfg["발행액($B)"] = st.column_config.NumberColumn("발행액($B)", format="%.0f")
        cfg["낙찰금리(%)"] = st.column_config.NumberColumn("낙찰금리(%)", format="%.3f")
        order_cols = (["만기", "입찰일", "발행액($B)", "낙찰금리(%)"]
                      + [c for l in PCT_LABELS.values() for c in (l, l + " 3년", l + " 장기", l + " 판정")] + ["직접(%)"])

        st.markdown("**만기별 최신 입찰** — 열 이름에 마우스를 올리면 '3년 위치·장기 위치' 설명이 나옵니다")
        st.dataframe(
            sdf[order_cols].style.map(_verdict_style, subset=[l + " 판정" for l in PCT_LABELS.values()]),
            column_config=cfg, use_container_width=True, hide_index=True,
        )
        st.caption("판정 색: 빨강 = 수요 강함(응찰배율·간접 '강함', 딜러 '낮음'), 파랑 = 수요 약함(응찰배율·간접 '저조', 딜러 '높음'). "
                   "3년/장기 위치는 0~100 백분위(100 = 과거 최고).")

        # ── 만기별 한 줄 해석 ──
        def _pos(p):
            if p is None:
                return "비교 불가"
            return ("비교 기간 중 가장 낮은 수준" if p <= 3 else "낮은 편" if p < 20 else "평범한 수준" if p <= 80
                    else "높은 편" if p < 97 else "비교 기간 중 가장 높은 수준")

        st.markdown("**한눈에 읽기**")
        lines = []
        for term, last, pcts in notes:
            parts = []
            if "btc" in pcts:
                v, p3, pl = pcts["btc"]
                parts.append(f"응찰배율 **{v:.2f}배** — 3년 기준 {_pos(p3)}(위치 {p3:.0f}), 장기 기준 {_pos(pl)}(위치 {pl:.0f})"
                             + (" → 주문이 평소보다 적게 몰렸음" if p3 is not None and p3 < 20 else
                                " → 주문이 평소보다 많이 몰렸음" if p3 is not None and p3 > 80 else ""))
            if "indirect" in pcts:
                v, p3, pl = pcts["indirect"]
                parts.append(f"간접입찰 **{v:.1f}%** — 3년 기준 {_pos(p3)}(위치 {p3:.0f})"
                             + (" → 해외·운용사 등 실수요 낙찰이 적었음" if p3 is not None and p3 < 20 else
                                " → 해외·운용사 등 실수요 낙찰이 많았음" if p3 is not None and p3 > 80 else ""))
            if "dealer" in pcts:
                v, p3, pl = pcts["dealer"]
                parts.append(f"딜러 **{v:.1f}%** — 3년 기준 {_pos(p3)}(위치 {p3:.0f})"
                             + (" → 팔리지 않아 딜러가 떠안은 물량이 거의 없었음(수요 강함)" if p3 is not None and p3 < 20 else
                                " → 팔리지 않아 딜러가 떠안은 물량이 많았음(수요 약함)" if p3 is not None and p3 > 80 else ""))
            lines.append(f"- **{term}** ({last['auction_date']:%m/%d}): " + " / ".join(parts))
        st.markdown("\n".join(lines))

        st.divider()

        # ── 만기별 장기 추이 ──
        c_term, c_per = st.columns([2, 3])
        term_sel = c_term.radio("만기", AUCTION_TERMS, index=AUCTION_TERMS.index("10-Year"),
                                horizontal=True, key="auc_term")
        per_sel = c_per.radio("기간", ["전체", "20년", "10년", "5년", "3년", "1년"], index=0,
                              horizontal=True, key="auc_period")
        d = auc[auc["security_term"] == term_sel]
        if per_sel != "전체":
            d = d[d["auction_date"] >= d["auction_date"].max() - pd.DateOffset(years=int(per_sel[:-1]))]

        fig_a = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.07,
                              subplot_titles=("응찰배율 (배) — 높을수록 수요 강함", "간접입찰 비중 (%) — 높을수록 실수요 많음",
                                              "프라이머리딜러 비중 (%) — 낮을수록 수요 강함"))
        for r, (key, color) in enumerate([("btc", "#1f77b4"), ("indirect", "#2ca02c"), ("dealer", "#9467bd")], start=1):
            dd = d.dropna(subset=[key])
            fig_a.add_trace(go.Scatter(x=dd["auction_date"], y=dd[key], mode="markers", name="개별 입찰",
                                       marker=dict(size=5, color=color, opacity=0.45), showlegend=(r == 1),
                                       hovertemplate="%{x|%Y-%m-%d}: %{y:.2f}<extra></extra>"), row=r, col=1)
            fig_a.add_trace(go.Scatter(x=dd["auction_date"], y=dd[key].rolling(8, min_periods=1).mean(),
                                       mode="lines", line=dict(color="#e8590c", width=2), name="8회 이동평균",
                                       showlegend=(r == 1), hoverinfo="skip"), row=r, col=1)
        fig_a.update_layout(height=780, margin=dict(l=20, r=20, t=40, b=20),
                            legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="right", x=1))
        st.plotly_chart(fig_a, use_container_width=True, config={"scrollZoom": False})
        st.caption("점 = 개별 입찰, 주황선 = 최근 8회 이동평균. 간접입찰·딜러 비중은 2008년 4월 이전 데이터가 없어 그 이전 구간은 비어 있습니다.")

        with st.expander(f"{term_sel} 최근 입찰 20건 보기"):
            recent = auc[auc["security_term"] == term_sel].tail(20).iloc[::-1]
            show = pd.DataFrame({
                "입찰일": recent["auction_date"].dt.strftime("%Y-%m-%d"),
                "재발행": recent["reopening"].map({"Yes": "Y", "No": ""}).fillna(""),
                "발행액($B)": recent["offering_amt"] / 1e9, "낙찰금리(%)": recent["high_yield"],
                "응찰배율": recent["btc"], "간접(%)": recent["indirect"],
                "직접(%)": recent["direct"], "딜러(%)": recent["dealer"]})
            st.dataframe(show.style.format({"발행액($B)": "{:.0f}", "낙찰금리(%)": "{:.3f}", "응찰배율": "{:.2f}",
                                            "간접(%)": "{:.1f}", "직접(%)": "{:.1f}", "딜러(%)": "{:.1f}"}, na_rep="-"),
                         use_container_width=True, hide_index=True)


# ==========================================
with tab13:
    import importlib.util
    _fdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fss_foreign")

    @st.cache_data(ttl=3600)
    def get_fss_foreign_figs(mtime):
        spec = importlib.util.spec_from_file_location("fss_build", os.path.join(_fdir, "build.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        figs, (idx, *_rest, miss) = mod.figs()
        return figs, idx[-1], miss

    figs_f, last_f, miss_f = get_fss_foreign_figs(os.path.getmtime(os.path.join(_fdir, "parsed.json")))
    st.subheader("외국인 증권투자 동향")
    st.caption(f"출처: 금융감독원 월별 「외국인 증권투자 동향」 보도자료(결제기준) · 최신 {last_f}"
               + (f" · 원자료 미확보 월(공란): {', '.join(miss_f)}" if miss_f else ""))
    st.markdown("**붙임1 · 주식**")
    st.plotly_chart(figs_f[0], use_container_width=True, config={"scrollZoom": False})
    st.plotly_chart(figs_f[1], use_container_width=True, config={"scrollZoom": False})
    st.markdown("**붙임2 · 채권**")
    st.plotly_chart(figs_f[2], use_container_width=True, config={"scrollZoom": False})
    st.plotly_chart(figs_f[3], use_container_width=True, config={"scrollZoom": False})


# ==========================================
# [Page 9 리스크 관리 > 풋콜 레이티오] 풋콜 레이티오 (S&P500 / 나스닥)
# 데이터: putcall/data.csv — OCC(옵션청산공사) 일별 거래량, putcall/fetch.py가 매 영업일 갱신
# ==========================================
PC_MARKETS = {
    "S&P 500": {"index": "SPX", "etf": "SPY", "px": "^GSPC", "px_name": "S&P 500"},
    "나스닥(100)": {"index": "NDX", "etf": "QQQ", "px": "^NDX", "px_name": "나스닥 100"},
    "KOSPI200": {"index": "KOSPI200", "etf": None, "px": "^KS200", "px_name": "KOSPI 200"},
}
PC_PERIODS = {"1개월": 31, "3개월": 92, "6개월": 183, "1년": 366, "전체(2년)": 10_000}
_PC_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "putcall", "data.csv")


@st.cache_data(ttl=3600)
def get_putcall_data(mtime):
    df = pd.read_csv(_PC_CSV, parse_dates=["date"])
    df["pc"] = df["put"] / df["call"]
    return df


# KOSPI200 옵션: Page 10과 같은 방식으로 Secrets의 KRX_ID/KRX_PW(pykrx 로그인)를 써서 앱이 직접 집계합니다.
# 앱 서버엔 영구 저장소가 없어 받은 값은 putcall/kospi_cache.csv(재배포 시 초기화)에 누적하고, 빠진 날만 이어서 받습니다.
KOSPI_OPT_PRODS = ("KRDRVOPK2I", "KRDRVOPWKI")   # KOSPI200 옵션(월물), KOSPI200 위클리옵션
KOSPI_PC_DAYS = 180                               # 최초 수집 범위(달력일)
_KOSPI_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "putcall", "kospi_cache.csv")


def _kospi_day_volume(day):
    """하루치 KOSPI200 옵션(월물+위클리) 콜/풋 거래량 합. 반환: (콜, 풋, 진단dict)"""
    from pykrx.website.krx.future.core import 전종목시세
    c = p = 0
    diag = {}
    for prod in KOSPI_OPT_PRODS:
        df = 전종목시세().fetch(day.strftime("%Y%m%d"), prod)
        if df is None or df.empty:
            continue
        name = df["ISU_NM"].astype(str)
        kind = name.str.extract(r"\s([CP])\s")[0]                                           # 이름의 C/P 표기
        kind = kind.fillna(df["ISU_SRT_CD"].astype(str).str[:1].map({"2": "C", "3": "P"}))  # 보조: 단축코드 201/301
        vol = pd.to_numeric(df["ACC_TRDVOL"].astype(str).str.replace(",", "").str.strip()
                            .replace({"-": "0", "": "0"}), errors="coerce").fillna(0)
        c += int(vol[kind == "C"].sum())
        p += int(vol[kind == "P"].sum())
        diag[prod] = {"행 수": len(df), "C/P 인식": int(kind.notna().sum()), "종목명 샘플": name.head(3).tolist()}
    return c, p, diag


def get_kospi_pc(pc_all):
    """누락된 영업일만 KRX에서 받아 캐시에 누적한 뒤 (DataFrame[call,put,pc], 안내문) 반환. 세션당 1회만 수집."""
    empty = pd.DataFrame(columns=["call", "put", "pc"])
    if not PYKRX_AVAILABLE:
        return empty, f"pykrx 임포트 실패: {PYKRX_IMPORT_ERROR}"
    if not KRX_LOGIN_CONFIGURED:
        return empty, KRX_LOGIN_HELP
    try:
        cache = pd.read_csv(_KOSPI_CACHE, parse_dates=["date"]) if os.path.exists(_KOSPI_CACHE) \
            else pd.DataFrame(columns=["date", "call", "put"])
    except Exception:
        cache = pd.DataFrame(columns=["date", "call", "put"])
    if not st.session_state.get("pc_kospi_done"):
        today = pd.Timestamp(datetime.date.today())
        have = set(pd.to_datetime(cache["date"]).dt.normalize())
        missing = [d for d in pd.bdate_range(today - pd.Timedelta(days=KOSPI_PC_DAYS), today) if d not in have]
        rows, got_any = [], False
        if missing:
            bar = st.progress(0.0, text=f"KRX에서 KOSPI200 옵션 거래량 수집 중… (0/{len(missing)}일)")
            for i, d in enumerate(reversed(missing)):          # 최신일부터 거꾸로 — 중간에 끊겨도 최근 값부터 확보
                try:
                    c, p, diag = _kospi_day_volume(d)
                    if diag:
                        st.session_state["pc_kospi_diag"] = diag
                except Exception as e:
                    c = p = 0
                    st.session_state["pc_kospi_err"] = f"{type(e).__name__}: {e}"
                if c + p > 0:
                    got_any = True
                    rows.append({"date": d, "call": c, "put": p})
                elif d < today - pd.Timedelta(days=3):          # 오래된 빈 날 = 휴장일로 기록 (아래에서 로그인 실패 시엔 저장 안 함)
                    rows.append({"date": d, "call": 0, "put": 0})
                bar.progress((i + 1) / len(missing), text=f"KRX에서 KOSPI200 옵션 거래량 수집 중… ({i + 1}/{len(missing)}일)")
            bar.empty()
            if got_any:    # 한 건도 못 받았다면 로그인 실패일 수 있으니 휴장일 기록으로 캐시를 오염시키지 않음
                cache = pd.concat([cache, pd.DataFrame(rows)]).drop_duplicates("date", keep="last").sort_values("date")
                try:
                    cache.to_csv(_KOSPI_CACHE, index=False)
                except Exception:
                    pass
        st.session_state["pc_kospi_done"] = True
    use = cache[(cache["call"] > 0) & (cache["put"] > 0)].copy()
    saved = pc_all[pc_all["symbol"] == "KOSPI200"][["date", "call", "put"]]
    use = pd.concat([use, saved]).drop_duplicates("date", keep="last").sort_values("date")
    if use.empty:
        err = st.session_state.get("pc_kospi_err")
        return empty, ("KRX에서 옵션 거래량을 받지 못했습니다. " + (f"마지막 오류: {err}" if err else
                       "로그인 실패(KRX_ID/KRX_PW 확인) 또는 응답 형식 변경일 수 있습니다."))
    use["pc"] = use["put"] / use["call"]
    return use.set_index("date"), ""


with sub_pc:       # Page 9 리스크 관리 > 풋콜 레이티오
    st.subheader("풋콜 레이티오 (Put/Call Ratio)")
    if not os.path.exists(_PC_CSV):
        st.warning("putcall/data.csv 가 없습니다. `python putcall/fetch.py` 로 먼저 데이터를 받아주세요.")
    else:
        pc_all = get_putcall_data(os.path.getmtime(_PC_CSV))
        c1, c2, c3 = st.columns([1, 1, 2])
        mk = c1.radio("시장", list(PC_MARKETS), horizontal=True, key="pc_mk")
        cfg = PC_MARKETS[mk]
        kind = c2.radio("옵션 종류", ["지수옵션", "ETF옵션"], horizontal=True, key="pc_kind") if cfg["etf"] else "지수옵션"
        per = c3.radio("기간", list(PC_PERIODS), index=3, horizontal=True, key="pc_per")
        sym = cfg["index"] if kind == "지수옵션" else cfg["etf"]
        kospi_msg = ""
        if sym == "KOSPI200":
            d, kospi_msg = get_kospi_pc(pc_all)
        else:
            d = pc_all[pc_all["symbol"] == sym].sort_values("date").set_index("date")
        if d.empty:
            st.info(kospi_msg or f"{mk} 풋콜 데이터가 아직 없습니다.")
        else:
            span_days = (d.index.max() - d.index.min()).days
            SP = "2년" if span_days > 600 else f"{max(1, round(span_days / 30))}개월"   # 데이터 길이에 맞춘 표기
            d["ma5"] = d["pc"].rolling(5).mean()
            d["ma20"] = d["pc"].rolling(20).mean()
            view = d[d.index >= d.index.max() - pd.Timedelta(days=PC_PERIODS[per])]
            show_px = st.checkbox(f"{cfg['px_name']} 지수 겹쳐보기 (우측 축)", value=True, key="pc_px")

            fig = make_subplots(specs=[[{"secondary_y": True}]])
            if show_px:
                px_s = get_single_index_close(cfg["px"], (view.index.min() - pd.Timedelta(days=5)).strftime("%Y-%m-%d"))
                px_s = px_s[(px_s.index >= view.index.min()) & (px_s.index <= view.index.max())]
                fig.add_trace(go.Scatter(x=px_s.index, y=px_s.values, name=cfg["px_name"], line=dict(color="#b0b7c3", width=1.5),
                                         hovertemplate="%{y:,.0f}<extra>" + cfg["px_name"] + "</extra>"), secondary_y=True)
            mean_all, std_all = d["pc"].mean(), d["pc"].std()
            fig.add_hrect(y0=mean_all - std_all, y1=mean_all + std_all, fillcolor="#2a9d8f", opacity=0.07, line_width=0)
            fig.add_hline(y=mean_all, line=dict(color="#2a9d8f", width=1, dash="dot"),
                          annotation_text=f"{SP} 평균 {mean_all:.2f}", annotation_position="top left")
            fig.add_trace(go.Scatter(x=view.index, y=view["pc"], name="일별", mode="lines", line=dict(color="#9ab6d8", width=1),
                                     hovertemplate="%{y:.2f}<extra>일별</extra>"), secondary_y=False)
            fig.add_trace(go.Scatter(x=view.index, y=view["ma5"], name="5일 평균", line=dict(color="#1f3a5f", width=2),
                                     hovertemplate="%{y:.2f}<extra>5일 평균</extra>"), secondary_y=False)
            fig.add_trace(go.Scatter(x=view.index, y=view["ma20"], name="20일 평균", line=dict(color="#e76f51", width=2.5),
                                     hovertemplate="%{y:.2f}<extra>20일 평균</extra>"), secondary_y=False)
            fig.update_yaxes(title_text="풋/콜 비율", secondary_y=False)
            fig.update_yaxes(title_text=cfg["px_name"], secondary_y=True, showgrid=False)
            fig.update_layout(height=520, hovermode="x unified", margin=dict(l=20, r=20, t=40, b=20),
                              title=f"{mk} · {sym} 옵션 풋/콜 비율 ({kind})",
                              legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1))
            st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": False})
            st.caption(f"출처: OCC(옵션청산공사)·KRX 일별 거래량 · 풋/콜 = 풋 거래량 ÷ 콜 거래량 · 최신 {d.index.max():%Y-%m-%d} · "
                       f"음영 = {SP} 평균 ±1표준편차")

            # --- 수치 요약 + 해석 -------------------------------------------------
            last = d.iloc[-1]
            pct = (d["pc"] < last["pc"]).mean() * 100
            pct20 = (d["ma20"].dropna() < last["ma20"]).mean() * 100
            z = (last["pc"] - mean_all) / std_all
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("최근 일별", f"{last['pc']:.2f}", f"{last['pc'] - d['pc'].iloc[-2]:+.2f} (전일비)")
            m2.metric("5일 평균", f"{last['ma5']:.2f}")
            m3.metric("20일 평균", f"{last['ma20']:.2f}")
            m4.metric(f"{SP} 내 백분위(일별)", f"{pct:.0f}%", help=f"100%에 가까울수록 최근 {SP} 중 풋이 가장 쏠린 날")
            m5.metric("z-점수", f"{z:+.1f}σ", help=f"{SP} 평균 대비 표준편차 몇 배 떨어져 있는지")

            if pct20 >= 80:
                tone = "🔴 풋 쏠림(헤지·경계 심리 강함)"
                msg = ("최근 20일 평균이 2년 분포 상위권입니다. 하락 대비 수요가 많다는 뜻이라 시장이 불안한 국면에서 나타납니다. "
                       "다만 극단적일수록 비관이 과도해 반등으로 이어지는 '역발상' 해석도 있어, 방향 판단보다는 심리 온도계로 쓰시길 권합니다.")
            elif pct20 <= 20:
                tone = "🟢 콜 우위(낙관·추종 매수 강함)"
                msg = "최근 20일 평균이 2년 분포 하위권입니다. 상승 베팅이 많은 낙관 국면이며, 지나치게 낮아지면 과열 신호로 읽기도 합니다."
            else:
                tone = "⚪ 중립 구간"
                msg = "최근 20일 평균이 2년 분포 중간대에 있어 뚜렷한 쏠림이 없습니다."
            msg = msg.replace("2년", SP)
            st.info(f"**현재 해석 — {tone}**\n\n{msg}\n\n"
                    f"• 최근 일별 {last['pc']:.2f}는 {SP} 평균 {mean_all:.2f} 대비 {z:+.1f}σ, 20일 평균은 {SP} 분포의 {pct20:.0f}% 지점입니다.")

            with st.expander("📖 풋콜 레이티오, 이렇게 읽으세요"):
                st.markdown("""
    - **정의**: 하루 동안 거래된 풋옵션 수 ÷ 콜옵션 수. **1보다 크면 풋(하락 베팅·헤지)이, 작으면 콜(상승 베팅)이 더 많이 거래**됐다는 뜻입니다.
    - **절대 수준보다 '평소 대비'가 중요합니다.** 지수옵션(SPX·NDX)은 기관이 포트폴리오 헤지로 풋을 상시 사기 때문에 평소에도 1 안팎 이상이 정상이고, 개별종목 위주의 주식옵션은 0.6~0.8 수준입니다. 그래서 위 해석은 **이 지수의 수집된 기간(S&P·나스닥은 2년, KOSPI200은 약 6개월) 분포**와 비교해 만듭니다.
    - **지수옵션 vs ETF옵션**: 지수옵션은 기관 헤지 성격이, ETF옵션(SPY·QQQ)은 개인·단기 매매 성격이 상대적으로 강합니다. 두 값이 엇갈리면 '기관은 방어, 개인은 공격' 같은 온도차로 해석할 수 있습니다.
    - **일별 vs 이동평균**: 일별 값은 만기일·이벤트 헤지 거래로 튀는 날이 많아 5일·20일 평균 추세를 함께 보세요.
    - **한계**: 거래량 기준 심리지표라 **단독 매매 신호로는 약합니다.** 지수 급락 직후 풋 쏠림, 상승장 말기 콜 쏠림처럼 '극단값 이후 되돌림' 경향이 참고 정도로만 관찰됩니다.
    - **데이터 범위**: S&P500·나스닥은 OCC(옵션청산공사)가 최근 2년치만 제공해 그 이전 이력이 없고, 매 영업일 누적 저장합니다. 거래량은 모든 거래소·계좌유형(고객/회사/시장조성자) 합산입니다.
    - **KOSPI200**: KRX 전종목 시세에서 월물·위클리 옵션의 콜/풋 거래량을 앱이 직접 합산합니다(최근 약 6개월, 앱 서버에 누적). 처음 선택할 때만 몇 분 걸립니다.
                """)
            if sym == "KOSPI200" and st.session_state.get("pc_kospi_diag"):
                with st.expander("🔧 KOSPI200 콜/풋 인식 진단 (종목명 형식 확인용)"):
                    st.json(st.session_state["pc_kospi_diag"])
            with st.expander(f"{sym} 최근 20거래일 데이터"):
                t = d.tail(20).iloc[::-1]
                st.dataframe(pd.DataFrame({"일자": t.index.strftime("%Y-%m-%d"), "풋 거래량": t["put"], "콜 거래량": t["call"],
                                           "풋/콜": t["pc"], "5일 평균": t["ma5"], "20일 평균": t["ma20"]})
                             .style.format({"풋 거래량": "{:,.0f}", "콜 거래량": "{:,.0f}", "풋/콜": "{:.2f}",
                                            "5일 평균": "{:.2f}", "20일 평균": "{:.2f}"}, na_rep="-"),
                             use_container_width=True, hide_index=True)


# ==========================================
# [Page 9 리스크 관리 > 예탁금·신용잔고] 금융투자협회 FreeSIS 증시자금추이·신용공여잔고 (1999~, 일별, 로그인 불필요)
# ==========================================
FREESIS_URL = "https://freesis.kofia.or.kr/meta/getMetaDataList.do"
# OBJ_NM → {응답 열: 이름}. 단위 백만원(비중만 %).
FREESIS_TABLES = {
    "STATSCU0100000060BO": {"TMPV2": "예탁금", "TMPV5": "미수금", "TMPV6": "반대매매", "TMPV7": "반대매매비중"},
    "STATSCU0100000070BO": {"TMPV2": "신용_전체", "TMPV3": "신용_코스피", "TMPV4": "신용_코스닥"},
    "STATSCU0100000020BO": {"TMPV5": "시총_코스피"},   # 유가증권시장 동향(지수·거래대금·시가총액)
    "STATSCU0100000030BO": {"TMPV5": "시총_코스닥"},
}
CREDIT_MARKETS = {"코스피": ("신용_코스피", "시총_코스피", "^KS11"), "코스닥": ("신용_코스닥", "시총_코스닥", "^KQ11")}
CREDIT_DROP_WIN = 20       # 신용 감소율 계산 창(거래일)
MARGIN_SPIKE_X = 2.5       # 반대매매가 직전 250일 중앙값의 몇 배 이상이면 '급증' (2008·2011·2015·2018·2020 등 포착)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def get_credit_deposit(tables=tuple(FREESIS_TABLES)):
    """일자 인덱스 DataFrame — 금액 열은 조원, 반대매매는 억원, 반대매매비중 %. 0은 미집계로 보고 NaN.
    tables 인자는 캐시 키용 — FREESIS_TABLES에 표를 추가하면 옛 캐시 대신 새로 받음."""
    parts = []
    for obj in tables:
        cols = FREESIS_TABLES[obj]
        body = {"dmSearch": {"tmpV40": "1000000", "tmpV41": "1", "tmpV1": "D", "tmpV45": "19990101",
                             "tmpV46": datetime.date.today().strftime("%Y%m%d"), "OBJ_NM": obj}}
        for _try in range(3):   # FreeSIS가 가끔 연결을 끊어(reset) 짧게 쉬고 다시 시도
            try:
                r = requests.post(FREESIS_URL, json=body, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
                r.raise_for_status()
                break
            except requests.RequestException:
                if _try == 2:
                    raise
                time.sleep(1.5 * (_try + 1))
        df = pd.DataFrame(r.json()["ds1"])
        df.index = pd.to_datetime(df.pop("TMPV1"))
        parts.append(df[list(cols)].rename(columns=cols).astype(float))
    df = pd.concat(parts, axis=1).sort_index().replace(0, float("nan"))
    money = [c for c in df.columns if c not in ("반대매매", "반대매매비중")]
    df[money] = df[money] / 1e6           # 백만원 → 조원
    df["반대매매"] = df["반대매매"] / 100   # 백만원 → 억원
    return df


def pct_rank(s):
    """마지막 값이 기간 내에서 몇 % 위치인지 (0 = 기간 최저, 100 = 최고)."""
    s = s.dropna()
    return float((s < s.iloc[-1]).mean() * 100) if len(s) else float("nan")


with sub_credit:   # Page 9 리스크 관리 > 예탁금·신용잔고
    st.subheader("💳 지수 vs 투자자예탁금 · 신용융자 잔고")
    st.caption("신용 잔고 '수준'은 주가×레버리지라 지수와 같이 움직이는 동행지표입니다. 그래서 두 가지로 걸러 봅니다. "
               "① 신용÷시가총액 = 지수 효과를 뺀 순수 레버리지 수준(높을수록 같은 충격에 낙폭이 커짐 → 리스크 크기 판단). "
               "② 신용 20일 급감 + 반대매매 급증 = 강제청산(투매) 국면 → 매도 압력 소진 확인(예측이 아니라 동시·후행 확인 신호).")
    k1, k2, k3, k4 = st.columns([3, 1, 2, 1.3])
    cr_per = k1.radio("기간", ["1년", "3년", "5년", "10년", "20년", "Max"], index=2, horizontal=True, key="cr_per")
    cr_log = k2.radio("지수 축", ["선형", "로그"], horizontal=True, key="cr_log") == "로그"
    cr_show = k3.multiselect("보조축(조원)", ["신용융자", "예탁금"], default=["신용융자", "예탁금"], key="cr_show")
    cr_th = k4.number_input(f"청산 신호: 신용 {CREDIT_DROP_WIN}일 변화율 ≤ (%)", -50.0, -1.0, -15.0, 1.0, key="cr_th",
                            help="-15%는 1999년 이후 2008·2011·2015·2018·2020·2022 같은 큰 하락 국면만 잡는 수준. -10%로 낮추면 더 자주 뜹니다.")
    try:
        cd_all = get_credit_deposit(tuple(FREESIS_TABLES))
    except Exception as e:
        st.error(f"금융투자협회 FreeSIS 조회 실패: {e}")
        cd_all = None
    if cd_all is not None:
        cr_start = pd.Timestamp(get_start_date(cr_per))
        cd = cd_all[cd_all.index >= cr_start]
        st.caption(f"최근 집계일 {cd_all.index.max():%Y-%m-%d} (FreeSIS는 보통 1~2영업일 늦게 반영)")
        for mkt, (ccol, capcol, ytk) in CREDIT_MARKETS.items():
            px_s = get_single_index_close(ytk, (cr_start - pd.Timedelta(days=7)).strftime("%Y-%m-%d"))
            px_s = px_s[px_s.index >= cr_start]
            # 20일 변화율은 기간 시작 전 데이터로 미리 계산해야 첫 20일이 비지 않음
            drop_all = cd_all[ccol].dropna().pct_change(CREDIT_DROP_WIN, fill_method=None) * 100
            m = pd.DataFrame({"지수": px_s, "신용융자": cd[ccol], "예탁금": cd["예탁금"], "시총": cd[capcol]}).dropna(subset=["신용융자"])
            m["지수"] = m["지수"].ffill()
            m["신용/예탁금"] = m["신용융자"] / m["예탁금"] * 100
            m["신용/시총"] = m["신용융자"] / m["시총"] * 100
            m["신용 20일"] = drop_all.reindex(m.index)
            m = m.dropna(subset=["지수"])
            if m.empty:
                st.warning(f"{mkt}: 선택한 기간에 데이터가 없습니다.")
                continue
            sig = m[m["신용 20일"] <= cr_th]
            st.markdown(f"#### {mkt}")
            fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.56, 0.22, 0.22], vertical_spacing=0.04,
                                specs=[[{"secondary_y": True}], [{}], [{}]])
            fig.add_scatter(x=m.index, y=m["지수"], name=mkt, line=dict(color="#374151", width=1.6),
                            hovertemplate="%{y:,.2f}<extra>" + mkt + "</extra>", row=1, col=1)
            for name, color in (("신용융자", "#e63946"), ("예탁금", "#2a9d8f")):
                if name in cr_show:
                    fig.add_scatter(x=m.index, y=m[name], name=f"{name}(조원, 우)", line=dict(color=color, width=1.4),
                                    hovertemplate="%{y:,.2f}조<extra>" + name + "</extra>", secondary_y=True, row=1, col=1)
            fig.add_scatter(x=sig.index, y=sig["지수"], mode="markers", name=f"청산 신호(신용 {CREDIT_DROP_WIN}일 ≤ {cr_th:.0f}%)",
                            marker=dict(color="#d62828", size=6, symbol="triangle-up"),
                            hovertemplate="%{y:,.2f}<extra>청산 신호</extra>", row=1, col=1)
            r = m["신용/시총"]
            fig.add_scatter(x=m.index, y=r, name="신용/시총(%)", line=dict(color="#8e6cc7", width=1.3), showlegend=False,
                            hovertemplate="%{y:.2f}%<extra>신용/시총</extra>", row=2, col=1)
            for q in (0.9, 0.1):   # 기간 상·하위 10% 선 — 레버리지 과열/바닥권 눈금
                fig.add_hline(y=r.quantile(q), line=dict(color="#9aa3af", dash="dot", width=1), row=2, col=1,
                              annotation_text=f"{'상위' if q > 0.5 else '하위'} 10% {r.quantile(q):.2f}%",
                              annotation_position="top left", annotation_font_size=10)
            dch = m["신용 20일"]
            fig.add_bar(x=m.index, y=dch, name=f"신용 {CREDIT_DROP_WIN}일 변화율", showlegend=False,
                        marker_color=["#d62828" if v <= cr_th else "#c9ced6" for v in dch.fillna(0)],
                        hovertemplate="%{y:+.1f}%<extra>신용 " + f"{CREDIT_DROP_WIN}일</extra>", row=3, col=1)
            fig.add_hline(y=cr_th, line=dict(color="#d62828", dash="dot", width=1), row=3, col=1)
            fig.update_yaxes(type="log" if cr_log else "linear", tickformat=",.0f", title_text=mkt, row=1, col=1, secondary_y=False)
            fig.update_yaxes(showgrid=False, tickformat=",.0f", title_text="조원", row=1, col=1, secondary_y=True)
            fig.update_yaxes(title_text="신용/시총 %", row=2, col=1)
            fig.update_yaxes(title_text=f"신용 {CREDIT_DROP_WIN}일 %", row=3, col=1)
            apply_title_and_legend(fig, f"{mkt} {m['지수'].iloc[-1]:,.2f} · 신용 {m['신용융자'].iloc[-1]:,.2f}조 · "
                                        f"신용/시총 {r.iloc[-1]:.2f}% · {CREDIT_DROP_WIN}일 {dch.iloc[-1]:+.1f}% "
                                        f"({'로그' if cr_log else '선형'}축)", height=680)
            fig.update_layout(hovermode="x unified", bargap=0)
            fig.update_xaxes(range=[m.index.min(), m.index.max() + pd.Timedelta(days=3)])   # 막대 폭 때문에 축이 다음 해로 늘어나는 것 방지
            st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": False}, key=f"credit_{mkt}")

            rows = ("신용융자", "예탁금", "신용/예탁금", "신용/시총")
            chg = m[["지수", *rows]].pct_change(20, fill_method=None)   # 20거래일 변화율 상관 — 수준 상관은 둘 다 우상향이면 착시가 큼
            st.dataframe(pd.DataFrame({
                "현재": [m[c].iloc[-1] for c in rows],
                "기간 최저": [m[c].min() for c in rows],
                "기간 최고": [m[c].max() for c in rows],
                "기간 내 위치(%)": [pct_rank(m[c]) for c in rows],
                "지수와 상관(수준)": [m["지수"].corr(m[c]) for c in rows],
                "지수와 상관(20일 변화율)": [chg["지수"].corr(chg[c]) for c in rows],
            }, index=["신용융자(조원)", "예탁금(조원)", "신용/예탁금(%)", "신용/시총(%)"]).style.format("{:,.2f}"),
                use_container_width=True)
            if not sig.empty:
                st.caption(f"기간 중 청산 신호 {len(sig)}일 · 최근 {sig.index[-1]:%Y-%m-%d}")

        st.markdown("#### 반대매매 · 위탁매매 미수금 (코스피+코스닥 합산)")
        med = cd_all["반대매매"].rolling(250, min_periods=60).median().reindex(cd.index)   # 기간 전 데이터로 기준선 계산
        spike = cd["반대매매"] >= med * MARGIN_SPIKE_X
        fig_r = make_subplots(specs=[[{"secondary_y": True}]])
        fig_r.add_bar(x=cd.index, y=cd["반대매매"], name=f"반대매매(억원, 진한색 = 250일 중앙값 ×{MARGIN_SPIKE_X} 이상 급증)",
                      marker_color=["#d62828" if s else "#f1a7ad" for s in spike],
                      hovertemplate="%{y:,.0f}억<extra>반대매매</extra>")
        fig_r.add_scatter(x=cd.index, y=med * MARGIN_SPIKE_X, name="급증 기준선", line=dict(color="#d62828", width=1, dash="dot"),
                          hovertemplate="%{y:,.0f}억<extra>급증 기준</extra>")
        fig_r.add_scatter(x=cd.index, y=cd["반대매매비중"], name="미수금 대비 반대매매 비중(%, 우)",
                          line=dict(color="#374151", width=1.2), hovertemplate="%{y:.1f}%<extra>비중</extra>", secondary_y=True)
        fig_r.update_yaxes(title_text="억원", tickformat=",", secondary_y=False)
        fig_r.update_yaxes(title_text="%", showgrid=False, secondary_y=True)
        apply_title_and_legend(fig_r, f"반대매매 {cd['반대매매'].iloc[-1]:,.0f}억 · 비중 {cd['반대매매비중'].iloc[-1]:.1f}% · "
                                      f"기간 중 급증 {int(spike.sum())}일", height=360)
        fig_r.update_layout(hovermode="x unified")
        st.plotly_chart(fig_r, use_container_width=True, config={"scrollZoom": False}, key="credit_margin_call")
        st.caption("출처: 금융투자협회 FreeSIS(증시자금추이·신용공여잔고·유가증권/코스닥시장 동향의 시가총액) · 지수는 Yahoo Finance · 예탁금은 시장 구분 없는 전체 값이라 "
                   "신용/예탁금 비율은 '해당 시장 신용융자 ÷ 전체 예탁금' · 기간 내 위치 = 기간 중 현재값보다 낮았던 날의 비율 · 6시간 캐시")


# ==========================================
# [Page 15] 미·일·한 국채 10년 금리 & 환헤지 타당성
# 헤지비용 ≈ (투자대상국 단기 정책금리 − 투자자 본국 정책금리). 실제 스왑포인트·CRS 베이시스와는 차이가 있는 근사치.
# ==========================================
JGB_CSV = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv"


@st.cache_data(ttl=3600)
def get_10y_yields(years: int = 3):
    """미(yfinance ^TNX)·일(재무성 CSV)·한(네이버 금융 국고채10년) 10년물 일별 금리. 반환: (DataFrame, 오류 dict)"""
    start = pd.Timestamp.today().normalize() - pd.DateOffset(years=years)
    cols, errs = {}, {}
    try:
        d = yf.download("^TNX", start=start, progress=False)["Close"]
        cols["미국"] = d.iloc[:, 0] if isinstance(d, pd.DataFrame) else d
    except Exception as e:
        errs["미국"] = str(e)
    try:
        r = requests.get(JGB_CSV, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        j = pd.read_csv(io.StringIO(r.text), skiprows=1)
        j["Date"] = pd.to_datetime(j["Date"], errors="coerce")
        j["10Y"] = pd.to_numeric(j["10Y"], errors="coerce")
        j = j.dropna(subset=["Date", "10Y"]).set_index("Date")["10Y"]
        cols["일본"] = j[j.index >= start]
    except Exception as e:
        errs["일본"] = str(e)
    # 한국 10년물: Streamlit Cloud에서는 ecos.bok.or.kr 접속이 막히는 경우가 있어 네이버 금융 API를 사용
    try:
        rows, page = [], 1
        while page <= 30:
            r = requests.get("https://m.stock.naver.com/front-api/marketIndex/prices",
                             params={"category": "bond", "reutersCode": "KR10YT=RR", "page": page, "pageSize": 60},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            res = r.json().get("result") or []
            if not res:
                break
            rows += [(x["localTradedAt"][:10], float(x["closePrice"])) for x in res]
            if pd.Timestamp(res[-1]["localTradedAt"][:10]) < start:
                break
            page += 1
        k = pd.Series({pd.Timestamp(d): v for d, v in rows}).sort_index()
        if k.empty:
            raise ValueError("응답이 비어 있음")
        cols["한국"] = k[k.index >= start]
    except Exception as e:
        errs["한국"] = f"{type(e).__name__}: {e}"
    return pd.DataFrame(cols).sort_index().ffill(), errs


@st.cache_data(ttl=86400)
def get_bok_base_rate():
    today = datetime.date.today()
    df, _ = get_ecos_series("722Y001", "M", (today - datetime.timedelta(days=120)).strftime("%Y%m"), today.strftime("%Y%m"), "0101000")
    return float(df["DATA_VALUE"].dropna().iloc[-1]) if not df.empty else None


with tab15:
    st.subheader("🛡️ 미·일·한 기준금리 · 국채 10년 비교와 환헤지 타당성")
    ydf, yerrs = get_10y_yields()
    for k, v in yerrs.items():
        st.warning(f"{k} 10년물 자동 조회 실패 — 아래 입력칸에 직접 입력하세요. ({v})")
    last10 = {k: float(ydf[k].dropna().iloc[-1]) for k in ydf.columns} if not ydf.empty else {}
    bok_auto = get_bok_base_rate()

    st.markdown("**① 금리 입력** (10년물은 자동 조회, 기준금리는 최신 값으로 직접 확인·수정)")
    c = st.columns(6)
    fed_lo = c[0].number_input("美 기준금리 하단(%)", value=3.50, step=0.25, key="hg_fed_lo")
    fed_hi = c[1].number_input("美 기준금리 상단(%)", value=3.75, step=0.25, key="hg_fed_hi")
    boj = c[2].number_input("日 기준금리(%)", value=0.75, step=0.25, key="hg_boj")
    bok = c[3].number_input("韓 기준금리(%)" + (" · ECOS" if bok_auto else ""), value=bok_auto if bok_auto is not None else 2.50, step=0.25, key="hg_bok")
    y_us = c[4].number_input("美 10Y(%)", value=round(last10.get("미국", 4.5), 3), step=0.01, key="hg_y_us")
    y_jp = c[5].number_input("日 10Y(%)", value=round(last10.get("일본", 3.0), 3), step=0.01, key="hg_y_jp")
    y_kr = st.number_input("韓 10Y(%)", value=round(last10.get("한국", 3.5), 3), step=0.01, key="hg_y_kr")
    pol = {"미국": (fed_lo + fed_hi) / 2, "일본": boj, "한국": bok}
    y10 = {"미국": y_us, "일본": y_jp, "한국": y_kr}

    # 투자자(본국) × 투자대상 매트릭스: 헤지수익률 = 대상국 10Y − (대상국 정책금리 − 본국 정책금리)
    rows = []
    for home in ["한국", "일본", "미국"]:
        for tgt in ["미국", "일본", "한국"]:
            if home == tgt:
                continue
            cost = pol[tgt] - pol[home]
            hedged = y10[tgt] - cost
            diff = hedged - y10[home]
            rows.append({"투자자": f"{home} 투자자", "투자대상": f"{tgt}국채 10Y", "표면금리(%)": y10[tgt],
                         "헤지비용(%p)": cost, "헤지 후(%)": hedged, "본국 10Y(%)": y10[home], "본국채 대비(%p)": diff,
                         "판정": "🟢 헤지 투자 유리" if diff > 0.3 else "🔴 본국채가 유리" if diff < -0.3 else "⚪ 비슷"})
    mdf = pd.DataFrame(rows)

    st.markdown("**② 환헤지 후 수익률 비교** — 헤지 후 = 10Y − (대상국 정책금리 − 본국 정책금리)")
    st.dataframe(mdf.style.format({"표면금리(%)": "{:.2f}", "헤지비용(%p)": "{:+.2f}", "헤지 후(%)": "{:.2f}",
                                  "본국 10Y(%)": "{:.2f}", "본국채 대비(%p)": "{:+.2f}"}),
                 use_container_width=True, hide_index=True)

    ex = mdf[mdf["투자자"] == "한국 투자자"]
    jp_k = ex[ex["투자대상"].str.startswith("일본")].iloc[0]
    us_k = ex[ex["투자대상"].str.startswith("미국")].iloc[0]
    us_j = mdf[(mdf["투자자"] == "일본 투자자") & mdf["투자대상"].str.startswith("미국")].iloc[0]
    jp_kr = mdf[(mdf["투자자"] == "일본 투자자") & mdf["투자대상"].str.startswith("한국")].iloc[0]
    st.info(
        f"**일본 투자자 → 韓국채** — 韓 10Y {y_kr:.2f}% − 헤지비용 {jp_kr['헤지비용(%p)']:.2f}%p(韓 {bok:.2f}% − 日 {boj:.2f}%) = "
        f"{jp_kr['헤지 후(%)']:.2f}% vs 日 10Y {y_jp:.2f}% ({jp_kr['본국채 대비(%p)']:+.2f}%p) → {jp_kr['판정']}. "
        f"헤지 없이 사면(환노출) {y_kr:.2f}%를 그대로 받지만 원화가 엔화 대비 약세가 되면 환차손, 강세가 되면 이자+환차익 이중 이득입니다.\n\n"
        f"**일본 투자자 관점** — 美 10Y {y_us:.2f}% 에서 헤지비용 {us_j['헤지비용(%p)']:.2f}%p를 빼면 {us_j['헤지 후(%)']:.2f}% 로, "
        f"日 10Y {y_jp:.2f}% 대비 {us_j['본국채 대비(%p)']:+.2f}%p → {us_j['판정']}\n\n"
        f"**한국 투자자 관점** — 美국채 헤지 후 {us_k['헤지 후(%)']:.2f}% ({us_k['본국채 대비(%p)']:+.2f}%p vs 韓 10Y), "
        f"日국채 헤지 후 {jp_k['헤지 후(%)']:.2f}% ({jp_k['본국채 대비(%p)']:+.2f}%p vs 韓 10Y)")

    g1, g2 = st.columns(2)
    with g1:
        fig_b = go.Figure()
        names = ["미국", "일본", "한국"]
        fig_b.add_bar(x=names, y=[pol[n] for n in names], name="기준금리", text=[f"{pol[n]:.2f}" for n in names])
        fig_b.add_bar(x=names, y=[y10[n] for n in names], name="국채 10Y", text=[f"{y10[n]:.2f}" for n in names])
        apply_title_and_legend(fig_b, "기준금리 vs 국채 10년 (%)", height=380)
        st.plotly_chart(fig_b, use_container_width=True, config={"scrollZoom": False})
    with g2:
        if not ydf.empty:
            fig_l = go.Figure()
            for n in ydf.columns:
                fig_l.add_scatter(x=ydf.index, y=ydf[n], name=f"{n} 10Y", mode="lines")
            apply_title_and_legend(fig_l, "국채 10년 금리 추이 (최근 3년, %)", height=380)
            st.plotly_chart(fig_l, use_container_width=True, config={"scrollZoom": False})

    with st.expander("📖 해석 및 한계"):
        st.markdown("""
- **헤지비용 ≈ 대상국 정책금리 − 본국 정책금리.** 금리가 높은 통화 자산을 본국 통화로 헤지하면 금리차만큼 수익이 깎입니다(커버드 이자율 평가). 예) 美 상단·하단 평균 3.63% − 日 0.75% ≈ 2.9%p.
- 일본 투자자가 美10Y 4.5%를 헤지하면 약 1.6%로, 헤지 없이 日10Y 3%대를 사는 쪽이 유리해질 수 있습니다(블로그 사례와 동일한 논리).
- 실제 헤지비용은 3개월물 FX스왑포인트·**CRS 베이시스(달러 프리미엄)**, 롤오버 시점 금리 변동에 따라 달라집니다. 이 화면은 **정책금리 기반 개략치**이며 ±0.3%p 이내는 '비슷'으로 표시합니다.
- 헤지를 하지 않으면 환율 변동 위험을 그대로 지므로 위 비교는 '헤지 시' 기준입니다. 韓 10Y는 네이버 금융(국고채 10년), 韓 기준금리는 ECOS(접속 가능할 때)에서 가져옵니다. 日 10Y는 일본 재무성, 美 10Y는 ^TNX(야후) 기준입니다.
        """)

with sub_market:   # Page 11 하위 탭 — 컨테이너는 나중에 채워도 그 자리에 그려짐
    st.subheader("🧭 코스피·코스닥 투자자별 순매수")
    c1, c2, c3 = st.columns([3, 2, 1.4])
    inv_per = c1.radio("기간", list(INV_PERIODS), index=2, horizontal=True, key="inv_per")
    inv_cum_from = c2.radio("누적 기준", ["기간 시작일", "올해 1월 1일"], horizontal=True, key="inv_cum",
                            help="누적 순매수를 어디서부터 더할지. '올해 1월 1일'은 기간이 YTD보다 짧을 때만 의미가 있습니다.")
    inv_log = c3.radio("지수 축", ["선형", "로그"], horizontal=True, key="inv_log",
                       help="로그축은 같은 높이 = 같은 등락률. 3년·5년처럼 지수 수준이 크게 바뀐 기간에 유용합니다.") == "로그"
    inv_sel = st.multiselect("투자자", INV_ALL, default=["개인", "외국인", "기관", "금융투자", "연기금"], key="inv_sel",
                             help="금융투자·연기금은 '기관'에 포함된 세부 항목입니다.")
    today = datetime.date.today()
    inv_start = datetime.date(today.year, 1, 1) if INV_PERIODS[inv_per] is None else today - datetime.timedelta(days=INV_PERIODS[inv_per])
    cum_base = datetime.date(today.year, 1, 1) if inv_cum_from == "올해 1월 1일" and inv_start > datetime.date(today.year, 1, 1) else inv_start
    cum_label = f"{cum_base:%Y-%m-%d}부터"
    inv_res, inv_src = {}, set()

    def _inv_load(name):
        code, _ = INV_MARKETS[name]
        with st.spinner(f"{name} 투자자별 매매동향 수집 중…"):
            raw, src = get_investor_flows(code, cum_base.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d"))
        if raw.empty:
            return None
        inv_src.add(src)
        d = raw[raw.index >= pd.Timestamp(inv_start)]
        return d, raw.cumsum().loc[d.index]

    def _inv_charts(name):
        res = _inv_load(name)
        if res is None:
            st.warning(f"{name} 데이터를 받지 못했습니다. (Daum·네이버 모두 응답 없음)")
            return
        d, cum = inv_res[name] = res
        code, ytk = INV_MARKETS[name]
        sel = [c for c in inv_sel if d[c].notna().any()]
        if not sel:
            st.info("표시할 투자자를 선택해주세요.")
            return
        px_s = get_single_index_close(ytk, (d.index.min() - pd.Timedelta(days=7)).strftime("%Y-%m-%d"))
        render_flow_charts(d, cum, sel, px_s[px_s.index >= d.index.min()], name, key=code, title=name, cum_label=cum_label,
                           px_log=inv_log)

    lc, rc = st.columns(2)
    with lc:
        st.markdown("#### 코스피")
        _inv_charts("코스피")
    with rc:
        st.markdown("#### 코스닥")
        _inv_charts("코스닥")
    st.caption(f"출처: {' / '.join(sorted(inv_src)) or '-'}(한국거래소 집계) · 단위 억원 · 장중에는 당일 값이 잠정치 · "
               "기관 = 금융투자·보험·투신·사모·은행·연기금·기타금융 합계 · 외국인 = 등록 외국인(기타외국인 제외) · "
               "회색선 = 지수 종가(우측 축) · 30분 캐시")

    # --- 지수 기술적 차트 -------------------------------------------------------
    st.divider()
    st.subheader("📐 지수 차트 — 이동평균 · 매물대 · RSI")
    t1, t2, t3 = st.columns([3, 1, 1])
    tech_mas = t1.multiselect("이동평균선", list(TECH_MAS), default=[20, 60, 120], format_func=lambda n: f"{n}일",
                              key="tech_mas")
    tech_vp = t2.checkbox("매물대", value=True, key="tech_vp",
                          help="선택 기간의 거래량을 가격대별로 합산한 가로막대. 점선 = 거래가 가장 많이 쌓인 가격(POC).")
    tech_rsi = t3.checkbox("RSI(14)", value=True, key="tech_rsi", help="70 이상 과매수 · 30 이하 과매도 (Wilder 방식)")
    tl, tr = st.columns(2)
    for col, name in ((tl, "코스피"), (tr, "코스닥")):
        code, ytk = INV_MARKETS[name]
        with col:
            ohlc = get_index_ohlcv(ytk, (inv_start - datetime.timedelta(days=TECH_WARMUP_DAYS)).strftime("%Y-%m-%d"))
            if ohlc.empty:
                st.warning(f"{name} 지수 데이터를 받지 못했습니다.")
            else:
                render_index_tech(ohlc, inv_start, name, code, sorted(tech_mas), inv_log, tech_vp, tech_rsi)
    st.caption("기간·지수 축은 위 수급 차트와 같은 선택을 씁니다 · 출처 Yahoo Finance(^KS11·^KQ11) · "
               "매물대는 일봉 근사(하루 거래량을 (고가+저가+종가)/3 가격대에 배정) · 이평선·RSI는 기간 이전 데이터로 미리 계산")

    # --- 외국인 수급 vs 매크로 -------------------------------------------------
    st.divider()
    st.subheader("🌐 외국인 수급 vs 매크로 (미국채 금리 · 달러/원)")
    m1, m2, m3 = st.columns([2, 2, 3])
    mac_mkt = m1.radio("외국인 순매수", ["코스피", "코스닥", "합산"], horizontal=True, key="mac_mkt")
    tenor = m2.radio("미국채 만기", ["10년", "2년"], horizontal=True, key="mac_tenor",
                     help="10년 = 글로벌 할인율·위험자산 밸류에이션(기본). 2년 = 연준 정책금리 기대 → 달러 방향에 더 민감.")
    flip = m3.checkbox("환율·금리 축 뒤집기 (위로 갈수록 원화 강세·금리 하락)", value=True, key="mac_flip")

    parts = [inv_res[n][0]["외국인"] for n in (["코스피", "코스닥"] if mac_mkt == "합산" else [mac_mkt]) if n in inv_res]
    if not parts:
        st.warning("외국인 순매수 데이터가 없습니다.")
    else:
        f_day = pd.concat(parts, axis=1).fillna(0).sum(axis=1)
        f_cum = f_day.cumsum()
        jo = f_cum.abs().max() >= 1e5
        f_y, f_unit = (f_cum / 1e4, "조원") if jo else (f_cum, "억원")
        fx = get_usdkrw((inv_start - datetime.timedelta(days=10)).strftime("%Y-%m-%d"))
        curve, curve_err = get_treasury_curve_data()
        rate = curve[{"10년": "10Y", "2년": "2Y"}[tenor]] if not curve.empty else pd.Series(dtype=float)
        lo = f_day.index.min()
        fx, rate = fx[fx.index >= lo], rate[rate.index >= lo]

        def _mac_fig(series, sname, color, yfmt, title):
            fig = make_subplots(specs=[[{"secondary_y": True}]])
            fig.add_scatter(x=f_y.index, y=f_y.values, name=f"외국인 누적({mac_mkt})", fill="tozeroy",
                            line=dict(color=INV_COLORS["외국인"], width=2), fillcolor="rgba(230,57,70,0.12)",
                            hovertemplate=("%{y:+,.2f}조" if jo else "%{y:+,.0f}억") + "<extra>외국인 누적</extra>", secondary_y=False)
            fig.add_scatter(x=series.index, y=series.values, name=sname, line=dict(color=color, width=2),
                            hovertemplate=yfmt + "<extra>" + sname + "</extra>", secondary_y=True)
            fig.update_yaxes(title_text=f"외국인 누적 순매수({f_unit})", secondary_y=False, tickformat=",", zeroline=True, zerolinecolor="#888")
            fig.update_yaxes(title_text=sname + (" (축 반전)" if flip else ""), secondary_y=True, showgrid=False,
                             autorange="reversed" if flip else True)
            apply_title_and_legend(fig, title, height=400)
            fig.update_layout(hovermode="x unified")
            return fig

        g1, g2 = st.columns(2)
        with g1:
            if fx.empty:
                st.warning("달러/원 환율을 받지 못했습니다 (yfinance KRW=X).")
            else:
                st.plotly_chart(_mac_fig(fx, "달러/원", "#264653", "%{y:,.1f}원", "외국인 누적 순매수 vs 달러/원"),
                                use_container_width=True, config={"scrollZoom": False}, key="mac_fx")
        with g2:
            if rate.empty:
                st.warning(f"미국채 금리를 받지 못했습니다. {curve_err or ''}")
            else:
                st.plotly_chart(_mac_fig(rate, f"미국채 {tenor}", "#e9c46a", "%{y:.2f}%", f"외국인 누적 순매수 vs 미국채 {tenor}"),
                                use_container_width=True, config={"scrollZoom": False}, key="mac_rate")

        # 주간 상관: 주간 외국인 순매수 합 ↔ 같은 주 환율·금리 변화 (수준끼리 비교하면 추세 때문에 가짜 상관이 생김)
        wk_f = f_day.resample("W-FRI").sum()
        wk = pd.DataFrame({"f": wk_f,
                           "fx": fx.resample("W-FRI").last().diff() if not fx.empty else pd.Series(dtype=float),
                           "rt": rate.resample("W-FRI").last().diff() * 100 if not rate.empty else pd.Series(dtype=float)})
        wk = wk[wk.index.isin(wk_f.index)]
        n = int(wk.dropna().shape[0])
        if n < 8:
            st.caption("기간이 짧아(8주 미만) 주간 상관계수는 생략합니다. 3개월 이상을 선택하세요.")
        else:
            def _stat(col):
                x = wk[["f", col]].dropna()
                c = x["f"].corr(x[col])
                slope = x["f"].cov(x[col]) / x["f"].var() * 1e4    # 외국인 1조 순매수당 변화
                return c, slope
            c_fx, s_fx = _stat("fx")
            c_rt, s_rt = _stat("rt")
            k1, k2, k3 = st.columns(3)
            k1.metric("주간 상관: 외국인 순매수 ↔ 환율 변화", f"{c_fx:+.2f}", f"1조 순매수당 {s_fx:+.1f}원", delta_color="off")
            k2.metric(f"주간 상관: 외국인 순매수 ↔ 미국채 {tenor} 변화", f"{c_rt:+.2f}", f"1조 순매수당 {s_rt:+.1f}bp", delta_color="off")
            k3.metric(f"표본 ({wk.index.min():%Y-%m-%d}~)", f"{n}주")

            def _word(c):
                return "뚜렷한" if abs(c) >= 0.5 else "약한" if abs(c) >= 0.2 else "거의 없는"
            st.info(
                f"**환율** — 상관 {c_fx:+.2f}({_word(c_fx)} 관계). "
                + ("외국인이 많이 산 주에 달러/원이 내리는(원화 강세) 전형적 패턴입니다." if c_fx <= -0.2 else
                   "외국인이 산 주에 오히려 환율이 오르는 경향 — 수급보다 달러 강세 등 대외 요인이 컸던 구간입니다." if c_fx >= 0.2 else
                   "이 기간엔 외국인 수급과 환율이 따로 움직였습니다.")
                + f"\n\n**미국채 {tenor}** — 상관 {c_rt:+.2f}({_word(c_rt)} 관계). "
                + ("금리가 내린 주에 외국인이 사는(위험선호) 관계가 보입니다." if c_rt <= -0.2 else
                   "금리가 오른 주에 외국인이 사는 경향 — 성장 기대로 금리·주식이 함께 오른 구간일 수 있습니다." if c_rt >= 0.2 else
                   "이 기간엔 외국인 수급과 미국 금리 변화의 연결이 약했습니다."))

        with st.expander("📖 해석 가이드 — 왜 10년물? 금융투자 = ETF 수급?"):
            st.markdown("""
- **미국채 10년물이 기본인 이유**: 전 세계 위험자산의 할인율이자 신흥국 주식 밸류에이션의 기준이라, 외국인의 한국 주식 비중 조절과 가장 자주 함께 거론됩니다. **2년물**은 연준 정책금리 기대를 반영해 **달러 강·약세**와 더 직접 연결되므로, 환율 경로를 통한 영향을 보려면 2년물로 바꿔 비교해 보세요.
- **달러/원**: 외국인 순매수 → 원화 매수(환율 하락)와, 원화 강세 기대 → 외국인 유입이 서로 원인이자 결과입니다. 축을 뒤집으면 두 선이 같은 방향일 때 '정상적인' 관계로 읽힙니다.
- **상관계수는 주간 '변화'끼리** 계산합니다. 누적 순매수와 금리 '수준'을 바로 비교하면 둘 다 추세가 있어 의미 없는 높은 상관이 나오기 쉽습니다.
- **금융투자 ≠ 순수 ETF 수급**: 금융투자는 증권사 계정으로, ETF 설정·환매 시 LP/AP가 바스켓을 사고파는 물량이 크게 잡혀 **ETF 수급의 대리지표**로 많이 씁니다. 다만 증권사 자기매매, 선물·현물 **차익거래**, 파생상품 헤지도 섞여 있어 그대로 ETF 자금 유입이라 단정하긴 어렵습니다. 개인의 ETF 매수는 개인이 아니라 금융투자 매수로 잡히는 경우가 많습니다.
- **연기금**: 국민연금 등. 자산배분 리밸런싱(주가 급락 시 매수, 급등 시 매도)으로 역추세 성격이 강합니다.
- **기타법인**: 일반 기업. 자사주 매입·소각이 늘면 크게 순매수로 잡힙니다(코스피 개인+외국인+기관 합이 0이 안 되는 주된 이유).
            """)

    # --- 외국인 순매수 ÷ 시가총액 ------------------------------------------------
    st.divider()
    st.subheader("📏 외국인 순매수, 시장 크기로 나누면")
    st.caption("외국인 매도 '금액'은 시장이 커질수록 커지기 마련입니다. 같은 기간 **평균 시가총액으로 나눈 비율(%)**로 봐야 "
               "해마다 공정하게 비교할 수 있습니다. 연간 비율 = 그해 외국인 순매수 합계 ÷ 그해 일평균 시가총액 × 100.")
    f1, f2, f3 = st.columns([2.2, 1.3, 3])
    fmc_mkt = f1.radio("시장", ["코스피", "코스닥", "합산"], horizontal=True, key="fmc_mkt")
    fmc_from = int(f2.number_input("시작 연도", 2005, today.year, 2005, key="fmc_from"))
    fmc_roll = f3.radio("롤링 창 (추적용)", list(FMC_ROLL), index=3, horizontal=True, key="fmc_roll",
                        help="최근 N거래일 순매수 합계 ÷ 같은 기간 평균 시가총액. 연간 막대를 매일 갱신되는 선으로 본 것입니다.")
    _fmc_names = ["코스피", "코스닥"] if fmc_mkt == "합산" else [fmc_mkt]
    fmc_err = []
    try:
        with st.spinner("시가총액(금융투자협회 FreeSIS) 받는 중…"):
            _mc_all = get_credit_deposit()
    except Exception as e:
        _mc_all = pd.DataFrame()
        fmc_err.append(f"시가총액: {type(e).__name__}: {e}")
    _frames = []
    for _n in _fmc_names:
        _code, _mcol = FMC_MARKETS[_n]
        with st.spinner(f"{_n} 외국인 순매수 전체 이력(Daum) 받는 중… 처음 한 번만 오래 걸립니다"):
            _fl, _fe = get_foreign_flow_history(_code)
        if _fe:
            fmc_err.append(f"{_n}: {_fe}")
        if not _fl.empty and _mcol in _mc_all:
            _frames.append(foreign_mcap_frame(_fl, _mc_all[_mcol]))
    if len(_frames) != len(_fmc_names) or any(f.empty for f in _frames):
        st.warning("외국인 순매수 또는 시가총액을 받지 못했습니다. 출처 사이트가 잠깐 연결을 끊는 경우가 있어, 잠시 후 새로고침하면 "
                   "대부분 해결됩니다(실패는 캐시하지 않음). — " + " / ".join(fmc_err))
    else:
        fmc = _frames[0] if len(_frames) == 1 else _frames[0].join(_frames[1], how="inner", lsuffix="_a", rsuffix="_b") \
            .pipe(lambda x: pd.DataFrame({"flow": x["flow_a"] + x["flow_b"], "mcap": x["mcap_a"] + x["mcap_b"]}))
        yr = foreign_mcap_yearly(fmc)
        yr = yr[(yr.index >= fmc_from) & ~(yr["부분"] & (yr.index != today.year) & (yr["거래일"] < 120))]
        cur_y = int(yr.index.max())
        cur = yr.loc[cur_y]
        past = yr[(yr.index != cur_y) & ~yr["부분"]]
        cur_partial = bool(cur["부분"])
        _ylab = [f"{y % 100:02d}" + ("*" if (r["부분"]) else "") for y, r in yr.iterrows()]

        # 가장 비슷한 해(비율 기준)와 순위
        sim_y = int((past["비율"] - cur["비율"]).abs().idxmin()) if len(past) else None
        # 올해 비율이 0 근처면 어느 해와도 '비슷'해 보이므로, ±1% 이상일 때만 닮은 해를 강조
        sim_strong = bool(sim_y) and abs(cur["비율"]) >= 1 and abs(past.loc[sim_y, "비율"] - cur["비율"]) < 0.5
        rank_ratio = int((yr["비율"] < cur["비율"]).sum() + 1)       # 1 = 가장 큰 순매도
        rank_nom = int((yr["순매수"] < cur["순매수"]).sum() + 1)
        sell = cur["순매수"] < 0

        def _fmc_colors(col):
            out = []
            for y, r in yr.iterrows():
                if y == cur_y or (sim_strong and y == sim_y):
                    out.append("#d64541")
                else:
                    out.append("#2f6db5" if r[col] < 0 else "#c9c9c9")
            return out

        m1, m2, m3, m4 = st.columns(4)
        m1.metric(f"{cur_y}년 외국인 순매수{' (YTD)' if cur_partial else ''}", f"{cur['순매수']:+,.1f}조",
                  f"금액 기준 {'순매도' if sell else '순매수'} 규모 {rank_nom if sell else len(yr) - rank_nom + 1}위 / {len(yr)}년",
                  delta_color="off")
        m2.metric("시가총액 대비", f"{cur['비율']:+.2f}%",
                  f"비율 기준 {'순매도' if cur['비율'] < 0 else '순매수'} 규모 "
                  f"{rank_ratio if cur['비율'] < 0 else len(yr) - rank_ratio + 1}위 / {len(yr)}년", delta_color="off")
        m3.metric(f"{cur_y}년 일평균 시가총액", f"{cur['평균시총']:,.0f}조",
                  f"{sim_y}년의 {cur['평균시총'] / past.loc[sim_y, '평균시총']:.1f}배" if sim_y else None, delta_color="off")
        if sim_y:
            m4.metric("비율이 가장 비슷한 해", f"{sim_y}년", f"{past.loc[sim_y, '비율']:+.2f}% · 금액 {past.loc[sim_y, '순매수']:+,.1f}조",
                      delta_color="off")
        if cur_partial:
            st.caption(f"* {cur_y}년은 {cur['끝날']:%m-%d}까지 {int(cur['거래일'])}거래일 기준(진행 중). "
                       f"같은 속도로 1년을 채우면 약 {cur['비율'] * 250 / cur['거래일']:+.2f}%입니다.")

        _title = (f"시장 크기로 나누면 {cur_y}년은 {sim_y}년과 비슷하다" if sim_strong
                  else f"{cur_y}년 외국인 순매수는 시가총액의 {cur['비율']:+.2f}%")
        st.markdown(f"##### {_title}")
        gl, gr = st.columns(2)
        for col, key, title, fmt_, unit in ((gl, "순매수", f"금액 — 연간 순매수 (조원)", "%{y:+,.1f}조", "조원"),
                                            (gr, "비율", f"비율 — 연간 순매수 ÷ 그해 평균 시가총액 (%)", "%{y:+.2f}%", "%")):
            fig = go.Figure(go.Bar(
                x=_ylab, y=yr[key], marker_color=_fmc_colors(key),
                text=[(f"{v:+.1f}" if key == "비율" else f"{v:+,.0f}") if (y == cur_y or (sim_strong and y == sim_y)) else ""
                      for y, v in yr[key].items()],
                textposition="outside", cliponaxis=False,
                customdata=list(zip(yr.index, yr["순매수"], yr["평균시총"], yr["비율"])),
                hovertemplate="%{customdata[0]}년<br>순매수 %{customdata[1]:+,.1f}조<br>평균 시총 %{customdata[2]:,.0f}조"
                              "<br>비율 %{customdata[3]:+.2f}%<extra></extra>"))
            fig.add_hline(y=0, line_color="#888", line_width=1)
            apply_title_and_legend(fig, f"<b>{title}</b>", height=420)
            fig.update_yaxes(ticksuffix="%" if key == "비율" else "", tickformat="+.1f" if key == "비율" else "+,")
            fig.update_xaxes(type="category", tickangle=-45)
            with col:
                st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": False}, key=f"fmc_bar_{key}")
        st.caption(f"{fmc_mkt} · 빨강 = {cur_y}년" + (f"과 비율이 가장 비슷한 {sim_y}년" if sim_strong else "")
                   + " · 파랑 = 순매도, 회색 = 순매수 · * = 1년을 다 채우지 못한 해. 금액 순위와 비율 순위가 다르면 '시장이 커져서 "
                   "금액만 커 보이는' 착시가 있다는 뜻입니다.")

        # 롤링 비율 — 매일 갱신되는 추적선
        win = FMC_ROLL[fmc_roll]
        roll = foreign_mcap_rolling(fmc, win)
        roll = roll[roll.index >= pd.Timestamp(fmc_from, 1, 1)]
        if not roll.empty:
            now_v = float(roll.iloc[-1])
            pctl = float((roll < now_v).mean() * 100)
            figr = make_subplots(specs=[[{"secondary_y": True}]])
            figr.add_trace(go.Scatter(x=roll.index, y=roll.values, name=f"최근 {fmc_roll} 순매수 ÷ 평균 시총",
                                      line=dict(color=INV_COLORS["외국인"], width=1.8), fill="tozeroy",
                                      fillcolor="rgba(230,57,70,0.10)",
                                      hovertemplate="%{x|%Y-%m-%d}<br>%{y:+.2f}%<extra></extra>"), secondary_y=False)
            if fmc_mkt != "합산":
                _px = get_single_index_close(INV_MARKETS[fmc_mkt][1], roll.index.min().strftime("%Y-%m-%d"))
                if len(_px):
                    figr.add_trace(go.Scatter(x=_px.index, y=_px.values, name=f"{fmc_mkt} 지수(오른쪽)",
                                              line=dict(color="#9aa0a6", width=1),
                                              hovertemplate="%{x|%Y-%m-%d}<br>%{y:,.0f}<extra></extra>"), secondary_y=True)
            figr.add_hline(y=0, line_color="#888", line_width=1)
            figr.add_annotation(x=roll.index[-1], y=now_v, text=f"{now_v:+.2f}%", showarrow=False, xanchor="left",
                                xshift=6, font=dict(color=INV_COLORS["외국인"], size=12))
            apply_title_and_legend(figr, f"<b>최근 {fmc_roll}({win}거래일) 외국인 순매수 ÷ 같은 기간 평균 시가총액</b>", height=420)
            figr.update_yaxes(title_text="시총 대비 (%)", ticksuffix="%", secondary_y=False)
            figr.update_yaxes(title_text="지수", showgrid=False, secondary_y=True)
            figr.update_layout(hovermode="x unified")
            st.plotly_chart(figr, use_container_width=True, config={"scrollZoom": False}, key="fmc_roll_chart")
            _lo_d = roll.idxmin()
            st.caption(f"현재 {now_v:+.2f}%는 {fmc_from}년 이후 같은 창 값 중 하위 {pctl:.0f}% 지점입니다"
                       f"(최저 {roll.min():+.2f}%, {_lo_d:%Y-%m-%d}). 0 아래로 깊을수록 시장 크기 대비 외국인 매도가 큰 구간입니다.")

        with st.expander("연도별 표 · CSV"):
            tbl = pd.DataFrame({
                "연도": [f"{y}{' (부분)' if r['부분'] else ''}" for y, r in yr.iterrows()],
                "외국인 순매수(조원)": yr["순매수"].values, "일평균 시가총액(조원)": yr["평균시총"].values,
                "시총 대비(%)": yr["비율"].values,
                "금액 순매도 순위": yr["순매수"].rank(method="min").astype(int).values,
                "비율 순매도 순위": yr["비율"].rank(method="min").astype(int).values,
                "거래일": yr["거래일"].astype(int).values,
            })
            st.dataframe(tbl.style.format({"외국인 순매수(조원)": "{:+,.1f}", "일평균 시가총액(조원)": "{:,.0f}",
                                           "시총 대비(%)": "{:+.2f}"}), use_container_width=True, hide_index=True)
            st.download_button("CSV 저장", tbl.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"외국인순매수_시총대비_{fmc_mkt}.csv", mime="text/csv", key="fmc_csv")
        st.caption(f"출처: 외국인 순매수 = 2016-05-13 이후 Daum 금융(등록 외국인), 그 이전은 네이버 증권 일별 자료를 받아 둔 CSV(둘 다 "
                   f"한국거래소 집계 — 두 곳의 '외국인' 범위가 조금 달라 겹치는 해로 비교하면 연간 비율 차이 0.02%p 이내) · 시가총액 = "
                   f"금융투자협회 FreeSIS 유가증권·코스닥시장 동향 · 6시간 캐시 · 자료 "
                   f"{fmc.index.min():%Y-%m-%d} ~ {fmc.index.max():%Y-%m-%d}"
                   + (f" · ⚠ {' / '.join(fmc_err)}" if fmc_err else ""))


# ==========================================
# [Page 16] 네이버 뉴스 키워드 검색 (네이버 검색 Open API — 최신순 최대 1,000건)
# 키: Secrets의 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET (developers.naver.com → 검색 API)
# ==========================================
NAVER_PRESS = {
    "yna.co.kr": "연합뉴스", "yonhapnewstv.co.kr": "연합뉴스TV", "newsis.com": "뉴시스", "news1.kr": "뉴스1",
    "hankyung.com": "한국경제", "mk.co.kr": "매일경제", "sedaily.com": "서울경제", "edaily.co.kr": "이데일리",
    "mt.co.kr": "머니투데이", "fnnews.com": "파이낸셜뉴스", "asiae.co.kr": "아시아경제", "heraldcorp.com": "헤럴드경제",
    "etoday.co.kr": "이투데이", "chosun.com": "조선일보", "joongang.co.kr": "중앙일보", "donga.com": "동아일보",
    "hani.co.kr": "한겨레", "khan.co.kr": "경향신문", "kmib.co.kr": "국민일보", "seoul.co.kr": "서울신문",
    "segye.com": "세계일보", "hankookilbo.com": "한국일보", "munhwa.com": "문화일보", "etnews.com": "전자신문",
    "dt.co.kr": "디지털타임스", "zdnet.co.kr": "지디넷코리아", "newspim.com": "뉴스핌", "inews24.com": "아이뉴스24",
    "ajunews.com": "아주경제", "nocutnews.co.kr": "노컷뉴스", "sbs.co.kr": "SBS", "kbs.co.kr": "KBS",
    "imbc.com": "MBC", "jtbc.co.kr": "JTBC", "mbn.co.kr": "MBN", "ytn.co.kr": "YTN", "sbsbiz.co.kr": "SBS Biz",
    "wowtv.co.kr": "한국경제TV", "mtn.co.kr": "머니투데이방송", "thebell.co.kr": "더벨", "dailypharm.com": "데일리팜",
    "yakup.com": "약업신문", "medipana.com": "메디파나", "hitnews.co.kr": "히트뉴스", "pinpointnews.co.kr": "핀포인트뉴스", "biospectator.com": "바이오스펙테이터",
    "pharmnews.com": "팜뉴스", "businesspost.co.kr": "비즈니스포스트", "newsway.co.kr": "뉴스웨이", "ebn.co.kr": "EBN",
    "dailian.co.kr": "데일리안", "viva100.com": "브릿지경제", "kukinews.com": "쿠키뉴스", "medicaltimes.com": "메디칼타임즈",
}


def _naver_press(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.").removeprefix("m.")
    for dom, name in NAVER_PRESS.items():
        if host == dom or host.endswith("." + dom):
            return name
    return host or "네이버"


@st.cache_data(ttl=600, show_spinner=False)
def get_naver_news(keyword: str, total: int, cid: str, sec: str):
    """최신순 최대 total건 수집 → 같은 제목(여러 매체 재게재)은 하나로 묶음. 반환: (DataFrame, 원본 건수, API 전체 건수)"""
    import html as _html, re as _re
    from email.utils import parsedate_to_datetime
    clean = lambda s: _html.unescape(_re.sub(r"<[^>]+>", "", s or "")).strip()
    raw, api_total = [], 0
    for start in range(1, min(total, 1000) + 1, 100):
        r = requests.get("https://openapi.naver.com/v1/search/news.json", timeout=15,
                         params={"query": keyword, "display": 100, "start": start, "sort": "date"},
                         headers={"X-Naver-Client-Id": cid, "X-Naver-Client-Secret": sec})
        r.raise_for_status()
        data = r.json()
        api_total = data.get("total", 0)
        raw += data.get("items", [])
        if len(data.get("items", [])) < 100:
            break
    groups = {}
    for it in raw[:total]:
        title = clean(it["title"])
        key = _re.sub(r"[\W_]+", "", _re.sub(r"\[[^\]]*\]", "", title))   # [속보] 등 머리말·기호 무시
        url = it.get("originallink") or it["link"]
        if key in groups:
            groups[key]["동일기사"].append(_naver_press(url))
            continue
        groups[key] = {
            "일시": parsedate_to_datetime(it["pubDate"]).replace(tzinfo=None), "언론사": _naver_press(url),
            "제목": title, "요약": clean(it["description"]), "원문": url,
            "네이버": it["link"] if "news.naver.com" in it["link"] else "", "동일기사": [],
        }
    df = pd.DataFrame(groups.values())
    if not df.empty:
        df["재게재"] = df["동일기사"].str.len()
        df["동일기사"] = df["동일기사"].str.join(", ")
        df = df.sort_values("일시", ascending=False, ignore_index=True)
    return df, len(raw[:total]), api_total


with tab16:
    st.subheader("📰 네이버 뉴스 키워드 검색")
    def _naver_secret(*names):
        """최상위 키 또는 [naver] 같은 섹션 안의 키를 이름 대소문자 무관하게 찾음 → 없으면 환경변수."""
        try:
            flat = {str(k).upper(): v for k, v in st.secrets.items() if not hasattr(v, "items")}
            for sec_name, sec in st.secrets.items():
                if hasattr(sec, "items"):
                    flat.update({f"{str(sec_name).upper()}_{str(k).upper()}": v for k, v in sec.items()})
                    flat.update({str(k).upper(): v for k, v in sec.items() if str(k).upper() not in flat})
        except Exception:
            flat = {}
        for n in names:
            v = flat.get(n) or os.environ.get(n, "")
            if v:
                return str(v).strip()
        return ""
    _nv_id = _naver_secret("NAVER_CLIENT_ID", "NAVER_ID", "CLIENT_ID")
    _nv_sec = _naver_secret("NAVER_CLIENT_SECRET", "NAVER_SECRET", "CLIENT_SECRET")
    if not (_nv_id and _nv_sec):
        st.warning("Secrets에 `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`을 넣어야 동작합니다 "
                   "(로컬은 .streamlit/secrets.toml, Streamlit Cloud는 App settings → Secrets).")
        st.caption(f"현재 Secrets 키 이름: {_secret_key_names()}")
    else:
        c1, c2 = st.columns([3, 1])
        nv_kw = c1.text_input("검색 키워드", value="클래시스", key="nv_kw")
        nv_n = c2.selectbox("수집 개수 (최신순)", [100, 300, 500, 1000], index=3, key="nv_n")
        if nv_kw.strip():
            try:
                with st.spinner(f"'{nv_kw}' 뉴스 수집 중…"):
                    nv_df, nv_raw, nv_api_total = get_naver_news(nv_kw.strip(), nv_n, _nv_id, _nv_sec)
            except requests.HTTPError as e:
                st.error(f"네이버 API 오류 {e.response.status_code}: {e.response.text[:300]}")
                nv_df = None
            if nv_df is not None and nv_df.empty:
                st.info("검색 결과가 없습니다.")
            elif nv_df is not None:
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("수집 기사", f"{nv_raw:,}", help=f"네이버 전체 검색 결과 {nv_api_total:,}건 중 최신순")
                m2.metric("중복 정리 후", f"{len(nv_df):,}")
                m3.metric("같은 기사 재게재", f"{int(nv_df['재게재'].sum()):,}")
                m4.metric("기간", f"{nv_df['일시'].min():%m/%d} ~ {nv_df['일시'].max():%m/%d}")

                daily = nv_df.groupby(nv_df["일시"].dt.normalize()).size()
                daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max()), fill_value=0)
                cc1, cc2 = st.columns([2.2, 1])
                fig = go.Figure(go.Bar(x=daily.index, y=daily.values, marker_color="#4C78A8",
                                       hovertemplate="%{x|%Y-%m-%d}: %{y}건<extra></extra>"))
                fig.update_layout(title="일자별 기사 수", height=300, margin=dict(l=10, r=10, t=40, b=10),
                                  yaxis_title="건", bargap=0.15)
                cc1.plotly_chart(fig, use_container_width=True)
                press = nv_df["언론사"].value_counts().rename_axis("언론사").reset_index(name="건수")
                cc2.dataframe(press, use_container_width=True, hide_index=True, height=300)

                f1, f2, f3 = st.columns([2, 1, 1])
                q = f1.text_input("결과 안에서 검색 (제목·요약)", key="nv_q")
                days = ["전체"] + [f"{d:%Y-%m-%d}" for d in sorted(nv_df["일시"].dt.normalize().unique(), reverse=True)]
                pick_day = f2.selectbox("날짜", days, key="nv_day")
                pick_press = f3.selectbox("언론사", ["전체"] + press["언론사"].tolist(), key="nv_press")
                view = nv_df
                if q:
                    view = view[view["제목"].str.contains(q, case=False, regex=False)
                                | view["요약"].str.contains(q, case=False, regex=False)]
                if pick_day != "전체":
                    view = view[view["일시"].dt.strftime("%Y-%m-%d") == pick_day]
                if pick_press != "전체":
                    view = view[view["언론사"] == pick_press]

                st.dataframe(
                    view[["일시", "언론사", "제목", "요약", "재게재", "원문", "네이버"]],
                    use_container_width=True, hide_index=True, height=600,
                    column_config={
                        "일시": st.column_config.DatetimeColumn(format="YYYY-MM-DD HH:mm", width="small"),
                        "제목": st.column_config.TextColumn(width="large"),
                        "요약": st.column_config.TextColumn(width="large"),
                        "재게재": st.column_config.NumberColumn("동일기사", help="같은 제목으로 실린 다른 매체 수", width="small"),
                        "원문": st.column_config.LinkColumn(display_text="원문 ↗", width="small"),
                        "네이버": st.column_config.LinkColumn(display_text="네이버 ↗", width="small"),
                    })
                st.caption(f"{len(view):,}건 표시 · 표 머리글을 누르면 정렬, 링크를 누르면 기사로 이동합니다. "
                           "네이버 API는 키워드당 최신 1,000건까지만 제공합니다.")
                st.download_button(
                    "CSV 저장", view.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"{nv_kw.strip()}_뉴스_{datetime.date.today():%Y%m%d}.csv", mime="text/csv")


# ==========================================
# [Page 17] 하락장 비교 — 고점 → 저점 → 회복 사이클 (회차 탐지: bear_market.py)
# ==========================================
def _bm_log_ticks(lo, hi):
    """로그축 눈금: 1-2-5 단위(구간이 좁으면 더 촘촘하게)로 실제 숫자를 붙임."""
    lo, hi = max(lo, 1e-9), max(hi, lo * 1.0001)
    p0, p1 = math.floor(math.log10(lo)), math.ceil(math.log10(hi))
    vals = []
    for digits in ((1, 2, 5), (1, 1.5, 2, 3, 5, 7), (1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 7, 8, 9)):
        vals = [d * 10 ** p for p in range(p0, p1 + 1) for d in digits if lo <= d * 10 ** p <= hi]
        if len(vals) >= 4:
            break
    return vals


def _bm_fmt_num(v):
    return f"{v:,.0f}" if v >= 100 else (f"{v:,.1f}" if v >= 10 else f"{v:g}")


def _bm_xdtick(span_days):
    """기간 길이에 맞춘 날짜축 눈금 간격(1월 기준)."""
    yrs = span_days / 365.25
    for lim, dt, lab in ((40, "M60", "5년"), (16, "M24", "2년"), (7, "M12", "1년"),
                         (3, "M6", "6개월"), (1.2, "M3", "3개월")):
        if yrs > lim:
            return dt, lab
    return "M1", "1개월"


def _bm_ep_color(no):
    return BM_EP_COLORS[(no - 1) % len(BM_EP_COLORS)]


def _bm_style_table(df, selected_nos=(), pct_up=(), pct_dn=(), fmt=None):
    """회차 표 공통 스타일: 상승률 초록, 낙폭 빨강, 선택 회차 연분홍, 잠정 회차 연노랑."""
    # st.dataframe은 빈 칸(None/NaN)을 Styler의 na_rep와 상관없이 회색 'None'으로 그립니다.
    # 그래서 빈 칸이 있는 열만 미리 표시용 문자열로 바꾸고('—'), 빈 칸 없는 열은 숫자로 둬서 정렬이 맞게 합니다.
    fmt = dict(fmt or {})
    df = df.copy()
    for col in df.columns:
        if df[col].isna().any():
            f = fmt.pop(col, None)
            df[col] = [("—" if pd.isna(v) else (f.format(v) if f else str(v))) for v in df[col]]
    sty = df.style.format(fmt, na_rep="—")
    if pct_up:
        def _sign_color(v):
            if isinstance(v, str):
                v = -1 if v.startswith("-") else (1 if v.startswith("+") else 0)
            if pd.isna(v) or v == 0:
                return ""
            return "color:#2b8a3e;font-weight:600" if v > 0 else "color:#c92a2a;font-weight:600"
        sty = sty.map(_sign_color, subset=[c for c in pct_up if c in df.columns])
    if pct_dn:
        sty = sty.map(lambda v: "" if (isinstance(v, str) and v == "—") else "color:#c92a2a;font-weight:600",
                      subset=[c for c in pct_dn if c in df.columns])
    key_col = "회차 · 고점 유형"
    if key_col in df.columns:
        def _row_bg(row):
            lab = str(row[key_col])
            no = int(lab.split("회")[0]) if lab.split("회")[0].isdigit() else None
            if "잠정" in lab:
                return ["background-color:rgba(250,204,21,.16)"] * len(row)
            if no in selected_nos:
                return ["background-color:rgba(238,138,156,.16)"] * len(row)
            return [""] * len(row)
        sty = sty.apply(_row_bg, axis=1)
    return sty


with tab17:
    st.subheader("🐻 하락장 비교 — 고점 · 저점 · 반등 사이클")
    bm_main, bm_cmp, bm_data = st.tabs(["📉 종목별 하락장 분석", "🌐 시장 비교", "🗂️ 데이터 관리"])

    # ------------------------------------------------------------------
    # (1) 종목별 하락장 분석
    # ------------------------------------------------------------------
    with bm_main:
        _asset_opts = list(BEAR_ASSETS) + ["✏️ 직접 입력"]
        bm_asset = st.radio(
            "자산", _asset_opts, index=_asset_opts.index("SOX"), horizontal=True, key="bm_asset",
            format_func=lambda a: (f"🇰🇷 {a}" if a in BEAR_KR else (f"🌎 {a}" if a in BEAR_ASSETS else a)),
        )
        if bm_asset == "✏️ 직접 입력":
            bm_ticker = st.text_input("야후 파이낸스 티커 (예: ^N225, ^HSI, NVDA, 035420.KS)", value="^N225",
                                      key="bm_custom_ticker").strip()
            bm_name = bm_ticker
        else:
            bm_ticker, bm_name = BEAR_ASSETS[bm_asset], bm_asset

        cc1, cc2, cc3, cc4, cc5 = st.columns([5.2, 1.3, 1.5, 1.6, 1.4])
        with cc1:
            bm_period = st.radio("기간", list(BEAR_PERIODS) + ["직접"], index=2, horizontal=True, key="bm_period")
        with cc2:
            bm_years_custom = st.number_input("직접(년)", 1, 100, 40, key="bm_years_custom",
                                              disabled=bm_period != "직접")
        with cc3:
            bm_drop = st.number_input("최소 하락폭 (%)", 5.0, 95.0, 20.0, 1.0, key="bm_drop",
                                      help="고점 대비 이만큼 이상 빠져야 한 회차로 셉니다. 50% 초과도 입력할 수 있습니다.")
        with cc4:
            bm_rebound = st.number_input("저점 확정 최소 반등폭 (%)", 5.0, 1000.0, 80.0, 5.0, key="bm_rebound",
                                         help="저점(최저 종가)에서 이만큼 오르면 저점을 확정합니다. "
                                              "그 전에 누적 최고점을 넘어도 확정됩니다.")
        with cc5:
            bm_show_reb = st.checkbox("반등 고점 포함", value=True, key="bm_show_reb")
            bm_log = st.checkbox("로그 축", value=True, key="bm_log")

        if not bm_ticker:
            bm_s, bm_err = pd.Series(dtype=float), "티커를 입력하세요."
        else:
            with st.spinner(f"{bm_name} 전체 시세를 받는 중…"):
                bm_s, _bm_fetched, bm_err = get_bear_price(bm_ticker)
        if bm_s.empty:
            st.warning(f"{bm_name}({bm_ticker}) 시세를 불러오지 못했습니다 — {bm_err}")
        else:
            eps_all = get_bear_episodes(bm_ticker, float(bm_drop), float(bm_rebound))
            last_d = bm_s.index[-1]
            _yrs = bm_years_custom if bm_period == "직접" else BEAR_PERIODS[bm_period]
            win_start = max(bm_s.index[0], last_d - pd.DateOffset(years=int(_yrs))) if _yrs else bm_s.index[0]
            _per_label = f"{_yrs}년" if _yrs else "전체"

            def _in_window(e):
                end_e = e["recovery_date"] if e["recovered"] else last_d
                return end_e >= win_start

            eps_win = [e for e in eps_all if _in_window(e)]
            eps_shown = [e for e in eps_win if bm_show_reb or e["peak_type"] == bm.PEAK_ATH]
            ep_by_no = {e["no"]: e for e in eps_all}

            st.caption(
                f"고점에서 {bm_drop:g}% 이상 하락한 뒤, 이후 최저 종가에서 {bm_rebound:g}% 이상 반등하면(또는 "
                f"누적 최고점을 넘으면) 저점을 확정합니다. **누적 최고점**은 자료 시작일부터 그날까지 가장 높은 "
                f"종가, **반등 고점**은 직전 저점 이후 반등했지만 누적 최고점에 못 미친 고점입니다."
            )

            # ── 기준선(올해 고점 중 이후 낙폭이 가장 컸던 날) & 유사 경로 ─────────────
            _yr_start = pd.Timestamp(last_d.year, 1, 1)
            if (bm_s.index >= _yr_start).sum() >= 20:
                ref_peak, ref_dd = bm.worst_peak_in_window(bm_s, _yr_start)
                ref_label = f"{last_d.year}년"
            else:
                ref_peak, ref_dd = bm.worst_peak_in_window(bm_s, last_d - pd.Timedelta(days=365))
                ref_label = "최근 1년"
            ref_D = (last_d - ref_peak).days if ref_peak is not None else 0
            sim = bm.path_similarity(bm_s, eps_all, ref_peak) if ref_peak is not None else pd.DataFrame()
            ref_ep_no = next((e["no"] for e in eps_all if ref_peak is not None and e["peak_date"] == ref_peak), None)

            # ── 비교 회차 선택(가격 차트 음영 · 경로 비교 · 세로 비교표에 공통) ──────────
            sel_key = f"bm_sel_{bm_ticker}_{bm_drop:g}_{bm_rebound:g}"
            _all_nos = [e["no"] for e in eps_all]
            _top_sim = [int(n) for n in sim["no"].head(3)] if not sim.empty else []
            _default_sel = sorted(set(_top_sim + ([ref_ep_no] if ref_ep_no else [])
                                      + ([eps_all[-1]["no"]] if eps_all and not eps_all[-1]["recovered"] else [])))
            if sel_key not in st.session_state:
                st.session_state[sel_key] = _default_sel
            else:   # 캐시가 갱신돼 회차 번호가 바뀌었으면 없는 번호를 걸러 multiselect 오류를 막음
                st.session_state[sel_key] = [n for n in st.session_state[sel_key] if n in _all_nos]

            def _bm_set_sel(key, v):
                st.session_state[key] = v

            # ── 오늘의 국면 ────────────────────────────────────────────
            cur = bear_current_state(bm_s, eps_all, float(bm_drop), float(bm_rebound))
            done_eps = [e for e in eps_all if e["trough_confirmed"]]
            k1, k2, k3, k4 = st.columns(4)
            k1.metric(f"{bm_name} 종가 ({last_d:%Y-%m-%d})", _bm_fmt_num(cur["last"]),
                      f"{cur['dd_ath']:+.1f}% (누적 고점 대비)", delta_color="off")
            k2.metric(f"누적 고점 ({cur['ath_d']:%Y-%m-%d})", _bm_fmt_num(cur["ath"]),
                      f"회복까지 {(cur['ath'] / cur['last'] - 1) * 100:+.1f}%", delta_color="off")
            if cur["mode"] == "falling":
                e = cur["ep"]
                deeper = sum(1 for x in done_eps if x["mdd"] < e["mdd"])
                k3.metric(f"진행 중: {e['no']}회 ({e['peak_type']})",
                          f"{e['mdd']:.1f}% (저점 잠정)",
                          f"고점 후 {cur['days_peak']}일 · 저점 후 {cur['days_trough']}일", delta_color="off",
                          help="저점은 아직 확정되지 않았습니다. 아래 '저점 확정 조건'을 넘으면 확정됩니다.")
                k4.metric("저점 대비 반등", f"{cur['from_trough']:+.1f}%",
                          f"저점 확정선 {_bm_fmt_num(cur['confirm_level'])} (현재 대비 "
                          f"{(cur['confirm_level'] / cur['last'] - 1) * 100:+.1f}%)", delta_color="off")
                if done_eps:
                    med_fall = float(pd.Series([x["fall_days"] for x in done_eps]).median())
                    med_mdd = float(pd.Series([x["mdd"] for x in done_eps]).median())
                    st.info(
                        f"**{e['no']}회 하락장 진행 중** — {e['peak_date']:%Y-%m-%d} 고점 {_bm_fmt_num(e['peak'])}에서 "
                        f"지금까지 최대 {e['mdd']:.1f}%({e['trough_date']:%Y-%m-%d}) 빠졌습니다. 과거 확정 회차 "
                        f"{len(done_eps)}건 중 **{deeper}건({deeper / len(done_eps) * 100:.0f}%)이 이보다 깊었고**, "
                        f"과거 중앙값은 MDD {med_mdd:.1f}% · 하락 {med_fall:.0f}일(현재 {e['fall_days']}일)입니다. "
                        f"고점을 되찾으려면 {cur['to_recover']:+.1f}%가 필요합니다.", icon="🐻")
            else:
                k3.metric("국면", "상승 국면",
                          f"고점 후보 {cur['cand_d']:%Y-%m-%d} 대비 {cur['dd_cand']:+.1f}%", delta_color="off")
                k4.metric(f"회차 진입선 (−{bm_drop:g}%)", _bm_fmt_num(cur["trigger"]),
                          f"현재 대비 {(cur['trigger'] / cur['last'] - 1) * 100:+.1f}%", delta_color="off",
                          help="고점 후보에서 최소 하락폭만큼 내려오면 새 회차가 시작됩니다.")

            # ── 차트 1: 종가 + 고점·저점 + 전고점 대비 낙폭 ─────────────────────
            sel_nos = set(st.session_state.get(sel_key, []))
            s_win = bm_s[bm_s.index >= win_start]
            dd_all = bm.drawdown_series(bm_s)
            dd_win = dd_all[dd_all.index >= win_start]
            fig1 = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.63, 0.37],
                                 vertical_spacing=0.05)
            for e in eps_shown:
                _sel = e["no"] in sel_nos
                fig1.add_vrect(x0=e["peak_date"], x1=e["trough_date"], row="all", col=1, line_width=0,
                               fillcolor="#e8879a" if _sel else "#f6c4ce", opacity=0.42 if _sel else 0.33,
                               layer="below")
            fig1.add_trace(go.Scatter(x=s_win.index, y=s_win.values, mode="lines", name="종가",
                                      line=dict(color=BM_PRICE_C, width=1.3),
                                      hovertemplate="%{x|%Y-%m-%d}<br>종가 %{y:,.2f}<extra></extra>"),
                           row=1, col=1)
            _pk = [e for e in eps_shown if e["peak_date"] >= win_start]
            _tr = [e for e in eps_shown if e["trough_date"] >= win_start]
            fig1.add_trace(go.Scatter(
                x=[e["peak_date"] for e in _pk], y=[e["peak"] for e in _pk], mode="markers+text", name="고점",
                marker=dict(color=BM_PEAK_C, size=8), text=[f"{e['no']}회" for e in _pk],
                textposition="top center", textfont=dict(color=BM_PEAK_C, size=11),
                customdata=[[e["peak_type"], e["rise_pct"]] for e in _pk],
                hovertemplate="%{text} 고점 %{x|%Y-%m-%d}<br>%{y:,.2f} · %{customdata[0]}"
                              "<br>직전 상승률 %{customdata[1]:+.1f}%<extra></extra>"), row=1, col=1)
            fig1.add_trace(go.Scatter(
                x=[e["trough_date"] for e in _tr], y=[e["trough"] for e in _tr], mode="markers+text",
                name="저점 · 하락률",
                marker=dict(color=BM_TROUGH_C, size=9,
                            symbol=["triangle-up" if e["trough_confirmed"] else "triangle-up-open" for e in _tr]),
                text=[f"{e['mdd']:.1f}%" + ("" if e["trough_confirmed"] else " (잠정)") for e in _tr],
                textposition="bottom center", textfont=dict(color=BM_TROUGH_C, size=11),
                customdata=[e["no"] for e in _tr],
                hovertemplate="%{customdata}회 저점 %{x|%Y-%m-%d}<br>%{y:,.2f} · %{text}<extra></extra>"),
                row=1, col=1)
            fig1.add_trace(go.Scatter(x=dd_win.index, y=dd_win.values, mode="lines", name="전고점 대비 낙폭",
                                      line=dict(color=BM_DD_C, width=1.2),
                                      hovertemplate="%{x|%Y-%m-%d}<br>누적 고점 대비 %{y:.1f}%<extra></extra>"),
                           row=2, col=1)
            _first_green = True
            for e in eps_shown:
                if e["peak_type"] != bm.PEAK_REBOUND:
                    continue
                seg = bm_s.loc[e["peak_date"]:e["trough_date"]]
                seg = seg[seg.index >= win_start]
                if seg.empty:
                    continue
                fig1.add_trace(go.Scatter(x=seg.index, y=(seg / e["peak"] - 1) * 100, mode="lines",
                                          name="반등 고점 대비 낙폭", showlegend=_first_green,
                                          legendgroup="reb_dd", line=dict(color=BM_TROUGH_C, width=1.3),
                                          hovertemplate=f"{e['no']}회 반등 고점 대비 " + "%{y:.1f}%<extra></extra>"),
                               row=2, col=1)
                _first_green = False
            if len(s_win):
                lo, hi = float(s_win.min()), float(s_win.max())
                if bm_log:
                    tv = _bm_log_ticks(lo, hi)
                    fig1.update_yaxes(type="log", tickvals=tv, ticktext=[_bm_fmt_num(v) for v in tv],
                                      range=[math.log10(lo * 0.8), math.log10(hi * 1.45)], row=1, col=1)
                else:
                    pad = (hi - lo) * 0.08
                    fig1.update_yaxes(range=[lo - pad, hi + pad * 2], row=1, col=1)
            _dmin = float(dd_win.min()) if len(dd_win) else -50
            fig1.update_yaxes(title_text="종가", row=1, col=1)
            fig1.update_yaxes(title_text="전고점 대비 낙폭", ticksuffix="%", range=[min(_dmin * 1.08, -5), 3],
                              row=2, col=1)
            _dt, _dt_lab = _bm_xdtick((last_d - win_start).days)
            fig1.update_xaxes(range=[win_start, last_d + pd.Timedelta(days=max(20, (last_d - win_start).days // 18))],
                              dtick=_dt, tick0="2000-01-01",
                              tickformat="%Y" if _dt in ("M60", "M24", "M12") else "%Y-%m")
            apply_title_and_legend(fig1, f"<b>{bm_name} 종가와 전고점 대비 낙폭</b>", height=640)
            fig1.update_layout(hovermode="closest")
            st.caption(f"{bm_s.index[0]:%Y-%m-%d} ~ {last_d:%Y-%m-%d} · {_per_label} | 눈금 간격 {_dt_lab} · 1월 기준 | "
                       f"하락 구간 {len(eps_shown)}건 / 전체 {len(eps_all)}건 · 진한 음영 = 아래에서 고른 비교 회차")
            st.plotly_chart(fig1, use_container_width=True, config={'scrollZoom': False})
            st.markdown(
                f'<div style="background:rgba(128,128,128,.08);border-radius:8px;padding:8px 14px;font-size:14px;">'
                f'{last_d:%Y-%m-%d} &nbsp;&nbsp; 종가 <b>{cur["last"]:,.2f}</b> &nbsp;&nbsp; 누적 고점 '
                f'<b>{cur["ath"]:,.2f}</b> &nbsp;&nbsp; 낙폭 <b style="color:#c92a2a;">{cur["dd_ath"]:.1f}%</b></div>',
                unsafe_allow_html=True)
            st.write("")

            # ── 비교 회차 선택 ─────────────────────────────────────────
            sb1, sb2, sb3, sb4 = st.columns([6, 1.2, 1.2, 1.2])
            with sb1:
                st.multiselect(
                    "비교할 회차 (가격 차트 진한 음영 · 경로 비교 · 세로 비교표에 함께 적용)", _all_nos, key=sel_key,
                    format_func=lambda n: (f"{n}회 · {ep_by_no[n]['peak_date']:%Y-%m-%d} "
                                           f"({ep_by_no[n]['mdd']:.0f}%{'' if ep_by_no[n]['trough_confirmed'] else ', 잠정'})"),
                )
            sb2.button("전체 선택", key=f"{sel_key}_all", on_click=_bm_set_sel, args=(sel_key, _all_nos),
                       use_container_width=True)
            sb3.button(f"{last_d.year}년만", key=f"{sel_key}_yr", use_container_width=True, on_click=_bm_set_sel,
                       args=(sel_key, [e["no"] for e in eps_all if e["peak_date"].year == last_d.year]))
            sb4.button("유사 Top3", key=f"{sel_key}_sim", use_container_width=True, on_click=_bm_set_sel,
                       args=(sel_key, _default_sel), help="오늘까지의 경로가 가장 비슷한 과거 회차 3개 + 진행 중 회차")
            sel_eps = [ep_by_no[n] for n in st.session_state.get(sel_key, []) if n in ep_by_no]

            # ── 차트 2: 하락장별 경로 비교 (고점 = 100) ─────────────────────────
            st.markdown("#### 하락장별 경로 비교 · 고점 = 100")
            pc1, pc2, pc3 = st.columns([1.4, 1.4, 3])
            _hz = {"6개월": 182, "1년": 365, "2년": 730, "3년": 1095, "5년": 1825, "10년": 3650}
            with pc1:
                bm_hz_lab = st.selectbox("고점 이후", list(_hz), index=2, key="bm_hz")
            with pc2:
                bm_min_tick = st.selectbox("최소 눈금 간격", [30, 60, 90, 180, 365], index=0, key="bm_min_tick",
                                           format_func=lambda d: f"{d}일")
            with pc3:
                bm_proj = st.checkbox("유사 회차의 '그다음 경로'를 오늘 수준에 이어 그리기 (점선)", value=True,
                                      key="bm_proj")
            bm_hz = max(_hz[bm_hz_lab], ref_D + 30)
            _tick = next((t for t in (30, 60, 90, 120, 180, 365, 730, 1460) if t >= bm_min_tick and bm_hz / t <= 13), 1460)

            fig2 = go.Figure()
            fig2.add_hline(y=100, line_color="#adb5bd", line_width=1)
            at_D = []
            for e in sel_eps:
                if e["no"] == ref_ep_no:
                    continue
                p = bm.peak_path(bm_s, e["peak_date"], bm_hz)
                if p.empty:
                    continue
                col = _bm_ep_color(e["no"])
                fig2.add_trace(go.Scatter(
                    x=p.index, y=p.values, mode="lines", name=f"{e['no']}회 · {e['peak_date']:%Y-%m-%d}",
                    line=dict(color=col, width=1.4), opacity=0.9,
                    hovertemplate=f"{e['no']}회 {e['peak_date']:%Y-%m-%d}" + "<br>고점 후 %{x}일 · %{y:.2f}<extra></extra>"))
                if len(p) > ref_D:
                    at_D.append((f"{e['peak_date']:%Y-%m-%d}", float(p.iloc[ref_D]), col))
            ref_path = bm.peak_path(bm_s, ref_peak, ref_D) if ref_peak is not None and ref_D > 0 else pd.Series(dtype=float)
            if not ref_path.empty:
                _ref_name = f"{ref_label} · {ref_peak:%Y-%m-%d} 고점" + (f" ({ref_ep_no}회)" if ref_ep_no else "")
                fig2.add_trace(go.Scatter(
                    x=ref_path.index, y=ref_path.values, mode="lines", name=_ref_name,
                    line=dict(color=BM_REF_C, width=3.4),
                    hovertemplate=_ref_name + "<br>고점 후 %{x}일 · %{y:.2f}<extra></extra>"))
                _ref_now = float(ref_path.iloc[-1])
                fig2.add_annotation(x=ref_D, y=_ref_now, text=f"{last_d.year} · {_ref_now:.2f}", showarrow=False,
                                    xanchor="left", xshift=6, font=dict(color=BM_REF_C, size=12))
                fig2.add_vline(x=ref_D, line_dash="dot", line_color="#868e96")
                at_D.append((f"{ref_peak:%Y-%m-%d}", _ref_now, BM_REF_C))
                if bm_proj and not sim.empty:
                    for _, r in sim.head(3).iterrows():
                        e = ep_by_no[int(r["no"])]
                        p = bm.peak_path(bm_s, e["peak_date"], bm_hz)
                        if len(p) <= ref_D + 1:
                            continue
                        fut = p.iloc[ref_D:] / float(p.iloc[ref_D]) * _ref_now
                        fig2.add_trace(go.Scatter(
                            x=fut.index, y=fut.values, mode="lines", name=f"{e['no']}회 경로를 오늘에 이어붙임",
                            line=dict(color=_bm_ep_color(e["no"]), width=1.3, dash="dot"), opacity=0.75,
                            hovertemplate=f"{e['no']}회처럼 움직이면" + "<br>고점 후 %{x}일 · %{y:.2f}<extra></extra>"))
            apply_title_and_legend(fig2, f"<b>고점 후 0 ~ {bm_hz}일 · 눈금 간격 {_tick}일</b>", height=520)
            fig2.update_xaxes(range=[0, bm_hz], dtick=_tick, ticksuffix="일", title_text="고점 후 경과일(달력일)")
            fig2.update_yaxes(title_text="고점 = 100")
            st.caption(
                f"고점일을 0일로 맞추고 종가를 고점 대비 100으로 환산했습니다. 휴장일에는 직전 거래일 종가를 씁니다. "
                f"**굵은 빨간 선은 {ref_peak:%Y-%m-%d} 고점 기준**입니다 — {ref_label} 고점 중 이후 낙폭이 가장 컸던 "
                f"날({ref_dd:.1f}%)을 비교용으로 표시하며, 기준폭(−{bm_drop:g}%) 미달이면 회차 집계에서는 제외됩니다."
                if ref_peak is not None else "올해 기준선을 만들 자료가 부족합니다."
            )
            st.plotly_chart(fig2, use_container_width=True, config={'scrollZoom': False})
            if at_D:
                st.markdown(
                    f'<div style="background:rgba(128,128,128,.08);border-radius:8px;padding:8px 14px;font-size:14px;">'
                    f'<b>고점 후 {ref_D}일</b> &nbsp; ' + " &nbsp;&nbsp; ".join(
                        f'{d} <b style="color:{c};">{v:.2f}</b>' for d, v, c in at_D) + '</div>',
                    unsafe_allow_html=True)
                st.write("")

            # ── 유사 경로 순위 ──────────────────────────────────────────
            if not sim.empty and ref_D > 0:
                with st.expander(f"🔎 오늘까지 {ref_D}일 경로가 비슷한 과거 회차 — 그 회차는 이후 어떻게 움직였나", expanded=True):
                    _sim = sim.head(6).copy()
                    show = pd.DataFrame({
                        "회차": [f"{int(n)}회 · {t}" for n, t in zip(_sim["no"], _sim["peak_type"])],
                        "고점일": _sim["peak_date"].dt.date,
                        "경로 차이(RMSE)": _sim["rmse"],
                        f"고점 후 {ref_D}일 수준": _sim["level_at_D"],
                        "해당 회차 MDD": _sim["mdd"],
                        "이후 1개월": _sim["next_30"], "이후 3개월": _sim["next_91"],
                        "이후 6개월": _sim["next_182"], "이후 1년": _sim["next_365"],
                    })
                    _pc = ["이후 1개월", "이후 3개월", "이후 6개월", "이후 1년"]
                    med = show.head(3)[_pc].median()
                    st.dataframe(
                        _bm_style_table(show, pct_up=_pc, pct_dn=["해당 회차 MDD"], fmt={
                            "경로 차이(RMSE)": "{:.1f}", f"고점 후 {ref_D}일 수준": "{:.1f}", "해당 회차 MDD": "{:.1f}%",
                            **{c: "{:+.1f}%" for c in _pc}}),
                        use_container_width=True, hide_index=True)
                    _parts = [f"{c.replace('이후 ', '')} {v:+.1f}% (→ {_bm_fmt_num(cur['last'] * (1 + v / 100))})"
                              for c, v in med.items() if pd.notna(v)]
                    if _parts:
                        st.markdown("**유사 Top3 중앙값을 오늘 종가에 대입하면:** " + " · ".join(_parts))
                    st.caption("경로 차이 = 고점 이후 0일부터 오늘과 같은 경과일까지, 고점=100 기준 일별 값 차이의 RMSE(작을수록 "
                               "비슷). '이후' 수익률은 그 회차의 같은 경과일 시점부터 잰 값입니다. 과거 경로가 반복된다는 "
                               "보장은 없으며, 시나리오 범위를 가늠하는 참고용입니다.")

            # ── 표 1: 하락장 비교 ───────────────────────────────────────
            st.markdown("#### 하락장 비교")
            tv1, tv2 = st.columns([3, 1])
            with tv1:
                bm_view = st.radio("보기", ["하락 반등", "전체 기간·수익률"], horizontal=True, key="bm_view",
                                   label_visibility="collapsed")
            n_conf = sum(1 for e in eps_shown if e["trough_confirmed"])
            n_rec = sum(1 for e in eps_shown if e["recovered"])
            fc = bm.forward_counts(eps_shown)
            st.caption(
                f"{_per_label} · {bm_s.index[0]:%Y-%m-%d} ~ {last_d:%Y-%m-%d} · 고점일 기준 · {len(eps_shown)}건 "
                f"(전체 기간 회차 번호 유지) | 집계 대상: 저점 확정 {n_conf}건 · 고점 회복 완료 {n_rec}건 · 수익률 집계 "
                + " · ".join(f"{k} {v}건" for k, v in fc.items())
            )
            if not eps_shown:
                st.info("이 기간·조건에 해당하는 하락 구간이 없습니다. 최소 하락폭을 낮추거나 기간을 늘려 보세요.")
            else:
                sm = bm.summary_rows(eps_shown)
                if bm_view == "하락 반등":
                    t1 = bm.episodes_table(eps_shown)
                    fmt1 = {"고점": "{:,.2f}", "직전 상승률": "{:+.1f}%", "직전 상승일수": "{:,.0f}", "저점": "{:,.2f}",
                            "MDD": "{:.1f}%", "하락일": "{:,.0f}", "회복 지수": "{:,.2f}", "반등일": "{:,.0f}"}
                    st.dataframe(_bm_style_table(t1, sel_nos, pct_up=["직전 상승률"], pct_dn=["MDD"], fmt=fmt1),
                                 use_container_width=True, hide_index=True, height=min(35 * (len(t1) + 1) + 3, 640))
                    if not sm.empty:
                        sm_v = sm[["구분", "직전 상승률", "직전 상승일수", "직전 상승 기간", "MDD", "하락일", "하락 기간",
                                   "반등일", "반등 기간"]]
                        st.dataframe(_bm_style_table(sm_v, pct_up=["직전 상승률"], pct_dn=["MDD"], fmt={
                            "직전 상승률": "{:+.1f}%", "직전 상승일수": "{:,.0f}", "MDD": "{:.1f}%",
                            "하락일": "{:,.0f}", "반등일": "{:,.0f}"}), use_container_width=True, hide_index=True)
                    csv_df = t1
                else:
                    t2 = bm.returns_table(eps_shown)
                    _rc = [c for c in t2.columns if c.startswith("저점 후")]
                    st.dataframe(_bm_style_table(t2, sel_nos, pct_up=_rc, pct_dn=["MDD"], fmt={
                        "MDD": "{:.1f}%", "전체(일)": "{:,.0f}", **{c: "{:+.1f}%" for c in _rc}}),
                        use_container_width=True, hide_index=True, height=min(35 * (len(t2) + 1) + 3, 640))
                    if not sm.empty:
                        sm_v = sm[["구분", "MDD", "전체(일)", "전체 기간"] + _rc]
                        st.dataframe(_bm_style_table(sm_v, pct_up=_rc, pct_dn=["MDD"], fmt={
                            "MDD": "{:.1f}%", "전체(일)": "{:,.0f}", **{c: "{:+.1f}%" for c in _rc}}),
                            use_container_width=True, hide_index=True)
                    csv_df = t2
                st.caption(
                    "**직전 상승률**은 직전 확정 저점의 실제 저점일 종가부터 이번 고점 종가까지의 상승률입니다. 기간을 좁히거나 "
                    "반등 고점을 숨겨도 직전 저점은 유지하며, 첫 회차만 자료 시작일 종가를 기준으로 합니다. 일수는 달력일, "
                    "'*'는 아직 회복 전이라 오늘까지 센 잠정값입니다. 평균·중앙값은 저점 잠정 회차를 빼고, 반등 값은 회복이 "
                    "끝난 회차만으로 계산합니다. 연노랑 = 저점 잠정, 연분홍 = 비교 회차.")
                st.download_button("CSV 저장", csv_df.to_csv(index=False).encode("utf-8-sig"),
                                   file_name=f"하락장비교_{bm_name}_{last_d:%Y%m%d}.csv", mime="text/csv",
                                   key="bm_csv_main")

            # ── 표 2: 선택 회차 세로 비교 ────────────────────────────────
            if sel_eps:
                st.markdown("#### 선택 회차 나란히 비교")
                _cur_no = eps_all[-1]["no"] if eps_all and not eps_all[-1]["recovered"] else None
                _labels = {}
                with st.expander("✏️ 열 이름 바꾸기 (예: IT버블 · 인플레이션 · 현재)", expanded=False):
                    lc = st.columns(min(len(sel_eps), 6))
                    for i, e in enumerate(sel_eps):
                        _def = "현재" if e["no"] == _cur_no else f"{e['no']}회 ({e['peak_date'].year})"
                        _labels[e["no"]] = lc[i % len(lc)].text_input(
                            f"{e['no']}회", value=_def, key=f"bm_lab_{bm_ticker}_{e['no']}")
                # 같은 이름이 겹치면 열이 사라지므로 번호를 붙여 구분
                _seen = {}
                for n, v in list(_labels.items()):
                    v = v.strip() or f"{n}회"
                    _labels[n] = v if v not in _seen.values() else f"{v} ({n}회)"
                    _seen[n] = _labels[n]
                ct = bm.comparison_table(sel_eps, _labels, at_day=ref_D if ref_D > 0 else None, close=bm_s)
                _hl = {"직전 상승률", "MDD", "반등 기간"}

                def _ct_style(row):
                    base = "background-color:rgba(238,138,156,.18);font-weight:700;" if row.name in _hl else ""
                    if row.name == "MDD":
                        base += "color:#c92a2a;"
                    return [base] * len(row)
                st.dataframe(ct.style.apply(_ct_style, axis=1), use_container_width=True,
                             height=35 * (len(ct) + 1) + 3)
                st.download_button("세로 비교표 CSV", ct.to_csv().encode("utf-8-sig"),
                                   file_name=f"하락장_회차비교_{bm_name}_{last_d:%Y%m%d}.csv", mime="text/csv",
                                   key="bm_csv_cmp")

    # ------------------------------------------------------------------
    # (2) 시장 비교 — 8개 시장의 현재 국면을 한 표로
    # ------------------------------------------------------------------
    with bm_cmp:
        st.caption("8개 시장을 같은 기준(최소 하락폭 · 저점 확정 반등폭)으로 돌려 지금 어느 국면인지, 과거 하락장과 비교해 "
                   "얼마나 깊은지 한 번에 봅니다. 처음 켤 때 8개 시장 전체 시세를 받느라 시간이 걸리고, 이후 1시간은 캐시를 씁니다.")
        mc1, mc2, mc3 = st.columns([1.3, 1.6, 4])
        with mc1:
            cmp_drop = st.number_input("최소 하락폭 (%)", 5.0, 95.0, 20.0, 1.0, key="bm_cmp_drop")
        with mc2:
            cmp_reb = st.number_input("저점 확정 최소 반등폭 (%)", 5.0, 1000.0, 80.0, 5.0, key="bm_cmp_reb")
        with mc3:
            st.write("")
            cmp_on = st.toggle("8개 시장 불러와 비교하기", value=False, key="bm_cmp_on")
        if cmp_on:
            rows, paths = [], {}
            prog = st.progress(0.0, text="시세 받는 중…")
            for i, (nm, tk) in enumerate(BEAR_ASSETS.items()):
                prog.progress((i + 1) / len(BEAR_ASSETS), text=f"{nm} 계산 중…")
                s_, _, err_ = get_bear_price(tk)
                if s_.empty:
                    rows.append({"시장": nm, "상태": f"오류: {err_}"})
                    continue
                eps_ = get_bear_episodes(tk, float(cmp_drop), float(cmp_reb))
                c_ = bear_current_state(s_, eps_, float(cmp_drop), float(cmp_reb))
                done_ = [e for e in eps_ if e["trough_confirmed"]]
                rec_ = [e for e in done_ if e["recovered"]]
                row = {"시장": nm, "자료 시작": s_.index[0].date(), "최근 종가": c_["last"],
                       "누적 고점일": c_["ath_d"].date(), "누적 고점 대비": c_["dd_ath"]}
                if c_["mode"] == "falling":
                    e = c_["ep"]
                    row.update({"상태": f"{e['no']}회 하락장 (저점 잠정)", "진행 회차 고점일": e["peak_date"].date(),
                                "진행 회차 MDD": e["mdd"], "고점 후 일수": c_["days_peak"],
                                "저점 대비 반등": c_["from_trough"],
                                "과거 중 더 깊었던 비율": (sum(1 for x in done_ if x["mdd"] < e["mdd"]) / len(done_) * 100
                                                    if done_ else None)})
                else:
                    unrec = c_["unrecovered"]
                    row.update({"상태": "상승 국면" if not unrec else f"상승 국면 (미회복 {len(unrec)}건)",
                                "진행 회차 고점일": c_["cand_d"].date(), "진행 회차 MDD": c_["dd_cand"],
                                "고점 후 일수": (c_["last_d"] - c_["cand_d"]).days, "저점 대비 반등": None,
                                "과거 중 더 깊었던 비율": None})
                row.update({
                    "회차 수": len(eps_),
                    "과거 평균 MDD": float(pd.Series([e["mdd"] for e in done_]).mean()) if done_ else None,
                    "과거 중앙 하락기간": bm.fmt_days(float(pd.Series([e["fall_days"] for e in done_]).median())) if done_ else "—",
                    "과거 중앙 반등기간": bm.fmt_days(float(pd.Series([e["rebound_days"] for e in rec_]).median())) if rec_ else "—",
                })
                rows.append(row)
                rp, _ = bm.worst_peak_in_window(s_, pd.Timestamp(s_.index[-1].year, 1, 1))
                if rp is not None and (s_.index[-1] - rp).days > 0:
                    paths[nm] = (rp, bm.peak_path(s_, rp, (s_.index[-1] - rp).days))
            prog.empty()
            cmp_df = pd.DataFrame(rows)
            _pcols = ["누적 고점 대비", "진행 회차 MDD", "저점 대비 반등", "과거 평균 MDD", "과거 중 더 깊었던 비율"]
            st.dataframe(
                _bm_style_table(cmp_df, pct_up=["저점 대비 반등"], pct_dn=["누적 고점 대비", "진행 회차 MDD", "과거 평균 MDD"],
                                fmt={"최근 종가": "{:,.2f}", "고점 후 일수": "{:,.0f}", "회차 수": "{:,.0f}",
                                     **{c: "{:+.1f}%" for c in _pcols if c != "과거 중 더 깊었던 비율"},
                                     "과거 중 더 깊었던 비율": "{:.0f}%"}),
                use_container_width=True, hide_index=True)
            st.caption("'진행 회차'는 하락장 중이면 그 회차의 고점·MDD(잠정), 상승 국면이면 직전 저점 이후 최고점(고점 후보)과 "
                       "그 대비 현재 낙폭입니다. '과거 중 더 깊었던 비율'은 저점이 확정된 과거 회차 중 MDD가 현재보다 깊었던 비율 — "
                       "낮을수록 이미 역사적으로 깊은 하락입니다.")
            ok = cmp_df.dropna(subset=["누적 고점 대비"]) if "누적 고점 대비" in cmp_df else pd.DataFrame()
            if not ok.empty:
                gc1, gc2 = st.columns(2)
                with gc1:
                    figb = go.Figure()
                    figb.add_trace(go.Bar(y=ok["시장"], x=ok["누적 고점 대비"], orientation="h", name="누적 고점 대비",
                                          marker_color=BM_DD_C, texttemplate="%{x:.1f}%", textposition="outside"))
                    figb.add_trace(go.Bar(y=ok["시장"], x=ok["진행 회차 MDD"], orientation="h", name="진행 회차 고점 대비 최대",
                                          marker_color="#f08c9c", texttemplate="%{x:.1f}%", textposition="outside"))
                    figb.add_vline(x=-cmp_drop, line_dash="dot", line_color=BM_PEAK_C)
                    apply_title_and_legend(figb, "<b>지금 얼마나 빠져 있나</b>", height=460)
                    figb.update_layout(barmode="group")
                    _xmin = float(pd.concat([ok["누적 고점 대비"], ok["진행 회차 MDD"]]).min())
                    figb.update_xaxes(ticksuffix="%", range=[min(_xmin, -cmp_drop) * 1.22, 2])  # 막대 밖 라벨 여유
                    figb.update_yaxes(autorange="reversed")
                    st.plotly_chart(figb, use_container_width=True, config={'scrollZoom': False})
                with gc2:
                    figp = go.Figure()
                    figp.add_hline(y=100, line_color="#adb5bd", line_width=1)
                    for i, (nm, (rp, p)) in enumerate(paths.items()):
                        figp.add_trace(go.Scatter(x=p.index, y=p.values, mode="lines", name=f"{nm} ({rp:%m-%d})",
                                                  line=dict(color=BM_EP_COLORS[i % len(BM_EP_COLORS)], width=1.8),
                                                  hovertemplate=f"{nm} {rp:%Y-%m-%d} 고점" +
                                                                "<br>고점 후 %{x}일 · %{y:.2f}<extra></extra>"))
                    apply_title_and_legend(figp, "<b>올해 고점(이후 낙폭 최대일) = 100 경로</b>", height=460)
                    figp.update_xaxes(title_text="고점 후 경과일", ticksuffix="일")
                    figp.update_yaxes(title_text="고점 = 100")
                    st.plotly_chart(figp, use_container_width=True, config={'scrollZoom': False})
            st.download_button("시장 비교 CSV", cmp_df.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"하락장_시장비교_{datetime.date.today():%Y%m%d}.csv", mime="text/csv",
                               key="bm_csv_market")

    # ------------------------------------------------------------------
    # (3) 데이터 관리
    # ------------------------------------------------------------------
    with bm_data:
        st.caption("모든 시세는 야후 파이낸스 일별 종가(액면분할 반영 · 배당 미반영)를 전체 기간으로 받아 1시간 캐시합니다. "
                   "회차 탐지 규칙과 표의 정의는 저장소의 bear_market.py 맨 위에 적어 두었습니다.")
        dc1, dc2 = st.columns([2, 3])
        with dc1:
            if st.button("🔄 시세 캐시 비우고 다시 받기", key="bm_clear"):
                get_bear_price.clear()
                get_bear_episodes.clear()
                st.success("캐시를 비웠습니다. 다음 조회 때 새로 받습니다.")
        with dc2:
            data_on = st.toggle("8개 시장 자료 현황 보기", value=False, key="bm_data_on")
        if data_on:
            info = []
            for nm, tk in BEAR_ASSETS.items():
                s_, fetched_, err_ = get_bear_price(tk)
                _chg = s_.pct_change() if not s_.empty else pd.Series(dtype=float)
                _big = _chg[_chg.abs() >= 0.25]
                info.append({"시장": nm, "티커": tk,
                             "시작일": s_.index[0].date() if not s_.empty else None,
                             "마지막일": s_.index[-1].date() if not s_.empty else None,
                             "거래일 수": len(s_), "최근 종가": float(s_.iloc[-1]) if not s_.empty else None,
                             "하루 ±25% 이상": ", ".join(f"{d:%Y-%m-%d}({v * 100:+.0f}%)" for d, v in _big.items()) or "없음",
                             "받은 시각": fetched_, "오류": err_ or ""})
            st.dataframe(_bm_style_table(pd.DataFrame(info), fmt={"최근 종가": "{:,.2f}", "거래일 수": "{:,.0f}"}),
                         use_container_width=True, hide_index=True)
            st.caption("'하루 ±25% 이상'은 데이터 점검용입니다. 다음 날 바로 되돌아가지 않고 지수·종목이 함께 움직였다면 실제 "
                       "급변(예: 2026-07-31 KOSPI +17.9% · 삼성전자 +26.8% · SK하이닉스 +30%)이고, 하루만 튀었다 돌아오면 "
                       "야후 데이터 오류일 수 있습니다. SK하이닉스 2000~2001년 구간은 감자 등 자본 변동이 반영된 값이라 "
                       "그 시기 회차는 참고만 하세요.")
        dl_name = st.selectbox("내려받을 시장", list(BEAR_ASSETS), index=list(BEAR_ASSETS).index("SOX"), key="bm_dl")
        dl_s, _, dl_err = get_bear_price(BEAR_ASSETS[dl_name])
        if dl_s.empty:
            st.warning(f"{dl_name} 시세가 없습니다 — {dl_err}")
        else:
            d1, d2 = st.columns(2)
            d1.download_button(f"{dl_name} 일별 종가 CSV ({len(dl_s):,}일)",
                               dl_s.rename("Close").to_frame().to_csv().encode("utf-8-sig"),
                               file_name=f"{dl_name}_close.csv", mime="text/csv", key="bm_dl_close")
            _eps_dl = get_bear_episodes(BEAR_ASSETS[dl_name], 20.0, 80.0)
            if _eps_dl:
                _full = bm.episodes_table(_eps_dl).merge(
                    bm.returns_table(_eps_dl).drop(columns=["고점일", "저점일", "회복일", "MDD"]), on="회차 · 고점 유형")
                d2.download_button(f"{dl_name} 하락장 회차 CSV (20%/80% 기준, {len(_eps_dl)}건)",
                                   _full.to_csv(index=False).encode("utf-8-sig"),
                                   file_name=f"{dl_name}_bear_episodes.csv", mime="text/csv", key="bm_dl_eps")
