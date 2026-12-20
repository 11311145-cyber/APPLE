import os
import json
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from PIL import Image
from google import genai
from google.genai import types
from validate import span, overlap_minutes

st.set_page_config(page_title="早八救星：血條告急警報器", layout="wide")

SETTINGS_FILE = "user_settings.json"

def load_settings():
    default = {
        "target_name": "小明",
        "rules_text": (
            "A: 08:00-16:30\n"
            "A2: 09:30-18:00\n"
            "A6: 09:00-17:30\n"
            "A7: 10:00-18:30\n"
            "B: 13:30-22:00\n"
            "C: 14:00-22:30\n"
            "G: 18:00-22:00\n"
            "M2: 12:00-20:30\n"
            "休/例/特/國0: 休假（跳過）"
        )
    }
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                default.update(data)
        except Exception:
            pass
    return default

def save_settings(name, rules):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump({"target_name": name, "rules_text": rules}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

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

def find_free_slots(day_events, start_hour=8, end_hour=23, buf=30, min_dur=60):
    busy = []
    for _, row in day_events.iterrows():
        try:
            s, e = span(row["開始"], row["結束"], overnight=False)
            busy.append((max(start_hour * 60, s - buf), min(end_hour * 60, e + buf)))
        except Exception:
            continue
    busy.sort()

    merged = []
    for s, e in busy:
        if not merged or s > merged[-1][1]:
            merged.append([s, e])
        else:
            merged[-1][1] = max(merged[-1][1], e)

    free = []
    cur = start_hour * 60
    for s, e in merged:
        if s - cur >= min_dur:
            free.append((cur, s, s - cur))
        cur = max(cur, e)
    if end_hour * 60 - cur >= min_dur:
        free.append((cur, end_hour * 60, end_hour * 60 - cur))
    return free

def clean_json_text(text: str):
    raw = text.strip()
    fence = chr(96) * 3
    if raw.startswith(fence):
        parts = raw.split(fence)
        if len(parts) >= 2:
            raw = parts[1].strip()
            if raw.lower().startswith("json"):
                raw = raw[4:].strip()
    return json.loads(raw)

def parse_schedule_image(img: Image.Image, api_key: str):
    client = genai.Client(api_key=api_key)
    prompt = (
        "請讀取這張行事曆、課表或班表圖片中的所有行程。\n"
        "請嚴格只回傳 JSON 陣列格式（不要有 markdown 標記或多餘文字），每個元素必須包含：\n"
        '- "星期": 只能是 "週一", "週二", "週三", "週四", "週五", "週六", "週日" 其中之一\n'
        '- "類型": 只能是 "上課", "兼職", "作業" 其中之一\n'
        '- "名稱": 簡短行程名稱（字串）\n'
        '- "開始": 24小時制 HH:MM（例如 "08:20"）\n'
        '- "結束": 24小時制 HH:MM（例如 "12:10"）\n'
    )
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[img, prompt],
        config=types.GenerateContentConfig(temperature=0.1)
    )
    return clean_json_text(response.text)

def parse_roster_image(img: Image.Image, api_key: str, target_name: str, rules_text: str, week_hint: str):
    client = genai.Client(api_key=api_key)
    prompt = (
        f"這是一張多人代號式排班表。請找到姓名欄位為「{target_name}」的那一橫排。\n"
        f"班別代碼對照規則如下：\n{rules_text}\n\n"
        f"本次只需要讀取這個區間的班表：【{week_hint}】\n"
        "重要規定：\n"
        "1. 請嚴格只讀取上述指定區間（日期或週次）的欄位，其他週次的班不要輸出。\n"
        "2. 若該格代碼為休假（如：休、例、特、國0、空值或規則中標示休假者），請直接跳過不要輸出。\n"
        "3. 若格子上有直接標示時間（例如 0930-17 或 15-19），請優先使用格子上的時間。\n"
        "4. 請嚴格只回傳 JSON 陣列格式（不要有 markdown 標記或多餘文字），每個元素必須包含：\n"
        '   - "星期": 只能是 "週一", "週二", "週三", "週四", "週五", "週六", "週日" 其中之一\n'
        '   - "類型": 固定為 "兼職"\n'
        '   - "名稱": 格式為 "班別代碼(姓名)" 或 "兼職班別代碼"（例如 "A2班"）\n'
        '   - "開始": 24小時制 HH:MM（例如 "09:30"）\n'
        '   - "結束": 24小時制 HH:MM（例如 "18:00"）\n'
    )
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[img, prompt],
        config=types.GenerateContentConfig(temperature=0.1)
    )
    return clean_json_text(response.text)

def ai_recommend_shifts(summary_rows, api_key: str, shift_hours: float, max_load: int):
    client = genai.Client(api_key=api_key)
    prompt = (
        f"你是一位協助台灣大學生平衡課業與兼職的排班顧問。使用者預計每次排班約 {shift_hours} 小時，"
        f"且希望單日身體負荷分數不超過 {max_load} 分（滿分 100，≥ 75 為紅燈過載）。\n"
        "以下是去識別化後的每週課表與目前負荷分析數據：\n"
        f"{json.dumps(summary_rows, ensure_ascii=False, indent=2)}\n\n"
        "請用繁體中文回答，提供：\n"
        "1. **最適合排班的日子（前 3 名）**：列出具體星期、建議排班時段（必須落在可用空檔內）、預估加上班後的負荷評估。\n"
        "2. **不建議排班 / 建議劃休日**：說明原因（例如隔天有早八、課太滿、或排班後會爆紅燈）。\n"
        "3. **一句貼心的體力提醒**。\n"
        "請條列清晰、簡短好讀。"
    )
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.3)
    )
    return response.text.strip()

def has_real_overlap(matches):
    for i in range(len(matches)):
        for j in range(i + 1, len(matches)):
            s1, e1 = matches[i][2], matches[i][3]
            s2, e2 = matches[j][2], matches[j][3]
            if max(s1, s2) < min(e1, e2):
                return True
    return False

def build_timetable_html(df, start_hour=8, end_hour=23):
    days = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]
    color_map = {"上課": "#D6EAF8", "兼職": "#FDEBD0", "作業": "#E8DAEF"}
    border_map = {"上課": "#2E86C1", "兼職": "#CA6F1E", "作業": "#8E44AD"}

    html = """
    <style>
        .timetable { width: 100%; border-collapse: collapse; font-size: 13px; text-align: center; }
        .timetable th { background-color: #1B2631; color: white; padding: 8px; border: 1px solid #BDC3C7; }
        .timetable td { border: 1px solid #D5D8DC; padding: 4px; vertical-align: middle; min-width: 95px; height: 46px; }
        .time-col { background-color: #F4F6F7; font-weight: bold; width: 65px; }
        .sub-item { padding: 3px 4px; margin: 2px 0; border-radius: 4px; font-size: 12px; }
    </style>
    <table class="timetable"><tr><th>時間</th>
    """
    for d in days:
        html += f"<th>{d}</th>"
    html += "</tr>"

    for h in range(start_hour, end_hour):
        slot_s, slot_e = h * 60, (h + 1) * 60
        html += f"<tr><td class='time-col'>{h:02d}:00</td>"
        for d in days:
            matches = []
            sub = df[df["星期"] == d]
            for _, r in sub.iterrows():
                try:
                    s, e = span(r["開始"], r["結束"])
                    if s < slot_e and e > slot_s:
                        matches.append((r["類型"], r["名稱"], s, e, r["開始"], r["結束"]))
                except Exception:
                    continue
            matches.sort(key=lambda x: x[2])

            if not matches:
                html += "<td></td>"
            elif len(matches) == 1:
                t, name, _, _, st_t, ed_t = matches[0]
                bg = color_map.get(t, "#EAEDED")
                bd = border_map.get(t, "#7F8C8D")
                html += f"<td style='background-color:{bg}; border-left: 4px solid {bd};'><b>[{t}]</b><br>{name}<br><span style='font-size:10px;color:#555;'>{st_t}–{ed_t}</span></td>"
            elif has_real_overlap(matches):
                items_html = "<br>".join([f"[{t}] {n} ({st_t}–{ed_t})" for t, n, _, _, st_t, ed_t in matches])
                html += f"<td style='background-color:#FADBD8; border: 2px solid #E74C3C; color:#922B21;'><b>衝突</b><br>{items_html}</td>"
            else:
                blocks = ""
                for t, name, _, _, st_t, ed_t in matches:
                    bg = color_map.get(t, "#EAEDED")
                    bd = border_map.get(t, "#7F8C8D")
                    blocks += f"<div class='sub-item' style='background-color:{bg}; border-left: 3px solid {bd};'><b>[{t}]</b> {name} <span style='font-size:10px;color:#555;'>({st_t}–{ed_t})</span></div>"
                html += f"<td>{blocks}</td>"
        html += "</tr>"
    html += "</table>"
    return html

time_options = [f"{h:02d}:{m:02d}" for h in range(6, 24) for m in (0, 10, 20, 30, 40, 50)]
days_order = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]

default_rows = [
    {"星期": "週一", "類型": "上課", "名稱": "會計學", "開始": "08:20", "結束": "11:10"},
    {"星期": "週一", "類型": "兼職", "名稱": "門市晚班", "開始": "17:00", "結束": "21:00"},
    {"星期": "週三", "類型": "上課", "名稱": "統計學", "開始": "09:20", "結束": "12:10"},
    {"星期": "週四", "類型": "上課", "名稱": "早八程式設計", "開始": "08:20", "結束": "12:10"},
    {"星期": "週四", "類型": "兼職", "名稱": "早午班", "開始": "11:00", "結束": "15:00"},
    {"星期": "週四", "類型": "作業", "名稱": "大型報告初稿", "開始": "19:00", "結束": "21:00"},
]

if "schedule" not in st.session_state:
    st.session_state.schedule = default_rows.copy()
if "ai_shift_advice" not in st.session_state:
    st.session_state.ai_shift_advice = ""

st.title("早八救星：血條告急警報器")
st.caption("大專生課業、兼職與精力動態平衡決策助手｜團隊：早八不睡覺")

with st.sidebar:
    st.header("1. 上傳圖片自動辨識")
    api_key = st.secrets.get("GEMINI_API_KEY", "") if hasattr(st, "secrets") else ""
    if not api_key:
        api_key = st.text_input("輸入 Gemini API Key", type="password", help="於 Google AI Studio 免費申請")

    img_mode = st.radio(
        "選擇圖片類型",
        ["一般課表 / 行事曆（含時間）", "代號式班表（依姓名與規則）"]
    )

    if img_mode == "代號式班表（依姓名與規則）":
        saved = load_settings()
        target_name = st.text_input("輸入你在班表上的姓名", value=saved["target_name"])
        week_hint = st.text_input("要匯入哪一週 / 日期區間", value="第 1 週（或例如 12/14-12/20）")
        rules_text = st.text_area("輸入班別代碼規則（可自行修改）", value=saved["rules_text"], height=180)
        if st.button("💾 儲存我的姓名與排班規則", use_container_width=True):
            save_settings(target_name.strip(), rules_text)
            st.success("已自動儲存！下次不用重打。")

    uploaded_img = st.file_uploader("上傳課表 / 班表截圖", type=["png", "jpg", "jpeg"])

    if uploaded_img:
        img = Image.open(uploaded_img)
        st.image(img, caption="已上傳預覽", use_container_width=True)
        if st.button("AI 辨識並匯入星期表", type="primary", use_container_width=True):
            if not api_key:
                st.error("請先填入 Gemini API Key！")
            elif img_mode == "代號式班表（依姓名與規則）" and not target_name.strip():
                st.error("請先輸入你在班表上的姓名！")
            else:
                with st.spinner("Gemini 正在讀取圖片並轉換時間..."):
                    try:
                        if img_mode == "代號式班表（依姓名與規則）":
                            save_settings(target_name.strip(), rules_text)
                            parsed = parse_roster_image(img, api_key, target_name.strip(), rules_text, week_hint.strip())
                        else:
                            parsed = parse_schedule_image(img, api_key)

                        valid_items = []
                        for item in parsed:
                            if all(k in item for k in ("星期", "類型", "名稱", "開始", "結束")):
                                if item["星期"] in days_order:
                                    valid_items.append(item)
                        if valid_items:
                            st.session_state.schedule.extend(valid_items)
                            st.success(f"成功辨識並匯入 {len(valid_items)} 筆行程！")
                            st.rerun()
                        else:
                            st.warning("沒有辨識到符合格式的行程，請確認姓名、週次與圖片是否清晰。")
                    except Exception as e:
                        st.error(f"辨識失敗：{e}")

    st.divider()
    st.header("2. 手動新增上課 / 班表")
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
                    "星期": sel_day, "類型": sel_type,
                    "名稱": sel_name.strip() or sel_type,
                    "開始": sel_start, "結束": sel_end,
                })
                st.success(f"已新增：{sel_day} {sel_start}–{sel_end} {sel_name}")

    col_reset, col_clear = st.columns(2)
    if col_reset.button("恢復範例", use_container_width=True):
        st.session_state.schedule = default_rows.copy()
        st.rerun()
    if col_clear.button("全部清空", use_container_width=True):
        st.session_state.schedule = []
        st.rerun()
    if st.button("僅清除兼職（保留課表）", use_container_width=True):
        st.session_state.schedule = [r for r in st.session_state.schedule if r["類型"] != "兼職"]
        st.rerun()

    st.divider()
    st.header("3. 緩衝與精力設定")
    buf_min = st.number_input("通勤緩衝時間 (分鐘)", 0, 60, 30, 5)
    sleep = st.number_input("前晚睡眠時數 (小時)", 0.0, 12.0, 5.5, 0.5)
    energy = st.slider("自評精力 (1=極累, 5=滿血)", 1, 5, 2)
    carry = 0.15 if st.checkbox("觸發跨日疲勞加成 (+15%)", value=True) else 0.0

df = pd.DataFrame(st.session_state.schedule)
tab0, tab1, tab2, tab3, tab4 = st.tabs([
    "每週課表 / 班表",
    "AI 推薦可排班日與身體負荷表",
    "精力血條與衝突預警",
    "自動排休息時間",
    "管理我的行程（可直接編輯）"
])

if df.empty:
    st.info("目前行程表是空的，請從左側上傳圖片或使用選單新增！")
else:
    day_scores = {}
    conflicts = []
    body_load_rows = []
    ai_summary_payload = []

    for i_idx, d in enumerate(days_order):
        sub = df[df["星期"] == d].reset_index(drop=True)
        total_min, max_run, spans = 0, 0, []
        class_h, work_h, hw_h = 0.0, 0.0, 0.0

        for _, r in sub.iterrows():
            try:
                s, e = span(r["開始"], r["結束"])
                dur = e - s
                total_min += dur
                max_run = max(max_run, dur)
                spans.append((s, e, r["名稱"]))
                if r["類型"] == "上課":
                    class_h += dur / 60
                elif r["類型"] == "兼職":
                    work_h += dur / 60
                else:
                    hw_h += dur / 60
            except Exception:
                continue

        for i in range(len(spans)):
            for j in range(i + 1, len(spans)):
                ov = overlap_minutes((spans[i][0], spans[i][1]), (spans[j][0], spans[j][1]))
                if ov > 0:
                    conflicts.append(f"**{d}**：`{spans[i][2]}` 與 `{spans[j][2]}` 重疊 **{ov} 分鐘**")

        sc = load_score(total_min / 60, max_run / 60, sleep, energy, carry)
        day_scores[d] = sc

        free_slots = find_free_slots(sub, start_hour=8, end_hour=23, buf=buf_min, min_dur=120)
        free_text = "、".join([f"{fmt_min(fs)}–{fmt_min(fe)}" for fs, fe, _ in free_slots]) if free_slots else "無連續 ≥2hr 空檔"

        next_day = days_order[(i_idx + 1) % 7]
        next_sub = df[(df["星期"] == next_day) & (df["類型"] == "上課")]
        next_has_early = any(span(r["開始"], r["結束"])[0] <= 9 * 60 for _, r in next_sub.iterrows())

        if sc >= 75:
            status = "🔴 紅燈過載"
            action = "建議休假 / 拆分作業"
        elif sc >= 55:
            status = "🟡 黃燈偏累"
            action = "適合短班或休息"
        else:
            status = "🟢 綠燈充裕"
            action = "適合排班"

        body_load_rows.append({
            "星期": d,
            "上課(hr)": round(class_h, 1),
            "兼職(hr)": round(work_h, 1),
            "作業(hr)": round(hw_h, 1),
            "總活動(hr)": round(total_min / 60, 1),
            "身體負荷分數": sc,
            "狀態": status,
            "隔天有早八": "是" if next_has_early else "否",
            "可用排班空檔": free_text,
            "建議": action,
        })

        ai_summary_payload.append({
            "星期": d,
            "目前總活動時數": round(total_min / 60, 1),
            "目前負荷分數": sc,
            "隔天是否有早八": next_has_early,
            "可用排班空檔(已扣通勤緩衝)": free_text,
        })

    present_days = [d for d in days_order if d in df["星期"].unique()]

    with tab0:
        st.subheader("每週上課與上班時間表")
        st.markdown("圖例：藍色＝上課 ｜ 橘色＝兼職 ｜ 紫色＝作業 ｜ 紅色＝**時間重疊衝突**")
        st.markdown(build_timetable_html(df, start_hour=8, end_hour=23), unsafe_allow_html=True)

    with tab1:
        st.subheader("每週身體負荷表（含可排班空檔與隔日早八風險）")
        load_df = pd.DataFrame(body_load_rows)
        st.dataframe(load_df, use_container_width=True, hide_index=True)

        st.divider()
        st.subheader("AI 推薦可排班日")
        c_s1, c_s2, c_s3 = st.columns([1, 1, 1.2])
        with c_s1:
            want_hours = st.number_input("預計單次上班時數 (小時)", 2.0, 10.0, 4.0, 0.5)
        with c_s2:
            max_load = st.slider("可接受的最高身體負荷分數", 50, 90, 74, 1)
        with c_s3:
            st.write("")
            st.write("")
            ask_ai = st.button("AI 產生最佳排班建議", type="primary", use_container_width=True)

        if ask_ai:
            if not api_key:
                st.error("請先在左側邊欄或 Streamlit Secrets 設定 GEMINI_API_KEY！")
            else:
                with st.spinner("AI 正在評估你的課表空檔、隔日早八與身體負荷..."):
                    try:
                        for row in ai_summary_payload:
                            sim_h = row["目前總活動時數"] + want_hours
                            row["模擬排班後預估負荷分數"] = load_score(sim_h, max(want_hours, 4.0), sleep, energy, carry)
                        st.session_state.ai_shift_advice = ai_recommend_shifts(
                            ai_summary_payload, api_key, want_hours, max_load
                        )
                    except Exception as e:
                        st.error(f"AI 分析失敗：{e}")

        if st.session_state.ai_shift_advice:
            st.info(st.session_state.ai_shift_advice)
        else:
            st.caption("上傳課表或調整行程後，點擊上方按鈕即可由 Gemini 依據身體負荷表推薦最適合排班的日子。")

    with tab2:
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
                x=y_scores, y=x_days, orientation="h",
                marker_color=colors, text=[f"{s} 分" for s in y_scores], textposition="outside"
            ))
            fig.add_vline(x=75, line_dash="dash", line_color="red", annotation_text="75 分紅燈警戒線")
            fig.update_layout(
                xaxis=dict(range=[0, 105], title="四維負荷分數"),
                yaxis=dict(autorange="reversed"),
                height=360, margin=dict(l=20, r=40, t=30, b=30)
            )
            st.plotly_chart(fig, use_container_width=True)

    with tab3:
        st.subheader(f"系統自動建議之休息空檔（已保留前後 {buf_min} 分鐘通勤緩衝）")
        min_rest = st.slider("最短可安排休息時間 (分鐘)", 30, 180, 60, 15)
        for d in present_days:
            sub = df[df["星期"] == d]
            rests = find_free_slots(sub, start_hour=8, end_hour=23, buf=buf_min, min_dur=min_rest)
            with st.expander(f"{d}（負荷 {day_scores[d]} 分｜找到 {len(rests)} 個建議休息時段）", expanded=True):
                if rests:
                    for rs, re, dur in rests:
                        label = "建議午休 / 補眠" if dur >= 120 else "建議短暫休息 / 放空"
                        st.write(f"- **{fmt_min(rs)} – {fmt_min(re)}**（共 **{dur} 分鐘**）→ {label}")
                else:
                    st.write("這天行程排太滿，找不到足夠的連續休息空檔！")

    with tab4:
        st.subheader("直接編輯或刪除行程（像 Excel 一樣點兩下修改）")
        edited_df = st.data_editor(
            df,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            column_config={
                "星期": st.column_config.SelectboxColumn("星期", options=days_order, required=True),
                "類型": st.column_config.SelectboxColumn("類型", options=["上課", "兼職", "作業"], required=True),
                "名稱": st.column_config.TextColumn("名稱", required=True),
                "開始": st.column_config.SelectboxColumn("開始", options=time_options, required=True),
                "結束": st.column_config.SelectboxColumn("結束", options=time_options, required=True),
            },
            key="schedule_editor"
        )
        if st.button("💾 儲存修改並更新課表", type="primary"):
            cleaned = edited_df.dropna(subset=["星期", "類型", "名稱", "開始", "結束"])
            st.session_state.schedule = cleaned.to_dict("records")
            st.success("已更新！所有課表、衝突警報與負荷分數皆已重新計算。")
            st.rerun()
