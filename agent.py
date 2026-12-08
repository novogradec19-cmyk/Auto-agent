"""Авто-агент: тема -> видео с Pexels -> вертикальный ролик с текстом -> папка output."""
import json, os, re, shutil, subprocess, sys, textwrap
from datetime import date
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent
OUT, WORK, VOICES = ROOT / "output", ROOT / "work", ROOT / "voices"
STATE = ROOT / "state.json"
FONTS = ["C:/Windows/Fonts/arialbd.ttf",
         "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]

def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default

def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def new_topics(old):
    """ИИ придумывает новые темы (нужен платный ключ ANTHROPIC_API_KEY)."""
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return []
    prompt = ("Придумай 7 новых тем для коротких роликов об автомобилях на русском. "
              "Только проверенные и безопасные советы. Не повторяй: "
              + "; ".join(t["title"] for t in old)
              + '. Ответь только JSON-массивом объектов с полями "title", '
                '"query" (2-3 английских слова для поиска стокового видео), '
                '"lines" (4 короткие фразы).')
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=120,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        json={"model": "claude-haiku-5-5", "max_tokens": 3000,
              "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    text = "".join(b.get("text", "") for b in r.json()["content"])
    return json.loads(re.search(r"\[.*\]", text, re.S).group(0))

def fetch_clip(query, used):
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        sys.exit("Нет PEXELS_API_KEY. Получите бесплатный ключ на pexels.com/api")
    r = requests.get("https://api.pexels.com/v1/videos/search", timeout=60,
        headers={"Authorization": key},
        params={"query": query, "orientation": "portrait", "per_page": 30})
    r.raise_for_status()
    for v in r.json()["videos"]:
        files = [f for f in v["video_files"]
                 if f.get("width") and f.get("height") and f["height"] > f["width"]]
        if v["id"] in used or not files:
            continue
        best = min(files, key=lambda f: abs(f["width"] - 1080))
        path = WORK / "clip.mp4"
        with requests.get(best["link"], stream=True, timeout=300) as d:
            d.raise_for_status()
            with open(path, "wb") as fh:
                for chunk in d.iter_content(1 << 20):
                    fh.write(chunk)
        return path, v
    sys.exit(f"Не нашлось нового видео по запросу: {query}")

def render(clip, lines, out, voice=None):
    font = next((f for f in FONTS if Path(f).exists()), None)
    if not font:
        sys.exit("Не найден шрифт: впишите путь к .ttf в список FONTS")
    shutil.copy(font, WORK / "font.ttf")
    per = 4.0
    if voice:
        info = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
            "format=duration", "-of", "csv=p=0", str(voice)], text=True)
        per = float(info) / len(lines)
    total = per * len(lines)
    chain = ["scale=1080:1920:force_original_aspect_ratio=increase",
             "crop=1080:1920", "fps=30"]
    for i, line in enumerate(lines):
        rows = textwrap.wrap(line, 22)
        for j, row in enumerate(rows):
            (WORK / f"t{i}_{j}.txt").write_text(row, encoding="utf-8")
            chain.append(
                f"drawtext=fontfile=font.ttf:textfile=t{i}_{j}.txt:expansion=none:"
                f"fontsize=64:fontcolor=white:box=1:boxcolor=black@0.65:boxborderw=18:"
                f"x=(w-text_w)/2:y={760 + j * 105}:"
                f"enable='gte(t,{i * per:.2f})*lt(t,{(i + 1) * per:.2f})'")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(clip.resolve())]
    if voice:
        cmd += ["-i", str(voice.resolve()), "-map", "0:v", "-map", "1:a", "-c:a", "aac"]
    else:
        cmd += ["-an"]
    cmd += ["-vf", ",".join(chain), "-t", f"{total:.2f}", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", str(out.resolve())]
    subprocess.run(cmd, check=True, cwd=WORK)

def send_telegram(video, caption):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    try:
        with open(video, "rb") as fh:
            ok = requests.post(f"https://api.telegram.org/bot{token}/sendVideo", timeout=300,
                data={"chat_id": chat, "caption": caption[:1000]}, files={"video": fh}).ok
    except requests.RequestException:
        ok = False  # текст ошибки не печатаем: в нём есть токен
    if not ok:
        sys.exit("Telegram не принял видео: проверьте токен, chat id и нажмите Start у бота")

def main():
    for d in (OUT, WORK, VOICES):
        d.mkdir(exist_ok=True)
    topics = load(ROOT / "topics.json", [])
    state = load(STATE, {"done": [], "used": []})
    todo = [t for t in topics if t["title"] not in state["done"]]
    if not todo:
        todo = new_topics(topics)
        if not todo:
            sys.exit("Темы закончились: добавьте новые в topics.json")
        save(ROOT / "topics.json", topics + todo)
    topic = todo[0]
    clip, info = fetch_clip(topic["query"], state["used"])
    number = len(state["done"]) + 1
    name = f"{date.today()}_{number:03d}"
    voice = next((v for ext in ("m4a", "mp3")
                  if (v := VOICES / f"{number:03d}.{ext}").exists()), None)
    render(clip, topic["lines"], OUT / f"{name}.mp4", voice)
    (OUT / f"{name}.txt").write_text(
        f"{topic['title']} #авто #машина #автосоветы\n"
        f"Видео: {info['user']['name']} / Pexels {info['url']}\n", encoding="utf-8")
    send_telegram(OUT / f"{name}.mp4", (OUT / f"{name}.txt").read_text(encoding="utf-8"))
    state["done"].append(topic["title"])
    state["used"].append(info["id"])
    save(STATE, state)
    print("Готово:", OUT / f"{name}.mp4")

if __name__ == "__main__":
    main()
