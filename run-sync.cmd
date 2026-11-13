@echo off
rem Đồng bộ văn bản mới từ Công báo - chạy mỗi sáng bởi Task Scheduler ("luat-vn sync")
cd /d E:\luat-vn
echo ===== %date% %time% >> sync.log
.venv\Scripts\python.exe sync.py >> sync.log 2>&1
