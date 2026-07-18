import difflib
import hashlib
import html
import io
import os
import re
import time
from typing import List, Tuple

import streamlit as st

st.set_page_config(
    page_title="SQL Compare Studio",
    page_icon="🧾",
    layout="wide",
)

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Assets")


def asset(name: str) -> str:
    """Return path to a mascot asset, or None if it doesn't exist (avoids crashes)."""
    path = os.path.join(ASSETS_DIR, name)
    return path if os.path.exists(path) else None


# ----------------------------------------------------------------------------
# Core diff logic (cached so toggling a checkbox doesn't redo all the work)
# ----------------------------------------------------------------------------

def read_uploaded_bytes(uploaded_file) -> bytes:
    return uploaded_file.getvalue()


@st.cache_data(show_spinner=False)
def decode_lines(raw: bytes) -> List[str]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")
    return text.splitlines()


def remove_sql_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"--.*", "", text)
    return text


def normalize_line(line: str, ignore_case: bool, ignore_spaces: bool, ignore_comments: bool) -> str:
    if ignore_comments:
        line = remove_sql_comments(line)
    line = line.strip()
    if ignore_spaces:
        line = " ".join(line.split())
    if ignore_case:
        line = line.lower()
    return line


_TOKEN_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*|\d+\.\d+|\d+|>=|<=|<>|!=|=|\*|,|\(|\)|\.|'[^']*'|\"[^\"]*\"|\S"
)


def tokenize_sql(line: str) -> List[str]:
    return _TOKEN_RE.findall(line)


def highlight_tokens(old_line: str, new_line: str) -> Tuple[str, str]:
    old_tokens = tokenize_sql(old_line)
    new_tokens = tokenize_sql(new_line)
    matcher = difflib.SequenceMatcher(None, old_tokens, new_tokens)

    old_html, new_html = [], []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        old_part = " ".join(html.escape(t) for t in old_tokens[i1:i2])
        new_part = " ".join(html.escape(t) for t in new_tokens[j1:j2])
        if tag == "equal":
            old_html.append(old_part)
            new_html.append(new_part)
        elif tag == "replace":
            old_html.append(f"<span class='changed'>{old_part}</span>")
            new_html.append(f"<span class='changed'>{new_part}</span>")
        elif tag == "delete":
            old_html.append(f"<span class='removed'>{old_part}</span>")
        elif tag == "insert":
            new_html.append(f"<span class='added'>{new_part}</span>")

    return " ".join(old_html), " ".join(new_html)


@st.cache_data(show_spinner=False)
def compare_lines(old_lines: Tuple[str, ...], new_lines: Tuple[str, ...],
                   ignore_case: bool, ignore_spaces: bool, ignore_comments: bool):
    old_norm = [normalize_line(l, ignore_case, ignore_spaces, ignore_comments) for l in old_lines]
    new_norm = [normalize_line(l, ignore_case, ignore_spaces, ignore_comments) for l in new_lines]

    matcher = difflib.SequenceMatcher(None, old_norm, new_norm)

    rows = []
    added = removed = modified = unchanged = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        old_chunk = old_lines[i1:i2]
        new_chunk = new_lines[j1:j2]

        if tag == "equal":
            for offset, old_line in enumerate(old_chunk):
                unchanged += 1
                rows.append({
                    "type": "same", "old_no": i1 + offset + 1, "new_no": j1 + offset + 1,
                    "old": html.escape(old_line), "new": html.escape(new_chunk[offset]),
                    "old_raw": old_line, "new_raw": new_chunk[offset],
                })

        elif tag == "delete":
            for offset, old_line in enumerate(old_chunk):
                removed += 1
                rows.append({
                    "type": "removed", "old_no": i1 + offset + 1, "new_no": "",
                    "old": f"<span class='removed'>{html.escape(old_line)}</span>", "new": "",
                    "old_raw": old_line, "new_raw": "",
                })

        elif tag == "insert":
            for offset, new_line in enumerate(new_chunk):
                added += 1
                rows.append({
                    "type": "added", "old_no": "", "new_no": j1 + offset + 1,
                    "old": "", "new": f"<span class='added'>{html.escape(new_line)}</span>",
                    "old_raw": "", "new_raw": new_line,
                })

        elif tag == "replace":
            max_len = max(len(old_chunk), len(new_chunk))
            for offset in range(max_len):
                old_line = old_chunk[offset] if offset < len(old_chunk) else ""
                new_line = new_chunk[offset] if offset < len(new_chunk) else ""
                old_no = i1 + offset + 1 if offset < len(old_chunk) else ""
                new_no = j1 + offset + 1 if offset < len(new_chunk) else ""

                if old_line and new_line:
                    modified += 1
                    old_h, new_h = highlight_tokens(old_line, new_line)
                    row_type = "modified"
                elif old_line:
                    removed += 1
                    old_h = f"<span class='removed'>{html.escape(old_line)}</span>"
                    new_h = ""
                    row_type = "removed"
                else:
                    added += 1
                    old_h = ""
                    new_h = f"<span class='added'>{html.escape(new_line)}</span>"
                    row_type = "added"

                rows.append({
                    "type": row_type, "old_no": old_no, "new_no": new_no,
                    "old": old_h, "new": new_h, "old_raw": old_line, "new_raw": new_line,
                })

    similarity = difflib.SequenceMatcher(None, old_norm, new_norm).ratio() * 100
    stats = {
        "added": added, "removed": removed, "modified": modified,
        "unchanged": unchanged, "similarity": similarity,
    }
    return rows, stats


def build_compare_html(rows, wrap_lines: bool):
    table_rows = []
    for row in rows:
        table_rows.append(f"""
        <tr class="{row['type']}">
            <td class="line-no">{row['old_no']}</td>
            <td class="code-cell">{row['old']}</td>
            <td class="line-no">{row['new_no']}</td>
            <td class="code-cell">{row['new']}</td>
        </tr>
        """)

    wrap_css = "pre-wrap" if wrap_lines else "pre"
    overflow_css = "visible" if wrap_lines else "auto"

    return f"""
    <style>
        .compare-wrapper {{
            border: 1px solid #ddd;
            border-radius: 10px;
            overflow: auto;
            max-height: 720px;
            background: white;
        }}
        table.compare-table {{
            border-collapse: collapse;
            width: 100%;
            font-family: Consolas, Monaco, monospace;
            font-size: 13px;
        }}
        .compare-table th {{
            position: sticky;
            top: 0;
            background: #2b2440;
            color: white;
            padding: 10px;
            text-align: left;
            z-index: 2;
        }}
        .compare-table td {{
            border-bottom: 1px solid #eee;
            vertical-align: top;
            padding: 6px 8px;
            white-space: {wrap_css};
            word-break: break-word;
            overflow-x: {overflow_css};
        }}
        .line-no {{
            width: 55px;
            color: #777;
            background: #f7f7f7;
            text-align: right;
            user-select: none;
        }}
        .code-cell {{ width: 45%; }}
        tr.same td.code-cell {{ background: #ffffff; }}
        tr.modified td.code-cell {{ background: #fff8d6; }}
        tr.added td.code-cell {{ background: #e9ffe9; }}
        tr.removed td.code-cell {{ background: #ffecec; }}
        .changed {{ background: #ffdf80; padding: 2px 3px; border-radius: 3px; font-weight: 700; }}
        .added {{ background: #b8f5b8; padding: 2px 3px; border-radius: 3px; font-weight: 700; }}
        .removed {{ background: #ffb8b8; padding: 2px 3px; border-radius: 3px; font-weight: 700; }}
    </style>
    <div class="compare-wrapper">
        <table class="compare-table">
            <thead>
                <tr><th>Old #</th><th>Old SQL</th><th>New #</th><th>New SQL</th></tr>
            </thead>
            <tbody>{''.join(table_rows)}</tbody>
        </table>
    </div>
    """


def get_changed_summary(rows) -> str:
    output = []
    for row in rows:
        if row["type"] in {"modified", "added", "removed"}:
            output.append(
                f"Old line {row['old_no']} / New line {row['new_no']} | "
                f"{row['type'].upper()} | OLD: {row['old_raw']} | NEW: {row['new_raw']}"
            )
    return "\n".join(output)


def build_unified_diff(old_lines, new_lines, old_name, new_name) -> str:
    diff = difflib.unified_diff(old_lines, new_lines, fromfile=old_name, tofile=new_name, lineterm="")
    return "\n".join(diff)


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------

header_col1, header_col2 = st.columns([4, 1])
with header_col1:
    st.title("🧾 SQL Compare Studio")
    st.caption("Notepad++ style SQL/text compare tool, powered by Python + Streamlit. No LLM used.")
with header_col2:
    thinking_asset = asset("analyzing.png")
    if thinking_asset:
        st.image(thinking_asset, width=110)

with st.sidebar:
    st.header("⚙️ Compare Settings")
    ignore_case = st.checkbox("Ignore case", value=True, help="Treat 'SELECT' and 'select' as identical")
    ignore_spaces = st.checkbox("Ignore extra spaces", value=True, help="Collapse repeated whitespace")
    ignore_comments = st.checkbox("Ignore SQL comments", value=False, help="Strip -- and /* */ comments before comparing")
    show_only_changes = st.checkbox("Show only changes", value=False)
    wrap_lines = st.checkbox("Wrap long lines", value=False)

    st.divider()
    show_mascot = st.toggle("Show SQL Boss animations", value=True, help="Turn off for instant results, no delay")
    search_term = st.text_input("🔎 Filter rows by text", placeholder="e.g. WHERE, table name...")

    st.divider()
    st.info("Upload two SQL/TXT files to compare line and token-level changes.", icon="💡")

col1, col2 = st.columns(2)
with col1:
    old_file = st.file_uploader("Drag and drop Old SQL File here", type=["sql", "txt"], key="old",
                                 help="Upload old/base SQL file")
with col2:
    new_file = st.file_uploader("Drag and drop New SQL File here", type=["sql", "txt"], key="new",
                                 help="Upload new/changed SQL file")

swap = st.button("🔄 Swap old/new files", use_container_width=False, disabled=not (old_file and new_file))
if swap:
    st.session_state["old"], st.session_state["new"] = st.session_state.get("new"), st.session_state.get("old")
    st.rerun()

if old_file and new_file:
    old_raw = read_uploaded_bytes(old_file)
    new_raw = read_uploaded_bytes(new_file)

    # Detect a genuinely new pair of files so the fun mascot walk-through only
    # plays once per upload, not every time a checkbox is toggled.
    pair_signature = hashlib.md5(old_raw + b"||" + new_raw).hexdigest()
    is_new_pair = st.session_state.get("last_pair_signature") != pair_signature
    st.session_state["last_pair_signature"] = pair_signature

    status_placeholder = st.empty()

    if show_mascot and is_new_pair:
        progress = st.progress(0)
        analyzing = asset("analyzing.png")
        comparing = asset("comparing.png")
        if analyzing:
            status_placeholder.image(analyzing, caption="SQL Boss is analyzing queries...", width=340)
        progress.progress(35)
        time.sleep(0.6)

        if comparing:
            status_placeholder.image(comparing, caption="SQL Boss is comparing lines...", width=340)
        progress.progress(75)
        time.sleep(0.6)
        progress.progress(100)
        progress.empty()

    try:
        old_lines = decode_lines(old_raw)
        new_lines = decode_lines(new_raw)
    except Exception as e:
        st.error(f"Couldn't read one of the files: {e}")
        st.stop()

    if not old_lines and not new_lines:
        st.warning("Both files appear to be empty.")
        st.stop()

    rows, stats = compare_lines(tuple(old_lines), tuple(new_lines),
                                 ignore_case, ignore_spaces, ignore_comments)

    has_diff = stats["modified"] > 0 or stats["added"] > 0 or stats["removed"] > 0
    result_img = asset("difference_found.png") if has_diff else asset("perfect_match.png")
    result_caption = "Difference found!" if has_diff else "Perfect match!"
    if result_img:
        status_placeholder.image(result_img, caption=result_caption, width=340)
    else:
        (st.warning if has_diff else st.success)(result_caption)

    # Apply "show only changes" and text-search filters
    rows_to_show = [r for r in rows if r["type"] != "same"] if show_only_changes else rows
    if search_term.strip():
        term = search_term.lower()
        rows_to_show = [
            r for r in rows_to_show
            if term in r["old_raw"].lower() or term in r["new_raw"].lower()
        ]

    st.subheader("Summary")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("➕ Added", stats["added"])
    c2.metric("➖ Removed", stats["removed"])
    c3.metric("✏️ Modified", stats["modified"])
    c4.metric("✅ Unchanged", stats["unchanged"])
    c5.metric("📊 Similarity", f"{stats['similarity']:.1f}%")
    st.caption(f"Old file: {len(old_lines)} lines · New file: {len(new_lines)} lines")

    st.subheader("Side-by-side Compare")
    if not rows_to_show:
        st.info("No rows match the current filters.")
    else:
        compare_html = build_compare_html(rows_to_show, wrap_lines)
        st.components.v1.html(compare_html, height=760, scrolling=True)

    st.subheader("Changed Line Report")
    report = get_changed_summary(rows)
    tab1, tab2 = st.tabs(["Readable report", "Unified diff (patch format)"])

    with tab1:
        if report:
            st.text_area("Copy this report", report, height=220)
            st.download_button("⬇️ Download Change Report", data=report,
                                file_name="sql_compare_report.txt", mime="text/plain")
        else:
            st.success("No differences to report — the files match under the current settings.")

    with tab2:
        unified = build_unified_diff(old_lines, new_lines, old_file.name, new_file.name)
        if unified:
            st.code(unified, language="diff")
            st.download_button("⬇️ Download .patch file", data=unified,
                                file_name="sql_compare.patch", mime="text/plain")
        else:
            st.success("Files are identical — no patch needed.")

else:
    st.warning("Upload both files to start comparison.")
    st.subheader("Sample Expected Output")
    st.code(
        """Line 1 changed: [*, Id, Name]
Line 3 changed: [id=3, id=2]""",
        language="text",
    )

    mascot_cols = st.columns(4)
    captions = [
        ("analyzing.png", "Analyzing"),
        ("comparing.png", "Comparing"),
        ("difference_found.png", "Difference found"),
        ("perfect_match.png", "Perfect match"),
    ]
    for c, (fname, cap) in zip(mascot_cols, captions):
        img = asset(fname)
        if img:
            with c:
                st.image(img, caption=cap, use_container_width=True)