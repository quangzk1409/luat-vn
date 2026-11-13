"""Dựng luat-vn.db từ bộ dữ liệu HuggingFace th1nhng0/vietnamese-legal-documents (cache/*.parquet).

Chạy: .venv\\Scripts\\python build.py
"""
import os
import sys
import time
from multiprocessing import Pool

import pyarrow.parquet as pq

from common import DB_PATH, ROOT, connect, html_to_text, iso, set_meta

CACHE = ROOT / "cache"
META_COLS = ["id", "title", "so_ky_hieu", "loai_van_ban", "ngay_ban_hanh", "ngay_co_hieu_luc",
             "ngay_het_hieu_luc", "tinh_trang_hieu_luc", "co_quan_ban_hanh", "linh_vuc", "pham_vi"]


def convert(pair):
    doc_id, html = pair
    return doc_id, html_to_text(html)


def row(m, body):
    return (str(m["id"]), m["title"], m["so_ky_hieu"], m["loai_van_ban"], iso(m["ngay_ban_hanh"]),
            iso(m["ngay_co_hieu_luc"]), iso(m["ngay_het_hieu_luc"]), m["tinh_trang_hieu_luc"],
            m["co_quan_ban_hanh"], m["linh_vuc"], m["pham_vi"], body, "dataset")


def main():
    t0 = time.time()
    tmp = DB_PATH.with_suffix(".db.tmp")
    tmp.unlink(missing_ok=True)
    conn = connect(tmp)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")

    meta = {str(m["id"]): m for m in pq.read_table(CACHE / "metadata.parquet", columns=META_COLS).to_pylist()}
    print(f"metadata: {len(meta):,} văn bản", flush=True)

    sql = ("INSERT OR REPLACE INTO docs(id,title,so_ky_hieu,loai,ngay_ban_hanh,ngay_hieu_luc,ngay_het_hieu_luc,"
           "tinh_trang,co_quan,linh_vuc,pham_vi,body,nguon) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)")
    seen = set()
    pf = pq.ParquetFile(CACHE / "content.parquet")
    with Pool(max(1, (os.cpu_count() or 2) - 1)) as pool:
        for batch in pf.iter_batches(batch_size=2000):
            pairs = zip(map(str, batch.column("id").to_pylist()), batch.column("content_html").to_pylist())
            rows = []
            for doc_id, body in pool.imap(convert, pairs, chunksize=50):
                if doc_id in meta:
                    rows.append(row(meta[doc_id], body))
                    seen.add(doc_id)
            conn.executemany(sql, rows)
            conn.commit()
            print(f"  toàn văn: {len(seen):,} ({time.time() - t0:.0f}s)", flush=True)

    conn.executemany(sql, [row(m, None) for k, m in meta.items() if k not in seen])  # văn bản chỉ có PDF
    rels = pq.read_table(CACHE / "relationships.parquet").to_pylist()
    conn.executemany("INSERT OR IGNORE INTO rels VALUES(?,?,?)",
                     ((str(r["doc_id"]), str(r["other_doc_id"]), r["relationship"]) for r in rels))
    print(f"quan hệ: {len(rels):,}", flush=True)

    print("đang dựng chỉ mục tìm kiếm...", flush=True)
    conn.execute("INSERT INTO docs_fts(docs_fts) VALUES('rebuild')")
    set_meta(conn, "dataset_snapshot", "2026-07-23")
    set_meta(conn, "last_sync", "2026-07-23")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    os.replace(tmp, DB_PATH)
    print(f"XONG: {DB_PATH} ({DB_PATH.stat().st_size / 1e9:.2f} GB, {time.time() - t0:.0f}s)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
