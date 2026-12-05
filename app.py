import streamlit as st
import pandas as pd
import datetime
import json
import gspread
from google.oauth2.service_account import Credentials
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from pathlib import Path
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
from io import BytesIO
from xml.sax.saxutils import escape
import streamlit.components.v1 as components

# --- 1. 基本設定 ---
st.set_page_config(page_title="ALOHA Mentoring Base Pro", layout="wide")
COLUMNS = ["日付", "種別", "担当メンター", "生徒氏名", "学年", "文理", "試験名", "課題", "データJSON", "講師用メモ"]

# --- 2. ブラウザ離脱防止アラート ---
components.html(
    """
    <script>
    window.onbeforeunload = function() { return "入力内容が保存されない可能性があります。離れますか？"; };
    </script>
    """, height=0,
)

# --- 3. Google Sheets 接続関数 ---
def get_gspread_client():
    try:
        if "gspread_credentials" not in st.secrets: return None
        creds_dict = dict(st.secrets["gspread_credentials"])
        scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
        creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
        return gspread.authorize(creds)
    except Exception as e:
        st.error(f"認証エラー: {e}"); return None

def get_worksheet():
    client = get_gspread_client()
    if client:
        try:
            sheet_url = st.secrets["connections"]["gsheets"]["spreadsheet"]
            sheet = client.open_by_url(sheet_url)
            return sheet.worksheet("logs")
        except Exception as e:
            st.error(f"シート取得エラー: {e}")
    return None

def load_data():
    with st.spinner("スプレッドシートから最新データを読み込んでいます..."):
        ws = get_worksheet()
        if ws:
            try:
                data = ws.get_all_records()
                if data:
                    df = pd.DataFrame(data)
                    df['日付'] = pd.to_datetime(df['日付']).dt.date
                    return df
            except: pass
        return pd.DataFrame(columns=COLUMNS)

FONT_PATH = Path(__file__).parent / "fonts" / "ipaexg.ttf"

@st.cache_resource
def get_japanese_font():
    # 同梱フォントをPDFに埋め込む（CIDフォントは閲覧環境によって文字が表示されないため）
    if FONT_PATH.exists():
        pdfmetrics.registerFont(TTFont("IPAexGothic", str(FONT_PATH)))
        return "IPAexGothic"
    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    return "HeiseiKakuGo-W5"

def to_pdf_text(text):
    return escape(str(text)).replace(" ", "&nbsp;").replace("\n", "<br/>")

def create_pdf(df, student_name):
    buffer = BytesIO()
    font_name = get_japanese_font()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=45, leftMargin=45, topMargin=45, bottomMargin=45)
    title_style = ParagraphStyle("LogTitle", fontName=font_name, fontSize=16, leading=24, wordWrap="CJK")
    head_style = ParagraphStyle("LogHead", fontName=font_name, fontSize=11, leading=17, wordWrap="CJK")
    body_style = ParagraphStyle("LogBody", fontName=font_name, fontSize=10, leading=15, leftIndent=15, wordWrap="CJK")
    story = [Paragraph(to_pdf_text(f"指導記録まとめ: {student_name}"), title_style), Spacer(1, 12)]
    for _, row in df.iterrows():
        story.append(Paragraph(to_pdf_text(f"■ {row['日付']}　担当: {row['担当メンター']}"), head_style))
        story.append(Paragraph(to_pdf_text(f"課題: {row['課題']}"), body_style))
        story.append(Spacer(1, 10))
    doc.build(story)
    buffer.seek(0)
    return buffer

def create_report_pdf(report):
    buffer = BytesIO()
    font_name = get_japanese_font()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=45,
        leftMargin=45,
        topMargin=45,
        bottomMargin=45,
    )
    body_style = ParagraphStyle(
        "JapaneseReport",
        fontName=font_name,
        fontSize=10.5,
        leading=16,
        textColor=colors.black,
        wordWrap="CJK",
    )
    story = []
    for line in report.splitlines():
        if line:
            story.append(Paragraph(escape(line).replace(" ", "&nbsp;"), body_style))
        else:
            story.append(Spacer(1, 8))
    doc.build(story)
    buffer.seek(0)
    return buffer

# --- 4. セッション状態の初期化 ---
if 'actions' not in st.session_state: st.session_state.actions = []
if 'prev_actions' not in st.session_state: st.session_state.prev_actions = []
if 'dynamic_scores' not in st.session_state: st.session_state.dynamic_scores = []
if 'prev_target_scores' not in st.session_state: st.session_state.prev_target_scores = []  # 前回目標保持用
if 'edit_mode' not in st.session_state: st.session_state.edit_mode = False
if 'edit_index' not in st.session_state: st.session_state.edit_index = None
if 'edit_buffer' not in st.session_state: st.session_state.edit_buffer = {}
if 'reset_trigger' not in st.session_state: st.session_state.reset_trigger = 0

def reset_session():
    st.session_state.actions = []
    st.session_state.prev_actions = []
    st.session_state.dynamic_scores = []
    st.session_state.prev_target_scores = []
    st.session_state.edit_mode = False
    st.session_state.edit_index = None
    st.session_state.edit_buffer = {}
    st.session_state.reset_trigger += 1

# --- 5. メインUI ---
st.title("🎓 ALOHA Mentoring Base Pro")

col_top1, col_top2 = st.columns([3, 1])
with col_top1:
    m_type = st.segmented_control("指導種別", ["定期面談", "家庭教師"], default="家庭教師")
with col_top2:
    if st.button("🧹 全ての入力欄を完全リセット", use_container_width=True, type="primary"):
        reset_session()
        st.toast("フォームを完全にリセットしました")
        st.rerun()

tab_new, tab_alert, tab_search, tab_stats, tab_preview = st.tabs([
    "📝 面談記録入力", "⚠️ 未提出アラート", "🔍 過去ログ・PDF", "📈 指導詳細統計", "📄 レポート出力"
])

df_all = load_data()

prefix = f"v_{st.session_state.reset_trigger}_"
suffix = f"_edit_{st.session_state.edit_index}" if st.session_state.edit_mode else "_new"
final_suffix = f"{prefix}{suffix}"

# --- タブ1: 面談記録入力 ---
with tab_new:
    if st.session_state.edit_mode:
        st.warning("⚠️ 現在【編集モード】です。保存すると既存のデータが更新されます。")
        if st.button("編集をキャンセルして新規作成に戻る"):
            reset_session(); st.rerun()

    with st.container(border=True):
        c1, c2, c3 = st.columns([2, 2, 1])
        
        student_name = c1.text_input("生徒氏名", 
                                     value=st.session_state.edit_buffer.get("s_name", ""), 
                                     key=f"input_s_name_{final_suffix}")
        
        if c1.button("🔄 前回データを検索・読み込み"):
            if not student_name:
                st.error("生徒氏名を入力してから検索してください")
            else:
                with st.spinner(f"{student_name} 氏名の過去データを照合中..."):
                    res = df_all[df_all['生徒氏名'] == student_name]
                    if not res.empty:
                        last_row = res.iloc[-1]
                        last_json = json.loads(last_row['データJSON'])
                        st.session_state.prev_actions = last_json.get('actions', [])
                        
                        found_scores = []
                        for _, row in res[::-1].iterrows():
                            try:
                                js = json.loads(row['データJSON'])
                                if js.get('scores'): 
                                    found_scores = js.get('scores')
                                    break
                            except: pass
                        
                        st.session_state.prev_target_scores = found_scores
                        
                        if found_scores:
                            st.success(f"{last_row['日付']}のデータを取得（過去の目標点数データも発見しました）。")
                        else:
                            st.success(f"{last_row['日付']}のデータを取得（過去に目標点数の登録はありません）。")
                    else: 
                        st.warning("過去データなし")
        
        mentor_name = c2.text_input("担当メンター", 
                                    value=st.session_state.edit_buffer.get("m_name", ""), 
                                    key=f"input_m_name_{final_suffix}")
        
        stream_list = ["理系", "文系"]
        s_val = st.session_state.edit_buffer.get("stream", "理系")
        s_idx = stream_list.index(s_val) if s_val in stream_list else 0
        stream = c2.radio("文理", stream_list, index=s_idx, horizontal=True, key=f"input_stream_{final_suffix}")
        
        d_val = st.session_state.edit_buffer.get("date", datetime.date.today())
        date_val = c3.date_input("実施日", value=d_val, key=f"input_date_{final_suffix}")
        
        grade_list = ["中1", "中2", "中3", "高1", "高2", "高3", "既卒"]
        g_val = st.session_state.edit_buffer.get("grade", "高3")
        g_idx = grade_list.index(g_val) if g_val in grade_list else 5
        grade = c3.selectbox("学年", grade_list, index=g_idx, key=f"input_grade_{final_suffix}")

    sub1, sub2, sub3 = st.tabs(["✅ 1. 前回振り返り", "📊 2. 試験結果・課題認識", "🚀 3. ネクストアクション"])

    with sub1:
        if st.session_state.prev_actions:
            for i, p in enumerate(st.session_state.prev_actions):
                with st.container(border=True):
                    hidden_note = "　※前回レポート非表示（今回のレポートにも出力されません）" if not p.get('show_in_report', True) else ""
                    st.markdown(f"**【{p.get('subject','科目不明')}】**{hidden_note}")
                    details = f"方針: {p.get('policy','')} | 対象: {p.get('item','')} | 量: {p.get('amount','')} | 方法: {p.get('method','')} | 基準: {p.get('goal','')}"
                    st.caption(details)
                    col_a, col_b = st.columns([1, 2])
                    st.session_state.prev_actions[i]['status_num'] = col_a.number_input("達成度(%)", 0, 100, p.get('status_num', 100), 5, key=f"p_n_{i}_{final_suffix}")
                    st.session_state.prev_actions[i]['review_comment'] = col_b.text_area("進捗詳細・テスト結果", p.get('review_comment',''), key=f"p_r_{i}_{final_suffix}", height=70)
        else: st.info("生徒名入力後に前回データを読み込んでください。")

    with sub2:
        exam_name = st.text_input("試験名", value=st.session_state.edit_buffer.get("exam", ""), placeholder="例: 中間テスト", key=f"input_exam_{final_suffix}")
        
        if st.session_state.prev_target_scores:
            if st.button("🎯 前回の目標点数を再現する", use_container_width=True, type="secondary"):
                st.session_state.dynamic_scores = [
                    {"subject": s.get("subject", ""), "score": 0, "target": int(s.get("target", 0))}
                    for s in st.session_state.prev_target_scores
                ]
                st.rerun()
        else:
            st.caption("※この生徒の過去ログに目標点数のデータが見つからないため、再現ボタンは非表示です。新しく科目を追加して保存すると、次回から再現可能になります。")

        new_scores = []
        for i, item in enumerate(st.session_state.dynamic_scores):
            r = st.columns([2, 1, 1, 1, 0.5])
            sub_val = r[0].text_input("科目", value=item.get('subject',''), key=f"s_n_{i}_{final_suffix}")
            sc_val = r[1].number_input("点", value=int(item.get('score',0)), key=f"s_s_{i}_{final_suffix}")
            tg_val = r[2].number_input("目標", value=int(item.get('target',0)), key=f"s_t_{i}_{final_suffix}")
            r[3].markdown(f"<div style='margin-top:25px;'>{sc_val-tg_val:+}</div>", unsafe_allow_html=True)
            
            if r[4].button("🗑️", key=f"s_d_{i}_{final_suffix}"):
                st.session_state.dynamic_scores.pop(i)
                st.rerun()
            new_scores.append({"subject": sub_val, "score": sc_val, "target": tg_val})
        
        if new_scores:
            st.session_state.dynamic_scores = new_scores

        if st.button("＋ 科目追加"): 
            st.session_state.dynamic_scores.append({"subject": "", "score": 0, "target": 0})
            st.rerun()
            
        st.divider()
        current_issue = st.text_area("課題認識・指導内容（レポート用）", value=st.session_state.edit_buffer.get("issue", ""), key=f"input_issue_{final_suffix}", height=150)
        mentor_memo = st.text_area("内部用メモ", value=st.session_state.edit_buffer.get("memo", ""), key=f"input_memo_{final_suffix}", height=70)

    with sub3:
        with st.container(border=True):
            st.markdown("**📅 次回授業日程**")
            n1, n2 = st.columns(2)
            next_date = n1.date_input("次回日付", value=st.session_state.edit_buffer.get("next_date"), key=f"input_next_date_{final_suffix}")
            next_time = n2.time_input("次回時間", value=st.session_state.edit_buffer.get("next_time"), step=900, key=f"input_next_time_{final_suffix}")

        if st.session_state.prev_actions and st.button("📋 前回のアクションをコピー", use_container_width=True):
            for i in range(max(len(st.session_state.actions), len(st.session_state.prev_actions))):
                st.session_state.pop(f"ashow_{i}_{final_suffix}", None)
            st.session_state.actions = [
                {**dict(pa), 'show_in_report': True}
                for pa in st.session_state.prev_actions
            ]
            st.rerun()
            
        new_actions = []
        for i in range(len(st.session_state.actions)):
            with st.expander(f"Action {i+1} : {st.session_state.actions[i].get('subject','')}", expanded=True):
                a = st.session_state.actions[i]
                c_a, c_b, c_c = st.columns([2, 1, 2])
                act_subject = c_a.text_input("教科", a.get('subject',''), key=f"as_{i}_{final_suffix}")
                p_opts = ["高","中","低"]
                p_val = a.get('priority','中')
                p_idx = p_opts.index(p_val) if p_val in p_opts else 1
                act_priority = c_b.selectbox("優先", p_opts, index=p_idx, key=f"ap_{i}_{final_suffix}")
                act_deadline = c_c.text_input("期限", a.get('deadline','次回まで'), key=f"ad_{i}_{final_suffix}")
                act_policy = st.text_area("方針", a.get('policy',''), key=f"apol_{i}_{final_suffix}", height=70)
                
                l, r = st.columns(2)
                act_item = l.text_input("①対象", a.get('item',''), key=f"ai_{i}_{final_suffix}")
                act_amount = r.text_input("②量", a.get('amount',''), key=f"aa_{i}_{final_suffix}")
                
                l2, r2 = st.columns(2)
                act_method = l2.text_area("③方法", a.get('method',''), key=f"am_{i}_{final_suffix}", height=80)
                act_goal = r2.text_area("④基準", a.get('goal',''), key=f"ag_{i}_{final_suffix}", height=80)
                show_in_report = st.checkbox(
                    "レポートに表示",
                    value=a.get('show_in_report', True),
                    key=f"ashow_{i}_{final_suffix}",
                )
                
                if st.button("このアクションを削除", key=f"adel_{i}_{final_suffix}"):
                    st.session_state.actions = new_actions + st.session_state.actions[i + 1:]
                    # インデックス基準のウィジェット状態をクリアし、削除後に値がずれないようにする
                    for j in range(i, len(st.session_state.actions) + 1):
                        for k in ["as", "ap", "ad", "apol", "ai", "aa", "am", "ag", "ashow"]:
                            st.session_state.pop(f"{k}_{j}_{final_suffix}", None)
                    st.rerun()
                
                new_actions.append({
                    'subject': act_subject, 'priority': act_priority, 'deadline': act_deadline,
                    'policy': act_policy, 'item': act_item, 'amount': act_amount,
                    'method': act_method, 'goal': act_goal,
                    'show_in_report': show_in_report,
                })
        
        if new_actions:
            st.session_state.actions = new_actions

        if st.button("＋ アクション追加"): 
            st.session_state.actions.append({'priority':'中', 'deadline':'次回まで'})
            st.rerun()
            
        st.divider()
        
        save_label = "🆙 データを上書き保存" if st.session_state.edit_mode else "💾 データベースに保存"
        if st.button(save_label, type="primary", use_container_width=True):
            if not student_name: st.error("生徒名を入力してください")
            else:
                with st.spinner("クラウドデータベースに送信・保存処理中..."):
                    ws = get_worksheet()
                    if ws:
                        next_lesson = {"date": next_date.strftime('%Y-%m-%d') if next_date else "", "time": next_time.strftime('%H:%M') if next_time else ""}
                        full_json = {"scores": st.session_state.dynamic_scores, "actions": st.session_state.actions, "prev_review": st.session_state.prev_actions, "next_lesson": next_lesson}
                        new_row = [date_val.strftime('%Y-%m-%d'), m_type, mentor_name, student_name, grade, stream, exam_name, current_issue, json.dumps(full_json, ensure_ascii=False), mentor_memo]
                        if st.session_state.edit_mode:
                            ws.delete_rows(int(st.session_state.edit_index) + 2)
                            ws.insert_rows([new_row], int(st.session_state.edit_index) + 2)
                            st.toast("🆙 データを上書き保存しました！（入力データは保持されています）")
                        else:
                            ws.append_row(new_row)
                            st.toast("💾 データベースに保存しました！（入力データは保持されています）")
                        st.rerun()

# --- タブ2: 未提出アラート ---
with tab_alert:
    st.subheader("⚠️ 報告未提出チェック")
    if not df_all.empty:
        df_kt = df_all[df_all['種別'] == "家庭教師"]
        if not df_kt.empty:
            latest = df_kt.groupby('生徒氏名')['日付'].max().reset_index()
            missing = latest[latest['日付'] < (datetime.date.today() - datetime.timedelta(days=7))]
            if not missing.empty:
                missing['経過日数'] = (datetime.date.today() - missing['日付']).apply(lambda x: x.days)
                st.table(missing.sort_values('経過日数', ascending=False))
            else: st.success("滞りなし")

# --- タブ3: 過去ログ・PDF ---
with tab_search:
    st.subheader("🔍 過去ログ検索と管理")
    if not df_all.empty:
        target_s = st.selectbox("生徒を選択", ["すべて"] + list(df_all['生徒氏名'].unique()))
        filtered = df_all[df_all['生徒氏名'] == target_s] if target_s != "すべて" else df_all
        
        for idx, row in filtered[::-1].iterrows():
            with st.expander(f"{row['日付']} | {row['生徒氏名']} | {row['担当メンター']}"):
                col_txt, col_edit, col_del = st.columns([3, 1, 1])
                col_txt.write(f"**課題:** {row['課題']}")
                
                if col_edit.button("📝 編集", key=f"edit_btn_{idx}"):
                    data_obj = json.loads(row['データJSON'])
                    st.session_state.edit_mode = True
                    st.session_state.edit_index = idx
                    st.session_state.actions = data_obj.get('actions', [])
                    st.session_state.prev_actions = data_obj.get('prev_review', [])
                    st.session_state.dynamic_scores = data_obj.get('scores', [])
                    nl = data_obj.get('next_lesson', {})
                    st.session_state.edit_buffer = {
                        "s_name": row['生徒氏名'], "m_name": row['担当メンター'], "issue": row['課題'],
                        "memo": row['講師用メモ'], "exam": row['試験名'], "grade": row['学年'],
                        "stream": row['文理'], "date": row['日付'],
                        "next_date": datetime.date.fromisoformat(nl['date']) if nl.get('date') else None,
                        "next_time": datetime.time.fromisoformat(nl['time']) if nl.get('time') else None
                    }
                    st.info("データをロードしました。「📝 面談記録入力」タブに移動して編集してください。")
                    st.rerun()
                
                if col_del.button("🗑️ 削除", key=f"del_btn_{idx}"):
                    with st.spinner("スプレッドシートから該当行を削除中..."):
                        ws = get_worksheet()
                        if ws:
                            ws.delete_rows(int(idx) + 2)
                            st.success("削除しました")
                            st.rerun()
        
        if target_s != "すべて" and not filtered.empty:
            pdf = create_pdf(filtered, target_s)
            st.download_button("📄 PDFダウンロード", pdf, f"Report_{target_s}.pdf")

# --- タブ4: 指導詳細統計 ---
with tab_stats:
    st.subheader("📈 指導詳細レポート一覧")
    if not df_all.empty:
        stats_list = []
        for _, r in df_all.iterrows():
            d = json.loads(r['データJSON'])
            acts = d.get('actions', [])
            prev_rev = d.get('prev_review', [])
            score_avg = sum([p.get('status_num', 100) for p in prev_rev]) / max(len(prev_rev), 1)
            stats_list.append({
                "日付": r["日付"], "生徒": r["生徒氏名"], "メンター": r["担当メンター"],
                "平均達成度": f"{score_avg:.1f}%", "課題": r["課題"], 
                "宿題数": len(acts), "主な教科": ", ".join([a.get('subject','') for a in acts if a.get('subject')])
            })
        st.dataframe(pd.DataFrame(stats_list), use_container_width=True)
        st.divider()
        st.bar_chart(df_all.groupby('担当メンター').size())

# --- タブ5: レポート出力 ---
with tab_preview:
    st.subheader("📄 LINE用レポート")
    
    cur_s_name = st.session_state.get(f"input_s_name_{final_suffix}", "")
    cur_m_name = st.session_state.get(f"input_m_name_{final_suffix}", "")
    cur_issue = st.session_state.get(f"input_issue_{final_suffix}", "")
    cur_date = st.session_state.get(f"input_date_{final_suffix}", datetime.date.today())

    report = f"【{m_type}報告書】\n実施日: {cur_date}\n担当: {cur_m_name}\n生徒: {cur_s_name}様\n\n"
    report_prev_actions = [p for p in st.session_state.prev_actions if p.get('show_in_report', True)]
    if report_prev_actions:
        report += "■前回宿題の達成状況\n"
        for p in report_prev_actions:
            report += f"・{p.get('subject', '科目なし')}: 達成度 {p.get('status_num', 0)}%\n  [結果] {p.get('review_comment', '特記なし')}\n"
    report += f"\n■課題認識・指導内容\n{cur_issue}\n\n■ネクストアクション\n"
    report_actions = [
        action for action in st.session_state.actions
        if action.get('show_in_report', True)
    ]
    for i, a in enumerate(report_actions):
        report += f"{i+1}. 【{a.get('subject', '科目なし')}】 ({a.get('deadline', '期限なし')})\n"
        report += f"   - 方針: {a.get('policy','')}\n"
        report += f"   - 対象: {a.get('item','')}\n"  # ①対象の出力追加
        report += f"   - 分量: {a.get('amount','')}\n"  # ②量の出力追加
        report += f"   - 方法: {a.get('method','')}\n"
        report += f"   - 基準: {a.get('goal','')}\n\n"

    cur_next_date = st.session_state.get(f"input_next_date_{final_suffix}")
    cur_next_time = st.session_state.get(f"input_next_time_{final_suffix}")
    next_str = f"{cur_next_date.month}/{cur_next_date.day}({'月火水木金土日'[cur_next_date.weekday()]})" if cur_next_date else "未定"
    if cur_next_time: next_str += f" {cur_next_time.strftime('%H:%M')}〜"
    report += f"■次回授業日程\n{next_str}\n"

    st.code(report, language="text")
    st.download_button(
        "📄 レポートをPDFでダウンロード",
        create_report_pdf(report),
        file_name=f"ALOHA_Report_{cur_s_name or '生徒'}_{cur_date:%Y%m%d}.pdf",
        mime="application/pdf",
    )
