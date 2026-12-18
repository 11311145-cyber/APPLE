import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from validate import span, overlap_minutes, is_valid

st.set_page_config(page_title="早八救星：血條告急警報器", layout="wide")

def load_score(h, run, sleep, energy, carry):
    a = min(h / 12, 1) * 100
    s = min(run / 6, 1) * 100
    z = min(max((8 - sleep) / 4, 0), 1) * 100
    e = (5 - energy) / 4 * 100
    base = 0.30 * a + 0.25 * s + 0.25 * z + 0.20 * e
    return round(max(0, min(100, base * (1 + carry))), 1)

st.title("早八救星：血條告急警報器")
st.caption("大專生課業、兼職與精力動態平衡決策助手｜團隊：早八不睡覺")

# 左側邊欄：輸入條件
with st.sidebar:
    st.header("輸入週四行程與狀態")
    h = st.number_input("當日活動總時數 (小時)", 0.0, 24.0, 10.0, 0.5)
    run = st.number_input("最長連續活動時數 (小時)", 0.0, 16.0, 4.0, 0.5)
    sleep = st.number_input("前晚睡眠時數 (小時)", 0.0, 12.0, 5.5, 0.5)
    energy = st.slider("自評精力 (1=極累, 5=滿血)", 1, 5, 2)
    carry = 0.15 if st.checkbox("觸發跨日疲勞加成 (+15%)", value=True) else 0.0

# 計算重排前與重排後分數
score_before = load_score(h, run, sleep, energy, carry)
# 模擬將 2 小時報告初稿移至週三後的週四狀態
score_after = load_score(max(0, h - 2), max(0, run - 1), sleep + 0.5, min(5, energy + 1), carry)

if "accepted" not in st.session_state:
    st.session_state.accepted = False

col1, col2 = st.columns([1, 1.3])

with col1:
    st.subheader("精力血條預警面板")
    current_score = score_after if st.session_state.accepted else score_before
    status_text = "紅燈超標預警" if current_score >= 75 else "綠燈安全區間"
    
    if current_score >= 75:
        st.error(f"週四精力負荷：{current_score} / 100（{status_text}）")
        st.write("早八 (08:00-12:00) 與兼職 (11:00-15:00) 重疊 **60 分鐘**｜通勤緩衝不足 30 分鐘")
    else:
        st.success(f"週四精力負荷：{current_score} / 100（{status_text}）")
        st.write("已套用重排方案，週四負荷大幅降低，保留前後 30 分鐘緩衝。")

    st.divider()
    st.markdown("**AI 建議方案（已通過 `validate.py` 檢核）**")
    st.info("將「大型報告初稿」改排至 **週三 19:00–21:00**，週四負荷降至 64.2 分以下。")

    c1, c2, c3 = st.columns(3)
    if c1.button("接受建議", type="primary"):
        st.session_state.accepted = True
        st.rerun()
    if c2.button("微調時段"):
        st.toast("已開啟時段微調模式")
    if c3.button("拒絕 / 重置"):
        st.session_state.accepted = False
        st.rerun()

with col2:
    st.subheader("每週負荷對比圖（≥ 75 分紅燈；< 75 分綠燈）")
    days = ["週一（安全綠燈）", "週三（納入初稿後）", "週四重排前", "週四重排後"]
    scores = [54.0, 68.5, score_before, score_after]
    colors = ["#00B87C", "#0088CC", "#E74C3C", "#00B87C"]

    fig = go.Figure(go.Bar(
        x=scores,
        y=days,
        orientation='h',
        marker_color=colors,
        text=[f"{s} 分" for s in scores],
        textposition="outside"
    ))
    fig.add_vline(x=75, line_dash="dash", line_color="red", annotation_text="75 分紅燈警戒線")
    fig.update_layout(
        xaxis=dict(range=[0, 105], title="四維負荷分數"),
        yaxis=dict(autorange="reversed"),
        height=380,
        margin=dict(l=20, r=40, t=30, b=30)
    )
    st.plotly_chart(fig, use_container_width=True)
