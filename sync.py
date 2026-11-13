"""Đồng bộ văn bản mới từ Công báo (congbao.chinhphu.vn) vào luat-vn.db. Chạy mỗi sáng qua run-sync.cmd.

Nguồn: Công báo cho phép máy đọc (robots.txt: Allow /), và là bản có giá trị pháp lý.
Danh mục vbpl.vn có tường lửa chống bot nên KHÔNG dùng; tình trạng hiệu lực của văn bản cũ được
server.py làm mới trực tiếp qua cổng JSON công khai của vbpl khi tra cứu.
Lỗi -> ghi meta.last_sync_error, MCP cảnh báo trong mọi câu trả lời tới khi đồng bộ thành công.
"""
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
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


LC_BASE = "https://congbao.laocai.gov.vn"  # Công báo tỉnh Lào Cai (HTX Hoa Lợi); không có robots.txt
ANTIWORD = shutil.which("antiword") or r"E:\Git\ucrt64\bin\antiword.exe"


def doc_text(data):
    """File Word cũ (.doc) -> chữ, qua antiword (đi kèm Git for Windows)."""
    with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as f:
        f.write(data)
    try:
        return subprocess.run([ANTIWORD, "-w", "0", "-m", "UTF-8.txt", f.name],
                              capture_output=True, check=True).stdout.decode("utf-8", "replace").strip()
    finally:
        os.unlink(f.name)


def ngay_hieu_luc_trong_van_ban(body):
    m = re.search(r"có hiệu lực[^.\n]{0,30}?từ ngày\s+(\d{1,2})\s*(?:tháng|/)\s*(\d{1,2})\s*(?:năm|/)\s*(\d{4})", body)
    return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}" if m else None


def sync_laocai(conn, today):
    """Bù văn bản QPPL tỉnh Lào Cai từ các số Công báo tỉnh, số mới nhất trước."""
    home = lxml.html.fromstring(get(LC_BASE + "/"))
    nums = sorted({int(n) for h in home.xpath("//a/@href") for n in re.findall(r"pageid=98979&num=(\d+)", h)}, reverse=True)
    known = {r[0] for r in conn.execute("SELECT id FROM docs WHERE id LIKE 'laocai:%'")}
    added = 0
    for num in nums:
        root = lxml.html.fromstring(get(f"{LC_BASE}/?pageid=98979&num={num}"))
        co_quan, new_rows, old_rows = None, 0, 0
        for tr in root.xpath("//table[contains(@id,'tblDetail')]//tr"):
            group = tr.xpath("./td[contains(@class,'group')]")
            if group:
                if "PHẦN" not in group[0].text_content():
                    co_quan = group[0].text_content().strip()
                continue
            link = tr.xpath("./td[@class='t3']/a")
            if not link:
                continue
            doc_id = "laocai:" + re.search(r"p_Gazette=(\d+)", link[0].get("href"))[1]
            ban_hanh = iso(tr.findtext("./td[@class='t2']"))
            title = " ".join(link[0].text_content().split())
            m = re.match(r"(.+?)\s+(?:số\s+)?(\d+[^\s]*/\d{4}/\S+)", title)
            skh = m[2] if m else None
            # lùi 2 tháng trước ngày chụp bộ dữ liệu: văn bản tỉnh thường đăng Công báo chậm vài tuần
            # số ký hiệu văn bản tỉnh trùng giữa các tỉnh -> chỉ coi là đã có nếu cùng là của Lào Cai
            da_co = skh and conn.execute("SELECT 1 FROM docs WHERE so_ky_hieu=? AND id NOT LIKE 'laocai:%' AND "
                                         "(co_quan LIKE '%Lào Cai%' OR title LIKE '%Lào Cai%')", (skh,)).fetchone()
            if doc_id in known or (ban_hanh or "9999") < "2026-05-23" or da_co:
                old_rows += 1
                continue
            body = ""
            files = tr.xpath("./td[@class='t5']/a/@href")
            if files:
                try:
                    data = get(files[0])
                    body = docx_text(data) if data[:2] == b"PK" else doc_text(data)
                except Exception as e:  # noqa: BLE001 - không có toàn văn thì vẫn lưu thông tin văn bản
                    print(f"  không đọc được toàn văn {doc_id}: {e}", flush=True)
            ngay_hl = ngay_hieu_luc_trong_van_ban(body)
            upsert_doc(conn, {
                "id": doc_id, "title": title, "so_ky_hieu": skh, "loai": m[1] if m else None,
                "ngay_ban_hanh": ban_hanh, "ngay_hieu_luc": ngay_hl, "ngay_het_hieu_luc": None,
                "tinh_trang": ("Chưa có hiệu lực" if ngay_hl and ngay_hl > today else "Còn hiệu lực")
                + " (theo Công báo tỉnh Lào Cai, chưa đối chiếu vbpl)",
                "co_quan": co_quan, "linh_vuc": None, "pham_vi": "Tỉnh Lào Cai", "body": body,
                "url": f"{LC_BASE}/?pageid=99133&p_Gazette={doc_id.split(':')[1]}",
            }, f"sync:{today}")
            known.add(doc_id)
            new_rows += 1
            added += 1
            time.sleep(0.5)
        conn.commit()
        print(f"Lào Cai công báo num={num}: +{new_rows} (tổng {added})", flush=True)
        if new_rows == 0 and old_rows:  # cả số đều đã có / cũ hơn bộ dữ liệu -> dừng
            break
        time.sleep(1)
    return added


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
        added += sync_laocai(conn, today)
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
