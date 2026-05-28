"""Layanan "Input Stok Masuk" untuk Stasiun QC web.

Tujuan: tim QC menghitung stok fisik lalu input langsung dari HP, tanpa lewat
kertas. Tiap simpan menulis 1 baris ke sheet ``LOG_MASUK`` (kolom B=SKU,
C=pcs, D=keterangan). Kolom A (Tanggal) sengaja TIDAK ditulis supaya formula
tanggal milik sheet user yang mengisi — sama persis dengan logika Apps Script
(``code.gs`` fungsi approve restock).

Modul ini berdiri sendiri (tidak mengubah qc_stasiun.py / alur QC existing).
SKU disimpan apa adanya yang diketik QC — tidak ada validasi/lookup ke
DATABASE_STIKER (dulu sempat dipakai untuk auto-complete, dihapus atas
permintaan).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

LOG_MASUK_SHEET_NAME = "LOG_MASUK"
RESTOCK_BUNDLE_PCS = 10  # 1 bundle (plastik kecil gudang) = 10 pcs


@dataclass
class RecentEntry:
    row: int
    sku: str
    pcs: int
    waktu: str = field(default_factory=lambda: time.strftime("%H:%M"))


class StokMasukService:
    """Akses sheet LOG_MASUK untuk fitur input stok masuk.

    1 instance dipakai bersama semua request (per proses web). Menyimpan
    daftar entri terakhir sesi proses ini supaya bisa ditampil + diralat
    (hapus) langsung dari HP.
    """

    def __init__(self, spreadsheet):
        self.spreadsheet = spreadsheet
        self._lock = threading.Lock()
        self._recent: list[RecentEntry] = []

    def append(self, sku: str, pcs: int, keterangan: str = "Input QC (HP)") -> RecentEntry:
        """Tulis 1 baris ke LOG_MASUK (kolom B/C/D). Kolom A (Tanggal) dibiarkan
        untuk formula sheet. SKU ditulis apa adanya (trim whitespace saja).
        """
        sku = (sku or "").strip()
        if not sku:
            raise ValueError("SKU kosong.")
        pcs = int(pcs)
        if pcs <= 0:
            raise ValueError("Jumlah pcs harus lebih dari 0.")
        with self._lock:
            ws = self.spreadsheet.worksheet(LOG_MASUK_SHEET_NAME)
            # Cari baris kosong berikutnya berdasarkan kolom B (kolom A berisi formula).
            col_b = ws.col_values(2)
            next_row = len(col_b) + 1
            if next_row < 2:
                next_row = 2
            ws.update(
                range_name=f"B{next_row}:D{next_row}",
                values=[[sku, pcs, keterangan]],
                value_input_option="USER_ENTERED",
            )
            entry = RecentEntry(row=next_row, sku=sku, pcs=pcs)
            self._recent.insert(0, entry)
            del self._recent[20:]  # simpan maksimal 20 terbaru
            return entry

    def undo(self, row: int) -> RecentEntry:
        """Hapus baris yang barusan ditulis (ralat salah ketik). Ber-guard:
        hanya hapus kalau isi baris MASIH sama dengan yang kita catat. Return
        entry yang dihapus; raise kalau gagal/tidak cocok.
        """
        with self._lock:
            entry = next((e for e in self._recent if e.row == row), None)
            if entry is None:
                raise ValueError("Entri tidak ditemukan di daftar sesi ini.")
            ws = self.spreadsheet.worksheet(LOG_MASUK_SHEET_NAME)
            cur = ws.row_values(row)
            cur_sku = (cur[1] if len(cur) > 1 else "").strip()
            cur_pcs = (cur[2] if len(cur) > 2 else "").strip()
            if cur_sku != entry.sku or cur_pcs != str(entry.pcs):
                # Baris sudah berubah (mis. diedit manual di sheet) — jangan hapus sembarangan.
                raise ValueError(
                    "Baris di sheet sudah berubah — hapus/koreksi manual di LOG_MASUK."
                )
            ws.delete_rows(row)
            self._recent = [e for e in self._recent if e.row != row]
            # Baris setelah yang dihapus bergeser naik 1.
            for e in self._recent:
                if e.row > row:
                    e.row -= 1
            return entry

    def recent(self) -> list[RecentEntry]:
        return list(self._recent)
