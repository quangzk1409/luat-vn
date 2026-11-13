# luat-vn — MCP tra cứu văn bản pháp luật Việt Nam

Máy chủ [MCP](https://modelcontextprotocol.io) giúp trợ lý AI (Claude, Cursor…) tra **đúng điều luật, đúng tình trạng hiệu lực, có dẫn nguồn**, thay vì trả lời theo trí nhớ.

- Hơn **171.000 văn bản** trung ương và địa phương (toàn văn, tình trạng hiệu lực, hơn 1 triệu quan hệ sửa đổi / thay thế / hướng dẫn).
- **Đồng bộ mỗi ngày** văn bản mới từ Công báo trung ương và Công báo tỉnh Lào Cai.
- **Đối chiếu trực tiếp** tình trạng hiệu lực với Cơ sở dữ liệu quốc gia về pháp luật mỗi khi tra một văn bản.

**Tác giả:** quangzk1409

> ⚠️ Chỉ có giá trị tham khảo, **không thay thế tư vấn pháp lý**. Văn bản có giá trị pháp lý là bản đăng Công báo.

## Công cụ

| Công cụ | Làm gì |
|---|---|
| `search_laws` | Tìm văn bản theo từ khoá trong tên, số ký hiệu và toàn văn (có dấu hay không dấu đều được). Mặc định chỉ lấy văn bản còn hiệu lực |
| `get_law` | Đọc toàn văn hoặc đúng các Điều cần đọc, kèm danh sách văn bản sửa đổi / thay thế / hợp nhất liên quan |
| `law_status` | Tình trạng hiệu lực, kiểm tra hiệu lực tại một ngày, toàn bộ quan hệ với văn bản khác |
| `law_changes` | Văn bản bắt đầu / hết hiệu lực trong một khoảng thời gian, lọc theo từ khoá |

Mọi câu trả lời đều ghi dữ liệu cập nhật đến ngày nào; nếu lần đồng bộ gần nhất lỗi thì có cảnh báo.

## Cài đặt (Windows)

Cần Python 3.11+ và [uv](https://docs.astral.sh/uv/).

```bash
uv venv .venv
uv pip install --python .venv/Scripts/python.exe pyarrow mcp lxml truststore
mkdir cache
curl -L -o cache/metadata.parquet https://huggingface.co/datasets/th1nhng0/vietnamese-legal-documents/resolve/main/data/metadata.parquet
curl -L -o cache/relationships.parquet https://huggingface.co/datasets/th1nhng0/vietnamese-legal-documents/resolve/main/data/relationships.parquet
curl -L -o cache/content.parquet https://huggingface.co/datasets/th1nhng0/vietnamese-legal-documents/resolve/main/data/content.parquet
.venv/Scripts/python.exe build.py      # tạo luat-vn.db (~3,6 GB, vài phút); sau đó có thể xoá thư mục cache
.venv/Scripts/python.exe sync.py       # bù văn bản mới từ Công báo
```

Đăng ký với Claude Code:

```bash
claude mcp add luat-vn --scope user -- <đường-dẫn>/.venv/Scripts/python.exe <đường-dẫn>/server.py
```

Đồng bộ hằng ngày: đặt lịch chạy `run-sync.cmd` bằng Task Scheduler (sửa đường dẫn trong file cho đúng máy của bạn).

## Cấu trúc

| File | Vai trò |
|---|---|
| `common.py` | Cấu trúc cơ sở dữ liệu SQLite (FTS5), chuyển HTML sang chữ, ghi văn bản |
| `build.py` | Dựng `luat-vn.db` từ bộ dữ liệu HuggingFace |
| `sync.py` | Đồng bộ văn bản mới từ Công báo (đọc trang văn bản + file Word toàn văn) |
| `server.py` | Máy chủ MCP 4 công cụ; làm mới tình trạng hiệu lực qua cổng JSON công khai của Bộ Tư pháp |
| `run-sync.cmd` | Lệnh chạy đồng bộ cho Task Scheduler, ghi nhật ký vào `sync.log` |

## Nguồn dữ liệu và giấy phép

- **Văn bản pháp luật:** [Cơ sở dữ liệu quốc gia về pháp luật](https://vbpl.vn/) (Bộ Tư pháp) và [Công báo nước CHXHCN Việt Nam](https://congbao.chinhphu.vn/). Văn bản quy phạm pháp luật không thuộc phạm vi bảo hộ quyền tác giả (khoản 2 Điều 15 Luật Sở hữu trí tuệ, [Văn bản hợp nhất 160/2026/VBHN-LQ-VPQH](https://congbao.chinhphu.vn/van-ban/van-ban-hop-nhat-so-160-2026-vbhn-lq-vpqh-470657.htm)).
- **Bộ dữ liệu ban đầu:** [th1nhng0/vietnamese-legal-documents](https://huggingface.co/datasets/th1nhng0/vietnamese-legal-documents) của **Thịnh Ngô**, giấy phép [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) — bản chụp ngày 23/07/2026.
- **Ý tưởng bộ công cụ** tham khảo từ dự án luat-vn của thihodev (không dùng mã nguồn của dự án đó).
- **Mã nguồn** của repo này: giấy phép MIT (xem `LICENSE`).

Đồng bộ chỉ dùng nguồn cho phép máy đọc (Công báo: `robots.txt` cho phép toàn bộ) và cổng JSON công khai; không vượt tường lửa chống bot, có giãn cách giữa các yêu cầu.

## Giới hạn

- Văn bản lấy từ Công báo chưa có quan hệ sửa đổi / thay thế và chưa được đối chiếu tình trạng hiệu lực trên vbpl.vn.
- Đồng bộ hằng ngày lấy văn bản trung ương (Công báo) và tỉnh Lào Cai (congbao.laocai.gov.vn, toàn văn .doc đọc bằng antiword của Git for Windows); văn bản mới của tỉnh khác cần tra trực tiếp vbpl.vn.
- Tách theo Điều dựa vào dòng bắt đầu bằng "Điều N"; văn bản sửa đổi trích nguyên văn Điều cũ có thể bị cắt nhầm.
- Tình trạng hiệu lực phản ánh dữ liệu cổng thông tin, có thể chậm hơn thực tế.
