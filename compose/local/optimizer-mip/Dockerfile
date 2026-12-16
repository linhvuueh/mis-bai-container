# Image của bộ tối ưu MIP thật của nhóm (story 7.5), service `optimizer-mip`.
# Code của bộ tối ưu nằm ngoài repo này: docker-compose.local.yml đưa thư mục đó vào dưới
# tên `optimizer` (additional_contexts). Image riêng vì bộ tối ưu cần highspy và pulp, còn
# MIS thì không; hai bên chỉ nói chuyện qua /api/ext/v1.
FROM python:3.13-slim-bookworm

WORKDIR /optimizer
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

COPY --from=optimizer requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --from=optimizer optimizer ./optimizer
COPY --from=optimizer tests ./tests

USER nobody
CMD ["python", "-m", "optimizer.worker"]
