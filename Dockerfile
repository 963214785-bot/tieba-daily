# 贴吧日报 —— 容器镜像
#
# 为什么用 -slim：完整版 python 镜像 1GB+，这台机器内存只有 1.7G，
# slim 版约 120MB，而且我们只需要很轻的依赖。
FROM python:3.12-slim

# 时区：容器默认 UTC，不设的话"每天 08:00"会跑在北京时间 16:00
ENV TZ=Asia/Shanghai
# Python 的输出不缓冲，否则 docker logs 看不到实时日志
ENV PYTHONUNBUFFERED=1
ENV PYTHONUTF8=1

WORKDIR /app

# 抓取、通知、调度全走标准库；只有导出 Excel 需要 openpyxl
RUN pip install --no-cache-dir openpyxl

COPY daily.py loop.py notify.py sources.py export.py summarize.py db.py ./

# 输出目录。compose 里会把它挂到宿主机上，容器重建数据也不丢
RUN mkdir -p /app/output
VOLUME ["/app/output"]

CMD ["python", "-u", "loop.py"]
