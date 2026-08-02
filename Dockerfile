FROM python:3.13-alpine

RUN addgroup -S kubeproof && adduser -S -G kubeproof -u 10001 kubeproof
WORKDIR /app
COPY kubeproof /app/kubeproof
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1

ENTRYPOINT ["python", "-m", "kubeproof.agent"]
