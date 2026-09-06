"""Evidence report generation from the verified event chain.

A *report* is one bark-monitor episode turned into a printable,
forwardable PDF. It is deliberately honest about what it can and cannot
prove:

- The **episode** (device, label, duration, when it happened) and the
  **numbers** (barking seconds for the day and the 7 days up to it, the
  total events mirrored) are all derived from the verified events, the
  same numbers the dashboard serves. Recomputable from the chain.
- The **proof** is cryptographic: the episode is one hashed event, and it
  hashes its predecessor. The report prints that event's hash, the hash
  of the event before it, and the chain's verification verdict, so anyone
  with the stored events can re-derive every line.

Nothing here is hand-edited into existence: an episode with a broken
chain is still reported, but its status is shown as not verified.

Layout notes (fpdf2 specifics that took a while to get right):

- ``cell()`` only advances to the next line when you pass
  ``new_y=YPos.NEXT``; with ``YPos.LAST`` the cursor never moves and every
  row prints on top of the previous one. Every ``cell`` here moves.
- The core built-in fonts (Helvetica/Courier) are Latin-1 only, so all
  report text is deliberately ASCII. Device names and labels are
  transliterated before they reach the page.
- 64-char hex hashes are set in Courier 6.5pt across the full text
  width, which is exactly what fits on one line at A4 margins.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fpdf import FPDF
from fpdf.enums import XPos, YPos

# A calm, high-contrast palette (hex strings, as fpdf2 accepts directly).
_INK = "#1b2430"
_MUTED = "#57606a"
_OK = "#0a7d3f"
_DANGER = "#c02a2a"
_BAR = "#1e3a5f"
_LIGHT = "#eef1f4"

# Page geometry (mm). A4 portrait with a 16mm side margin.
_MARGIN = 16.0
_PAGE_W = 210.0
_PAGE_H = 297.0
_CONTENT_W = _PAGE_W - 2 * _MARGIN

# Column widths for the label/value rows.
_LABEL_W = 62.0

# Safe transliteration table for non-ASCII device names and labels.
_ASCII_MAP = {
    0x2013: "-", 0x2014: "-", 0x2018: "'", 0x2019: "'",
    0x201C: '"', 0x201D: '"', 0x2022: "*", 0x2026: "...",
    0x00A0: " ", 0x00E9: "e", 0x00E8: "e", 0x00EA: "e",
    0x00E0: "a", 0x00E4: "a", 0x00FC: "u", 0x00F6: "o",
    0x00DF: "ss", 0x00E7: "c", 0x00F1: "n",
}


@dataclass(frozen=True)
class EvidenceReport:
    """Everything one report needs to render a page.

    ``event_hash`` is the hashed event this episode corresponds to; the
    chain-derived numbers come from the same verified mirror the dashboard
    reads, so the report and the screen agree by construction.
    """

    device_name: str
    device_location: str
    label: str
    duration_seconds: int
    occurred_at: datetime
    event_hash: str
    prev_hash: str
    head_hash: str | None
    chain_verified: bool
    anchor_hash: str
    total_events: int
    day_seconds: int
    week_seconds: int
    audio_url: str
    audio_available: bool
    report_created_at: datetime


def _ascii(text: str) -> str:
    """Force a string to Latin-1-safe ASCII for the core PDF fonts."""
    cleaned = text.translate(_ASCII_MAP)
    return cleaned.encode("ascii", errors="replace").decode("ascii")


def _format_seconds(seconds: int) -> str:
    """Human duration from a second count: ``45s``, ``1m 05s``."""
    if seconds < 60:
        return f"{seconds}s"
    minutes, secs = divmod(seconds, 60)
    return f"{minutes}m {secs:02d}s"


class _ReportPDF(FPDF):
    """A tiny subclass: footer with page numbers, nothing else."""

    def footer(self) -> None:
        if self.page == 0:
            return
        self.set_y(-14)
        self.set_font("helvetica", "", 7.5)
        self.set_text_color(_MUTED)
        self.cell(0, 5, "bark monitor - tamper-evident event log",
                  align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.cell(0, 5, f"Page {self.page_no()}/{{nb}}",
                 align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _section(pdf: _ReportPDF, title: str) -> None:
    """A section heading: bold label with a thin rule underneath."""
    pdf.ln(2)
    pdf.set_font("helvetica", "B", 11)
    pdf.set_text_color(_BAR)
    pdf.cell(0, 7, _ascii(title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_draw_color(_BAR)
    pdf.set_line_width(0.5)
    pdf.line(_MARGIN, pdf.get_y() - 1.2, _PAGE_W - _MARGIN, pdf.get_y() - 1.2)
    pdf.ln(2)


def _row(pdf: _ReportPDF, label: str, value: str) -> None:
    """A two-column row: muted label left, ink value right."""
    pdf.set_font("helvetica", "", 9)
    pdf.set_text_color(_MUTED)
    pdf.cell(_LABEL_W, 6, _ascii(label), new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.set_font("helvetica", "B", 9)
    pdf.set_text_color(_INK)
    pdf.cell(0, 6, _ascii(value), new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _hash_row(pdf: _ReportPDF, label: str, value: str) -> None:
    """A label row followed by a full-width monospace hash on its own line.

    Courier 6.5pt over the full content width holds 64 hex characters;
    printing the hash on its own line keeps it a single, copyable token.
    """
    pdf.set_font("helvetica", "", 9)
    pdf.set_text_color(_MUTED)
    pdf.cell(0, 6, _ascii(label), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("courier", "", 6.5)
    pdf.set_text_color(_INK)
    pdf.multi_cell(0, 4.5, _ascii(value), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(1.5)


def _pill(pdf: _ReportPDF, text: str, color: str) -> None:
    """A small filled status pill with white bold text."""
    pdf.set_font("helvetica", "B", 9)
    width = pdf.get_string_width(text) + 10
    pdf.set_fill_color(color)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(width, 7, text, border=1, align="C", fill=True,
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(_INK)


def _header(pdf: _ReportPDF, report: EvidenceReport) -> None:
    """Masthead: app name, report title, and the device line."""
    pdf.set_fill_color(_BAR)
    pdf.rect(0, 0, _PAGE_W, 24, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_xy(_MARGIN, 4)
    pdf.set_font("helvetica", "B", 16)
    pdf.cell(0, 9, "bark monitor", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("helvetica", "", 9)
    pdf.cell(0, 6, "Evidence report - tamper-evident event log",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(_INK)

    # Report meta, right-aligned under the masthead.
    pdf.set_y(30)
    pdf.set_font("helvetica", "", 9)
    pdf.set_text_color(_MUTED)
    stamp = report.report_created_at.astimezone().strftime("%Y-%m-%d %H:%M")
    pdf.cell(0, 5, f"Report generated {stamp}",
             align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(_INK)


def _episode(pdf: _ReportPDF, report: EvidenceReport) -> None:
    _section(pdf, "The episode")
    location = f" ({report.device_location})" if report.device_location else ""
    _row(pdf, "Device", report.device_name + location)
    _row(pdf, "Episode", report.label or "Unlabeled bark")
    _row(pdf, "Happened (device local time)",
         report.occurred_at.astimezone().strftime("%Y-%m-%d %H:%M:%S"))
    _row(pdf, "Duration", _format_seconds(report.duration_seconds))


def _totals(pdf: _ReportPDF, report: EvidenceReport) -> None:
    _section(pdf, "Derived from the chain")
    _row(pdf, "Barking that day", f"{report.day_seconds}s")
    _row(pdf, "Barking over the 7 days up to it", f"{report.week_seconds}s")
    _row(pdf, "Events mirrored for this device", str(report.total_events))


def _proof(pdf: _ReportPDF, report: EvidenceReport) -> None:
    _section(pdf, "Chain proof")
    if report.chain_verified:
        _pill(pdf, "VERIFIED - chain is intact", _OK)
    else:
        _pill(pdf, "BROKEN - chain does not verify", _DANGER)
    pdf.ln(2)
    _row(pdf, "Chain start (anchor) hash", _truncate(report.anchor_hash))
    if report.head_hash:
        _hash_row(pdf, "Chain head (latest event of the device):", report.head_hash)
    _hash_row(pdf, "This episode's event hash:", report.event_hash)
    _hash_row(pdf, "Preceding event hash:", report.prev_hash)


def _audio(pdf: _ReportPDF, report: EvidenceReport) -> None:
    _section(pdf, "Recording")
    if report.audio_available:
        _row(pdf, "Status", "Recording synced to this device")
    else:
        _row(pdf, "Status", "Recording not synced to this device yet")
    _hash_row(pdf, "Recording download link:", report.audio_url)


def _footnote(pdf: _ReportPDF, report: EvidenceReport) -> None:
    _section(pdf, "How this is genuine")
    pdf.set_font("helvetica", "", 8.5)
    pdf.set_text_color(_MUTED)
    pdf.multi_cell(0, 4.5,
        "Every episode in bark-monitor is a hashed event. Each event hashes "
        "its predecessor, so the events form a chain: changing any episode "
        "breaks the hash of every episode after it. The numbers above "
        "(barking seconds, event count) are recomputed from those verified "
        "events, not stored by hand. Re-verify by hashing this episode's "
        "fields and confirming it links to the preceding event and the "
        "reported chain head.")
    pdf.set_text_color(_INK)


def _truncate(half_sha: str, width: int = 16) -> str:
    """First ``width`` hex chars of a hash, with an ellipsis marker."""
    if len(half_sha) <= width:
        return half_sha
    return f"{half_sha[:width]}..."


def build_evidence_pdf(report: EvidenceReport) -> bytes:
    """Render one evidence report to PDF bytes (ready to download)."""
    pdf = _ReportPDF(format="A4", unit="mm")
    pdf.set_margins(_MARGIN, _MARGIN, _MARGIN)
    pdf.set_auto_page_break(auto=True, margin=22)
    pdf.alias_nb_pages()
    pdf.add_page()

    _header(pdf, report)
    _episode(pdf, report)
    _totals(pdf, report)
    _proof(pdf, report)
    _audio(pdf, report)
    _footnote(pdf, report)

    return bytes(pdf.output())
