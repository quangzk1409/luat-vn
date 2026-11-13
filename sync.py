"""Đồng bộ văn bản mới từ Công báo (congbao.chinhphu.vn) vào luat-vn.db. Chạy mỗi sáng qua run-sync.cmd.

Nguồn: Công báo cho phép máy đọc (robots.txt: Allow /), và là bản có giá trị pháp lý.
Danh mục vbpl.vn có tường lửa chống bot nên KHÔNG dùng; tình trạng hiệu lực của văn bản cũ được
server.py làm mới trực tiếp qua cổng JSON công khai của vbpl khi tra cứu.
Lỗi -> ghi meta.last_sync_error, MCP cảnh báo trong mọi câu trả lời tới khi đồng bộ thành công.
"""
import io
import re
import sys
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from datetime import date

import lxml.etree
import lxml.html
import truststore

from common import connect, get_meta, iso, set_meta, upsert_doc

truststore.inject_into_ssl()  # dùng kho chứng chỉ Windows: CDN chính phủ thiếu chứng chỉ trung gian
BASE = "https://congbao.chinhphu.vn"
LIST_URL = BASE + "/van-ban-dang-cong-bao/trang-{}.htm"
UA = {"User-Agent": "luat-vn-sync/1.0 (tra cuu phap luat ca nhan)"}
DATASET_SNAPSHOT = "2026-07-23"
MAX_PAGES = 400  # 10 văn bản/trang
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def get(url, tries=3):
    for i in range(tries):
        try:
            safe_url = urllib.parse.quote(url, safe=":/?&=~%+")  # link tải có ký tự tiếng Việt
            with urllib.request.urlopen(urllib.request.Request(safe_url, headers=UA), timeout=60) as r:
                return r.read()
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def list_page(n):
    root = lxml.html.fromstring(get(LIST_URL.format(n)))
    return list(dict.fromkeys(h for h in root.xpath("//a/@href") if re.fullmatch(r"/van-ban/[a-z0-9-]+-\d+\.htm", h)))


def docx_text(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = lxml.etree.fromstring(z.read("word/document.xml"))
    paras = ("".join(t.text or "" for t in p.iter(W + "t")).strip() for p in xml.iter(W + "p"))
    return "\n".join(p for p in paras if p)


def parse_doc(path):
    root = lxml.html.fromstring(get(BASE + path))
    for bad in root.xpath("//script|//style"):
        bad.drop_tree()
    text = root.text_content()
    title = (root.xpath("string(//meta[@property='og:title']/@content)") or root.findtext(".//title") or "").strip()
    m = re.match(r"(.+?)\s+số\s+(\S+)", title)
    ban_hanh = re.search(r"Ban hành:\s*(\d{1,2}/\d{1,2}/\d{4})", text)
    hieu_luc = re.search(r"Hiệu lực:\s*(\d{1,2}/\d{1,2}/\d{4})", text)
    docx = [a for a in root.xpath("//a") if (a.text_content() or "").strip().lower().endswith(".docx")]
    body = ""
    if docx:
        try:
            body = docx_text(get(docx[0].get("href")))
        except Exception as e:  # noqa: BLE001 - không có toàn văn thì vẫn lưu thông tin văn bản
            print(f"  không đọc được toàn văn {path}: {e}", flush=True)
            body = ""
    ngay_hl = iso(hieu_luc[1]) if hieu_luc else None
    return {
        "id": "congbao:" + re.search(r"-(\d+)\.htm$", path)[1],
        "title": title, "so_ky_hieu": m[2] if m else None, "loai": m[1] if m else None,
        "ngay_ban_hanh": iso(ban_hanh[1]) if ban_hanh else None, "ngay_hieu_luc": ngay_hl, "ngay_het_hieu_luc": None,
        "tinh_trang": ("Chưa có hiệu lực" if ngay_hl and ngay_hl > date.today().isoformat() else "Còn hiệu lực")
        + " (theo Công báo, chưa đối chiếu vbpl)",
        "co_quan": None, "linh_vuc": None, "pham_vi": "Trung ương", "body": body, "url": BASE + path,
    }


def main():
    conn = connect()
    today = date.today().isoformat()
    known = {r[0] for r in conn.execute("SELECT id FROM docs WHERE id LIKE 'congbao:%'")}
    known_skh = {r[0] for r in conn.execute("SELECT so_ky_hieu FROM docs WHERE so_ky_hieu IS NOT NULL")}
    added = 0
    try:
        for n in range(1, MAX_PAGES + 1):
            links = list_page(n)
            if not links:
                break
            new_on_page = old_on_page = 0
            for path in links:
                doc_id = "congbao:" + re.search(r"-(\d+)\.htm$", path)[1]
                if doc_id in known:
                    old_on_page += 1
                    continue
                d = parse_doc(path)
                known.add(doc_id)
                if (d["ngay_ban_hanh"] or "9999") < DATASET_SNAPSHOT:
                    old_on_page += 1  # đã nằm trong bộ dữ liệu gốc
                    continue
                if d["so_ky_hieu"] in known_skh:  # đã có bản từ vbpl
                    old_on_page += 1
                    continue
                upsert_doc(conn, d, f"sync:{today}")
                known_skh.add(d["so_ky_hieu"])
                new_on_page += 1
                added += 1
                time.sleep(0.5)
            conn.commit()
            print(f"trang {n}: +{new_on_page} (tổng {added})", flush=True)
            if old_on_page == len(links):  # cả trang đều đã có -> hết văn bản mới
                break
            time.sleep(1)
        set_meta(conn, "last_sync", today)
        conn.execute("DELETE FROM meta WHERE k='last_sync_error'")
        conn.commit()
        print(f"XONG {today}: thêm {added} văn bản từ Công báo")
    except Exception as e:  # noqa: BLE001
        conn.commit()
        set_meta(conn, "last_sync_error", f"{today}: {e}")
        conn.commit()
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
