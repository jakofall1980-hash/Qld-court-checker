import io
import re
from pypdf import PdfReader
from streamlit_app import (
    fetch_court_list_links,
    fetch_court_list_text,
    extract_lines_from_pdf,
    line_matches_query,
)


def build_sample_qld_pdf() -> bytes:
    """Create a valid in-memory PDF formatted like a QLD Magistrates Daily Law List."""
    lines = [
        "MAG_DailyLawList",
        "Daily Law List - Brisbane - Test",
        "Matter Court Number Time",
        "Correia-Weber, Mathew James 19 09:00 AM",
        "SMITH, JOHN ANDREW 3 09:30 AM",
        "Acme Pty Ltd v Queensland 12 10:15 AM",
    ]
    cmds = ["BT", "/F1 11 Tf", "50 750 Td", "16 TL"]
    for i, text in enumerate(lines):
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        cmds.append(f"({escaped}) Tj" if i == 0 else f"T* ({escaped}) Tj")
    cmds.append("ET")
    stream_bytes = ("\n".join(cmds) + "\n").encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
        + stream_bytes
        + b"endstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        pdf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(pdf)


def test_synthetic_pdf():
    print("=== 1. Testing Synthetic QLD-Style PDF ===")
    pdf_bytes = build_sample_qld_pdf()
    lines = extract_lines_from_pdf(pdf_bytes)
    print(f"Extracted {len(lines)} lines from synthetic PDF.")
    assert len(lines) >= 6, "Expected at least 6 extracted lines"

    # Test smart whole-word matching ("First Last" against "LAST, FIRST MIDDLE")
    for query in ["John Smith", "Mathew Correia-Weber", "Acme Pty Ltd"]:
        hits = [ln for ln in lines if line_matches_query(ln, query, "Smart Name (Whole Words)")]
        print(f"  Query '{query}' -> {len(hits)} match(es): {hits}")
        assert len(hits) == 1, f"Expected 1 match for {query}, got {len(hits)}"

    # Ensure non-matching name returns 0 hits
    miss = [ln for ln in lines if line_matches_query(ln, "Nonexistent Person", "Smart Name (Whole Words)")]
    assert len(miss) == 0, "Expected 0 matches for Nonexistent Person"
    print("PASS: Synthetic PDF extraction and smart name search work.\n")


def test_live_qld_pdf():
    print("=== 2. Testing Live QLD Courts PDF ===")
    all_lists = fetch_court_list_links()
    pdf_lists = [item for item in all_lists if item["format"] == "PDF"]
    print(f"Discovered {len(all_lists)} total lists, {len(pdf_lists)} PDF lists.")
    assert len(pdf_lists) > 0, "No PDF links found on courts.qld.gov.au/daily-law-lists"

    sample = pdf_lists[0]
    print(f"Downloading: {sample['court_name']} -> {sample['url']}")
    lines, err = fetch_court_list_text(sample["url"], "PDF")
    assert err is None, f"Failed to fetch/parse PDF: {err}"
    print(f"Extracted {len(lines)} text lines from live PDF.")
    assert len(lines) > 0, "Live PDF produced 0 lines of text (may be image-only or empty)"

    print("Sample extracted lines:")
    for ln in lines[:10]:
        print("  |", ln)

    # Pick a real token from the extracted PDF text to verify live search
    probe_word = next(
        (w for ln in lines for w in re.findall(r"[A-Za-z]{4,}", ln)),
        None,
    )
    assert probe_word is not None, "Could not find a word in live PDF to test searching"
    hits = [ln for ln in lines if line_matches_query(ln, probe_word, "Smart Name (Whole Words)")]
    print(f"\nLive search for '{probe_word}' -> {len(hits)} match(es).")
    assert len(hits) >= 1
    print("PASS: Live QLD Courts PDF downloaded, parsed, and searched successfully.")


if __name__ == "__main__":
    test_synthetic_pdf()
    test_live_qld_pdf()
