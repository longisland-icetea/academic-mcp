"""Offline tests for supplementary-material discovery.

The fixtures are trimmed copies of the markup each publisher actually serves
(measured 2026-12-06), because the whole feature is a set of judgements about
*that* markup: which anchor is the appendix, which is the article's own PDF,
and which is a referee report that must not be downloaded as if it were the
paper's derivation.

No network here: `links_from_html` and friends are pure.
"""

from __future__ import annotations

import json

from academic_mcp import supplement as supp

# ── fixtures ──────────────────────────────────────────────────────────────

NATURE_PAGE = """
<html><body>
<a data-track-action="download pdf" href="/articles/s41467-020-20667-2.pdf">Download PDF</a>
<a href="https://media.springernature.com/m312/springer-static/image/art%3A10.1038%2Fs41467-020-20667-2/MediaObjects/41586_2020_Fig1_HTML.jpg">Fig. 1</a>
<section data-title="Supplementary information"><div class="c-article-section__content">
  <div data-test="supplementary-info">
    <div class="c-article-supplementary__item" data-test="supp-item" id="MOESM1">
      <h3 class="c-article-supplementary__title u-h3">
        <a data-test="supp-info-link" href="https://static-content.springer.com/esm/art%3A10.1038%2Fs41467-020-20667-2/MediaObjects/41467_2020_20667_MOESM1_ESM.pdf">Supplementary Information (download PDF <svg width="16"></svg>)</a>
      </h3>
    </div>
    <div class="c-article-supplementary__item" data-test="supp-item" id="MOESM2">
      <h3><a href="https://static-content.springer.com/esm/art%3A10.1038%2Fs41467-020-20667-2/MediaObjects/41467_2020_20667_MOESM2_ESM.pdf">Peer Review File</a></h3>
    </div>
    <div class="c-article-supplementary__item" data-test="supp-item" id="MOESM3">
      <h3><a href="https://static-content.springer.com/esm/art%3A10.1038%2Fs41467-020-20667-2/MediaObjects/41467_2020_20667_MOESM3_ESM.xlsx">Source Data</a></h3>
    </div>
  </div>
</div></section>
</body></html>
"""

# 10.1038/nature26154: Springer Nature renders every figure as a one-slide .ppt
# under the "Supplementary information" heading. Measured 2026-12-06 — four such
# files, four MinerU conversions, ~300 characters each, no actual appendix.
NATURE_FIGURE_SLIDES = """
<html><body>
<section data-title="Supplementary information"><div data-test="supplementary-info">
  <div class="c-article-supplementary__item" data-test="supp-item" id="MOESM1">
    <h3><a href="https://static-content.springer.com/esm/art%3A10.1038%2Fnature26154/MediaObjects/41586_2018_BFnature26154_MOESM1_ESM.ppt">PowerPoint slide for Fig. 1</a></h3>
  </div>
  <div class="c-article-supplementary__item" data-test="supp-item" id="MOESM2">
    <h3><a href="https://static-content.springer.com/esm/art%3A10.1038%2Fnature26154/MediaObjects/41586_2018_BFnature26154_MOESM2_ESM.ppt">PowerPoint slide for Fig. 2</a></h3>
  </div>
</div></section>
</body></html>
"""

WILEY_PAGE = """
<html><body>
<a href="https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/adma.202001234">PDF</a>
<a href="https://onlinelibrary.wiley.com/action/downloadSupplement?doi=10.1002%2Fadma.202001234&amp;file=adma202001234-sup-0001-SuppMat.pdf">Supporting Information</a>
</body></html>
"""

ELSEVIER_PAGE = """
<html><body>
<a href="/science/article/pii/S0092867420302294/pdfft?isDTMRedir=true&amp;download=true">Download PDF</a>
<section id="appendix">
  <a href="https://ars.els-cdn.com/content/image/1-s2.0-S0092867420302294-mmc1.pdf">Document S1. Figures S1–S4 and Table S1</a>
</section>
</body></html>
"""

APS_RENDERED_PAGE = """
<html><body>
<section class="article-page-section article supplemental" data-auth-required="false">
  <h2>Supplemental Material</h2>
  <div class="content" id="supplemental-content">
    <a href="https://journals.aps.org/prb/supplemental/10.1103/PhysRevB.107.184305/SuppMat.pdf">Supplemental Material</a>
  </div>
</section>
</body></html>
"""

NO_CUE_PAGE = """
<html><body>
<a href="https://example.org/files/paper.pdf">Download</a>
<a href="https://example.org/files/data.zip">archive</a>
</body></html>
"""

ARXIV_ABS = """
<html><body>
<td class="tablecell comments mathjax">results in ancillary files</td>
<div class="ancillary">
  <span class="descriptor">Ancillary-file links:</span>
  <h2>Ancillary files <span>(<a href="/src/2208.04612v1/anc">details</a>)</span>:</h2>
  <ul>
    <li><a href="/src/2208.04612v1/anc/deltaQ" class="anc-file-name">deltaQ</a></li>
    <li><a href="/src/2208.04612v1/anc/definitions.pdf" class="anc-file-name">definitions.pdf</a></li>
  </ul>
</div><!--end ancillary-->
</body></html>
"""


# ── links_from_html ───────────────────────────────────────────────────────


def test_nature_esm_is_found_and_named():
    links = supp.links_from_html(NATURE_PAGE, "https://www.nature.com/articles/s41467-020-20667-2")
    assert [link.label for link in links] == ["Supplementary Information"]
    assert links[0].url.endswith("41467_2020_20667_MOESM1_ESM.pdf")


def test_article_pdf_is_never_taken_for_the_appendix():
    """The page's own PDF follows the same "…/slug.pdf" shape as an ESM link."""
    links = supp.links_from_html(NATURE_PAGE, "https://www.nature.com/articles/s41467-020-20667-2")
    assert all("s41467-020-20667-2.pdf" != link.url.rsplit("/", 1)[-1] for link in links)


def test_nature_figure_slides_are_not_the_appendix():
    """A figure-export .ppt sits in the SI section but is not the SI."""
    assert supp.links_from_html(
        NATURE_FIGURE_SLIDES, "https://www.nature.com/articles/nature26154"
    ) == []


def test_a_genuine_supplementary_slide_deck_is_still_allowed():
    """Ranking slides last must not mean banning them outright."""
    page = """
    <div class="supplementary-material">
      <a href="https://example.org/s/Supplementary_slides.pptx">Supplementary slides (talk)</a>
    </div>"""
    links = supp.links_from_html(page, "https://example.org/a")
    assert [link.url for link in links] == ["https://example.org/s/Supplementary_slides.pptx"]


def test_peer_review_and_source_data_are_skipped():
    """Neither is the appendix: one is a referee transcript, the other data."""
    links = supp.links_from_html(NATURE_PAGE, "https://www.nature.com/articles/s41467-020-20667-2")
    names = " ".join(link.label.lower() for link in links)
    assert "peer review" not in names
    assert "source data" not in names


def test_a_source_data_only_paper_says_what_it_skipped():
    """10.1038/s41586-023-06289-w: 13 MOESM*.xlsx, no Supplementary Information.

    The verdict is still "none" — but it must name what the page offered, so a
    reader can tell "no appendix" from "we never opened the page".
    """
    page = "".join(
        f'<div class="c-article-supplementary__item" data-test="supp-item" id="MOESM{i}">'
        f'<h3><a href="https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-023-06289-w/'
        f'MediaObjects/41586_2023_6289_MOESM{i}_ESM.xlsx">Source Data Fig. {i} (download XLSX)</a>'
        f"</h3></div>"
        for i in range(1, 6)
    )
    assert supp.links_from_html(page, "https://www.nature.com/articles/s41586-023-06289-w") == []
    assert supp.skipped_summary(page, "https://www.nature.com/articles/s41586-023-06289-w") == {
        "Source Data": 5
    }


def test_a_supplementary_data_page_is_followed_one_hop():
    """IOP links a PAGE ("/article/<doi>/data"), not a file."""
    article = """
    <html><body>
      <a id="supplDataLink" href="/article/10.1088/2053-1583/acef3a/data">Supplementary data</a>
      <a href="/article/10.1088/2053-1583/acef3a">Abstract</a>
    </body></html>"""
    hubs = supp.hub_links(article, "https://iopscience.iop.org/article/10.1088/2053-1583/acef3a")
    assert hubs == ["https://iopscience.iop.org/article/10.1088/2053-1583/acef3a/data"]

    data_page = """
    <html><body>
      <a href="/article/10.1088/2053-1583/acef3a/data/Supplementary_data.pdf">
        Supplementary data (PDF)</a>
    </body></html>"""
    links = supp.links_from_html(
        data_page, "https://iopscience.iop.org/article/10.1088/2053-1583/acef3a/data"
    )
    assert [link.url.rsplit("/", 1)[-1] for link in links] == ["Supplementary_data.pdf"]


def test_wiley_download_supplement_is_found():
    links = supp.links_from_html(WILEY_PAGE, "https://onlinelibrary.wiley.com/doi/10.1002/adma.202001234")
    assert len(links) == 1
    assert "downloadSupplement" in links[0].url
    assert links[0].label == "Supporting Information"


def test_elsevier_document_s1_is_found():
    links = supp.links_from_html(
        ELSEVIER_PAGE, "https://www.sciencedirect.com/science/article/pii/S0092867420302294"
    )
    assert len(links) == 1
    assert links[0].url.endswith("S0092867420302294-mmc1.pdf")


def test_rendered_aps_section_is_found():
    links = supp.links_from_html(
        APS_RENDERED_PAGE, "https://journals.aps.org/prb/abstract/10.1103/PhysRevB.107.184305"
    )
    assert len(links) == 1
    assert links[0].url.endswith("SuppMat.pdf")


def test_a_pdf_without_any_supplement_cue_is_not_the_appendix():
    assert supp.links_from_html(NO_CUE_PAGE, "https://example.org/article") == []


def test_deduplication_keeps_the_strongest_evidence():
    page = """
    <div class="supplementary-material">
      <a href="https://static-content.springer.com/esm/x.pdf">Supplementary Information</a>
      <a href="https://static-content.springer.com/esm/x.pdf">SI</a>
    </div>"""
    links = supp.links_from_html(page, "https://example.org/a")
    assert len(links) == 1


def test_aps_journal_comes_from_the_article_url_not_from_a_redirect_stub():
    """doi.org lands on `link.aps.org/doi/<doi>` now; "doi" is not a journal."""
    from academic_mcp.resolvers import camoufox as camo

    assert camo.aps_journal_from_url(
        "https://journals.aps.org/prb/abstract/10.1103/PhysRevB.107.184305"
    ) == "prb"
    assert camo.aps_journal_from_url(
        "https://link.aps.org/doi/10.1103/PhysRevB.107.184305"
    ) == ""
    # ...and the DOI suffix is the fallback that still names the journal.
    assert camo.aps_journal_from_url("https://link.aps.org/doi/10.1103/PhysRevLett.116.061102") == ""
    assert camo.aps_journal("10.1103/PhysRevLett.116.061102") == "prl"
    assert camo._aps_section_url(
        "https://journals.aps.org/prb/abstract/10.1103/PhysRevB.107.184305",
        "10.1103/PhysRevB.107.184305",
    ) == "https://journals.aps.org/prb/supplemental/10.1103/PhysRevB.107.184305"


# ── the discovery state machine ───────────────────────────────────────────


async def test_a_consent_shell_is_not_an_answer(monkeypatch):
    """A 200 that is not the article must not become "this paper has no SI".

    Measured 2026-12-06: science.org's consent stub is 6.9 KB with the right
    <title> and an empty body. It satisfied "we read the page", produced no
    links, and the paper was filed as having no supplement.
    """

    async def fake_html(url, *, fresh=False):
        return "<html><head><title>Just a moment...</title></head><body></body></html>", ""

    async def no_browser(url):
        return None, "browser disabled"

    monkeypatch.setattr(supp, "_get_html", fake_html)
    monkeypatch.setattr(supp, "_browser_html", no_browser)
    monkeypatch.setattr(supp, "_article_urls", lambda doi: ["https://example.org/a"])

    found = await supp.discover("10.1/x")
    assert found.page_read is False
    assert found.confident is False
    assert found.notes and "not the article page" in found.notes[0]


async def test_a_good_page_with_no_links_is_an_answer(monkeypatch):
    async def fake_html(url, *, fresh=False):
        return "<html><body>" + ("<p>article body</p>" * 3000) + "</body></html>", ""

    monkeypatch.setattr(supp, "_get_html", fake_html)
    monkeypatch.setattr(supp, "_article_urls", lambda doi: ["https://example.org/a"])

    found = await supp.discover("10.1/x")
    assert found.page_read is True
    assert found.confident is True
    assert found.links == []


async def test_unreadable_page_is_stored_as_unresolved_not_none(tmp_path, monkeypatch):
    monkeypatch.setattr(supp.settings, "data_dir", tmp_path)
    monkeypatch.setattr(supp.settings, "supp_enabled", True)

    async def fake_discover(doi, *, force=False):
        d = supp.Discovery()
        d.notes.append("https://example.org/a: not the article page (6920 bytes)")
        return d

    monkeypatch.setattr(supp, "discover", fake_discover)
    result = await supp.ensure(doi="10.1/x", key="10.1_x")
    assert result.status == "unresolved"
    assert result.notes
    # ...and it is remembered with a retry window, not re-fetched on every read.
    cached = supp._load("10.1_x")
    assert cached is not None and cached.status == "unresolved"


async def test_a_read_page_with_no_links_is_stored_as_none(tmp_path, monkeypatch):
    monkeypatch.setattr(supp.settings, "data_dir", tmp_path)
    monkeypatch.setattr(supp.settings, "supp_enabled", True)

    async def fake_discover(doi, *, force=False):
        d = supp.Discovery(page_read=True, confident=True)
        return d

    monkeypatch.setattr(supp, "discover", fake_discover)
    result = await supp.ensure(doi="10.1/x", key="10.1_x")
    assert result.status == "none"
    assert result.notes, "a 'none' verdict must say why"
    assert supp._load("10.1_x").status == "none"


# ── Elsevier's Article Retrieval XML ──────────────────────────────────────

ELSEVIER_XML = """<?xml version="1.0"?>
<full-text-retrieval-response xmlns="http://www.elsevier.com/xml/svapi/article/dtd">
  <xocs:meta xmlns:xocs="http://www.elsevier.com/xml/xocs/dtd">
    <xocs:attachment-metadata-doc>
      <xocs:attachments>
        <xocs:attachment>
          <xocs:attachment-eid>1-s2.0-S0010465522003551-main.pdf</xocs:attachment-eid>
          <xocs:file-basename>main</xocs:file-basename>
          <xocs:attachment-type>WEB-PDF</xocs:attachment-type>
        </xocs:attachment>
        <xocs:attachment>
          <xocs:attachment-eid>1-s2.0-S0010465522003551-gr1.jpg</xocs:attachment-eid>
          <xocs:file-basename>gr1</xocs:file-basename>
          <xocs:attachment-type>IMAGE-HIGH-RES</xocs:attachment-type>
        </xocs:attachment>
        <xocs:attachment>
          <xocs:attachment-eid>1-s2.0-S0010465522003551-mmc1.pdf</xocs:attachment-eid>
          <xocs:file-basename>mmc1</xocs:file-basename>
          <xocs:filesize>14543541</xocs:filesize>
          <xocs:attachment-type>APPLICATION</xocs:attachment-type>
        </xocs:attachment>
        <xocs:attachment>
          <xocs:attachment-eid>1-s2.0-S0010465522003551-mmc2.zip</xocs:attachment-eid>
          <xocs:file-basename>mmc2</xocs:file-basename>
          <xocs:attachment-type>APPLICATION</xocs:attachment-type>
        </xocs:attachment>
      </xocs:attachments>
    </xocs:attachment-metadata-doc>
  </xocs:meta>
  <originalText>
    <ce:section xmlns:ce="http://www.elsevier.com/xml/common/dtd">
      <ce:e-component>
        <ce:label>MMC 1</ce:label>
        <ce:caption><ce:simple-para>Detailed DFT and tight-binding data.</ce:simple-para></ce:caption>
        <ce:link locator="mmc1" xlink:href="pii:S0010465522003551/mmc1" xmlns:xlink="http://www.w3.org/1999/xlink"/>
      </ce:e-component>
      <ce:e-component>
        <ce:label>MMC 1</ce:label>
        <ce:caption><ce:simple-para>Detailed DFT and tight-binding data.</ce:simple-para></ce:caption>
        <ce:link locator="mmc1" xlink:href="pii:S0010465522003551/mmc1" xmlns:xlink="http://www.w3.org/1999/xlink"/>
      </ce:e-component>
    </ce:section>
  </originalText>
</full-text-retrieval-response>
"""


def test_elsevier_xml_names_only_the_supplementary_files():
    links = supp.elsevier_links_from_xml(ELSEVIER_XML)
    assert links is not None
    urls = [link.url for link in links]
    # main.pdf and the figure are attachments too, but they are the article.
    assert urls == [
        "https://ars.els-cdn.com/content/image/1-s2.0-S0010465522003551-mmc1.pdf",
        "https://ars.els-cdn.com/content/image/1-s2.0-S0010465522003551-mmc2.zip",
    ]


def test_elsevier_xml_joins_the_caption_by_locator():
    links = supp.elsevier_links_from_xml(ELSEVIER_XML)
    assert links[0].label == "MMC 1: Detailed DFT and tight-binding data."
    # No caption for mmc2: the basename is the honest fallback.
    assert links[1].label == "mmc2"


def test_elsevier_xml_without_supplementary_files_is_an_empty_answer():
    plain = ELSEVIER_XML.replace("-mmc1.pdf", "-main.pdf").replace("-mmc2.zip", "-gr2.jpg")
    assert supp.elsevier_links_from_xml(plain) == []


def test_elsevier_xml_that_does_not_parse_is_not_an_answer():
    assert supp.elsevier_links_from_xml("<html>not xml") is None


# ── links_from_arxiv ──────────────────────────────────────────────────────


def test_arxiv_ancillary_files_are_read_and_details_link_is_skipped():
    links = supp.links_from_arxiv(ARXIV_ABS, "2208.04612")
    urls = [link.url for link in links]
    assert "https://arxiv.org/src/2208.04612v1/anc/deltaQ" in urls
    assert "https://arxiv.org/src/2208.04612v1/anc/definitions.pdf" in urls
    assert all(not url.endswith("/anc") for url in urls), urls


def test_arxiv_page_without_ancillary_files_yields_nothing():
    assert supp.links_from_arxiv("<html><body>no files</body></html>", "1706.03762") == []


# ── byte-level decisions ──────────────────────────────────────────────────


def test_html_detection_does_not_trust_the_content_type():
    """arXiv serves a plain-text ancillary file as ``text/html`` (measured)."""
    plain = b"(   + q * (   + 1 )   + ep*q*(n+8)^-1 * (\n"
    assert supp._is_html_document(plain) is False
    assert supp._is_html_document(b"<!DOCTYPE html><html><body>login</body></html>") is True


def test_a_challenge_page_is_not_accepted_as_the_file_it_claims():
    """A Cloudflare interstitial is ~600 KB of JS served with a 200.

    Measured on science.org: it was stored as a Science supplement and sent to
    MinerU, which answered "parsing failed" — a silent wrong answer instead of a
    retryable miss.
    """
    challenge = b"window._cf_chl_opt={cvId: '3', cType: 'managed'};" + b"x" * 600_000
    assert supp._claimed_type_ok(challenge, "https://x/suppl_file/paper_sm.pdf") is False
    assert supp._claimed_type_ok(b"%PDF-1.7 ...", "https://x/paper_sm.pdf") is True
    # A URL that does not claim a document type is judged on "not HTML" alone.
    assert supp._claimed_type_ok(b"( + q * x)", "https://x/anc/data") is True
    assert supp._claimed_type_ok(b"<!DOCTYPE html><html></html>", "https://x/anc/data") is False
    assert supp._claimed_type_ok(b"PK\x03\x04", "https://x/data.zip") is True


def test_an_extension_less_video_is_named_by_its_magic():
    """A "Supplementary Video" with no extension used to land as `.bin`."""
    mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 400
    assert supp._suffix_for("https://static-content.springer.com/esm/x/MediaObjects/vid", "", mp4) == ".mp4"


def test_suffix_comes_from_the_bytes_when_the_url_has_none():
    data = b"(   + q * (   + 1 )   ...\n"
    assert supp._suffix_for("https://arxiv.org/src/1.2/anc/deltaQ", "text/html", data) == ".txt"
    assert supp._suffix_for("https://x/y/unknown", "application/pdf", b"%PDF-1.7 ...") == ".pdf"
    assert supp._suffix_for("https://x/y/mmc1.pdf", "text/html", b"junk") == ".pdf"


def test_filename_is_safe_and_ordered():
    name = supp._filename(3, "Supplementary Information: β & γ", "https://x/y.pdf", ".pdf")
    assert name.startswith("03_")
    assert name.endswith(".pdf")
    assert "/" not in name and ":" not in name


# ── the index ─────────────────────────────────────────────────────────────


def _index_payload(tmp_path):
    pdf = tmp_path / "01_SI.pdf"
    pdf.write_bytes(b"%PDF-1.7")
    md = tmp_path / "01_SI.md"
    md.write_text("# SI\n", encoding="utf-8")
    return {
        "status": "ok",
        "doi": "10.1/x",
        "title": "A paper",
        "article_url": "https://example.org/a",
        "sources": ["landing-page"],
        "md_path": str(md),
        "chars": 5,
        "files": [{
            "name": "Supplementary Information",
            "kind": "pdf",
            "url": "https://example.org/si.pdf",
            "path": str(pdf),
            "md_path": str(md),
            "bytes": 8,
            "ok": True,
            "converted": True,
        }],
    }


def test_index_roundtrip_keeps_every_path(tmp_path):
    payload = _index_payload(tmp_path)
    result = supp._from_index("10.1_x", json.loads(json.dumps(payload)))
    assert result is not None
    assert result.status == "ok"
    assert result.files[0].converted is True
    assert result.files[0].md_path.endswith("01_SI.md")
    assert result.md_path.endswith("01_SI.md")


def test_index_is_invalidated_when_a_file_disappeared(tmp_path):
    """A pruned cache must be re-examined, not reported as complete."""
    payload = _index_payload(tmp_path)
    (tmp_path / "01_SI.pdf").unlink()
    assert supp._from_index("10.1_x", payload) is None


def test_a_failed_conversion_is_retried_but_bounded(tmp_path):
    """A transient MinerU failure must retry; a corrupt file must not, forever."""
    pdf = tmp_path / "01_SI.pdf"
    pdf.write_bytes(b"%PDF-1.7")
    result = supp.SuppResult(
        status="partial", key="10.1_x", doi="10.1/x",
        files=[supp.SuppFile(name="SI", kind="pdf", path=str(pdf), ok=True,
                             convert_error="MinerU timed out")],
    )
    # One failure is not a verdict: the next read retries it.
    assert len(supp._pending(result)) == 1
    result.files[0].convert_attempts = supp.CONVERT_ATTEMPTS
    assert supp._pending(result) == []


def test_a_vanished_markdown_is_not_reported_as_converted(tmp_path):
    pdf = tmp_path / "01_SI.pdf"
    pdf.write_bytes(b"%PDF-1.7")
    payload = _index_payload(tmp_path)
    (tmp_path / "01_SI.md").unlink()
    result = supp._from_index("10.1_x", payload)
    assert result is not None
    assert result.files[0].converted is False
    assert result.files[0].md_path == ""
    assert result.md_path == ""


def test_combined_markdown_holds_every_converted_file(tmp_path):
    si1 = tmp_path / "01_SI.md"
    si1.write_text("# Supplementary Note 1\n\nDerivation.\n", encoding="utf-8")
    si2 = tmp_path / "02_SM.md"
    si2.write_text("# Supplemental Material\n\nModel.\n", encoding="utf-8")
    result = supp.SuppResult(
        status="ok",
        key="10.1_x",
        doi="10.1/x",
        title="A paper",
        files=[
            supp.SuppFile(name="Supplementary Information", kind="pdf", path=str(si1),
                          md_path=str(si1), ok=True, converted=True),
            supp.SuppFile(name="Supplemental Material", kind="pdf", path=str(si2),
                          md_path=str(si2), ok=True, converted=True),
        ],
    )
    supp._write_combined(tmp_path, result)

    text = (tmp_path / "supplementary.md").read_text(encoding="utf-8")
    assert "Derivation." in text and "Model." in text
    assert text.index("Supplementary Note 1") < text.index("Model.")
    assert result.md_path.endswith("supplementary.md")
    assert result.chars == len(text)


def test_combined_markdown_still_lists_unconverted_files(tmp_path):
    result = supp.SuppResult(
        status="partial",
        key="10.1_x",
        doi="10.1/x",
        files=[
            supp.SuppFile(name="Supporting Information", kind="pdf", ok=True,
                          path=str(tmp_path / "x.pdf"), convert_error="budget exhausted"),
        ],
    )
    supp._write_combined(tmp_path, result)
    text = (tmp_path / "supplementary.md").read_text(encoding="utf-8")
    assert "Supporting Information" in text
    assert "budget exhausted" in text


def test_summary_never_claims_success_for_a_missing_supplement():
    assert supp.SuppResult(status="none").summary() == "supplementary: none found"
    assert "disabled" in supp.SuppResult(status="disabled").summary()
    assert "unreachable" in supp.SuppResult(status="unreachable").summary()
