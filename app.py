import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from validate import span, overlap_minutes

st.set_page_config(page_title="早八救星：血條告急警報器", layout="wide")

def load_score(h, run, sleep, energy, carry):
    a = min(h / 12, 1) * 100
    s = min(run / 6, 1) * 100
    z = min(max((8 - sleep) / 4, 0), 1) * 100
    e = (5 - energy) / 4 * 100
    base = 0.30 * a + 0.25 * s + 0.25 * z + 0.20 * e
    return round(max(0, min(100, base * (1 + carry))), 1)

def fmt_min(m):
    m = int(m) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"

def find_rest_slots(day_events, start_hour=8, end_hour=23, buf=30, min_rest=60):
    busy = []
    for _, row in day_events.iterrows():
        s, e = span(row["開始"], row["結束"], overnight=False)
        busy.append((max(start_hour * 60, s - buf), min(end_hour * 60, e + buf)))
    busy.sort()

    merged = []
    for s, e in busy:
        if not merged or s > merged[-1][1]:
            merged.append([s, e])
        else:
            merged[-1][1] = max(merged[-1][1], e)

    rests = []
    cur = start_hour * 60
    for s, e in merged:
        if s - cur >= min_rest:
            rests.append((cur, s, s - cur))
        cur = max(cur, e)
    if end_hour * 60 - cur >= min_rest:
        rests.append((cur, end_hour * 60, end_hour * 60 - cur))
    return rests

time_options = [f"{h:02d}:{m:02d}" for h in range(6, 24) for m in (0, 30)]
days_order = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]

default_rows = [
    {"星期": "週一", "類型": "上課", "名稱": "會計學", "開始": "08:00", "結束": "11:00"},
    {"星期": "週一", "類型": "兼職", "名稱": "門市晚班", "開始": "17:00", "結束": "21:00"},
    {"星期": "週三", "類型": "上課", "名稱": "統計學", "開始": "09:00", "結束": "12:00"},
    {"星期": "週四", "類型": "上課", "名稱": "早八程式設計", "開始": "08:00", "結束": "12:00"},
    {"星期": "週四", "類型": "兼職", "名稱": "早午班", "開始": "11:00", "結束": "15:00"},
    {"星期": "週四", "類型": "作業", "名稱": "大型報告初稿", "開始": "19:00", "結束": "21:00"},
]

if "schedule" not in st.session_state:
    st.session_state.schedule = default_rows.copy()

st.title("早八救星：血條告急警報器")
st.caption("大專生課業、兼職與精力動態平衡決策助手｜團隊：早八不睡覺")

with st.sidebar:
    st.header("1. 新增上課 / 班表")
    with st.form("add_event_form", clear_on_submit=False):
        sel_day = st.selectbox("星期幾", days_order, index=3)
        sel_type = st.selectbox("類型", ["上課", "兼職", "作業"])
        sel_name = st.text_input("名稱（例如：經濟學、晚班）", value="打工")
        c1, c2 = st.columns(2)
        with c1:
            sel_start = st.selectbox("開始時間", time_options, index=time_options.index("18:00"))
        with c2:
            sel_end = st.selectbox("結束時間", time_options, index=time_options.index("22:00"))
        submitted = st.form_submit_button("＋ 新增到行程表", use_container_width=True)

        if submitted:
            if time_options.index(sel_end) <= time_options.index(sel_start):
                st.error("結束時間必須晚於開始時間！")
            else:
                st.session_state.schedule.append({
                    "星期": sel_day,
                    "類型": sel_type,
                    "名稱": sel_name.strip() or sel_type,
                    "開始": sel_start,
                    "結束": sel_end,
                })
                st.success(f"已新增：{sel_day} {sel_start}–{sel_end} {sel_name}")

    col_reset, col_clear = st.columns(2)
    if col_reset.button("恢復範例", use_container_width=True):
        st.session_state.schedule = default_rows.copy()
        st.rerun()
    if col_clear.button("全部清空", use_container_width=True):
        st.session_state.schedule = []
        st.rerun()

    st.divider()
    st.header("2. 緩衝與精力設定")
    buf_min = st.number_input("通勤緩衝時間 (分鐘)", 0, 60, 30, 5)
    sleep = st.number_input("前晚睡眠時數 (小時)", 0.0, 12.0, 5.5, 0.5)
    energy = st.slider("自評精力 (1=極累, 5=滿血)", 1, 5, 2)
    carry = 0.15 if st.checkbox("觸發跨日疲勞加成 (+15%)", value=True) else 0.0

df = pd.DataFrame(st.session_state.schedule)

tab1, tab2, tab3 = st.tabs(["精力血條與衝突預警", "自動排休息時間", "管理我的行程"])

if df.empty:
    st.info("目前行程表是空的，請從左側選單新增你的上課或兼職時間！")
else:
    present_days = [d for d in days_order if d in df["星期"].unique()]
    day_scores = {}
    conflicts = []

    for d in present_days:
        sub = df[df["星期"] == d].reset_index(drop=True)
        total_min = 0
        max_run = 0
        spans = []
        for _, r in sub.iterrows():
            s, e = span(r["開始"], r["結束"])
            dur = e - s
            total_min += dur
            max_run = max(max_run, dur)
            spans.append((s, e, r["名稱"]))

        for i in range(len(spans)):
            for j in range(i + 1, len(spans)):
                ov = overlap_minutes((spans[i][0], spans[i][1]), (spans[j][0], spans[j][1]))
                if ov > 0:
                    conflicts.append(f"**{d}**：`{spans[i][2]}` 與 `{spans[j][2]}` 重疊 **{ov} 分鐘**")

        day_scores[d] = load_score(total_min / 60, max_run / 60, sleep, energy, carry)

    with tab1:
        col1, col2 = st.columns([1, 1.3])
        with col1:
            st.subheader("衝突與紅燈警報")
            if conflicts:
                for c in conflicts:
                    st.error(c)
            else:
                st.success("恭喜！所有課表與班表皆無時間重疊衝突。")

            high_days = [d for d, sc in day_scores.items() if sc >= 75]
            if high_days:
                st.warning(f"高負荷紅燈警戒日：{', '.join(high_days)}（建議優先安排休息或拆分任務）")

        with col2:
            st.subheader("每日負荷分數對比（≥ 75 分紅燈）")
            x_days = list(day_scores.keys())
            y_scores = list(day_scores.values())
            colors = ["#E74C3C" if s >= 75 else "#00B87C" for s in y_scores]

            fig = go.Figure(go.Bar(
                x=y_scores,
                y=x_days,
                orientation="h",
                marker_color=colors,
                text=[f"{s} 分" for s in y_scores],
                textposition="outside"
            ))
            fig.add_vline(x=75, line_dash="dash", line_color="red", annotation_text="75 分紅燈警戒線")
            fig.update_layout(
                xaxis=dict(range=[0, 105], title="四維負荷分數"),
                yaxis=dict(autorange="reversed"),
                height=360,
                margin=dict(l=20, r=40, t=30, b=30)
            )
            st.plotly_chart(fig, use_container_width=True)

    with tab2:
        st.subheader(f"系統自動建議之休息空檔（已保留前後 {buf_min} 分鐘通勤緩衝）")
        min_rest = st.slider("最短可安排休息時間 (分鐘)", 30, 180, 60, 15)
        for d in present_days:
            sub = df[df["星期"] == d]
            rests = find_rest_slots(sub, start_hour=8, end_hour=23, buf=buf_min, min_rest=min_rest)
            with st.expander(f"{d}（負荷 {day_scores[d]} 分｜找到 {len(rests)} 個建議休息時段）", expanded=True):
                if rests:
                    for rs, re, dur in rests:
                        label = "建議午休 / 補眠" if dur >= 120 else "建議短暫休息 / 放空"
                        st.write(f"- **{fmt_min(rs)} – {fmt_min(re)}**（共 **{dur} 分鐘**）→ {label}")
                else:
                    st.write("這天行程排太滿，找不到足夠的連續休息空檔！")

    with tab3:
        st.subheader("目前已加入的行程")
        for idx, row in df.iterrows():
            c_info, c_del = st.columns([5, 1])
            c_info.write(f"**{row['星期']}** ｜ `{row['類型']}` {row['名稱']}（{row['開始']}–{row['結束']}）")
            if c_del.button("刪除", key=f"del_{idx}"):
                st.session_state.schedule.pop(idx)
                st.rerun()
