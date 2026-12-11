import streamlit as st
import pandas as pd
import datetime
import json
import uuid
import hashlib
import gspread
from google.oauth2.service_account import Credentials
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from pathlib import Path
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, KeepTogether, HRFlowable, PageBreak
from io import BytesIO
from xml.sax.saxutils import escape
import streamlit.components.v1 as components

# --- 1. 基本設定 ---
st.set_page_config(page_title="ALOHA Mentoring Base Pro", layout="wide")
INACTIVE_DAYS = 30  # この日数以上、記録も次回予定もない生徒は未提出アラートに出さない（退塾・休止扱い）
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

# --- 記録の特定（行番号ではなく記録IDで探す） ---
def record_key(row):
    """過去ログの行から、シート上でその記録を探すためのキーを作る"""
    raw_json = str(row['データJSON'])
    try:
        rec_id = json.loads(raw_json).get('id')
    except Exception:
        rec_id = None
    return {"id": rec_id, "name": str(row['生徒氏名']), "json": raw_json}

def find_row_number(ws, key):
    """シートを読み直して記録の行番号を返す。見つからなければ None"""
    values = ws.get_all_values()
    if not values:
        return None
    header = values[0]
    if "生徒氏名" not in header or "データJSON" not in header:
        return None
    name_i, json_i = header.index("生徒氏名"), header.index("データJSON")
    for n, vals in enumerate(values[1:], start=2):
        raw = vals[json_i] if json_i < len(vals) else ""
        if key.get("id"):
            try:
                if json.loads(raw).get("id") == key["id"]:
                    return n
            except Exception:
                pass
        elif name_i < len(vals) and vals[name_i] == key["name"] and raw == key["json"]:
            # IDのない古い記録は、生徒名とデータ内容の一致で特定する
            return n
    return None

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

def report_to_text(d):
    """LINE用テキストレポート"""
    report = f"【{d['m_type']}報告書】\n実施日: {d['date']}\n担当: {d['mentor']}\n生徒: {d['student']}様\n\n"
    if d['prev']:
        report += "■前回宿題の達成状況\n"
        for p in d['prev']:
            report += f"・{p['subject']}: 達成度 {p['status']}%\n  [結果] {p['comment']}\n"
    if d['scores']:
        report += f"\n■試験結果・目標点数{'（' + d['exam'] + '）' if d['exam'] else ''}\n"
        for s in d['scores']:
            if s['score']:
                report += f"・{s['subject']}: {s['score']}点 / 目標 {s['target']}点 ({s['score'] - s['target']:+})\n"
            else:
                report += f"・{s['subject']}: 目標 {s['target']}点\n"
    report += f"\n■課題認識・指導内容\n{d['issue']}\n\n■ネクストアクション\n"
    for i, a in enumerate(d['actions']):
        report += f"{i+1}. 【{a['subject']}】 ({a['deadline']})\n"
        for label, value in a['fields']:
            report += f"   - {label}: {value}\n"
        report += "\n"
    report += f"■次回授業日程\n{d['next']}\n"
    return report

# レポートPDFの基調色（実施日の月で切り替える）。白文字が読める濃さにしている
MONTH_COLORS = {
    1: "#A0292E",   # 紅（正月）
    2: "#8B4A7A",   # 梅
    3: "#8A6D12",   # 菜の花
    4: "#B5536F",   # 桜
    5: "#2F7D4F",   # 新緑
    6: "#4A5BA8",   # 紫陽花
    7: "#1F6FA8",   # 夏空
    8: "#B05E10",   # 向日葵
    9: "#5B4A9E",   # 桔梗
    10: "#B4522A",  # 柿
    11: "#7A5233",  # 栗
    12: "#2E5E46",  # 柊
}
PDF_TEXT = colors.HexColor("#222222")

def tint(hex_color, ratio):
    """基調色を白に混ぜて薄い色を作る（ratio=基調色の割合）"""
    c = colors.HexColor(hex_color)
    return colors.Color(1 - (1 - c.red) * ratio, 1 - (1 - c.green) * ratio, 1 - (1 - c.blue) * ratio)

def create_report_pdf(d):
    """保護者向けの報告書PDF（ヘッダー・表組みのレイアウト）"""
    base = MONTH_COLORS.get(d.get('month'), "#1F3A5F")
    PDF_BRAND = colors.HexColor(base)  # 見出し・ヘッダーの色
    PDF_LIGHT = tint(base, 0.10)       # ラベル欄の背景
    PDF_LINE = tint(base, 0.30)        # 罫線
    buffer = BytesIO()
    font = get_japanese_font()
    page_w, _ = A4
    margin = 40
    width = page_w - margin * 2 - 12  # フレームの内側余白(左右6pt)を除いた幅

    def style(name, size, leading=None, color=PDF_TEXT, align=0):
        return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading or size * 1.55,
                              textColor=color, alignment=align, wordWrap="CJK")
    s_brand = style("brand", 20, 24, colors.white)
    s_title = style("title", 13, 18, colors.white, align=2)
    s_label = style("label", 9.5, color=PDF_BRAND)
    s_body = style("body", 10)
    s_head = style("head", 12.5, 18, PDF_BRAND)
    s_th = style("th", 9.5, color=colors.white)
    s_act = style("act", 10.5, color=PDF_BRAND)
    s_next = style("next", 13, 20, PDF_BRAND, align=1)
    s_cont = style("cont", 10.5, color=PDF_BRAND, align=2)

    def P(text, s=s_body):
        return Paragraph(to_pdf_text(text if str(text).strip() else "－"), s)

    def section(title):
        return [Spacer(1, 14), Paragraph(to_pdf_text(title), s_head),
                HRFlowable(width="100%", thickness=1.2, color=PDF_BRAND, spaceBefore=2, spaceAfter=8)]

    grid = [("GRID", (0, 0), (-1, -1), 0.6, PDF_LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7)]

    story = []
    # ヘッダー帯
    header = Table([[Paragraph("ALOHA", s_brand), Paragraph(to_pdf_text(f"{d['m_type']} 報告書"), s_title)]],
                   colWidths=[width * 0.5, width * 0.5])
    header.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), PDF_BRAND), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                ("TOPPADDING", (0, 0), (-1, -1), 12), ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
                                ("LEFTPADDING", (0, 0), (-1, -1), 14), ("RIGHTPADDING", (0, 0), (-1, -1), 14)]))
    story += [header, Spacer(1, 12)]

    # 基本情報
    lw = 55
    info = Table([
        [P("生徒", s_label), P(f"{d['student']} 様"), P("実施日", s_label), P(d['date'])],
        [P("担当", s_label), P(d['mentor']), P("種別", s_label), P(d['m_type'])],
    ], colWidths=[lw, width / 2 - lw, lw, width / 2 - lw])
    info.setStyle(TableStyle(grid + [("BACKGROUND", (0, 0), (0, -1), PDF_LIGHT), ("BACKGROUND", (2, 0), (2, -1), PDF_LIGHT)]))
    story.append(info)

    # 前回宿題の達成状況
    if d['prev']:
        story += section("前回宿題の達成状況")
        rows = [[P("教科", s_th), P("達成度", s_th), P("結果・コメント", s_th)]]
        rows += [[P(p['subject']), P(f"{p['status']}%"), P(p['comment'])] for p in d['prev']]
        t = Table(rows, colWidths=[90, 55, width - 145], repeatRows=1)
        t.setStyle(TableStyle(grid + [("BACKGROUND", (0, 0), (-1, 0), PDF_BRAND)]))
        story.append(t)

    # 試験結果・目標点数（点数が0のものは未受験として目標だけ出す）
    if d['scores']:
        story += section(f"試験結果・目標点数{'（' + d['exam'] + '）' if d['exam'] else ''}")
        rows = [[P("教科", s_th), P("点数", s_th), P("目標", s_th), P("目標との差", s_th)]]
        for s in d['scores']:
            taken = bool(s['score'])
            rows.append([P(s['subject']), P(f"{s['score']}点" if taken else "－"), P(f"{s['target']}点"),
                         P(f"{s['score'] - s['target']:+}" if taken else "－")])
        cw = (width - 150) / 3
        t = Table(rows, colWidths=[150, cw, cw, cw], repeatRows=1)
        t.setStyle(TableStyle(grid + [("BACKGROUND", (0, 0), (-1, 0), PDF_BRAND)]))
        story.append(KeepTogether(t))

    # 課題認識・指導内容
    story += section("課題認識・指導内容")
    story.append(P(d['issue']))

    # ネクストアクション（新しいページから始め、前のページの末尾に続きがあることを明記する）
    if d['actions']:
        story += [Spacer(1, 18), Paragraph(to_pdf_text("▶ ネクストアクションは次のページに続きます"), s_cont), PageBreak()]
    story += section("ネクストアクション")
    if not d['actions']:
        story.append(P("（今回のアクションはありません）"))
    for i, a in enumerate(d['actions']):
        rows = [[P(f"{i+1}. {a['subject']}　（期限: {a['deadline']}）", s_act), ""]]
        rows += [[P(label, s_label), P(value)] for label, value in a['fields']]
        t = Table(rows, colWidths=[lw, width - lw])
        t.setStyle(TableStyle(grid + [("SPAN", (0, 0), (-1, 0)), ("BACKGROUND", (0, 0), (-1, 0), PDF_LIGHT),
                                      ("BACKGROUND", (0, 1), (0, -1), colors.white)]))
        story += [KeepTogether(t), Spacer(1, 8)]

    # 次回授業日程
    story += section("次回授業日程")
    nt = Table([[P(d['next'], s_next)]], colWidths=[width])
    nt.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1.2, PDF_BRAND), ("BACKGROUND", (0, 0), (-1, -1), PDF_LIGHT),
                            ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
    story.append(KeepTogether(nt))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor("#888888"))
        canvas.drawString(margin, 22, "ALOHA Mentoring")
        canvas.drawRightString(page_w - margin, 22, f"{doc.page} ページ")
        canvas.restoreState()

    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=45,
                            title=f"{d['m_type']}報告書 {d['student']} {d['date']}")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    buffer.seek(0)
    return buffer

# --- 4. セッション状態の初期化 ---
if 'actions' not in st.session_state: st.session_state.actions = []
if 'prev_actions' not in st.session_state: st.session_state.prev_actions = []
if 'dynamic_scores' not in st.session_state: st.session_state.dynamic_scores = []
if 'prev_target_scores' not in st.session_state: st.session_state.prev_target_scores = []  # 前回目標保持用
if 'edit_mode' not in st.session_state: st.session_state.edit_mode = False
if 'edit_key' not in st.session_state: st.session_state.edit_key = None  # 編集中の記録（record_key の形式）
if 'edit_buffer' not in st.session_state: st.session_state.edit_buffer = {}
if 'reset_trigger' not in st.session_state: st.session_state.reset_trigger = 0
if 'confirm_delete' not in st.session_state: st.session_state.confirm_delete = None
if 'confirm_dup' not in st.session_state: st.session_state.confirm_dup = False

# レポートで個別に表示ON/OFFできるアクション項目
REPORT_FIELDS = [("policy", "方針"), ("item", "対象"), ("amount", "分量"), ("method", "方法"), ("goal", "基準")]

def clear_action_widget_state(i, final_suffix):
    for k in ["as", "ap", "ad", "apol", "ai", "aa", "am", "ag", "ashow"]:
        st.session_state.pop(f"{k}_{i}_{final_suffix}", None)
    for field, _ in REPORT_FIELDS:
        st.session_state.pop(f"ashf_{field}_{i}_{final_suffix}", None)

def clear_score_widget_state(i, final_suffix):
    for k in ["s_n", "s_s", "s_t", "s_sh"]:
        st.session_state.pop(f"{k}_{i}_{final_suffix}", None)

def reset_session():
    st.session_state.actions = []
    st.session_state.prev_actions = []
    st.session_state.dynamic_scores = []
    st.session_state.prev_target_scores = []
    st.session_state.edit_mode = False
    st.session_state.edit_key = None
    st.session_state.edit_buffer = {}
    st.session_state.confirm_dup = False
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

# 入力欄のキー。リセット時と過去記録の読み込み時だけ変わる（保存後に編集モードへ移っても入力は消えない）
final_suffix = f"v_{st.session_state.reset_trigger}"

# --- タブ1: 面談記録入力 ---
with tab_new:
    if st.session_state.edit_mode:
        st.warning("⚠️ 現在【編集モード】です。保存するとこの記録が上書きされます。")
        if st.button("新規作成に戻る（入力をクリア）"):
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
                    # 実施日順に並べ、いちばん新しい記録を「前回」とする（同じ日付ならシート上で後の記録）
                    res = df_all[df_all['生徒氏名'].astype(str) == student_name].sort_values('日付', kind='stable')
                    if not res.empty:
                        last_row = res.iloc[-1]
                        last_json = json.loads(last_row['データJSON'])
                        st.session_state.prev_actions = last_json.get('actions', [])
                        
                        # 目標点数のある過去の記録をすべて集める（新しい順）。再現時にどれを使うか選べるようにする
                        found_scores = []
                        for _, row in res[::-1].iterrows():
                            try:
                                js = json.loads(row['データJSON'])
                                if js.get('scores'):
                                    found_scores.append({"date": str(row['日付']), "exam": str(row['試験名'] or ""), "scores": js['scores']})
                            except: pass

                        st.session_state.prev_target_scores = found_scores
                        st.session_state.pop(f"target_pick_{final_suffix}", None)  # 別の生徒の選択が残らないようにする

                        if found_scores:
                            st.success(f"{last_row['日付']}のデータを取得（過去の目標点数データも{len(found_scores)}件発見しました）。")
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
        
        candidates = st.session_state.prev_target_scores
        # 古い形式（目標点数のリストそのもの）が残っている場合も扱えるようにする
        if candidates and "scores" not in candidates[0]:
            candidates = [{"date": "前回", "exam": "", "scores": candidates}]
        if candidates:
            def target_label(i):
                c = candidates[i]
                subjects = "・".join(s.get("subject", "") for s in c["scores"] if s.get("subject"))
                return f"{c['date']}　{c['exam'] or '試験名なし'}（{subjects}）"
            t1, t2 = st.columns([3, 1])
            pick = t1.selectbox("再現する目標点数", range(len(candidates)), format_func=target_label, key=f"target_pick_{final_suffix}")
            t2.markdown("<div style='margin-top:28px;'></div>", unsafe_allow_html=True)
            if t2.button("🎯 この目標点数を再現する", use_container_width=True, type="secondary"):
                chosen = candidates[pick]["scores"]
                for i in range(max(len(st.session_state.dynamic_scores), len(chosen))):
                    clear_score_widget_state(i, final_suffix)
                st.session_state.dynamic_scores = [
                    {"subject": s.get("subject", ""), "score": 0, "target": int(s.get("target", 0)),
                     "show_in_report": s.get("show_in_report", True)}
                    for s in chosen
                ]
                st.rerun()
        else:
            st.caption("※この生徒の過去ログに目標点数のデータが見つからないため、再現ボタンは非表示です。新しく科目を追加して保存すると、次回から再現可能になります。")

        new_scores = []
        for i, item in enumerate(st.session_state.dynamic_scores):
            r = st.columns([2, 1, 1, 1, 1, 0.5])
            sub_val = r[0].text_input("科目", value=item.get('subject',''), key=f"s_n_{i}_{final_suffix}")
            sc_val = r[1].number_input("点", value=int(item.get('score',0)), key=f"s_s_{i}_{final_suffix}")
            tg_val = r[2].number_input("目標", value=int(item.get('target',0)), key=f"s_t_{i}_{final_suffix}")
            r[3].markdown(f"<div style='margin-top:25px;'>{sc_val-tg_val:+}</div>", unsafe_allow_html=True)
            r[4].markdown("<div style='margin-top:28px;'></div>", unsafe_allow_html=True)
            sh_val = r[4].checkbox("レポートに表示", value=item.get('show_in_report', True), key=f"s_sh_{i}_{final_suffix}")

            if r[5].button("🗑️", key=f"s_d_{i}_{final_suffix}"):
                st.session_state.dynamic_scores = new_scores + st.session_state.dynamic_scores[i + 1:]
                # インデックス基準のウィジェット状態をクリアし、削除後に値がずれないようにする
                for j in range(i, len(st.session_state.dynamic_scores) + 1):
                    clear_score_widget_state(j, final_suffix)
                st.rerun()
            new_scores.append({"subject": sub_val, "score": sc_val, "target": tg_val, "show_in_report": sh_val})
        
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
                clear_action_widget_state(i, final_suffix)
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
                hidden = a.get('hidden_fields', [])
                f_cols = st.columns([1.2] + [1] * len(REPORT_FIELDS))
                f_cols[0].caption("レポートに出す項目")
                hidden_fields = [
                    field for col, (field, label) in zip(f_cols[1:], REPORT_FIELDS)
                    if not col.checkbox(label, value=field not in hidden, key=f"ashf_{field}_{i}_{final_suffix}", disabled=not show_in_report)
                ]

                if st.button("このアクションを削除", key=f"adel_{i}_{final_suffix}"):
                    st.session_state.actions = new_actions + st.session_state.actions[i + 1:]
                    # インデックス基準のウィジェット状態をクリアし、削除後に値がずれないようにする
                    for j in range(i, len(st.session_state.actions) + 1):
                        clear_action_widget_state(j, final_suffix)
                    st.rerun()
                
                new_actions.append({
                    'subject': act_subject, 'priority': act_priority, 'deadline': act_deadline,
                    'policy': act_policy, 'item': act_item, 'amount': act_amount,
                    'method': act_method, 'goal': act_goal,
                    'show_in_report': show_in_report,
                    'hidden_fields': hidden_fields,
                })
        
        if new_actions:
            st.session_state.actions = new_actions

        if st.button("＋ アクション追加"): 
            st.session_state.actions.append({'priority':'中', 'deadline':'次回まで'})
            st.rerun()
            
        st.divider()
        
        def save_record():
            with st.spinner("クラウドデータベースに送信・保存処理中..."):
                ws = get_worksheet()
                if not ws:
                    return
                editing = st.session_state.edit_mode
                rec_id = (st.session_state.edit_key or {}).get("id") if editing else None
                rec_id = rec_id or uuid.uuid4().hex
                next_lesson = {"date": next_date.strftime('%Y-%m-%d') if next_date else "", "time": next_time.strftime('%H:%M') if next_time else ""}
                full_json = {"id": rec_id, "scores": st.session_state.dynamic_scores, "actions": st.session_state.actions, "prev_review": st.session_state.prev_actions, "next_lesson": next_lesson}
                new_row = [date_val.strftime('%Y-%m-%d'), m_type, mentor_name, student_name, grade, stream, exam_name, current_issue, json.dumps(full_json, ensure_ascii=False), mentor_memo]
                if editing:
                    if not isinstance(st.session_state.edit_key, dict):
                        # アプリ更新前から開いていた画面など、編集中の記録が分からない場合は保存しない
                        st.error("編集中の記録を特定できませんでした。保存は行っていません。お手数ですが「🔍 過去ログ・PDF」から記録を開き直してください（入力内容は画面に残っています）。")
                        return
                    row_no = find_row_number(ws, st.session_state.edit_key)
                    if row_no is None:
                        st.error("編集元の記録がシート上に見つかりませんでした（他の人が削除・変更した可能性があります）。保存は行っていません。")
                        return
                    ws.update(range_name=f"A{row_no}", values=[new_row])
                    st.toast("🆙 データを上書き保存しました！（入力データは保持されています）")
                else:
                    ws.append_row(new_row)
                    st.toast("💾 保存しました！以降の保存はこの記録の上書きになります")
                # 保存後はこの記録の編集モードにして、もう一度押しても二重登録にならないようにする
                st.session_state.edit_mode = True
                st.session_state.edit_key = {"id": rec_id}
                st.session_state.confirm_dup = False
                st.rerun()

        save_label = "🆙 データを上書き保存" if st.session_state.edit_mode else "💾 データベースに保存"
        if st.button(save_label, type="primary", use_container_width=True):
            if not student_name: st.error("生徒名を入力してください")
            else:
                is_dup = (
                    not st.session_state.edit_mode and not df_all.empty
                    and ((df_all['生徒氏名'].astype(str) == student_name) & (df_all['日付'] == date_val)).any()
                )
                if is_dup:
                    st.session_state.confirm_dup = True
                else:
                    save_record()

        if st.session_state.confirm_dup and not st.session_state.edit_mode:
            st.warning(f"⚠️ {student_name} さんの {date_val} の記録はすでに保存されています。二重登録になっていないか確認してください。")
            d1, d2 = st.columns(2)
            if d1.button("それでも新規保存する", use_container_width=True):
                save_record()
            if d2.button("キャンセル", use_container_width=True):
                st.session_state.confirm_dup = False
                st.rerun()

# --- タブ2: 未提出アラート ---
with tab_alert:
    st.subheader("⚠️ 報告未提出チェック")
    if not df_all.empty:
        df_kt = df_all[df_all['種別'] == "家庭教師"]
        if not df_kt.empty:
            today = datetime.date.today()
            overdue, inactive = [], []
            # 生徒ごとに実施日がいちばん新しい記録を見る
            for name, g in df_kt.sort_values('日付', kind='stable').groupby('生徒氏名', sort=False):
                last = g.iloc[-1]
                try:
                    nd = json.loads(last['データJSON']).get('next_lesson', {}).get('date')
                    next_date = datetime.date.fromisoformat(nd) if nd else None
                except Exception:
                    next_date = None
                # 最後の記録日・次回授業日のうち遅いほうから INACTIVE_DAYS 以上たったら退塾・休止とみなす
                last_activity = max(last['日付'], next_date) if next_date else last['日付']
                if (today - last_activity).days >= INACTIVE_DAYS:
                    inactive.append({"生徒氏名": name, "最終記録日": last['日付'], "担当メンター": last['担当メンター']})
                    continue
                # 次回授業日があればその日を過ぎたら、なければ最終記録から7日で未提出とする
                due = next_date if next_date else last['日付'] + datetime.timedelta(days=7)
                if today > due:
                    overdue.append({
                        "生徒氏名": name, "担当メンター": last['担当メンター'], "最終記録日": last['日付'],
                        "予定授業日": next_date if next_date else "未入力（最終記録+7日で判定）",
                        "超過日数": (today - due).days,
                    })
            if overdue:
                st.table(pd.DataFrame(overdue).sort_values('超過日数', ascending=False).reset_index(drop=True))
            else: st.success("滞りなし")
            st.caption(f"※次回授業日を過ぎても報告がない生徒を表示しています（次回授業日が未入力の場合は最終記録から7日）。{INACTIVE_DAYS}日以上記録も予定もない生徒は退塾・休止とみなして表示しません。")
            if inactive:
                with st.expander(f"非表示の生徒（{INACTIVE_DAYS}日以上動きなし）: {len(inactive)}人"):
                    st.table(pd.DataFrame(inactive).sort_values('最終記録日', ascending=False).reset_index(drop=True))

# --- タブ3: 過去ログ・PDF ---
with tab_search:
    st.subheader("🔍 過去ログ検索と管理")
    if not df_all.empty:
        target_s = st.selectbox("生徒を選択", ["すべて"] + list(df_all['生徒氏名'].unique()))
        filtered = df_all[df_all['生徒氏名'] == target_s] if target_s != "すべて" else df_all
        
        seen = {}
        for _, row in filtered[::-1].iterrows():
            key = record_key(row)
            # ボタンのキーは行番号ではなく記録そのものから作る（他の人の追加・削除で行がずれても別の記録を操作しないため）
            base = key["id"] or hashlib.md5((key["name"] + key["json"]).encode("utf-8")).hexdigest()[:12]
            seen[base] = seen.get(base, 0) + 1
            idx = f"{base}_{seen[base]}"
            confirming = st.session_state.confirm_delete == key
            with st.expander(f"{row['日付']} | {row['生徒氏名']} | {row['担当メンター']}", expanded=confirming):
                col_txt, col_edit, col_del = st.columns([3, 1, 1])
                col_txt.write(f"**課題:** {row['課題']}")

                if col_edit.button("📝 編集", key=f"edit_btn_{idx}"):
                    data_obj = json.loads(row['データJSON'])
                    st.session_state.edit_mode = True
                    st.session_state.edit_key = key
                    st.session_state.confirm_dup = False
                    st.session_state.reset_trigger += 1  # 入力欄を読み込んだ記録の内容で作り直す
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
                    st.session_state.confirm_delete = key
                    st.rerun()

                if confirming:
                    st.error(f"{row['日付']} の {row['生徒氏名']} さんの記録を削除します。元に戻せません。よろしいですか？")
                    y_col, n_col = st.columns(2)
                    if y_col.button("削除する", key=f"del_yes_{idx}", type="primary", use_container_width=True):
                        with st.spinner("スプレッドシートから該当行を削除中..."):
                            ws = get_worksheet()
                            if ws:
                                row_no = find_row_number(ws, key)
                                if row_no is None:
                                    st.error("この記録がシート上に見つかりませんでした（すでに削除・変更された可能性があります）。削除は行っていません。")
                                else:
                                    ws.delete_rows(row_no)
                                    st.session_state.confirm_delete = None
                                    ek = st.session_state.edit_key or {}
                                    if ek == key or (ek.get("id") and ek.get("id") == key["id"]):
                                        reset_session()  # 編集中の記録を消した場合は新規作成に戻す
                                    st.toast("🗑️ 削除しました")
                                    st.rerun()
                    if n_col.button("キャンセル", key=f"del_no_{idx}", use_container_width=True):
                        st.session_state.confirm_delete = None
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

    cur_next_date = st.session_state.get(f"input_next_date_{final_suffix}")
    cur_next_time = st.session_state.get(f"input_next_time_{final_suffix}")
    next_str = f"{cur_next_date.month}/{cur_next_date.day}({'月火水木金土日'[cur_next_date.weekday()]})" if cur_next_date else "未定"
    if cur_next_time: next_str += f" {cur_next_time.strftime('%H:%M')}〜"

    report_data = {
        "m_type": m_type, "date": str(cur_date), "month": cur_date.month, "mentor": cur_m_name, "student": cur_s_name,
        "prev": [
            {"subject": p.get('subject', '科目なし'), "status": p.get('status_num', 0), "comment": p.get('review_comment', '特記なし')}
            for p in st.session_state.prev_actions if p.get('show_in_report', True)
        ],
        "exam": st.session_state.get(f"input_exam_{final_suffix}", ""),
        "scores": [
            {"subject": s.get('subject') or '科目なし', "score": s.get('score', 0), "target": s.get('target', 0)}
            for s in st.session_state.dynamic_scores if s.get('show_in_report', True)
        ],
        "issue": cur_issue,
        "actions": [
            {
                "subject": a.get('subject', '科目なし'), "deadline": a.get('deadline', '期限なし'),
                "fields": [(label, a.get(field, '')) for field, label in REPORT_FIELDS if field not in a.get('hidden_fields', [])],
            }
            for a in st.session_state.actions if a.get('show_in_report', True)
        ],
        "next": next_str,
    }

    st.code(report_to_text(report_data), language="text")
    st.download_button(
        "📄 レポートをPDFでダウンロード",
        create_report_pdf(report_data),
        file_name=f"ALOHA_Report_{cur_s_name or '生徒'}_{cur_date:%Y%m%d}.pdf",
        mime="application/pdf",
    )
