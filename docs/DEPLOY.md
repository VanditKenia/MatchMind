# Deploying the demo

**Render free web service (used).** `render.yaml` defines it; the same Dockerfile runs it (Render supplies `PORT`).
1. render.com → **New +** → **Blueprint** → connect GitHub → pick `VanditKenia/MatchMind` → **Connect**.
2. Render reads `render.yaml` and asks for `GEMINI_API_KEY`: paste it there (or later: service → **Environment** → add/edit it). Plan shows **Free**.
3. **Apply** / **Deploy Blueprint**. The first build takes several minutes; the service URL is `https://matchmind-<id>.onrender.com`.
4. Free services sleep after ~15 minutes idle; the next visit takes about a minute to wake.

The Hugging Face Space route below needs a PRO subscription for Docker Spaces (free CPU Docker Spaces were not available when I tried), so it is optional.

---

# Alternative: Hugging Face Space (Docker)

## 1. Push the code to GitHub
```bash
git remote add origin https://github.com/VanditKenia/MatchMind.git   # skip if already set
git push -u origin main
```

## 2. Create the Space
1. huggingface.co → **New Space** → name `matchmind`, SDK **Docker** (Blank), **Public**, CPU basic (free).
2. Space **Settings → Variables and secrets → New secret**: `GEMINI_API_KEY` = your key. (Optional variables: `DEMO_MAX_LIVE_PER_HOUR`, `DEMO_MAX_ASK_PER_HOUR`, `DEMO_MAX_PER_IP_PER_HOUR`; set `DEMO_FORCE_CACHE=true` to run with no live model at all.)

## 3. Push the packaged folder
```bash
python -m scripts.package_space          # builds build/space/ with the Space README header
cd build/space
git init -b main
git remote add space https://huggingface.co/spaces/<your-hf-username>/matchmind
git add . && git commit -m "Deploy MatchMind demo"
git push space main --force              # use a HF access token (write) as the password
```
The Space builds the image (a few minutes) and starts. First boot seeds the database in about 10 seconds.

## 4. After it is live
- Put the Space URL in the README "Live demo" section and push to GitHub.
- When the Gemini quota resets, run `python -m eval.run_eval --parts ask,scans` then `python -m scripts.update_readme_results` to fill the Ask and real-scan rows.

## Local container test
```bash
docker build -t matchmind-demo .
docker run --rm -p 7860:7860 -e DEMO_FORCE_CACHE=true matchmind-demo   # no key needed
# open http://localhost:7860
```
Notes: the disk is ephemeral (state resets on restart); a free Space sleeps when idle.
