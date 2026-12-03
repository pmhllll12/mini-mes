FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 모델은 /models/<product_type>/{model.onnx, model.json} (볼륨 마운트, vision/export_onnx.py로 생성)
EXPOSE 9101
CMD ["python", "worker.py"]
