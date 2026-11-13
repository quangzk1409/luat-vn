"""Phần dùng chung cho build.py, sync.py, server.py: schema SQLite, HTML -> text, ghi văn bản."""
import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import lxml.html

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("LUAT_VN_DB", ROOT / "luat-vn.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  rowid INTEGER PRIMARY KEY,
  id TEXT UNIQUE NOT NULL,
  title TEXT, so_ky_hieu TEXT, loai TEXT,
  ngay_ban_hanh TEXT, ngay_hieu_luc TEXT, ngay_het_hieu_luc TEXT,  -- ISO YYYY-MM-DD
  tinh_trang TEXT, co_quan TEXT, linh_vuc TEXT, pham_vi TEXT,
  body TEXT,
  url TEXT,   -- chỉ với văn bản lấy từ Công báo
  nguon TEXT  -- 'dataset' hoặc 'sync:YYYY-MM-DD'
);
CREATE INDEX IF NOT EXISTS docs_skh ON docs(so_ky_hieu);
CREATE INDEX IF NOT EXISTS docs_hl ON docs(ngay_hieu_luc);
CREATE INDEX IF NOT EXISTS docs_hhl ON docs(ngay_het_hieu_luc);
CREATE TABLE IF NOT EXISTS rels(doc_id TEXT, other_id TEXT, rel TEXT, UNIQUE(doc_id, other_id, rel));
CREATE INDEX IF NOT EXISTS rels_other ON rels(other_id);
CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
  title, so_ky_hieu, body, content='docs', content_rowid='rowid',
  tokenize="unicode61 remove_diacritics 2"
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""

_BLOCK_TAGS = ("br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote")


def connect(path=DB_PATH):
    conn = sqlite3.connect(path, check_same_thread=False)  # MCP gọi công cụ từ luồng khác
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def iso(d):
    """'DD/MM/YYYY' hoặc ISO datetime -> 'YYYY-MM-DD'; rỗng -> None."""
    if not d:
        return None
    d = str(d).strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", d)
    if m:
        return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}"
    try:
        return datetime.fromisoformat(d.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def html_to_text(html):
    if not html:
        return ""
    if html.startswith('"'):  # một số dòng trong dataset là chuỗi JSON bị escape
        try:
            html = json.loads(html)
        except ValueError:
            pass
    try:
        root = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return ""
    for bad in root.xpath("//script|//style"):
        bad.drop_tree()
    for el in root.iter(*_BLOCK_TAGS):
        el.tail = "\n" + (el.tail or "")
    text = root.text_content().replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def upsert_doc(conn, d, nguon):
    """d: dict có id, title, so_ky_hieu, loai, ngay_*, tinh_trang, co_quan, linh_vuc, pham_vi, body."""
    old = conn.execute("SELECT rowid, title, so_ky_hieu, body FROM docs WHERE id=?", (d["id"],)).fetchone()
    if old:
        conn.execute(
            "INSERT INTO docs_fts(docs_fts, rowid, title, so_ky_hieu, body) VALUES('delete',?,?,?,?)",
            (old["rowid"], old["title"], old["so_ky_hieu"], old["body"]),
        )
        if not d.get("body"):  # chi tiết mới không có toàn văn -> giữ bản cũ
            d["body"] = old["body"]
    cols = ("id", "title", "so_ky_hieu", "loai", "ngay_ban_hanh", "ngay_hieu_luc", "ngay_het_hieu_luc",
            "tinh_trang", "co_quan", "linh_vuc", "pham_vi", "body", "url")
    vals = [d.get(c) for c in cols] + [nguon]
    conn.execute(
        f"INSERT INTO docs({','.join(cols)},nguon) VALUES({','.join('?' * (len(cols) + 1))}) "
        f"ON CONFLICT(id) DO UPDATE SET {','.join(f'{c}=excluded.{c}' for c in cols[1:])}, nguon=excluded.nguon",
        vals,
    )
    rowid = conn.execute("SELECT rowid FROM docs WHERE id=?", (d["id"],)).fetchone()[0]
    conn.execute(
        "INSERT INTO docs_fts(rowid, title, so_ky_hieu, body) VALUES(?,?,?,?)",
        (rowid, d.get("title"), d.get("so_ky_hieu"), d.get("body")),
    )


def set_meta(conn, k, v):
    conn.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def get_meta(conn, k):
    r = conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else None
