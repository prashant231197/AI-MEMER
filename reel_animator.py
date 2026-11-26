"""
AI Reel-to-Animation Meme Creator (reel_animator.py)
Termux (Android) & Windows Cross-Platform Compatible.
Works with:
- Pure Pillow (PIL) + FFmpeg (Termux Zero-Dependency Mode)
- Optional ONNX Runtime (Ghibli / Hayao & FacePaint) when available
- Optional Hugging Face GPU Space (akhaliq/AnimeGANv2 with user's HF_TOKEN)
- Optional OpenCV when available
"""

import os
import sys
import time
import math
import wave
import struct
import shutil
import random
import subprocess
import threading
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance, ImageOps

# Base directories
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")
OUTPUT_DIR = os.path.join(BASE_DIR, "media", "videos")
os.makedirs(MODELS_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

# -------------------------------------------------------------
# Optional Dependencies (Graceful Fallback for Termux)
# -------------------------------------------------------------
try:
    import cv2
except Exception:
    cv2 = None

try:
    import onnxruntime as ort
except Exception:
    ort = None

try:
    import numpy as np
except Exception:
    np = None

# Locate FFmpeg binary reliably across Windows and Termux (Android)
def get_ffmpeg_binary():
    # 1. Check imageio_ffmpeg
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            ff_dir = os.path.dirname(exe)
            target_exe = os.path.join(ff_dir, "ffmpeg.exe")
            if not os.path.exists(target_exe) and os.path.exists(exe):
                try:
                    shutil.copyfile(exe, target_exe)
                except Exception:
                    pass
            if ff_dir and ff_dir not in os.environ.get("PATH", ""):
                os.environ["PATH"] = ff_dir + os.pathsep + os.environ.get("PATH", "")
            return exe
    except Exception:
        pass

    # 2. Check shutil.which
    which_ff = shutil.which("ffmpeg")
    if which_ff:
        return which_ff

    # 3. Check Termux & Linux standard paths
    for p in [
        "/data/data/com.termux/files/usr/bin/ffmpeg",
        "/usr/bin/ffmpeg",
        "/usr/local/bin/ffmpeg"
    ]:
        if os.path.exists(p):
            return p

    return "ffmpeg"

FFMPEG_BIN = get_ffmpeg_binary()
FFMPEG_DIR = os.path.dirname(FFMPEG_BIN) if (FFMPEG_BIN and os.path.isabs(FFMPEG_BIN)) else None

_ONNX_SESSIONS = {}
_HF_CLIENT = None
ANIMATOR_JOBS = {}

# -------------------------------------------------------------
# Token & API Helpers
# -------------------------------------------------------------
def get_hf_token():
    token = os.environ.get("HF_TOKEN")
    if not token and os.path.exists(os.path.join(BASE_DIR, ".env")):
        with open(os.path.join(BASE_DIR, ".env"), "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("HF_TOKEN="):
                    token = line.strip().split("=", 1)[1]
                    break
    return token

def get_onnx_session(model_name="face_paint_512_v2_0.onnx"):
    global _ONNX_SESSIONS
    if ort is None:
        return None
    if model_name in _ONNX_SESSIONS:
        return _ONNX_SESSIONS[model_name]
    
    model_path = os.path.join(MODELS_DIR, model_name)
    if not os.path.exists(model_path):
        from huggingface_hub import hf_hub_download
        token = get_hf_token()
        repo = "akhaliq/AnimeGANv2-ONNX" if "face_paint" in model_name else "frankminors123/AnimeGAN_Hayao_Style_ONNX"
        model_path = hf_hub_download(repo_id=repo, filename=model_name, local_dir=MODELS_DIR, token=token)
    
    sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    _ONNX_SESSIONS[model_name] = sess
    return sess

def get_hf_client():
    global _HF_CLIENT
    if _HF_CLIENT is not None:
        return _HF_CLIENT
    try:
        from gradio_client import Client
        token = get_hf_token()
        _HF_CLIENT = Client("akhaliq/AnimeGANv2", token=token)
        return _HF_CLIENT
    except Exception as e:
        print(f"[HF Client Init Error] {e}")
        return None

# -------------------------------------------------------------
# Image Stylization Engines (Pure PIL + ONNX + HF)
# -------------------------------------------------------------
def stylize_pil_cartoon(pil_img):
    """
    Pure Python & Pillow Comic Cel-Shading.
    Runs everywhere (Termux, Android, Linux, Windows) with ZERO external binary dependencies!
    """
    img = pil_img.convert("RGB")
    
    # 1. Black Ink Outlines
    gray = img.convert("L")
    edges = gray.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.SMOOTH)
    edges_inv = ImageOps.invert(edges)
    threshold = 185
    edges_mask = edges_inv.point(lambda p: 255 if p > threshold else 0)

    # 2. Cel-shaded painted color smoothing
    smooth = img.filter(ImageFilter.MedianFilter(size=5))
    smooth = smooth.filter(ImageFilter.SMOOTH_MORE)
    smooth = smooth.filter(ImageFilter.SMOOTH_MORE)

    # 3. Vibrant Anime Saturation & Contrast
    enh_color = ImageEnhance.Color(smooth).enhance(1.4)
    enh_contrast = ImageEnhance.Contrast(enh_color).enhance(1.15)

    # 4. Composite ink outlines on smoothed colors
    cartoon = Image.composite(enh_contrast, Image.new("RGB", img.size, (15, 15, 15)), edges_mask)
    return cartoon

def stylize_image(pil_img, style="hayao"):
    """
    Dispatches to appropriate stylizer based on available packages.
    """
    # 1. Hugging Face Space (if requested and available)
    if style == "hf_animegan":
        try:
            client = get_hf_client()
            if client:
                import tempfile
                from gradio_client import handle_file
                with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
                    tmp_p = tmp.name
                pil_img.save(tmp_p)
                res = client.predict(image=handle_file(tmp_p), version="Version 2", api_name="/convert")
                if os.path.exists(tmp_p):
                    os.remove(tmp_p)
                if isinstance(res, dict) and "image_data" in res:
                    import base64, io
                    b64 = res["image_data"].split(",", 1)[1]
                    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
                elif isinstance(res, str) and os.path.exists(res):
                    return Image.open(res).convert("RGB")
        except Exception as e:
            print(f"[HF Stylize Error] {e}")

    # 2. Local ONNX (if onnxruntime & numpy available)
    if ort is not None and np is not None and style in ["hayao", "face_paint"]:
        try:
            model_file = "generator_hayao.onnx" if style == "hayao" else "face_paint_512_v2_0.onnx"
            sess = get_onnx_session(model_file)
            if sess:
                input_meta = sess.get_inputs()[0]
                shape = input_meta.shape
                tw = shape[3] if isinstance(shape[3], int) else 512
                th = shape[2] if isinstance(shape[2], int) else 512
                
                orig_size = pil_img.size
                resized = pil_img.resize((tw, th), Image.Resampling.LANCZOS)
                arr = np.array(resized).astype(np.float32)
                norm = (arr / 127.5) - 1.0
                inp = np.transpose(norm, (2, 0, 1))[np.newaxis, ...]
                out = sess.run(None, {input_meta.name: inp})[0]
                out_img = ((out[0].transpose(1, 2, 0) + 1.0) * 127.5).clip(0, 255).astype(np.uint8)
                return Image.fromarray(out_img).resize(orig_size, Image.Resampling.LANCZOS)
        except Exception as e:
            print(f"[ONNX Stylize Error] {e}")

    # 3. Default Universal Pure PIL Cartoonizer
    return stylize_pil_cartoon(pil_img)

# -------------------------------------------------------------
# Font & Visual Element Helpers (Pure Pillow)
# -------------------------------------------------------------
def get_font(size=36, emoji=False):
    # Try Windows emoji font
    if emoji and os.path.exists("C:\\Windows\\Fonts\\seguiemj.ttf"):
        try:
            return ImageFont.truetype("C:\\Windows\\Fonts\\seguiemj.ttf", size)
        except Exception:
            pass
    # Try common system fonts
    for p in [
        "C:\\Windows\\Fonts\\arialbd.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
        "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/system/fonts/Roboto-Bold.ttf",
        "/system/fonts/DroidSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    ]:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()

def draw_pil_speed_lines(canvas, seed=0):
    w, h = canvas.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    
    cx, cy = w // 2, h // 2
    r_min = int(min(w, h) * 0.28)
    r_max = int(max(w, h) * 0.95)
    rng = random.Random(seed)
    
    for _ in range(45):
        angle = rng.uniform(0, 2 * math.pi)
        line_w = rng.randint(2, 5)
        alpha = rng.randint(70, 160)
        x1 = int(cx + r_min * math.cos(angle))
        y1 = int(cy + r_min * math.sin(angle))
        x2 = int(cx + r_max * math.cos(angle))
        y2 = int(cy + r_max * math.sin(angle))
        draw.line([(x1, y1), (x2, y2)], fill=(255, 255, 255, alpha), width=line_w)
        
    return Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")

def render_vertical_frame(content_img, title="BIHARI AURA 💀🔥", subtitle="Wait For The Real Ending! 😂💸", tag="ANIMATED PREQUEL", badge="STORY PREQUEL 📖"):
    canvas = Image.new("RGB", (1080, 1920), (14, 12, 24))
    draw = ImageDraw.Draw(canvas)
    
    font_tag = get_font(size=30, emoji=True)
    font_title = get_font(size=54, emoji=True)
    font_sub = get_font(size=38, emoji=True)
    font_badge = get_font(size=32, emoji=True)
    
    # 1. Top live tag
    draw.rounded_rectangle([45, 50, 280, 105], radius=15, fill=(230, 20, 50))
    draw.text((65, 62), f"● {tag}", fill=(255, 255, 255), font=font_tag)
    
    # 2. Top yellow meme banner
    draw.rounded_rectangle([35, 125, 1045, 225], radius=18, fill=(255, 215, 0), outline=(255, 255, 255), width=3)
    bbox_t = draw.textbbox((0, 0), title, font=font_title)
    tw = bbox_t[2] - bbox_t[0]
    draw.text(((1080 - tw) // 2, 145), title, fill=(15, 15, 15), font=font_title)
    
    # 3. Middle video placement
    cw, ch = content_img.size
    scale = min(1000 / cw, 1420 / ch)
    nw, nh = int(cw * scale), int(ch * scale)
    scaled_content = content_img.resize((nw, nh), Image.Resampling.LANCZOS)
    
    x = (1080 - nw) // 2
    y = 245 + (1420 - nh) // 2
    
    # Video border card
    draw.rounded_rectangle([x - 6, y - 6, x + nw + 6, y + nh + 6], radius=18, fill=(30, 30, 45), outline=(255, 215, 0), width=4)
    canvas.paste(scaled_content, (x, y))
    
    # Refresh draw after paste
    draw = ImageDraw.Draw(canvas)
    
    # 4. Comic Badge (on top of video)
    if badge:
        bbox_b = draw.textbbox((0, 0), badge, font=font_badge)
        bw = bbox_b[2] - bbox_b[0]
        bh = bbox_b[3] - bbox_b[1]
        bx, by = x + 25, y + 25
        draw.rounded_rectangle([bx, by, bx + bw + 30, by + bh + 20], radius=12, fill=(255, 220, 0), outline=(220, 20, 60), width=3)
        draw.text((bx + 15, by + 10), badge, fill=(15, 15, 15), font=font_badge)
        
    # 5. Bottom subtitle
    draw.rounded_rectangle([50, 1710, 1030, 1820], radius=20, fill=(25, 25, 40), outline=(0, 220, 255), width=3)
    bbox_s = draw.textbbox((0, 0), subtitle, font=font_sub)
    sw = bbox_s[2] - bbox_s[0]
    draw.text(((1080 - sw) // 2, 1740), subtitle, fill=(255, 255, 255), font=font_sub)
    
    # 6. Viral watermark
    draw.text((410, 1850), "🔥 #ViralReel #AIAnimation", fill=(160, 160, 180), font=font_tag)
    
    return canvas

def create_overlay_template(title="BIHARI AURA DAY BY DAY 💀🔥", subtitle="Wait For The Real Ending! 😂💸", tag="REAL REEL"):
    """
    Creates 1080x1920 PNG with transparent cutout for the real video.
    """
    overlay = Image.new("RGBA", (1080, 1920), (14, 12, 24, 255))
    draw = ImageDraw.Draw(overlay)
    
    font_tag = get_font(size=30, emoji=True)
    font_title = get_font(size=54, emoji=True)
    font_sub = get_font(size=38, emoji=True)
    
    # Cutout transparent window for video
    window = [40, 245, 1040, 1680]
    draw.rounded_rectangle(window, radius=18, fill=(0, 0, 0, 0), outline=(255, 215, 0, 255), width=4)
    
    # Top banner
    draw.rounded_rectangle([45, 50, 280, 105], radius=15, fill=(230, 20, 50, 255))
    draw.text((65, 62), f"● {tag}", fill=(255, 255, 255, 255), font=font_tag)
    draw.rounded_rectangle([35, 125, 1045, 225], radius=18, fill=(255, 215, 0, 255), outline=(255, 255, 255, 255), width=3)
    bbox_t = draw.textbbox((0, 0), title, font=font_title)
    tw = bbox_t[2] - bbox_t[0]
    draw.text(((1080 - tw) // 2, 145), title, fill=(15, 15, 15, 255), font=font_title)
    
    # Bottom banner
    draw.rounded_rectangle([50, 1710, 1030, 1820], radius=20, fill=(25, 25, 40, 255), outline=(0, 220, 255, 255), width=3)
    bbox_s = draw.textbbox((0, 0), subtitle, font=font_sub)
    sw = bbox_s[2] - bbox_s[0]
    draw.text(((1080 - sw) // 2, 1740), subtitle, fill=(255, 255, 255, 255), font=font_sub)
    draw.text((410, 1850), "🔥 #ViralReel #AIAnimation", fill=(160, 160, 180, 255), font=font_tag)
    
    return overlay

# -------------------------------------------------------------
# Pure Audio Synthesis (Standard Library)
# -------------------------------------------------------------
def create_cinematic_boom(duration=1.8, sample_rate=44100):
    boom_path = os.path.join(MODELS_DIR, "cinematic_boom.wav")
    if os.path.exists(boom_path) and os.path.getsize(boom_path) > 1000:
        return boom_path
        
    n_samples = int(sample_rate * duration)
    frames = bytearray()
    phase = 0.0
    for i in range(n_samples):
        t = i / sample_rate
        f = 35.0 + 145.0 * math.exp(-4.0 * t)
        phase += 2.0 * math.pi * f / sample_rate
        sine = math.sin(phase)
        env = math.exp(-2.2 * t)
        noise = (random.random() * 2.0 - 1.0) * 0.12 * math.exp(-7.0 * t)
        val = (sine * env + noise) * 0.85
        int16 = int(max(-32768, min(32767, val * 32767)))
        frames.extend(struct.pack("<h", int16))

    with wave.open(boom_path, "w") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(frames)
    return boom_path

# -------------------------------------------------------------
# Video Info & Download Helpers
# -------------------------------------------------------------
def download_reel(url, out_dir=None):
    import yt_dlp
    if not out_dir:
        out_dir = OUTPUT_DIR
    out_tmpl = os.path.join(out_dir, "reel_dl_%(id)s.%(ext)s")
    
    ydl_opts = {
        "format": "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best",
        "outtmpl": out_tmpl,
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
    }
    if FFMPEG_DIR and os.path.exists(FFMPEG_DIR):
        ydl_opts["ffmpeg_location"] = FFMPEG_DIR
        
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filename = ydl.prepare_filename(info)
        base, _ = os.path.splitext(filename)
        mp4_path = base + ".mp4"
        if os.path.exists(mp4_path):
            return mp4_path
        return filename

def get_video_duration(video_path):
    try:
        cmd = [FFMPEG_BIN, "-i", video_path]
        res = subprocess.run(cmd, stderr=subprocess.PIPE, text=True, errors="ignore")
        import re
        m = re.search(r"Duration:\s*(\d+):(\d+):([\d\.]+)", res.stderr)
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 10.0

# -------------------------------------------------------------
# Core Universal Animation Pipeline (Pure PIL + FFmpeg)
# -------------------------------------------------------------
def generate_animated_meme_reel(
    input_video_path,
    output_path=None,
    title="BIHARI AURA DAY BY DAY 💀🔥",
    subtitle="Wait For The Real Ending! 😂💸",
    style="hayao",
    mode="prequel_reveal",
    anime_duration=4.5,
    progress_callback=None
):
    if not output_path:
        filename = f"anime_meme_{int(time.time())}.mp4"
        output_path = os.path.join(OUTPUT_DIR, filename)
        
    temp_dir = os.path.join(MODELS_DIR, f"temp_{int(time.time())}_{random.randint(100, 999)}")
    os.makedirs(temp_dir, exist_ok=True)
    
    try:
        dur = get_video_duration(input_video_path)
        print(f"[Animator] Processing video duration: {dur:.2f}s, Style: {style}, Mode: {mode}")
        if progress_callback:
            progress_callback(10, "Extracting audio and video keyframes...")
            
        # 1. Extract audio
        audio_extracted = os.path.join(temp_dir, "orig_audio.aac")
        subprocess.run([FFMPEG_BIN, "-y", "-i", input_video_path, "-vn", "-acodec", "copy", audio_extracted], stderr=subprocess.DEVNULL)
        has_audio = os.path.exists(audio_extracted) and os.path.getsize(audio_extracted) > 500

        # 2. Extract keyframes for the anime prequel
        sample_times = [
            max(0.5, dur * 0.15),
            max(1.0, dur * 0.45),
            max(1.5, dur * 0.75)
        ]
        
        keyframes = []
        for i, st in enumerate(sample_times):
            kf_path = os.path.join(temp_dir, f"kf_{i}.jpg")
            subprocess.run([FFMPEG_BIN, "-y", "-ss", f"{st:.2f}", "-i", input_video_path, "-vframes", "1", "-q:v", "2", kf_path], stderr=subprocess.DEVNULL)
            if os.path.exists(kf_path) and os.path.getsize(kf_path) > 500:
                keyframes.append(Image.open(kf_path).convert("RGB"))
                
        if not keyframes:
            # Fallback extract at 0s
            kf_path = os.path.join(temp_dir, "kf_fallback.jpg")
            subprocess.run([FFMPEG_BIN, "-y", "-ss", "0", "-i", input_video_path, "-vframes", "1", "-q:v", "2", kf_path], stderr=subprocess.DEVNULL)
            if os.path.exists(kf_path):
                keyframes.append(Image.open(kf_path).convert("RGB"))
            else:
                keyframes.append(Image.new("RGB", (720, 1280), (40, 40, 60)))
                
        if progress_callback:
            progress_callback(30, "Stylizing keyframes into anime comic art...")
            
        # 3. Stylize keyframes
        stylized_shots = []
        for img in keyframes:
            stylized = stylize_image(img, style=style)
            stylized_shots.append(stylized)
            
        if progress_callback:
            progress_callback(50, "Generating animated prequel & speed lines...")
            
        # 4. Render 1080x1920 framed anime images with speed lines & badges
        badges = ["STORY PREQUEL 📖", "WAIT FOR IT... 💀", "REAL MOMENT NEXT 💥"]
        shot_paths = []
        for idx, shot in enumerate(stylized_shots):
            framed = render_vertical_frame(
                shot,
                title=title,
                subtitle="Wait For The Ending! 😂🔥",
                tag="ANIMATED PREQUEL",
                badge=badges[idx % len(badges)]
            )
            speed_lined = draw_pil_speed_lines(framed, seed=idx * 17)
            shot_file = os.path.join(temp_dir, f"shot_{idx}.jpg")
            speed_lined.save(shot_file, quality=92)
            shot_paths.append(shot_file)
            
        # 5. Create Intro Video with FFmpeg (Audio: Cinematic Boom)
        cinematic_boom = create_cinematic_boom()
        intro_mp4 = os.path.join(temp_dir, "intro.mp4")
        shot_dur = anime_duration / len(shot_paths)
        
        ffmpeg_inputs = []
        filter_inputs = []
        for idx, sp in enumerate(shot_paths):
            ffmpeg_inputs.extend(["-loop", "1", "-t", f"{shot_dur:.2f}", "-i", sp])
            filter_inputs.append(f"[{idx}:v]")
            
        filter_complex_intro = f"{''.join(filter_inputs)}concat=n={len(shot_paths)}:v=1:a=0,fps=30,format=yuv420p[vout]"
        boom_idx = len(shot_paths)
        cmd_intro = [FFMPEG_BIN, "-y"] + ffmpeg_inputs + [
            "-i", cinematic_boom,
            "-filter_complex", filter_complex_intro,
            "-map", "[vout]",
            "-map", f"{boom_idx}:a",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-ac", "2",
            "-ar", "44100",
            "-c:a", "aac",
            "-shortest",
            intro_mp4
        ]
        subprocess.run(cmd_intro, check=True, stderr=subprocess.DEVNULL)
        
        if progress_callback:
            progress_callback(70, "Framing original reel into 9:16 viral template...")
            
        # 6. Frame the Real Video inside 9:16 template
        overlay_banner = create_overlay_template(title=title, subtitle=subtitle, tag="REAL REEL")
        overlay_path = os.path.join(temp_dir, "overlay.png")
        overlay_banner.save(overlay_path)
        
        real_framed_mp4 = os.path.join(temp_dir, "real_framed.mp4")
        real_filter = (
            "[0:v]scale=1000:1435:force_original_aspect_ratio=decrease,pad=1080:1920:(1080-iw)/2:245+(1435-ih)/2:color=0x0e0c18[bg_vid];"
            "[bg_vid][1:v]overlay=0:0:format=auto,fps=30,format=yuv420p[vout]"
        )
        
        if has_audio:
            cmd_real = [
                FFMPEG_BIN, "-y",
                "-i", input_video_path,
                "-i", overlay_path,
                "-filter_complex", real_filter,
                "-map", "[vout]",
                "-map", "0:a",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-ac", "2",
                "-ar", "44100",
                "-c:a", "aac",
                real_framed_mp4
            ]
        else:
            cmd_real = [
                FFMPEG_BIN, "-y",
                "-i", input_video_path,
                "-i", overlay_path,
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                "-filter_complex", real_filter,
                "-map", "[vout]",
                "-map", "2:a",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-ac", "2",
                "-ar", "44100",
                "-c:a", "aac",
                "-shortest",
                real_framed_mp4
            ]
        subprocess.run(cmd_real, check=True, stderr=subprocess.DEVNULL)
        
        if progress_callback:
            progress_callback(85, "Mastering audio & beat drop transition...")
            
        # 7. Merge Intro + Real Footage seamlessly (setsar=1 ensures identical SAR match)
        cmd_final = [
            FFMPEG_BIN, "-y",
            "-i", intro_mp4,
            "-i", real_framed_mp4,
            "-filter_complex", "[0:v]setsar=1[v0];[1:v]setsar=1[v1];[v0][0:a][v1][1:a]concat=n=2:v=1:a=1[v_cat][aout];[v_cat]fps=30,format=yuv420p[vout]",
            "-map", "[vout]",
            "-map", "[aout]",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "22",
            "-c:a", "aac",
            "-b:a", "192k",
            output_path
        ]
        res = subprocess.run(cmd_final, capture_output=True, text=True)
        if res.returncode != 0:
            print(f"[FFmpeg Concat Simple Fallback] {res.stderr[:200]}")
            subprocess.run([
                FFMPEG_BIN, "-y",
                "-i", intro_mp4,
                "-i", real_framed_mp4,
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[vout]",
                "-map", "[vout]",
                "-c:v", "libx264",
                output_path
            ], stderr=subprocess.DEVNULL)
            
        if progress_callback:
            progress_callback(100, "Done! Video rendered successfully.")
            
        print(f"[Animator] Complete! Output saved to: {output_path}")
        return output_path
        
    finally:
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass

# -------------------------------------------------------------
# Async Worker
# -------------------------------------------------------------
def start_async_animation_job(job_id, payload):
    def _worker():
        try:
            ANIMATOR_JOBS[job_id] = {
                "status": "processing",
                "progress": 5,
                "step": "Starting reel animation...",
                "error": None,
                "filename": None,
                "videoUrl": None
            }
            
            def _cb(pct, msg):
                ANIMATOR_JOBS[job_id]["progress"] = pct
                ANIMATOR_JOBS[job_id]["step"] = msg
                
            url = payload.get("url", "").strip()
            video_name = payload.get("video_name", "").strip()
            title = payload.get("title", "VIRAL AURA REEL 💀🔥").strip()
            subtitle = payload.get("subtitle", "Wait For The Real Ending! 😂💸").strip()
            style = payload.get("style", "hayao")
            mode = payload.get("mode", "prequel_reveal")
            anime_duration = float(payload.get("anime_duration", 4.5))
            
            input_path = None
            if url:
                _cb(12, "Downloading video from URL...")
                input_path = download_reel(url)
            elif video_name:
                cand = os.path.join(OUTPUT_DIR, video_name)
                cand2 = os.path.join(MODELS_DIR, video_name)
                cand3 = os.path.join(BASE_DIR, video_name)
                for c in [cand, cand2, cand3]:
                    if os.path.exists(c):
                        input_path = c
                        break
            elif "video_base64" in payload:
                _cb(15, "Decoding uploaded video...")
                import base64
                data = payload["video_base64"]
                if "," in data:
                    data = data.split(",", 1)[1]
                input_path = os.path.join(OUTPUT_DIR, f"upload_{job_id}.mp4")
                with open(input_path, "wb") as f:
                    f.write(base64.b64decode(data))
                    
            if not input_path or not os.path.exists(input_path):
                raise ValueError("Could not find or download input video file.")
                
            out_filename = f"anime_reel_{job_id}.mp4"
            out_filepath = os.path.join(OUTPUT_DIR, out_filename)
            
            generate_animated_meme_reel(
                input_video_path=input_path,
                output_path=out_filepath,
                title=title,
                subtitle=subtitle,
                style=style,
                mode=mode,
                anime_duration=anime_duration,
                progress_callback=_cb
            )
            
            ANIMATOR_JOBS[job_id] = {
                "status": "completed",
                "progress": 100,
                "step": "Complete!",
                "filename": out_filename,
                "videoUrl": f"/api/serve-video?name={out_filename}",
                "error": None
            }
        except Exception as e:
            print(f"[Async Job {job_id} Error] {e}")
            import traceback
            traceback.print_exc()
            ANIMATOR_JOBS[job_id] = {
                "status": "failed",
                "progress": 0,
                "step": "Failed",
                "error": str(e)
            }
            
    th = threading.Thread(target=_worker, daemon=True)
    th.start()
