"""pdf2docx's table step without the quadratic cell lookups.

pdf2docx fills a Word table cell by cell through python-docx's ``table.cell(i, j)``,
which rebuilds the table's whole cell list (``Table._cells``) on every call: about four
calls per cell, each walking every cell. A 2-page Arabic report with a 384-cell table
spent 4.7 of its 9.5 s there, and a 40-page one timed out.

While pdf2docx builds one table, that table (and only it) keeps its cell list and reuses
it. Inside that step the table's structure changes only when pdf2docx merges cells, and
the list is dropped right after each merge. Borders, shading, widths and contents don't
change the list. Other code that uses python-docx (Document AI's builder, the Arabic
repair) never sees a cached table. Same docx, byte for byte; tests compare the two.
"""
from __future__ import annotations

import threading

from docx.table import Table

_CACHE = "_pdfmasry_cells"
_lock = threading.Lock()
_installed = False


class _TableWithCachedCells(Table):
    """A python-docx Table whose ``_cells`` is built once and reused until dropped."""

    @property
    def _cells(self):  # type: ignore[override]
        cells = self.__dict__.get(_CACHE)
        if cells is None:
            cells = Table._cells.fget(self)  # type: ignore[attr-defined]
            self.__dict__[_CACHE] = cells
        return cells


def install() -> None:
    """Wrap pdf2docx's table and cell builders. Safe to call more than once and from threads."""
    global _installed
    with _lock:
        if _installed:
            return
        from pdf2docx.table.Cell import Cell
        from pdf2docx.table.TableBlock import TableBlock

        table_make_docx = TableBlock.make_docx
        cell_make_docx = Cell.make_docx

        def make_table(self, table):
            plain = type(table) is Table
            if plain:
                table.__class__ = _TableWithCachedCells
            try:
                return table_make_docx(self, table)
            finally:
                table.__dict__.pop(_CACHE, None)
                if plain:
                    table.__class__ = Table

        def make_cell(self, table, indexes):
            try:
                return cell_make_docx(self, table, indexes)
            finally:
                # A cell spanning rows or columns was just merged: the grid changed.
                if max(self.merged_cells) > 1:
                    table.__dict__.pop(_CACHE, None)

        TableBlock.make_docx = make_table
        Cell.make_docx = make_cell
        _installed = True
