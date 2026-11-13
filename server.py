"""MCP server tra cứu văn bản pháp luật Việt Nam (dữ liệu vbpl.vn - Bộ Tư pháp)."""
import json
import re
import sys
import urllib.request
from datetime import date

from mcp.server.mcpserver import MCPServer

from common import connect, get_meta, iso

mcp = MCPServer("luat-vn")
conn = connect()
live_ok = set()  # id đã đối chiếu trực tiếp với vbpl trong phiên này
GATEWAY = "https://vbpl-bientap-gateway.moj.gov.vn/api/qtdc/public/doc/{}"
REF_TYPES = {1: "Bãi bỏ", 2: "Bản dịch", 3: "Căn cứ", 4: "Dẫn chiếu", 5: "Đình chỉ thi hành", 6: "Đính chính",
             7: "Hợp nhất", 8: "Hướng dẫn áp dụng", 9: "Quy định chi tiết, hướng dẫn thi hành",
             10: "Sửa đổi, bổ sung", 11: "Tạm ngưng hiệu lực", 12: "Thay thế", 13: "Bổ sung", 14: "Giải thích",
             15: "Công bố"}

DIEU_RE = re.compile(r"^Điều\s+(\d+[a-zđ]?)\b", re.M)
NGUON = "https://vbpl.vn/van-ban/chi-tiet/{}"


def footer():
    sync, err = get_meta(conn, "last_sync"), get_meta(conn, "last_sync_error")
    s = f"\n\n---\nDữ liệu vbpl.vn cập nhật đến: {sync}."
    if err:
        s += f"\n⚠️ LẦN ĐỒNG BỘ GẦN NHẤT BỊ LỖI: {err}. Dữ liệu có thể thiếu văn bản mới — kiểm tra trực tiếp vbpl.vn."
    return s + "\nChỉ để tham khảo, không thay thế tư vấn pháp lý. Bản có giá trị pháp lý là bản đăng Công báo."


def refresh_live(doc_id):
    """Lấy tình trạng hiệu lực + quan hệ mới nhất từ cổng JSON công khai của vbpl (Bộ Tư pháp). Lỗi mạng -> giữ dữ liệu cũ."""
    if doc_id.startswith(("congbao:", "laocai:")):
        return False
    try:
        req = urllib.request.Request(GATEWAY.format(doc_id), headers={"Accept": "application/json", "Referer": "https://vbpl.vn/"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            d = json.load(resp).get("data")
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(d, dict):
        return False
    conn.execute(
        "UPDATE docs SET tinh_trang=?, ngay_hieu_luc=?, ngay_het_hieu_luc=? WHERE id=?",
        ((d.get("effStatus") or {}).get("name") or None, iso(d.get("effFrom")), iso(d.get("effTo")), doc_id),
    )
    for ref in d.get("references") or []:
        tid = (ref.get("targetDocument") or {}).get("id")
        if tid:
            conn.execute("INSERT OR IGNORE INTO rels VALUES(?,?,?)",
                         (doc_id, str(tid), REF_TYPES.get(ref.get("referenceType"), f"Loại {ref.get('referenceType')}")))
    conn.commit()
    return True


def find_doc(ma, live=False):
    """ma: id vbpl hoặc số ký hiệu (vd '17/2023/QH15'). live=True: làm mới hiệu lực từ vbpl trước khi trả."""
    r = conn.execute("SELECT * FROM docs WHERE id=?", (ma,)).fetchone()
    if not r:
        rows = conn.execute(
            "SELECT * FROM docs WHERE so_ky_hieu=? COLLATE NOCASE ORDER BY loai='Bản dịch văn bản', loai='Văn bản hợp nhất', ngay_ban_hanh DESC",
            (ma.strip(),),
        ).fetchall()
        r = rows[0] if rows else None
    if r and live and refresh_live(r["id"]):
        r = conn.execute("SELECT * FROM docs WHERE id=?", (r["id"],)).fetchone()
        live_ok.add(r["id"])
    return r


def brief(r):
    live = " ✓ đã đối chiếu trực tiếp vbpl hôm nay" if r["id"] in live_ok else ""
    return (f"- [{r['so_ky_hieu'] or '?'}] {r['title']}\n  id={r['id']} | {r['loai'] or ''} | ban hành {r['ngay_ban_hanh'] or '?'}"
            f" | hiệu lực {r['ngay_hieu_luc'] or '?'} → {r['ngay_het_hieu_luc'] or '…'} | {r['tinh_trang'] or 'chưa rõ tình trạng'}{live}")


def link(r):
    return r["url"] or NGUON.format(r["id"])


def fts_query(text):
    words = re.findall(r"[\w/.-]+", text)
    return " ".join(f'"{w}"' for w in words)


def relations(doc_id):
    out = []
    q = """SELECT r.rel, d.id, d.so_ky_hieu, d.title, d.ngay_ban_hanh, d.tinh_trang
           FROM rels r LEFT JOIN docs d ON d.id = {other} WHERE r.{me} = ? ORDER BY d.ngay_ban_hanh DESC"""
    for direction, me, other in (("→", "doc_id", "r.other_id"), ("←", "other_id", "r.doc_id")):
        for r in conn.execute(q.format(me=me, other=other), (doc_id,)):
            if r["id"]:
                out.append((r["rel"] in ("Căn cứ", "Dẫn chiếu"),
                            f"  {direction} {r['rel']}: [{r['so_ky_hieu']}] {(r['title'] or '')[:120]} "
                            f"(ban hành {r['ngay_ban_hanh']}, {r['tinh_trang'] or '?'}, id={r['id']})"))
    # sửa đổi / thay thế / hướng dẫn / hợp nhất lên trước, "căn cứ" xuống cuối
    return [line for _, line in sorted(out, key=lambda x: x[0])]


@mcp.tool()
def search_laws(tu_khoa: str, chi_con_hieu_luc: bool = True, loai: str = "", gioi_han: int = 15) -> str:
    """Tìm văn bản pháp luật Việt Nam theo từ khoá (trong tên, số ký hiệu và toàn văn; có dấu hay không dấu đều được).
    chi_con_hieu_luc: chỉ lấy văn bản còn hiệu lực (mặc định True).
    loai: lọc loại văn bản, vd 'Luật', 'Nghị định', 'Thông tư', 'Văn bản hợp nhất'."""
    sql = """SELECT d.*, snippet(docs_fts, 2, '«', '»', '…', 24) AS trich
             FROM docs_fts JOIN docs d ON d.rowid = docs_fts.rowid
             WHERE docs_fts MATCH ?"""
    args = [fts_query(tu_khoa)]
    if chi_con_hieu_luc:
        sql += " AND d.tinh_trang LIKE 'Còn hiệu lực%'"
    if loai:
        sql += " AND d.loai = ?"
        args.append(loai)
    sql += " ORDER BY bm25(docs_fts, 10.0, 5.0, 1.0) LIMIT ?"
    limit = min(gioi_han, 50)
    words = re.findall(r"[\w/.-]+", tu_khoa)
    rows, seen = [], set()
    # khớp nguyên cụm trước, thiếu thì bổ sung khớp từng từ
    for q in ([f'"{" ".join(words)}"'] if len(words) > 1 else []) + [fts_query(tu_khoa)]:
        for r in conn.execute(sql, [q] + args[1:] + [limit]):
            if r["id"] not in seen and len(rows) < limit:
                seen.add(r["id"])
                rows.append(r)
    if not rows:
        return f"Không tìm thấy văn bản khớp '{tu_khoa}'." + footer()
    return "\n".join(f"{brief(r)}\n  …{r['trich']}" for r in rows) + footer()


@mcp.tool()
def get_law(ma: str, dieu: str = "", tu_ky_tu: int = 0, so_ky_tu: int = 20000) -> str:
    """Đọc văn bản theo id vbpl hoặc số ký hiệu (vd '17/2023/QH15').
    dieu: các Điều cần đọc, vd '5' hoặc '5,7,12' (để trống = đọc toàn văn theo trang tu_ky_tu/so_ky_tu).
    Luôn kèm danh sách văn bản sửa đổi/thay thế/hợp nhất liên quan — PHẢI xem để biết nội dung đã bị sửa chưa."""
    r = find_doc(ma, live=True)
    if not r:
        return f"Không có văn bản '{ma}'. Dùng search_laws để tìm id." + footer()
    body = r["body"] or ""
    head = brief(r) + f"\n  Nguồn: {link(r)}"
    if not body:
        text = "(Văn bản không có toàn văn dạng chữ trên vbpl.vn — chỉ có PDF, mở link nguồn để đọc.)"
    elif dieu:
        # ponytail: tách Điều theo dòng bắt đầu bằng "Điều N"; văn bản sửa đổi có trích nguyên Điều cũ có thể bị cắt nhầm
        wanted = {x.strip() for x in dieu.split(",") if x.strip()}
        marks = list(DIEU_RE.finditer(body))
        parts = []
        for i, m in enumerate(marks):
            if m[1] in wanted:
                end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
                parts.append(body[m.start():end].strip())
        text = "\n\n".join(parts) or f"Không tìm thấy Điều {dieu}. Văn bản có {len(marks)} Điều."
    else:
        text = body[tu_ky_tu:tu_ky_tu + so_ky_tu]
        if tu_ky_tu + so_ky_tu < len(body):
            text += f"\n\n[… còn {len(body) - tu_ky_tu - so_ky_tu:,} ký tự — gọi lại với tu_ky_tu={tu_ky_tu + so_ky_tu} hoặc dùng dieu=]"
    rel = relations(r["id"])
    rel_txt = ("\n\nVăn bản liên quan (→ văn bản này có quan hệ với X, ← X có quan hệ với văn bản này; "
               "chiều ghi trên vbpl.vn không nhất quán, hãy dựa vào ngày ban hành để biết văn bản nào sửa văn bản nào):\n"
               + "\n".join(rel[:40])) if rel else ""
    return f"{head}\n\n{text}{rel_txt}{footer()}"


@mcp.tool()
def law_status(ma: str, ngay: str = "") -> str:
    """Tình trạng hiệu lực của văn bản (id hoặc số ký hiệu) và mọi quan hệ: sửa đổi, thay thế, bãi bỏ, hướng dẫn, hợp nhất.
    ngay (YYYY-MM-DD, tuỳ chọn): kiểm tra văn bản có hiệu lực vào ngày đó không."""
    r = find_doc(ma, live=True)
    if not r:
        return f"Không có văn bản '{ma}'." + footer()
    out = [brief(r), f"  Cơ quan: {r['co_quan']} | Lĩnh vực: {r['linh_vuc']} | Nguồn: {link(r)}"]
    if ngay:
        bd, kt = r["ngay_hieu_luc"], r["ngay_het_hieu_luc"]
        if not bd:
            out.append(f"Vào {ngay}: không xác định (thiếu ngày có hiệu lực).")
        else:
            ok = bd <= ngay and (not kt or kt > ngay)
            out.append(f"Vào {ngay}: {'CÓ hiệu lực' if ok else 'KHÔNG có hiệu lực'} (từ {bd} đến {kt or 'nay'}).")
    rel = relations(r["id"])
    out.append("Quan hệ:\n" + ("\n".join(rel) if rel else "  (không có)"))
    return "\n".join(out) + footer()


@mcp.tool()
def law_changes(tu_ngay: str, den_ngay: str = "", tu_khoa: str = "") -> str:
    """Văn bản bắt đầu có hiệu lực hoặc hết hiệu lực trong khoảng [tu_ngay, den_ngay] (YYYY-MM-DD), lọc tuỳ chọn theo từ khoá.
    Dùng để rà xem luật nào mới đổi ảnh hưởng tới thiết kế."""
    den_ngay = den_ngay or date.today().isoformat()
    sql = """SELECT d.*, CASE WHEN d.ngay_hieu_luc BETWEEN :a AND :b THEN 'BẮT ĐẦU hiệu lực' ELSE 'HẾT hiệu lực' END AS su_kien
             FROM docs d {join} WHERE (d.ngay_hieu_luc BETWEEN :a AND :b OR d.ngay_het_hieu_luc BETWEEN :a AND :b)
             AND d.loai NOT IN ('Văn bản hợp nhất') {cond} ORDER BY d.ngay_hieu_luc DESC LIMIT 100"""
    args = {"a": tu_ngay, "b": den_ngay}
    join = cond = ""
    if tu_khoa:
        join, cond = "JOIN docs_fts ON docs_fts.rowid = d.rowid", "AND docs_fts MATCH :q"
        args["q"] = fts_query(tu_khoa)
    rows = conn.execute(sql.format(join=join, cond=cond), args).fetchall()
    if not rows:
        return f"Không có thay đổi từ {tu_ngay} đến {den_ngay}." + footer()
    return "\n".join(f"{r['su_kien']}: {brief(r)}" for r in rows) + footer()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    mcp.run()
