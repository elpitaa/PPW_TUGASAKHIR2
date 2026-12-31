import csv
import html
import inspect
import math
import tempfile
from pathlib import Path

import networkx as nx
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analysis.analisis_kositasi import graph_summary
from analysis.ekstraksi_referensi import extract_references

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PAGE_SIZE = 20

CSV_COLUMNS = {
    "hasil_gabungan.csv": [
        "source", "title", "abstract", "abstract_source", "authors", "year",
        "journal", "doi", "issn", "eissn", "doc_type", "keywords", "source_id",
    ],
    "status_pdf.csv": [
        "source", "title", "abstract", "abstract_source", "authors", "year",
        "journal", "doi", "issn", "eissn", "doc_type", "keywords", "source_id",
        "link", "status_pdf", "sumber_pdf", "file_pdf", "alasan",
    ],
    "log_pencarian.csv": [
        "database", "tanggal", "kueri", "tahun", "jumlah_hasil", "per_tahun", "catatan",
    ],
    "referensi_ekstraksi.csv": [
        "source_pdf", "source_title", "source_year", "reference_text",
        "reference_key", "reference_title", "reference_authors", "reference_year", "doi",
    ],
    "pdf_gagal_diproses.csv": ["source_pdf", "source_title", "error"],
}

PAGES = [
    "Dashboard",
    "Web Crawling",
    "Data Jurnal",
    "Ekstraksi Referensi",
    "Graf Ko-Sitasi",
    "Analisis Ko-Sitasi",
    "Tentang Proyek",
]


@st.cache_data(show_spinner=False)
def load_csv(filename):
    path = DATA_DIR / filename
    if not path.exists():
        return pd.DataFrame(columns=CSV_COLUMNS[filename])
    return pd.read_csv(path, dtype=str, keep_default_na=False)


@st.cache_data(show_spinner=False)
def cached_graph_summary(references):
    return graph_summary(references)


def _filter_records(frame, query="", columns=(), year_column=None, year=""):
    filtered = frame
    query = query.strip().casefold()
    if query:
        searchable = [column for column in columns if column in filtered.columns]
        mask = pd.Series(False, index=filtered.index)
        for column in searchable:
            mask |= filtered[column].astype(str).str.casefold().str.contains(
                query, regex=False, na=False
            )
        filtered = filtered[mask]
    if year and year_column and year_column in filtered.columns:
        filtered = filtered[filtered[year_column].astype(str) == year]
    return filtered


def _show_paged_table(frame, key, page_size=PAGE_SIZE):
    total = len(frame)
    pages = max(1, math.ceil(total / page_size))
    page = st.selectbox(
        "Halaman",
        options=list(range(1, pages + 1)),
        format_func=lambda value: f"{value} dari {pages}",
        key=f"{key}-page",
    )
    first = (page - 1) * page_size
    st.caption(f"{total:,} baris · menampilkan {min(page_size, max(total - first, 0))} baris")
    st.dataframe(frame.iloc[first:first + page_size], hide_index=True, width="stretch")


def _format_num(value):
    return f"{int(value):,}".replace(",", ".")


def _references():
    current = st.session_state.get("uploaded_references")
    if current is not None:
        return current.copy()
    return load_csv("referensi_ekstraksi.csv")


def _failures():
    current = st.session_state.get("uploaded_failures")
    if current is not None:
        return current.copy()
    return load_csv("pdf_gagal_diproses.csv")


def _extract_uploaded_pdfs(uploaded_files):
    with tempfile.TemporaryDirectory(prefix="iot-cocitation-") as temp_dir:
        data_dir = Path(temp_dir)
        pdf_dir = data_dir / "pdf"
        pdf_dir.mkdir()
        source_rows = []
        for index, uploaded_file in enumerate(uploaded_files, start=1):
            original_name = Path(uploaded_file.name.replace("\\", "/")).name
            safe_name = f"{index}_{original_name or 'uploaded.pdf'}"
            (pdf_dir / safe_name).write_bytes(uploaded_file.getvalue())
            source_rows.append(
                {
                    "status_pdf": "berhasil",
                    "file_pdf": safe_name,
                    "title": Path(original_name).stem,
                    "year": "",
                }
            )

        with (data_dir / "status_pdf.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=["status_pdf", "file_pdf", "title", "year"]
            )
            writer.writeheader()
            writer.writerows(source_rows)

        result = extract_references(data_dir)
        references = pd.read_csv(
            result["output_path"], dtype=str, keep_default_na=False
        )
        failures = pd.read_csv(
            data_dir / "pdf_gagal_diproses.csv", dtype=str, keep_default_na=False
        )
    return references, failures, result


def _render_dashboard(articles, statuses, references):
    st.title("Peta Bibliometrik Penelitian IoT Penyiraman Tanaman")
    st.write("Ringkasan data crawling, ketersediaan PDF, dan analisis ko-sitasi.")

    status_counts = (
        statuses["status_pdf"].str.strip().str.casefold().value_counts()
        if "status_pdf" in statuses
        else pd.Series(dtype=int)
    )
    pdf_success = int(status_counts.get("berhasil", 0))
    pdf_failed = int(status_counts.get("gagal", 0))
    reference_ready = not references.empty
    summary = cached_graph_summary(references)
    graph = summary["graph"]

    metrics = st.columns(6)
    values = [
        ("Artikel ditemukan", len(articles)),
        ("PDF berhasil", pdf_success),
        ("PDF gagal", pdf_failed),
        ("Referensi unik", summary["unique_references"] if reference_ready else "—"),
        ("Node graf", graph.number_of_nodes() if reference_ready else "—"),
        ("Edge ko-sitasi", graph.number_of_edges() if reference_ready else "—"),
    ]
    for column, (label, value) in zip(metrics, values):
        column.metric(label, _format_num(value) if isinstance(value, int) else value)

    local_pdf_count = len(list((DATA_DIR / "pdf").glob("*.pdf")))
    if local_pdf_count and pdf_success != local_pdf_count:
        st.info(
            f"Catatan dataset: CSV mencatat {pdf_success:,} unduhan berhasil, "
            f"sementara folder lokal berisi {local_pdf_count:,} PDF."
        )
    elif not local_pdf_count:
        st.caption("PDF tidak disertakan pada hosting; unggah PDF melalui halaman Ekstraksi Referensi.")

    chart_columns = st.columns(2)
    if "year" in articles:
        years = pd.to_numeric(articles["year"], errors="coerce").dropna().astype(int)
        yearly_counts = years.value_counts().sort_index()
        with chart_columns[0]:
            st.subheader("Jurnal berdasarkan tahun")
            st.bar_chart(yearly_counts)
    with chart_columns[1]:
        st.subheader("Status unduhan PDF")
        status_frame = pd.DataFrame(
            {"Jumlah": [pdf_success, pdf_failed]},
            index=["Berhasil", "Gagal"],
        )
        st.bar_chart(status_frame)

    source_counts = statuses["source"].value_counts().head(6) if "source" in statuses else pd.Series(dtype=int)
    bottom_columns = st.columns(2)
    with bottom_columns[0]:
        st.subheader("Sumber pencarian")
        if source_counts.empty:
            st.info("Data sumber belum tersedia.")
        else:
            st.dataframe(
                source_counts.rename_axis("Sumber").reset_index(name="Jumlah"),
                hide_index=True,
                width="stretch",
            )
    with bottom_columns[1]:
        st.subheader("Analisis ko-sitasi")
        if reference_ready:
            st.write(
                f"**{_format_num(summary['unique_references'])}** referensi unik "
                f"dalam **{_format_num(summary['pair_count'])}** pasangan."
            )
        else:
            st.info("Belum ada hasil ekstraksi referensi.")


def _render_crawling(statuses, logs):
    st.title("Web Crawling")
    st.write("Ringkasan pencarian jurnal dan catatan status unduhan.")
    status_column = statuses.get("status_pdf", pd.Series(dtype=str)).str.strip().str.casefold()
    metrics = st.columns(3)
    metrics[0].metric("Total rekaman status", _format_num(len(statuses)))
    metrics[1].metric("Berhasil menurut CSV", _format_num(int(status_column.eq("berhasil").sum())))
    metrics[2].metric("Gagal menurut CSV", _format_num(int(status_column.eq("gagal").sum())))

    st.subheader("Log pencarian jurnal")
    if logs.empty:
        st.info("Log pencarian tidak tersedia.")
    else:
        st.dataframe(logs, hide_index=True, width="stretch")

    st.subheader("Status unduhan PDF")
    query = st.text_input("Cari judul, penulis, DOI, atau sumber", key="crawling-query")
    status_filter = st.selectbox("Filter status", ["Semua status", "Berhasil", "Gagal"])
    filtered = _filter_records(
        statuses, query, ("title", "authors", "doi", "source", "journal")
    )
    if status_filter != "Semua status" and "status_pdf" in filtered:
        filtered = filtered[
            filtered["status_pdf"].str.casefold() == status_filter.casefold()
        ]
    columns = [
        column for column in ("title", "source", "year", "status_pdf", "sumber_pdf", "alasan")
        if column in filtered
    ]
    _show_paged_table(filtered[columns], "crawling")


def _render_journals(articles):
    st.title("Data Jurnal")
    st.write("Telusuri metadata artikel dari hasil gabungan Scopus, Web of Science, dan sumber lainnya.")
    query = st.text_input("Cari judul, penulis, DOI, atau sumber", key="journal-query")
    years = sorted(
        (value for value in articles.get("year", pd.Series(dtype=str)).unique() if str(value).strip()),
        key=lambda value: (not str(value).isdigit(), int(value) if str(value).isdigit() else str(value)),
    )
    selected_year = st.selectbox("Tahun", ["Semua tahun"] + years)
    filtered = _filter_records(
        articles,
        query,
        ("title", "authors", "doi", "source", "journal"),
        year_column="year",
        year="" if selected_year == "Semua tahun" else selected_year,
    )
    columns = [
        column for column in ("title", "authors", "year", "doi", "source")
        if column in filtered
    ]
    _show_paged_table(filtered[columns], "journals")

    if not filtered.empty:
        st.subheader("Detail artikel")
        selected_index = st.selectbox(
            "Pilih artikel",
            options=list(filtered.index),
            format_func=lambda index: str(filtered.loc[index].get("title", "Judul tidak tersedia")),
            key="journal-detail",
        )
        article = filtered.loc[selected_index]
        detail_columns = st.columns(2)
        for column, key in zip(detail_columns, ("authors", "year", "journal", "source", "doi")):
            column.write(f"**{key.title()}**")
            column.write(article.get(key, "") or "Tidak tersedia")
        st.markdown("**Abstrak**")
        st.write(article.get("abstract", "") or "Tidak tersedia")


def _render_references():
    st.title("Ekstraksi Referensi")
    st.write(
        "Unggah PDF untuk mengekstrak daftar pustaka. Berkas diproses sementara; "
        "unduh hasilnya jika ingin menyimpan salinan."
    )
    uploaded_files = st.file_uploader(
        "Pilih satu atau beberapa PDF",
        type=["pdf"],
        accept_multiple_files=True,
        key="reference-pdf-uploader",
    )
    if st.button("Ekstrak referensi", type="primary", disabled=not uploaded_files):
        with st.spinner("Mengekstrak referensi dari PDF..."):
            references, failures, result = _extract_uploaded_pdfs(uploaded_files)
        st.session_state["uploaded_references"] = references
        st.session_state["uploaded_failures"] = failures
        st.success(
            f"Ekstraksi selesai: {result['unique_references']:,} referensi unik "
            f"dari {result['processed_pdfs']:,} PDF; "
            f"{result['failed_pdfs']:,} PDF gagal diproses."
        )

    references = _references()
    failures = _failures()
    if references.empty:
        st.info("Belum ada hasil ekstraksi. Unggah PDF untuk memulai.")
        return

    st.metric("Referensi unik", _format_num(references["reference_key"].nunique()))
    st.download_button(
        "Unduh CSV referensi",
        data=references.to_csv(index=False).encode("utf-8-sig"),
        file_name="referensi_ekstraksi.csv",
        mime="text/csv",
    )
    query = st.text_input("Cari kutipan, judul, penulis, atau DOI", key="reference-query")
    filtered = _filter_records(
        references, query, ("reference_text", "reference_title", "reference_authors", "doi")
    )
    columns = [
        column for column in (
            "source_title", "source_pdf", "reference_text", "reference_authors",
            "reference_year", "doi",
        )
        if column in filtered
    ]
    _show_paged_table(filtered[columns], "references")

    st.subheader("PDF yang gagal diproses")
    if failures.empty:
        st.info("Belum ada file gagal diproses.")
    else:
        st.dataframe(failures.head(10), hide_index=True, width="stretch")


def _render_graph(references):
    st.title("Graf Ko-Sitasi")
    st.write("Node mewakili referensi; edge menghubungkan referensi yang dikutip bersama.")
    if references.empty:
        st.info("Belum ada hasil ekstraksi referensi.")
        return

    summary = cached_graph_summary(references)
    graph = summary["graph"]
    if not graph.number_of_edges():
        st.info("Graf belum memiliki pasangan ko-sitasi. Unggah dan ekstrak PDF terlebih dahulu.")
        return

    st.caption(
        f"{summary['unique_references']:,} node dan {summary['pair_count']:,} edge "
        "pada keseluruhan jaringan."
    )
    max_weight = max(attributes["weight"] for _, _, attributes in graph.edges(data=True))
    controls = st.columns(2)
    with controls[0]:
        min_weight = st.slider(
            "Bobot minimum edge", min_value=1, max_value=max_weight,
            value=min(2, max_weight),
        )
    with controls[1]:
        max_nodes = st.slider("Batas node yang digambar", min_value=20, max_value=500, value=200)

    filtered_edges = [
        (left, right, attributes)
        for left, right, attributes in graph.edges(data=True)
        if attributes["weight"] >= min_weight
    ]
    participants = {node for left, right, _ in filtered_edges for node in (left, right)}
    ordered_nodes = sorted(
        participants,
        key=lambda node: (
            -graph.nodes[node]["citation_count"],
            str(graph.nodes[node].get("title", "")).casefold(),
        ),
    )[:max_nodes]
    selected = set(ordered_nodes)
    selected_edges = [
        (left, right, attributes)
        for left, right, attributes in filtered_edges
        if left in selected and right in selected
    ]
    if not selected_edges:
        st.info("Tidak ada edge yang cocok dengan filter bobot.")
        return

    subgraph = graph.subgraph(ordered_nodes)
    positions = nx.spring_layout(subgraph, seed=17, weight="weight", iterations=30)
    edge_x, edge_y = [], []
    for left, right, _ in selected_edges:
        edge_x.extend([positions[left][0], positions[right][0], None])
        edge_y.extend([positions[left][1], positions[right][1], None])

    node_labels = []
    node_hover = []
    node_sizes = []
    node_x, node_y = [], []
    for node in ordered_nodes:
        attributes = graph.nodes[node]
        label = attributes.get("title") or attributes.get("reference_text", "")
        node_labels.append(str(label)[:70])
        node_hover.append(
            "<b>{}</b><br>Kutipan: {}<br>Penulis: {}<br>Tahun: {}<br>DOI: {}".format(
                html.escape(str(label)),
                attributes.get("citation_count", 0),
                html.escape(str(attributes.get("authors", ""))),
                html.escape(str(attributes.get("year", ""))),
                html.escape(str(attributes.get("doi", ""))),
            )
        )
        node_sizes.append(10 + min(20, attributes["citation_count"] * 2))
        node_x.append(positions[node][0])
        node_y.append(positions[node][1])

    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=edge_x, y=edge_y, mode="lines",
            line={"width": 1, "color": "#a9bac6"},
            hoverinfo="skip",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=node_x, y=node_y, mode="markers",
            marker={"size": node_sizes, "color": "#4c7e9e", "line": {"width": 1, "color": "white"}},
            text=node_hover, hovertemplate="%{text}<extra></extra>",
            customdata=node_labels,
        )
    )
    figure.update_layout(
        height=700,
        showlegend=False,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        plot_bgcolor="white",
        xaxis={"visible": False},
        yaxis={"visible": False},
    )
    st.caption(f"{len(ordered_nodes):,} node dan {len(selected_edges):,} edge ditampilkan.")
    chart_options = {"config": {"scrollZoom": True}}
    if "width" in inspect.signature(st.plotly_chart).parameters:
        chart_options["width"] = "stretch"
    else:
        chart_options["use_container_width"] = True
    st.plotly_chart(figure, **chart_options)


def _render_analysis(references):
    st.title("Analisis Ko-Sitasi")
    if references.empty:
        st.info("Analisis menunggu hasil ekstraksi referensi.")
        return
    summary = cached_graph_summary(references)
    graph = summary["graph"]
    metrics = st.columns(3)
    metrics[0].metric("Referensi unik", _format_num(summary["unique_references"]))
    metrics[1].metric("Pasangan ko-sitasi", _format_num(summary["pair_count"]))
    metrics[2].metric("Entri kutipan", _format_num(len(references)))

    columns = st.columns(2)
    with columns[0]:
        st.subheader("Referensi paling sering dikutip")
        st.dataframe(
            pd.DataFrame(summary["top_references"])[["label", "count"]]
            if summary["top_references"] else pd.DataFrame(columns=["label", "count"]),
            hide_index=True,
            width="stretch",
        )
    with columns[1]:
        st.subheader("Pasangan ko-sitasi teratas")
        st.dataframe(
            pd.DataFrame(summary["top_pairs"])[["left", "right", "weight"]]
            if summary["top_pairs"] else pd.DataFrame(columns=["left", "right", "weight"]),
            hide_index=True,
            width="stretch",
        )

    st.subheader("Kelompok referensi")
    if summary["communities"]:
        communities = pd.DataFrame(summary["communities"])
        communities = communities.rename(
            columns={"number": "Kelompok", "size": "Jumlah node", "label": "Contoh referensi"}
        )
        st.dataframe(communities, hide_index=True, width="stretch")
    elif graph.number_of_edges() == 0:
        st.info("Komunitas belum dapat dihitung tanpa edge ko-sitasi.")


def _render_about():
    st.title("Tentang Proyek")
    st.write(
        "Ruang kerja analisis literatur mengenai sistem penyiraman tanaman otomatis berbasis IoT."
    )
    st.header(
        "Web Crawling dan Analisis Ko-Sitasi Jurnal pada Penelitian IoT Penyiraman Tanaman Otomatis"
    )
    st.write(
        "Proyek ini memanfaatkan data hasil pencarian literatur untuk memahami perkembangan "
        "topik dan keterhubungan referensi ilmiah."
    )
    columns = st.columns(2)
    with columns[0]:
        st.subheader("Tujuan")
        st.write(
            "Mengorganisasi artikel terkait penyiraman otomatis berbasis IoT dan "
            "mengidentifikasi referensi yang menjadi fondasi bersama dalam publikasi penelitian."
        )
        st.subheader("Sumber dan pencarian")
        st.write(
            "Dataset bersumber dari hasil pencarian Scopus, Web of Science, serta sumber lain "
            "yang tercatat pada log crawling. Rentang penelitian yang dikaji adalah 2016–2026."
        )
    with columns[1]:
        st.subheader("Ekstraksi referensi")
        st.write(
            "PyMuPDF membaca PDF dan mendeteksi bagian References atau Bibliography. Hasilnya "
            "menyimpan teks kutipan dan metadata yang dapat dikenali."
        )
        st.subheader("Metode ko-sitasi")
        st.write(
            "Referensi menjadi node. Dua referensi terhubung jika dikutip bersama oleh artikel "
            "sumber yang sama; bobot edge menunjukkan banyaknya artikel yang mengutip pasangan itu."
        )
    st.subheader("Alur analisis")
    st.write("1. Data hasil crawling\n2. Ekstraksi daftar pustaka dari PDF\n3. Analisis jaringan ko-sitasi")


st.set_page_config(
    page_title="IoT Research & Co-Citation Analysis",
    page_icon="🌱",
    layout="wide",
)

st.markdown(
    """
    <style>
    .block-container {padding-top: 2rem; padding-bottom: 2.5rem;}
    [data-testid="stMetric"] {background: #f6f8fb; padding: 1rem; border-radius: .75rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

st.sidebar.title("IoT Research")
st.sidebar.caption("CO-CITATION WORKSPACE")
selected_page = st.sidebar.radio("Navigasi", PAGES)
st.sidebar.divider()
st.sidebar.caption("Jurnal · 2016–2026")

articles = load_csv("hasil_gabungan.csv")
statuses = load_csv("status_pdf.csv")
logs = load_csv("log_pencarian.csv")
references = _references()

if selected_page == "Dashboard":
    _render_dashboard(articles, statuses, references)
elif selected_page == "Web Crawling":
    _render_crawling(statuses, logs)
elif selected_page == "Data Jurnal":
    _render_journals(articles)
elif selected_page == "Ekstraksi Referensi":
    _render_references()
elif selected_page == "Graf Ko-Sitasi":
    _render_graph(references)
elif selected_page == "Analisis Ko-Sitasi":
    _render_analysis(references)
else:
    _render_about()
