"""Iteration 10 — verify serve_file ?download=1 header behavior for label PDFs
and inline preservation for product images."""
import os
import requests

BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") if os.environ.get("REACT_APP_BACKEND_URL") else "https://peptide-checkout-12.preview.emergentagent.com"

ALL_LABELS = f"{BASE_URL}/api/files/eternal-biolabs/labels/ALL_LABELS.pdf"
SINGLE_LABEL = f"{BASE_URL}/api/files/eternal-biolabs/labels/retatrutide-10mg.pdf"
PRODUCT_IMG = f"{BASE_URL}/api/files/eternal-biolabs/products/retatrutide-10mg.png"


class TestLabelDownloadHeader:
    """?download=1 must add Content-Disposition: attachment; absent otherwise."""

    def test_all_labels_download_flag_sets_attachment(self) -> None:
        r = requests.get(ALL_LABELS, params={"download": 1}, timeout=60)
        assert r.status_code == 200
        assert r.headers.get("content-type") == "application/pdf"
        cd = r.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert 'filename="ALL_LABELS.pdf"' in cd
        assert r.content[:4] == b"%PDF"
        assert len(r.content) > 100_000  # a real multi-page PDF (admins may re-upload smaller files)

    def test_all_labels_no_download_flag_inline(self) -> None:
        r = requests.get(ALL_LABELS, timeout=60)
        assert r.status_code == 200
        assert r.headers.get("content-type") == "application/pdf"
        assert "content-disposition" not in {k.lower() for k in r.headers.keys()}

    def test_single_label_download_flag_sets_attachment(self) -> None:
        r = requests.get(SINGLE_LABEL, params={"download": 1}, timeout=60)
        assert r.status_code == 200
        assert r.headers.get("content-type") == "application/pdf"
        cd = r.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert 'filename="retatrutide-10mg.pdf"' in cd
        assert r.content[:4] == b"%PDF"


class TestProductImageInlineRegression:
    """Product images must still be served inline (no attachment header)."""

    def test_product_png_no_attachment(self) -> None:
        r = requests.get(PRODUCT_IMG, timeout=60)
        assert r.status_code == 200
        assert r.headers.get("content-type") == "image/png"
        assert "content-disposition" not in {k.lower() for k in r.headers.keys()}
        assert r.content[:8].startswith(b"\x89PNG")
