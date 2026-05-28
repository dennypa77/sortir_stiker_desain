"""Layanan "Input Stok Masuk" untuk Stasiun QC web.

Tujuan: tim QC menghitung stok fisik lalu input langsung dari HP, tanpa lewat
kertas. Tiap simpan menulis 1 baris ke sheet ``LOG_MASUK`` (kolom B=SKU,
C=pcs, D=keterangan). Kolom A (Tanggal) sengaja TIDAK ditulis supaya formula
tanggal milik sheet user yang mengisi — sama persis dengan logika Apps Script
(``code.gs`` fungsi approve restock).

Modul ini berdiri sendiri (tidak mengubah qc_stasiun.py / alur QC existing).
Daftar SKU untuk auto-complete diambil dari sheet ``DATABASE_STIKER``.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from qc_stasiun import parse_sku

LOG_MASUK_SHEET_NAME = "LOG_MASUK"
DATABASE_STIKER_SHEET_NAME = "DATABASE_STIKER"
RESTOCK_BUNDLE_PCS = 10  # 1 bundle (plastik kecil gudang) = 10 pcs

# Kata kunci untuk auto-detect kolom nama desain di DATABASE_STIKER.
_NAME_KEYWORDS = ("nama", "desain", "design", "produk", "judul")
_CATALOG_TTL_SEC = 300  # cache katalog SKU 5 menit


def _norm_sku(raw) -> str:
    """Normalisasi SKU ke ID desain numerik kalau bisa (mis. '445-RETRO-10PCS' -> '445')."""
    if raw is None:
        return ""
    numeric_id, _ = parse_sku(raw)
    return numeric_id if numeric_id else str(raw).strip()


@dataclass
class RecentEntry:
    row: int
    sku: str
    nama: str
    pcs: int
    waktu: str = field(default_factory=lambda: time.strftime("%H:%M"))


class StokMasukService:
    """Akses sheet LOG_MASUK + DATABASE_STIKER untuk fitur input stok masuk.

    1 instance dipakai bersama semua request (per proses web). Punya:
      - cache katalog SKU->nama dari DATABASE_STIKER (TTL 5 menit),
      - daftar entri terakhir sesi proses ini (untuk tampil + ralat/hapus).
    """

    def __init__(self, spreadsheet):
        self.spreadsheet = spreadsheet
        self._lock = threading.Lock()
        # katalog
        self._catalog: dict[str, str] = {}
        self._catalog_at: float = 0.0
        # entri terakhir (terbaru di depan)
        self._recent: list[RecentEntry] = []

    # ---------- KATALOG SKU ----------
    def _build_catalog(self) -> dict[str, str]:
        ws = self.spreadsheet.worksheet(DATABASE_STIKER_SHEET_NAME)
        values = ws.get_all_values()
        if not values:
            return {}
        header = [str(c).strip().lower() for c in values[0]]
        name_col = None
        for idx, h in enumerate(header):
            if idx == 0:
                continue  # kolom A = SKU, jangan dianggap nama
            if any(k in h for k in _NAME_KEYWORDS):
                name_col = idx
                break
        catalog: dict[str, str] = {}
        for row in values[1:]:
            if not row or not str(row[0]).strip():
                continue
            sku = _norm_sku(row[0])
            if not sku:
                continue
            nama = ""
            if name_col is not None and len(row) > name_col:
                nama = str(row[name_col]).strip()
            # SKU pertama menang (hindari ketimpa baris duplikat kosong)
            catalog.setdefault(sku, nama)
        return catalog

    def _ensure_catalog(self, force: bool = False) -> dict[str, str]:
        now = time.time()
        if force or not self._catalog or (now - self._catalog_at) > _CATALOG_TTL_SEC:
            with self._lock:
                if force or not self._catalog or (now - self._catalog_at) > _CATALOG_TTL_SEC:
                    self._catalog = self._build_catalog()
                    self._catalog_at = time.time()
        return self._catalog

    def lookup_nama(self, sku: str) -> Optional[str]:
        """Nama desain untuk SKU. None kalau SKU tidak ada di DATABASE_STIKER."""
        key = _norm_sku(sku)
        if not key:
            return None
        cat = self._ensure_catalog()
        return cat.get(key)  # None = tidak dikenal

    def suggest(self, query: str, limit: int = 8) -> list[dict]:
        """Saran SKU untuk auto-complete. Cocokkan prefix SKU lalu substring nama."""
        q = (query or "").strip().lower()
        if not q:
            return []
        cat = self._ensure_catalog()
        prefix, contains = [], []
        for sku, nama in cat.items():
            sl, nl = sku.lower(), (nama or "").lower()
            if sl.startswith(q):
                prefix.append((sku, nama))
            elif q in sl or (nl and q in nl):
                contains.append((sku, nama))
            if len(prefix) >= limit:
                break
        prefix.sort(key=lambda x: (len(x[0]), x[0]))
        contains.sort(key=lambda x: (len(x[0]), x[0]))
        out = (prefix + contains)[:limit]
        return [{"sku": s, "nama": n} for s, n in out]

    # ---------- TULIS LOG_MASUK ----------
    def append(self, sku: str, pcs: int, keterangan: str = "Input QC (HP)") -> RecentEntry:
        """Tulis 1 baris ke LOG_MASUK (kolom B/C/D). Kolom A (Tanggal) dibiarkan
        untuk formula sheet. Return RecentEntry yang baru ditulis.
        """
        sku = _norm_sku(sku)
        if not sku:
            raise ValueError("SKU kosong / tidak valid.")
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
            entry = RecentEntry(
                row=next_row, sku=sku, nama=self.lookup_nama(sku) or "", pcs=pcs
            )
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
            cur_sku = cur[1] if len(cur) > 1 else ""
            cur_pcs = cur[2] if len(cur) > 2 else ""
            if _norm_sku(cur_sku) != entry.sku or str(cur_pcs).strip() != str(entry.pcs):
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
