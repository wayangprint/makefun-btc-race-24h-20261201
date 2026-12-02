"""Bot penahan inti-berbasis-dip untuk harness bars-replay/v1.

Gagasan dagang (ringkas, sesuai RISET.md):
  * Satu simbol saja, CBBTC, dengan kas awal $1.000.
  * Setiap penutup bar dicatat menurut urutan datangnya.
  * Mulai urutan 120, begitu penutup berada 40 bps atau lebih di bawah
    puncak 60 penutup terakhir, seluruh kas dibelikan sekaligus.
  * Pengaman: bila sampai urutan 240 belum juga masuk, beli penuh pada
    urutan 240 apa pun kondisi pasarnya.
  * Order beli yang ditolak dicoba lagi pada bar berikutnya; syarat
    pengaman tetap terpenuhi setelah urutan 240, sedangkan syarat dip
    dihitung ulang tiap bar.
  * Setelah masuk, posisi dipegang sampai harness meratakan di akhir;
    tidak ada jual, tidak ada stop, tidak ada filter tren.
  * Status "sudah masuk" hanya disimpulkan dari fill yang benar-benar
    terjadi (atau posisi yang memang sedang dipegang), bukan dari order
    yang sempat dikirim.

Aturan teknis: hanya pustaka standar Python 3.13; uang dihitung bulat
dalam satuan quote (1 USDC = 1.000.000 satuan); selip maksimum 500 bps;
paling banyak satu order tiap batch; tidak ada order saat pemanasan;
tanpa jam dinding, tanpa acak, tanpa environment, tanpa jaringan --
sepenuhnya deterministik.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SIMBOL = "CBBTC"
PENURUNAN_BPS = 40      # ambang masuk: 40 bps di bawah puncak jendela
JENDELA_PUNCAK = 60     # banyak penutup terakhir yang puncaknya diukur
SEQ_AWAL_DIP = 120      # masuk lewat dip baru diizinkan mulai urutan ini
SEQ_PENGAMAN = 240      # mulai urutan ini beli penuh apa pun yang terjadi
SLIPPAGE_MAKS_BPS = 500

_riwayat_penutup = []   # penutup CBBTC menurut urutan bar
_sudah_masuk = False    # benar begitu ada fill beli yang terlihat
_harga_masuk = None     # harga fill pembelian masuk (sekadar catatan log)


def _catat_fill_beli(state, batch):
    """Perbarui status masuk dari fill batch ini; order terkirim diabaikan."""
    global _sudah_masuk, _harga_masuk
    for fill in batch.get("fills", []):
        if (
            fill.get("symbol") == SIMBOL
            and fill.get("side") == "buy"
            and fill.get("status") == "filled"
        ):
            _sudah_masuk = True
            _harga_masuk = int(fill["price"])
            sys.stderr.write(
                "dip-core-hold: buy filled seq=%d price=%d qty=%s\n"
                % (state.seq, _harga_masuk, fill.get("qty"))
            )


def _posisi_sedang_dipegang(state):
    """Benar bila harness melaporkan posisi CBBTC dengan kuantitas positif."""
    pegangan = state.positions.get(SIMBOL)
    return pegangan is not None and pegangan.qty > 0


def _pilih_bar_simbol(batch):
    """Ambil bar CBBTC pertama dari batch; None bila batch ini tak membawanya."""
    for kandidat in batch.get("bars", []):
        if kandidat.get("symbol") == SIMBOL:
            return kandidat
    return None


def _jatuh_dari_puncak(penutup):
    """Uji dip dengan bilangan bulat: penutup*10000 <= puncak*(10000-40)."""
    jendela = _riwayat_penutup[-JENDELA_PUNCAK:]
    puncak = max(jendela)
    return penutup * 10_000 <= puncak * (10_000 - PENURUNAN_BPS)


def _waktunya_masuk(seq, penutup):
    """Masuk bila dip terpenuhi, atau bila urutan sudah melewati pengaman."""
    return _jatuh_dari_puncak(penutup) or seq >= SEQ_PENGAMAN


def _order_beli_seluruh_kas(kas):
    """Satu-satunya bentuk order bot ini: beli memakai seluruh kas."""
    return [
        {
            "side": "buy",
            "symbol": SIMBOL,
            "notional_quote_units": kas,
            "max_slippage_bps": SLIPPAGE_MAKS_BPS,
        }
    ]


def on_batch(state, batch):
    global _sudah_masuk

    # Fill yang masuk lebih dulu dicatat; posisi yang dipegang pun dihitung.
    _catat_fill_beli(state, batch)
    if _posisi_sedang_dipegang(state):
        _sudah_masuk = True

    # Sudah masuk atau masih pemanasan: diam, tanpa order apa pun.
    if _sudah_masuk:
        return []
    if state.warming_up:
        return []

    # Tanpa bar CBBTC yang segar, riwayat tidak bertambah dan tak ada putusan.
    bar = _pilih_bar_simbol(batch)
    if bar is None:
        return []

    penutup = int(bar["c"])
    _riwayat_penutup.append(penutup)

    seq = state.seq
    if seq < SEQ_AWAL_DIP:
        return []
    if state.cash <= 0:
        return []

    # Bila beli sempat ditolak, bar berikutnya mengulang putusan yang sama:
    # syarat pengaman tetap benar setelah urutan 240, syarat dip dicek ulang.
    if _waktunya_masuk(seq, penutup):
        return _order_beli_seluruh_kas(state.cash)
    return []


def on_done(state, done):
    sys.stderr.write(
        "dip-core-hold: done seq=%d invested=%s entry_price=%s equity=%d\n"
        % (state.seq, _sudah_masuk, _harga_masuk, state.equity)
    )


makefun_bars.run(on_batch, on_done=on_done)
