import streamlit as st
import pandas as pd
import re
import sqlite3
import io
import os


# === 1. 数据库处理类 ===
class RuleDatabase:
    def __init__(self):
        self.db_path = "rules_database.db"
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.create_table()

    def create_table(self):
        with self.conn:
            self.conn.execute('''
                CREATE TABLE IF NOT EXISTS rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger TEXT NOT NULL,
                    map_word TEXT NOT NULL,
                    col TEXT NOT NULL
                )
            ''')

    def add_rule(self, trigger, map_word, col):
        with self.conn:
            self.conn.execute('INSERT INTO rules (trigger, map_word, col) VALUES (?,?,?)', (trigger, map_word, col))

    def batch_import_rules(self, rule_list):
        count_ok = 0
        with self.conn:
            for trig, mapw, col in rule_list:
                if trig and mapw:
                    self.conn.execute('INSERT INTO rules (trigger, map_word, col) VALUES (?,?,?)', (trig, mapw, col))
                    count_ok += 1
        return count_ok

    def query_rules(self, search_col=None, search_trig=None):
        cursor = self.conn.cursor()
        query = "SELECT id, trigger, map_word, col FROM rules WHERE 1=1"
        params = []

        if search_col and search_col != "全部列":
            query += " AND col = ?"
            params.append(search_col)

        if search_trig:
            query += " AND trigger LIKE ?"
            params.append(f"%{search_trig}%")

        cursor.execute(query, params)
        results = cursor.fetchall()
        cursor.close()
        return results

    def delete_rule(self, rule_id):
        with self.conn:
            self.conn.execute('DELETE FROM rules WHERE id=?', (rule_id,))

    def delete_by_search_conditions(self, search_col=None, search_trig=None):
        with self.conn:
            query = "DELETE FROM rules WHERE 1=1"
            params = []
            if search_col and search_col != "全部列":
                query += " AND col = ?"
                params.append(search_col)
            if search_trig:
                query += " AND trigger LIKE ?"
                params.append(f"%{search_trig}%")
            self.conn.execute(query, params)

    def delete_rules_by_col(self, col_name):
        with self.conn:
            self.conn.execute('DELETE FROM rules WHERE col=?', (col_name,))

    def delete_all_rules(self):
        with self.conn:
            self.conn.execute('DELETE FROM rules')

    def get_all_rules(self):
        cursor = self.conn.cursor()
        cursor.execute('SELECT id, trigger, map_word, col FROM rules')
        results = cursor.fetchall()
        cursor.close()
        return results


# === 1.5 智能模糊列名识别与自动坍缩重排算法 (含普通产品排他逻辑) ===
def auto_sort_sku_groups(df):
    if df is None:
        return df

    cols = list(df.columns)
    sku_mapping = {}

    # 动态抓取 SKU 1~5 组的列
    for i in range(1, 6):
        sku_col = next((c for c in cols if re.search(f"sku\s*{i}", c, re.I) and "品名" not in c), None)
        name_col = next((c for c in cols if re.search(f"sku\s*{i}", c, re.I) and "品名" in c), None)
        if sku_col or name_col:
            sku_mapping[i] = (sku_col, name_col)

    # 动态抓取 “普通产品” 的列 (不区分大小写，支持模糊匹配)
    normal_sku_col = next((c for c in cols if "普通" in c and "品名" not in c), None)
    normal_name_col = next((c for c in cols if "普通" in c and "品名" in c), None)

    def compact_row(row):
        # 1. 抽取当前行所有 SKU 组的数据
        pairs = []
        has_sku_value = False  # 标记：当前行是否成功提取到了具体的 SKU 结果

        for i in sorted(sku_mapping.keys()):
            s_col, n_col = sku_mapping[i]
            s_val = row.get(s_col, "") if s_col else ""
            n_val = row.get(n_col, "") if n_col else ""

            # 判断是否有有效的内容填入
            if (not pd.isna(s_val) and str(s_val).strip()) or (not pd.isna(n_val) and str(n_val).strip()):
                has_sku_value = True

            pairs.append((s_val, n_val))

        # 🌟 核心增补：如果发现了具体 SKU，那么强行清空“普通产品”格子的内容
        if has_sku_value:
            if normal_sku_col: row[normal_sku_col] = ""
            if normal_name_col: row[normal_name_col] = ""

        # 2. 对 SKU 组执行原本的清洗过滤和横向靠拢坍缩
        valid_pairs = []
        for s, n in pairs:
            s_str = "" if pd.isna(s) else str(s).strip()
            n_str = "" if pd.isna(n) else str(n).strip()
            if s_str or n_str:
                valid_pairs.append((s, n))

        while len(valid_pairs) < len(sku_mapping):
            valid_pairs.append(("", ""))

        # 3. 回写靠拢后的结果
        for idx, i in enumerate(sorted(sku_mapping.keys())):
            s_col, n_col = sku_mapping[i]
            if s_col: row[s_col] = valid_pairs[idx][0]
            if n_col: row[n_col] = valid_pairs[idx][1]

        return row

    return df.apply(compact_row, axis=1)


# === 2. 环境初始化 ===
if 'db' not in st.session_state:
    st.session_state.db = RuleDatabase()
if 'df' not in st.session_state:
    st.session_state.df = None
if 'custom_columns' not in st.session_state:
    if os.path.exists("columns.config"):
        with open("columns.config", "r", encoding="utf-8") as f:
            st.session_state.custom_columns = [i.strip() for i in f.readlines() if i.strip()]
    else:
        st.session_state.custom_columns = []

st.set_page_config(page_title="超强模糊匹配", layout="wide")
st.title("🚀 超强模糊匹配提取工具 (性能提速版)")

# === 3. 侧边栏 ===
with st.sidebar:
    st.header("📁 数据管理")
    uploaded_file = st.file_uploader("导入业务表格", type=["xlsx", "csv"])
    if uploaded_file:
        if st.button("确认读取并初始化预览"):
            try:
                if uploaded_file.name.endswith(".csv"):
                    df = pd.read_csv(uploaded_file, usecols=[0], header=None, dtype=str, keep_default_na=False)
                else:
                    df = pd.read_excel(uploaded_file, usecols=[0], header=None, dtype=str, keep_default_na=False)

                df.columns = ["原始内容"]
                for col in st.session_state.custom_columns:
                    df[col] = ""
                st.session_state.df = df
                st.success("表格读取成功，第一行已安全保护！")
            except Exception as e:
                st.error(f"读取失败: {e}")

    st.divider()
    st.header("🛠️ 列管理")
    new_col = st.text_input("新增列名")
    if st.button("➕ 添加新列"):
        if new_col and new_col not in st.session_state.custom_columns:
            st.session_state.custom_columns.append(new_col)
            with open("columns.config", "w", encoding="utf-8") as f:
                f.write("\n".join(st.session_state.custom_columns))
            if st.session_state.df is not None:
                st.session_state.df[new_col] = ""
            st.rerun()

# === 4. 主逻辑 ===
if st.session_state.df is not None:
    tab1, tab2, tab3 = st.tabs(["🔍 符号提取", "⚙️ 规则匹配中心", "📊 数据下载"])

    with tab1:
        st.subheader("按符号提取")
        c1, c2, c3 = st.columns(3)
        with c1:
            l_sym = st.text_input("左侧符号")
        with c2:
            r_sym = st.text_input("右侧符号")
        with c3:
            target_col = st.selectbox("提取到哪一列", st.session_state.df.columns)

        if st.button("开始执行提取"):
            if l_sym and r_sym:
                pattern = re.compile(re.escape(l_sym) + r"(.*?)" + re.escape(r_sym))
                st.session_state.df[target_col] = st.session_state.df["原始内容"].apply(
                    lambda x: (pattern.search(str(x)).group(1).strip() if pattern.search(str(x)) else "")
                )
                st.session_state.df = auto_sort_sku_groups(st.session_state.df)
                st.success("提取完成！检测到空缺项已自动向前补位对齐。")

    with tab2:
        # === 智能规则多条件搜索面板 ===
        st.subheader("🔍 规则智能检索与在线管理")
        sc1, sc2 = st.columns([1, 2])
        with sc1:
            col_options = ["全部列"] + st.session_state.custom_columns
            search_col = st.selectbox("📁 按列名称筛选", options=col_options)
        with sc2:
            search_trig = st.text_input("🔑 按触发词搜索", placeholder="输入触发词关键字，支持模糊搜索...")

        if search_col != "全部列" or search_trig:
            search_results = st.session_state.db.query_rules(search_col, search_trig)
            if search_results:
                st.success(f"🎯 成功检索到 {len(search_results)} 条符合条件的规则：")
                st.dataframe(pd.DataFrame(search_results, columns=["ID", "触发词", "对应值", "目标列"]),
                             use_container_width=True)

                st.markdown("#### 🛠️ 搜索结果在线快捷删除")
                del_c1, del_c2 = st.columns([2, 2])

                with del_c1:
                    single_del_id = st.number_input("📌 输入要删除的指定规则 ID", min_value=1, step=1, key="single_id")
                    if st.button("❌ 精准删除该单条ID", type="secondary", use_container_width=True):
                        st.session_state.db.delete_rule(single_del_id)
                        st.toast(f"已成功移除 ID 为 {single_del_id} 的专属规则！")
                        st.rerun()

                with del_c2:
                    st.write("")
                    st.write("")
                    if st.button(f"🔥 一键清空本次搜索出的 {len(search_results)} 条规则", type="primary",
                                 use_container_width=True):
                        st.session_state.db.delete_by_search_conditions(search_col, search_trig)
                        st.toast(f"已批量注销这 {len(search_results)} 条筛选规则！")
                        st.rerun()
            else:
                st.warning(" 呜哇，没有找到任何符合条件的规则，无法执行在线删除。")
        else:
            st.info("💡 提示：在上方选择列名或输入触发词，即可进行规则库过滤检索及在线执行删除。")

        st.divider()

        # 批量导入
        st.subheader("📥 批量导入规则")
        rule_file = st.file_uploader("上传规则表", type=["xlsx", "csv"], key="rule_up")
        if rule_file:
            rf = pd.read_excel(rule_file, header=None) if rule_file.name.endswith(".xlsx") else pd.read_csv(rule_file,
                                                                                                            header=None)
            b1, b2, b3, b4 = st.columns(4)
            with b1:
                t_idx = st.selectbox("触发词列", range(rf.shape[1]))
            with b2:
                m_idx = st.selectbox("对应值列", range(rf.shape[1]), index=min(1, rf.shape[1] - 1))
            with b3:
                r_col = st.selectbox("归类到列", st.session_state.custom_columns)
            with b4:
                if st.button("执行批量导入"):
                    rules_to_add = [(str(row[t_idx]).strip(), str(row[m_idx]).strip(), r_col) for _, row in
                                    rf.iterrows()]
                    st.session_state.db.batch_import_rules(rules_to_add)
                    st.success("导入成功！")
                    st.rerun()

        st.divider()
        st.subheader("🗑️ 快速清空规则")
        dc1, dc2 = st.columns([3, 1])
        with dc1:
            clear_target = st.selectbox("选择要清空的页面", st.session_state.custom_columns)
        with dc2:
            if st.button(f"删除【{clear_target}】整页"):
                st.session_state.db.delete_rules_by_col(clear_target)
                st.rerun()

        st.divider()
        all_rules = st.session_state.db.get_all_rules()

        # --- 高性能匹配逻辑 (动态智能排他防护版) ---
        if st.button("🔥 一键极速模糊匹配 (优化版)", type="primary", use_container_width=True):
            if not all_rules:
                st.error("数据库里没有规则！")
            else:
                with st.spinner("正在全力计算中，请稍后..."):
                    rules_by_col = {}
                    for _, trig, val, col in all_rules:
                        if col not in rules_by_col: rules_by_col[col] = []
                        rules_by_col[col].append((trig, val))

                    for col_name in rules_by_col:
                        rules_by_col[col_name].sort(key=lambda x: len(str(x[0])), reverse=True)


                    def fast_match(row):
                        text = str(row["原始内容"])
                        clean_text = "".join(text.split()).lower()

                        # 正常进行各列的初始匹配（包含普通产品列也照样扫）
                        for col_name, rule_list in rules_by_col.items():
                            for t, v in rule_list:
                                clean_trigger = "".join(str(t).split()).lower()
                                if clean_trigger and (clean_trigger in clean_text):
                                    row[col_name] = v
                                    break
                        return row


                    st.session_state.df = st.session_state.df.apply(fast_match, axis=1)

                    # 🌟 核心：进入靠拢算法。一旦检查到1~4组里有任何值，普通产品的数据就会自动被清空！
                    st.session_state.df = auto_sort_sku_groups(st.session_state.df)
                    st.success(f"匹配计算与排他过滤全部完成！已成功处理 {len(st.session_state.df)} 行数据。")

        if all_rules:
            with st.expander(f"📋 管理规则 ({len(all_rules)} 条全量大表)"):
                st.dataframe(pd.DataFrame(all_rules, columns=["ID", "触发词", "对应值", "目标列"]),
                             use_container_width=True)
                if st.button("清空所有"):
                    st.session_state.db.delete_all_rules()
                    st.rerun()

    with tab3:
        st.subheader("预览与导出")
        if st.session_state.df is not None:
            st.dataframe(st.session_state.df, use_container_width=True)
            output = io.BytesIO()
            with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
                st.session_state.df.to_excel(writer, index=False)
            st.download_button("📥 下载结果", output.getvalue(), "result.xlsx")