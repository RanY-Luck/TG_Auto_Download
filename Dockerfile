FROM python:3.11-slim

# 设置工作目录
WORKDIR /app

# 设置环境变量，防止 python 缓存文件和缓冲输出
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PORT=7979

ARG PIP_INDEX_URL=https://pypi.org/simple

# 安装系统依赖（如需后续编译某些 python 库可能需要）
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# 复制依赖文件并安装
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -i ${PIP_INDEX_URL}

# 复制项目代码
COPY . .

# 创建下载目录
RUN mkdir -p downloads

# 暴露端口
EXPOSE 7979

# 启动应用
CMD ["python", "main.py"]
