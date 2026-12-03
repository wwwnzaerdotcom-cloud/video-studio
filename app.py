import os
import json
import time
import asyncio
import urllib.parse
import subprocess
import requests
import edge_tts
from flask import Flask, request, jsonify, render_template, send_file
from google import genai
from google.genai import types

app = Flask(__name__)

BASE_DIR = "/tmp/AI_Studio"
WORK_DIR = "/tmp/temp_workspace"
os.makedirs(BASE_DIR, exist_ok=True)
os.makedirs(WORK_DIR, exist_ok=True)

def format_srt_time(seconds):
    ms = int((seconds - int(seconds)) * 1000)
    s = int(seconds) % 60
    m = (int(seconds) // 60) % 60
    h = int(seconds) // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

async def make_tts_and_srt(text, voice, audio_path, srt_path):
    communicate = edge_tts.Communicate(text, voice)
    words = []
    with open(audio_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 10_000_000
                dur = chunk["duration"] / 10_000_000
                words.append((start, start + dur, chunk["text"]))

    with open(srt_path, "w", encoding="utf-8") as srt:
        idx = 1
        for i in range(0, len(words), 3):
            group = words[i:i+3]
            start_t = format_srt_time(group[0][0])
            end_t = format_srt_time(group[-1][1])
            line = " ".join(w[2] for w in group)
            srt.write(f"{idx}\n{start_t} --> {end_t}\n{line}\n\n")
            idx += 1

def get_duration(audio_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())

def download_image(prompt_text, save_path, seed):
    encoded_p = urllib.parse.quote(prompt_text + ", cinematic lighting, ultra detailed, 8k")
    img_url = f"https://image.pollinations.ai/prompt/{encoded_p}?width=720&height=1280&nologo=true&seed={seed}"
    headers = {"User-Agent": "Mozilla/5.0"}
    for _ in range(2):
        resp = requests.get(img_url, headers=headers, timeout=60)
        if resp.status_code == 200 and len(resp.content) > 1000:
            with open(save_path, "wb") as f:
                f.write(resp.content)
            return
        time.sleep(2)
    raise RuntimeError("فشل تحميل إحدى الصور من السيرفر المجاني، حاول مرة أخرى.")

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/video/<filename>")
def serve_video(filename):
    return send_file(os.path.join(BASE_DIR, filename), mimetype="video/mp4")

@app.route("/generate", methods=["POST"])
def generate():
    try:
        data = request.json
        api_key = data["apiKey"].strip()

        if api_key.startswith("AQ."):
            client = genai.Client(vertexai=True, api_key=api_key)
        else:
            client = genai.Client(api_key=api_key)

        prompt = f"""
        اكتب سيناريو فيديو قصير (4 مشاهد) عن الفكرة التالية: "{data['idea']}"
        اكتب التعليق الصوتي (narration) باللهجة: {data['dialect']} (بدون تشكيل معقد أو رموز).
        لكل مشهد اكتب وصفاً بصرياً دقيقاً باللغة الإنجليزية (image_prompt) لتوليد صورة سينمائية عمودية جذابة.
        أرجع النتيجة بصيغة JSON فقط بهذا الشكل:
        {{"scenes": [{{"narration": "...", "image_prompt": "..."}}]}}
        """

        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json")
        )

        raw_text = resp.text.strip().removeprefix("```json").removesuffix("```").strip()
        scenes = json.loads(raw_text)["scenes"]

        job_id = str(int(time.time()))
        clip_files = []
        for idx, sc in enumerate(scenes):
            img_path = os.path.join(WORK_DIR, f"{job_id}_img_{idx}.jpg")
            aud_path = os.path.join(WORK_DIR, f"{job_id}_aud_{idx}.mp3")
            srt_path = os.path.join(WORK_DIR, f"{job_id}_sub_{idx}.srt")
            clip_path = os.path.join(WORK_DIR, f"{job_id}_clip_{idx}.mp4")

            download_image(sc["image_prompt"], img_path, idx + 10)
            asyncio.run(make_tts_and_srt(sc["narration"], data["voice"], aud_path, srt_path))
            dur = get_duration(aud_path)
            frames = int(dur * 25) + 5

            base_vf = (
                f"scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1,"
                f"zoompan=z='min(zoom+0.0008,1.15)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=720x1280:fps=25"
            )
            sub_vf = base_vf + f",subtitles={srt_path}:force_style='FontName=Noto Sans Arabic,FontSize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Alignment=2,MarginV=120'"

            cmd_with_sub = [
                "ffmpeg", "-y", "-loop", "1", "-i", img_path, "-i", aud_path,
                "-vf", sub_vf, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-shortest", clip_path
            ]
            res_ff = subprocess.run(cmd_with_sub, capture_output=True)
            if res_ff.returncode != 0:
                cmd_no_sub = [
                    "ffmpeg", "-y", "-loop", "1", "-i", img_path, "-i", aud_path,
                    "-vf", base_vf, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2", "-shortest", clip_path
                ]
                subprocess.run(cmd_no_sub, check=True)

            clip_files.append(clip_path)

        concat_txt = os.path.join(WORK_DIR, f"{job_id}_concat.txt")
        with open(concat_txt, "w") as f:
            for c in clip_files:
                f.write(f"file '{os.path.abspath(c)}'\n")

        out_name = f"video_{job_id}.mp4"
        out_path = os.path.join(BASE_DIR, out_name)
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", out_path],
            check=True
        )

        return jsonify({"filename": out_name})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 7860))
    app.run(host="0.0.0.0", port=port)

