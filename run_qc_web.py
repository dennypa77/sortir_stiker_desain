"""run_qc_web.py
Launcher Stasiun QC versi web (Flask + HTMX).

Menjalankan server lokal lalu membuka browser otomatis. Konfigurasi koneksi
Google Sheet dibaca dari config.json (sama dengan run_qc.py / app.py).

Penggunaan:
    python run_qc_web.py
    (atau double-click start_qc_web.bat)

Catatan: ini berjalan BERDAMPINGAN dengan run_qc.py (desktop). Tidak ada file
desktop yang diubah.
"""
import threading
import webbrowser

from qc_web.app import create_app, WEB_HOST, WEB_PORT, lan_ip_candidates


def main():
    app = create_app()
    local_url = f"http://127.0.0.1:{WEB_PORT}/"
    qr_url = f"http://127.0.0.1:{WEB_PORT}/qr"
    candidates = lan_ip_candidates()
    # Buka browser PC ~1 dtk setelah server siap (pakai localhost, bukan 0.0.0.0).
    threading.Timer(1.0, lambda: webbrowser.open(local_url)).start()
    print("=" * 60)
    print("Stasiun QC web berjalan.  (Ctrl+C untuk berhenti)")
    print(f"  Di PC ini    : {local_url}")
    print(f"  Scan QR (HP) : {qr_url}    <-- buka ini di browser PC,")
    print( "                                 HP scan dgn kamera, langsung jalan.")
    if candidates:
        print("  Dari HP/LAN : atau ketik manual salah satu URL ini di HP:")
        for ip in candidates:
            tag = "  <- biasanya ini (LAN)" if ip.startswith("192.168.") else ""
            print(f"      http://{ip}:{WEB_PORT}/{tag}")
    else:
        print("  Dari HP/LAN : IP LAN tidak terdeteksi. Cek 'ipconfig' (IPv4 192.168.x.x).")
    print("  Catatan: kalau HP tak bisa connect, izinkan port di Windows Firewall")
    print("           (profil Private) & matikan VPN WARP kalau mengganggu.")
    print("=" * 60)
    # use_reloader=False supaya browser tidak kebuka 2x & timer tidak dobel.
    app.run(host=WEB_HOST, port=WEB_PORT, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
