FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd -m -u 1000 user
WORKDIR /home/user/app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=user app app
COPY --chown=user core core
COPY --chown=user ui ui
COPY --chown=user prompts prompts
COPY --chown=user scripts scripts
COPY --chown=user eval eval
COPY --chown=user demo demo
COPY --chown=user .streamlit .streamlit
RUN mkdir -p data && chown user data
USER user
# Local default 7860 (Hugging Face); Render sets PORT itself, which start_demo.sh honours.
EXPOSE 7860
CMD ["bash", "scripts/start_demo.sh"]
