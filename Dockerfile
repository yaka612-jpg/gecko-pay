FROM python:3.12-slim

RUN useradd -m -u 1000 user
WORKDIR /app

COPY --chown=user:user . .
RUN mkdir -p /app/data && chown -R user:user /app/data

USER user

ENV PYTHONUNBUFFERED=1
ENV HOST=0.0.0.0
ENV PORT=7860
ENV SOLANA_CLUSTER=devnet
ENV COINGECKO_API_TIER=public

EXPOSE 7860

CMD ["python3", "server.py"]
