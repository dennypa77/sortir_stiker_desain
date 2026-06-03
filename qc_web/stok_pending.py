"""Layanan "Stok Pending" untuk Stasiun QC web.

Ruang transit antara "sudah didata QC" dan "sudah masuk gudang". Tim QC input
stok ke sini dulu (tab ``STOK_PENDING``) tanpa langsung dianggap stok ada.
Ketika fisik benar-benar pindah ke rak, baris di-*promote*: ditulis ke
``LOG_MASUK`` (lewat :class:`StokMasukService`) lalu dihapus dari STOK_PENDING.

Kenapa tab sheet, bukan simpan lokal: input QC datang dari beberapa HP via LAN,
dan tim gudang perlu lihat daftar pending yang sama. Daftar dibaca ulang dari
sheet tiap render (stateless), bukan dari memori proses.

Struktur tab STOK_PENDING:
    A: Tanggal  B: SKU  C: Pcs  D: Keterangan  E: Operator

Catatan batas: Google Sheets tanpa transaksi. promote() menulis LOG_MASUK DULU
baru hapus pending — kalau hapus gagal, baris pending sisa (bisa di-promote
ulang setelah cek manual) jauh lebih aman daripada stok hilang. Tiap aksi
ber-guard: SKU baris dicek masih cocok dengan yang dikirim form sebelum
diubah/dihapus (lindungi dari nomor baris yang sudah bergeser).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

STOK_PENDING_SHEET_NAME = "STOK_PENDING"
PENDING_HEADER = ["Tanggal", "SKU", "Pcs", "Keterangan", "Operator"]


@dataclass
class PendingEntry:
    row: int
    tanggal: str
    sku: str
    pcs: int
    keterangan: str = ""
    operator: str = ""


class StokPendingService:
    """Akses tab STOK_PENDING + promote ke LOG_MASUK.

    1 instance dipakai bersama semua request. ``stok_masuk`` adalah
    :class:`StokMasukService` — satu-satunya penulis LOG_MASUK (dipakai saat
    promote, supaya tidak ada duplikasi logika tulis stok).
    """

    def __init__(self, spreadsheet, stok_masuk):
        self.spreadsheet = spreadsheet
        self.stok_masuk = stok_masuk
        self._lock = threading.Lock()
        self._ws = None

    # ---- sheet helpers -------------------------------------------------
    def _get_sheet(self):
        """Ambil worksheet STOK_PENDING; buat + isi header kalau belum ada."""
        if self._ws is not None:
            return self._ws
        try:
            ws = self.spreadsheet.worksheet(STOK_PENDING_SHEET_NAME)
        except Exception:  # noqa: BLE001 — belum ada, buat baru
            ws = self.spreadsheet.add_worksheet(
                title=STOK_PENDING_SHEET_NAME,
                rows=2000,
                cols=len(PENDING_HEADER),
            )
            ws.append_row(PENDING_HEADER, value_input_option="USER_ENTERED")
        else:
            try:
                first_row = ws.row_values(1)
            except Exception:  # noqa: BLE001
                first_row = []
            if not first_row:
                ws.append_row(PENDING_HEADER, value_input_option="USER_ENTERED")
        self._ws = ws
        return self._ws

    @staticmethod
    def _row_to_entry(row_idx, values) -> PendingEntry | None:
        """Konversi 1 baris sheet (list nilai) → PendingEntry. None kalau kosong."""
        cells = list(values) + [""] * (5 - len(values))
        sku = (cells[1] or "").strip()
        if not sku:
            return None
        try:
            pcs = int(float((cells[2] or "0").strip() or 0))
        except (TypeError, ValueError):
            pcs = 0
        return PendingEntry(
            row=row_idx,
            tanggal=(cells[0] or "").strip(),
            sku=sku,
            pcs=pcs,
            keterangan=(cells[3] or "").strip(),
            operator=(cells[4] or "").strip(),
        )

    # ---- operasi -------------------------------------------------------
    def add(self, sku: str, pcs: int, operator: str = "",
            keterangan: str = "Input QC (HP)") -> PendingEntry:
        """Tambah 1 baris ke STOK_PENDING. Tanggal diisi otomatis (waktu input)."""
        sku = (sku or "").strip()
        if not sku:
            raise ValueError("SKU kosong.")
        pcs = int(pcs)
        if pcs <= 0:
            raise ValueError("Jumlah pcs harus lebih dari 0.")
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            ws = self._get_sheet()
            ws.append_row(
                [ts, sku, pcs, keterangan, operator or ""],
                value_input_option="USER_ENTERED",
                table_range="A1",
            )
        return PendingEntry(row=0, tanggal=ts, sku=sku, pcs=pcs,
                            keterangan=keterangan, operator=operator or "")

    def list_all(self) -> list[PendingEntry]:
        """Semua baris pending (dibaca langsung dari sheet, terbaru di atas)."""
        with self._lock:
            ws = self._get_sheet()
            all_values = ws.get_all_values()
        entries = []
        for idx, values in enumerate(all_values[1:], start=2):  # lewati header
            e = self._row_to_entry(idx, values)
            if e is not None:
                entries.append(e)
        entries.reverse()  # terbaru (baris paling bawah) tampil di atas
        return entries

    def _verify_row(self, ws, row: int, expected_sku: str):
        """Pastikan baris masih berisi SKU yang diharapkan. Return list nilai baris."""
        cur = ws.row_values(row)
        cur_sku = (cur[1] if len(cur) > 1 else "").strip()
        if cur_sku != (expected_sku or "").strip():
            raise ValueError(
                "Baris di STOK_PENDING sudah berubah (mungkin sudah dipindah "
                "operator lain). Refresh halaman lalu coba lagi."
            )
        return cur

    def edit(self, row: int, expected_sku: str, pcs: int) -> PendingEntry:
        """Ubah jumlah pcs satu baris pending. Ber-guard cek SKU."""
        pcs = int(pcs)
        if pcs <= 0:
            raise ValueError("Jumlah pcs harus lebih dari 0.")
        with self._lock:
            ws = self._get_sheet()
            self._verify_row(ws, row, expected_sku)
            ws.update_acell(f"C{row}", pcs)
        return PendingEntry(row=row, tanggal="", sku=(expected_sku or "").strip(),
                            pcs=pcs)

    def delete(self, row: int, expected_sku: str) -> PendingEntry:
        """Hapus satu baris pending. Ber-guard cek SKU."""
        with self._lock:
            ws = self._get_sheet()
            cur = self._verify_row(ws, row, expected_sku)
            entry = self._row_to_entry(row, cur)
            ws.delete_rows(row)
        return entry

    def promote(self, row: int, expected_sku: str) -> PendingEntry:
        """Pindahkan satu baris pending ke LOG_MASUK (append dulu, baru hapus)."""
        with self._lock:
            ws = self._get_sheet()
            cur = self._verify_row(ws, row, expected_sku)
            entry = self._row_to_entry(row, cur)
            if entry is None:
                raise ValueError("Baris pending kosong / tidak valid.")
            # Tulis ke LOG_MASUK DULU. Kalau gagal, baris pending tetap utuh.
            self.stok_masuk.append(
                entry.sku, entry.pcs, keterangan=entry.keterangan or "Dari stok pending"
            )
            # Baru hapus dari pending. Kalau langkah ini gagal, stok sudah aman
            # di LOG_MASUK — operator diberi tahu agar hapus baris ini manual.
            try:
                ws.delete_rows(row)
            except Exception as e:  # noqa: BLE001
                raise ValueError(
                    f"Stok {entry.sku} SUDAH masuk LOG_MASUK, tapi gagal hapus "
                    f"dari STOK_PENDING ({e}). Hapus baris {row} manual agar "
                    "tidak terhitung dobel."
                ) from e
        return entry

    def promote_all(self) -> tuple[int, list[str]]:
        """Pindahkan SEMUA baris pending ke LOG_MASUK.

        Strategi anti-dobel: tulis SEMUA ke LOG_MASUK dulu (kumpulkan baris yang
        sukses), baru hapus dari bawah ke atas supaya nomor baris hasil baca awal
        tetap valid selama penghapusan. Return (jumlah_sukses, daftar_error).
        """
        with self._lock:
            ws = self._get_sheet()
            all_values = ws.get_all_values()
            entries = []
            for idx, values in enumerate(all_values[1:], start=2):
                e = self._row_to_entry(idx, values)
                if e is not None:
                    entries.append(e)

            if not entries:
                return 0, []

            promoted_rows: list[int] = []
            errors: list[str] = []
            for e in entries:
                try:
                    self.stok_masuk.append(
                        e.sku, e.pcs,
                        keterangan=e.keterangan or "Dari stok pending",
                    )
                    promoted_rows.append(e.row)
                except Exception as ex:  # noqa: BLE001
                    errors.append(f"{e.sku} ({e.pcs} pcs): {ex}")

            # Hapus baris yang sudah sukses, dari bawah ke atas.
            for row in sorted(promoted_rows, reverse=True):
                try:
                    ws.delete_rows(row)
                except Exception as ex:  # noqa: BLE001
                    errors.append(
                        f"Baris {row} sudah masuk LOG_MASUK tapi gagal dihapus "
                        f"dari pending ({ex}) — hapus manual agar tak dobel."
                    )
            return len(promoted_rows), errors
