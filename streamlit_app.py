import io
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup
from pypdf import PdfReader

INDEX_URL = "https://www.courts.qld.gov.au/daily-law-lists"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


def get_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    return session


@st.cache_data(ttl=900, show_spinner=False)
def fetch_court_list_links() -> list[dict]:
    """Scrape the QLD Daily Law Lists index page for all court list PDFs and pages."""
    session = get_session()
    resp = session.get(INDEX_URL, timeout=20)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    content = (
        soup.find("main")
        or soup.find(id="content")
        or soup.find(class_=re.compile(r"content|main", re.I))
        or soup.body
    )
    if content is None:
        return []

    seen_urls = set()
    court_lists = []

    for a in content.find_all("a", href=True):
        href = a["href"].strip()
        label = " ".join(a.get_text(" ", strip=True).split())

        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue

        full_url = urljoin(INDEX_URL, href)
        parsed = urlparse(full_url)

        if "courts.qld.gov.au" not in parsed.netloc:
            continue

        is_pdf = (
            ".pdf" in parsed.path.lower()
            or "/__data/assets/pdf_file/" in parsed.path.lower()
        )
        is_list_subpage = (
            "/daily-law-lists/" in parsed.path.lower()
            and parsed.path.rstrip("/") != "/daily-law-lists"
        )

        if not (is_pdf or is_list_subpage):
            continue

        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        if not label or label.lower() in {"pdf", "view", "download"}:
            label = parsed.path.rstrip("/").split("/")[-1]

        court_lists.append(
            {
                "court_name": label,
                "url": full_url,
                "format": "PDF" if is_pdf else "HTML",
            }
        )

    return court_lists


def extract_lines_from_pdf(content: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(content))
    lines = []
    for page in reader.pages:
        text = page.extract_text() or ""
        for raw_line in text.splitlines():
            clean = " ".join(raw_line.split())
            if clean:
                lines.append(clean)
    return lines


def extract_lines_from_html(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript"]):
        tag.decompose()

    main = (
        soup.find("main")
        or soup.find(id="content")
        or soup.find(class_=re.compile(r"content|main", re.I))
        or soup.body
        or soup
    )

    lines = []
    for tr in main.find_all("tr"):
        cells = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all(["th", "td"])]
        cells = [c for c in cells if c]
        if cells:
            lines.append(" | ".join(cells))
        tr.decompose()

    for raw_line in main.get_text("\n").splitlines():
        clean = " ".join(raw_line.split())
        if clean:
            lines.append(clean)

    return lines


@st.cache_data(ttl=900, show_spinner=False)
def fetch_court_list_text(url: str, fmt: str) -> tuple[list[str], str | None]:
    session = get_session()
    try:
        resp = session.get(url, timeout=20)
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "").lower()
        if fmt == "PDF" or "application/pdf" in content_type:
            return extract_lines_from_pdf(resp.content), None
        return extract_lines_from_html(resp.text), None
    except Exception as exc:
        return [], str(exc)


def parse_queries(raw_input: str) -> list[str]:
    queries = []
    for chunk in re.split(r"[\n;]+", raw_input):
        cleaned = " ".join(chunk.strip().split())
        if cleaned:
            queries.append(cleaned)
    return list(dict.fromkeys(queries))


def line_matches_query(line: str, query: str, mode: str) -> bool:
    if mode == "Substring (Partial)":
        return query.lower() in line.lower()

    tokens = [t for t in re.split(r"[\s,]+", query.strip()) if t]
    if not tokens:
        return False

    for token in tokens:
        pattern = rf"(?:^|\W){re.escape(token)}(?=\W|$)"
        if not re.search(pattern, line, flags=re.IGNORECASE):
            return False
    return True


def search_all_lists(
    lists_to_search: list[dict], queries: list[str], match_mode: str
) -> tuple[list[dict], list[dict]]:
    matches = []
    errors = []

    progress = st.progress(0, text="Downloading and searching court lists...")
    total = len(lists_to_search)

    with ThreadPoolExecutor(max_workers=8) as executor:
        future_map = {
            executor.submit(fetch_court_list_text, item["url"], item["format"]): item
            for item in lists_to_search
        }

        for idx, future in enumerate(as_completed(future_map), start=1):
            item = future_map[future]
            lines, err = future.result()

            if err:
                errors.append({"court_name": item["court_name"], "url": item["url"], "error": err})
            else:
                for line_idx, line in enumerate(lines):
                    for query in queries:
                        if line_matches_query(line, query, match_mode):
                            context = line
                            if line_idx + 1 < len(lines) and len(line) < 80:
                                context = f"{line}  //  {lines[line_idx + 1]}"
                            matches.append(
                                {
                                    "Searched Name": query,
                                    "Court List": item["court_name"],
                                    "Format": item["format"],
                                    "Listing Details": context,
                                    "Source URL": item["url"],
                                }
                            )

            progress.progress(
                idx / total,
                text=f"Searched {idx}/{total} lists ({item['court_name']})...",
            )

    progress.empty()
    return matches, errors


# ---------------- UI ----------------
st.set_page_config(
    page_title="QLD Daily Court List Search",
    page_icon="⚖️",
    layout="centered",
)

st.title("⚖️ QLD Daily Court List Search")
st.caption(
    "Searches live daily law lists on [courts.qld.gov.au](https://www.courts.qld.gov.au/daily-law-lists)."
)

try:
    with st.spinner("Loading available Queensland court lists..."):
        all_lists = fetch_court_list_links()
except Exception as e:
    st.error(f"Could not connect to Queensland Courts website: {e}")
    st.stop()

if not all_lists:
    st.warning("No daily law list links were detected right now. Please try refreshing shortly.")
    st.stop()

with st.container(border=True):
    names_input = st.text_area(
        "Names to search (one per line)",
        placeholder="John Smith\nJane Doe\nAcme Pty Ltd",
        height=110,
    )

    col_filter, col_mode = st.columns(2)
    with col_filter:
        location_filter = st.text_input(
            "Filter courts (optional)",
            placeholder="e.g. Brisbane, Southport",
        )
    with col_mode:
        match_mode = st.selectbox(
            "Match mode",
            options=["Smart Name (Whole Words)", "Substring (Partial)"],
            index=0,
        )

    btn1, btn2 = st.columns(2)
    search_clicked = btn1.button("Search Lists", type="primary", use_container_width=True)
    if btn2.button("Refresh Cache", use_container_width=True):
        st.cache_data.clear()
        st.toast("Cache cleared! Next search will fetch fresh lists.")

if location_filter.strip():
    keywords = [k.strip().lower() for k in location_filter.split(",") if k.strip()]
    filtered_lists = [
        item
        for item in all_lists
        if any(kw in item["court_name"].lower() or kw in item["url"].lower() for kw in keywords)
    ]
else:
    filtered_lists = all_lists

st.caption(f"Targeting **{len(filtered_lists)}** of **{len(all_lists)}** discovered court lists.")

if search_clicked:
    queries = parse_queries(names_input)
    if not queries:
        st.warning("Please enter at least one name to search.")
    elif not filtered_lists:
        st.warning("No court lists match your court filter.")
    else:
        results, errors = search_all_lists(filtered_lists, queries, match_mode)

        m1, m2, m3 = st.columns(3)
        m1.metric("Names", len(queries))
        m2.metric("Lists Checked", len(filtered_lists))
        m3.metric("Matches", len(results))

        if results:
            df = pd.DataFrame(results).drop_duplicates()
            st.dataframe(
                df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Source URL": st.column_config.LinkColumn("Official List", display_text="Open List")
                },
            )

            st.download_button(
                label="Download Results (CSV)",
                data=df.to_csv(index=False).encode("utf-8"),
                file_name="qld_court_list_matches.csv",
                mime="text/csv",
                use_container_width=True,
            )
        else:
            st.info("No matching entries found in the selected daily court lists.")

        if errors:
            with st.expander(f"⚠️ {len(errors)} list(s) could not be read"):
                st.dataframe(pd.DataFrame(errors), use_container_width=True, hide_index=True)

with st.expander("View discovered court lists"):
    st.dataframe(
        pd.DataFrame(filtered_lists),
        use_container_width=True,
        hide_index=True,
        column_config={"url": st.column_config.LinkColumn("URL")},
    )

st.caption(
    "Disclaimer: Published lists exclude suppressed/non-publication matters. "
    "Always verify details directly with Queensland Courts."
)
