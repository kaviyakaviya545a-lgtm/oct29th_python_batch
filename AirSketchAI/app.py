
import os
import io
import re
import json
import base64
import threading

import requests
import mediapipe as mp
from PIL import Image

from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get(
    "GEMINI_MODEL", "gemini-2.5-flash"
)

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    + GEMINI_MODEL + ":generateContent"
)

mp_hands = mp.solutions.hands

# Lightweight configuration for 8 GB RAM computers
hands = mp_hands.Hands(
    static_image_mode=False,
    max_num_hands=1,
    model_complexity=0,
    min_detection_confidence=0.55,
    min_tracking_confidence=0.50
)

hand_lock = threading.Lock()


# ---------------------------------------------------------
# 3D MODEL VALIDATION
# ---------------------------------------------------------

ALLOWED_SHAPES = {
    "box", "sphere", "cylinder", "cone", "torus"
}

def validate_model(data):
    if not isinstance(data, dict):
        raise ValueError("AI response is not a JSON object.")

    shapes = data.get("shapes")

    if not isinstance(shapes, list) or not shapes:
        raise ValueError("No 3D shapes were returned.")

    if len(shapes) > 25:
        raise ValueError("Too many shapes in model.")

    valid_shapes = []

    for item in shapes:
        if not isinstance(item, dict):
            continue

        shape_type = str(item.get("type", "")).lower()

        if shape_type not in ALLOWED_SHAPES:
            continue

        position = item.get("position", [0, 0, 0])
        scale = item.get("scale", [1, 1, 1])
        rotation = item.get("rotation", [0, 0, 0])

        if not isinstance(position, list) or len(position) != 3:
            position = [0, 0, 0]

        if not isinstance(scale, list) or len(scale) != 3:
            scale = [1, 1, 1]

        if not isinstance(rotation, list) or len(rotation) != 3:
            rotation = [0, 0, 0]

        def safe_number(value, default=0, minimum=-10, maximum=10):
            try:
                number = float(value)
                if not (number == number):  # NaN
                    return default
                if abs(number) == float("inf"):
                    return default
                return max(minimum, min(maximum, number))
            except (ValueError, TypeError):
                return default

        position = [
            safe_number(v, 0, -5, 5) for v in position
        ]

        scale = [
            safe_number(v, 1, 0.05, 5) for v in scale
        ]

        rotation = [
            safe_number(v, 0, -6.28, 6.28) for v in rotation
        ]

        valid_shapes.append({
            "type": shape_type,
            "position": position,
            "scale": scale,
            "rotation": rotation
        })

    if not valid_shapes:
        raise ValueError("No supported shapes found in AI response.")

    return {
        "description": str(data.get("description", "AI generated model"))[:300],
        "shapes": valid_shapes
    }


# ---------------------------------------------------------
# IMAGE OPTIMIZATION
# ---------------------------------------------------------

def optimize_sketch(data_url):
    if not isinstance(data_url, str):
        raise ValueError("Invalid drawing image.")

    if not data_url.startswith("data:image/"):
        raise ValueError("Please submit a valid sketch image.")

    try:
        header, encoded = data_url.split(",", 1)
        raw = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        raise ValueError("Unable to read sketch image.")

    if image.width < 10 or image.height < 10:
        raise ValueError("Your drawing is too small.")

    # Resize to reduce Gemini payload and memory use
    image.thumbnail((640, 640))

    # White background with sketch preserved
    background = Image.new("RGB", image.size, "white")
    background.paste(image)

    buffer = io.BytesIO()
    background.save(buffer, format="JPEG", quality=78, optimize=True)

    return base64.b64encode(buffer.getvalue()).decode("utf-8")


# ---------------------------------------------------------
# GEMINI VISION
# ---------------------------------------------------------

def analyze_with_gemini(image_base64):
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is missing. Configure it in Windows first."
        )

    prompt = """
You are an expert sketch-to-3D geometry interpreter.

Analyze the attached hand-drawn sketch and create a simple recognizable
3D model from primitive shapes.

Return ONLY valid JSON in this exact format:

{
  "description": "Short object description",
  "shapes": [
    {
      "type": "box",
      "position": [0, 0, 0],
      "scale": [1, 1, 1],
      "rotation": [0, 0, 0]
    }
  ]
}

Allowed types:
box, sphere, cylinder, cone, torus

Rules:
- Use up to 15 shapes.
- Scale values are positive.
- Position values must be between -5 and 5.
- Scale values must be between 0.05 and 5.
- Rotation is in radians.
- Use recognizable proportions.
- Center the object near the origin.
- Do not include markdown or explanation outside JSON.
- If the drawing is unclear, create the closest simple object.
"""

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": "image/jpeg",
                            "data": image_base64
                        }
                    }
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.25,
            "maxOutputTokens": 1800,
            "responseMimeType": "application/json"
        }
    }

    headers = {
        "x-goog-api-key": GEMINI_API_KEY,
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(
            GEMINI_URL,
            headers=headers,
            json=payload,
            timeout=(10, 75)
        )

    except requests.exceptions.Timeout:
        raise RuntimeError("Gemini request timed out. Please try again.")

    except requests.exceptions.ConnectionError:
        raise RuntimeError("Network connection failed. Check your internet.")

    if response.status_code == 400:
        raise RuntimeError("Gemini rejected the request. Check model or image.")

    if response.status_code == 401:
        raise RuntimeError("Gemini API key is invalid or unauthorized.")

    if response.status_code == 403:
        raise RuntimeError("Gemini access denied. Check project and API access.")

    if response.status_code == 429:
        raise RuntimeError("Gemini quota or rate limit exceeded. Try later.")

    if response.status_code >= 500:
        raise RuntimeError("Gemini service is temporarily unavailable.")

    if not response.ok:
        raise RuntimeError(
            "Gemini API error: " + str(response.status_code)
        )

    try:
        result = response.json()
        text = result["candidates"][0]["content"]["parts"][0]["text"]
        text = text.strip()

        # Remove markdown fences if returned unexpectedly
        text = re.sub(r"^```(?:json)?", "", text.strip())
        text = re.sub(r"```$", "", text.strip())

        parsed = json.loads(text)
        return validate_model(parsed)

    except (ValueError, KeyError, IndexError, TypeError):
        raise RuntimeError(
            "Gemini returned an invalid model response. Please redraw and retry."
        )


# ---------------------------------------------------------
# ROUTES
# ---------------------------------------------------------

@app.route("/")
def home():
    return render_template_string(HTML)


@app.route("/track", methods=["POST"])
def track():
    data = request.get_json(silent=True) or {}
    frame_data = data.get("image", "")

    if not frame_data.startswith("data:image/"):
        return jsonify({"error": "Invalid camera frame"}), 400

    try:
        encoded = frame_data.split(",", 1)[1]
        raw = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(raw)).convert("RGB")
        image.thumbnail((320, 240))

        frame = mp.Image(
            image_format=mp.ImageFormat.SRGB,
            data=__import__("numpy").array(image)
        )

        # Protect MediaPipe's stateful tracking instance
        with hand_lock:
            result = hands.process(frame)

        if not result.multi_hand_landmarks:
            return jsonify({"hand": False, "drawing": False})

        landmarks = result.multi_hand_landmarks[0].landmark

        index_tip = landmarks[8]
        index_pip = landmarks[6]

        middle_tip = landmarks[12]
        middle_pip = landmarks[10]

        ring_tip = landmarks[16]
        ring_pip = landmarks[14]

        pinky_tip = landmarks[20]
        pinky_pip = landmarks[18]

        # Finger is extended when tip is above PIP
        index_up = index_tip.y < index_pip.y
        middle_down = middle_tip.y > middle_pip.y
        ring_down = ring_tip.y > ring_pip.y
        pinky_down = pinky_tip.y > pinky_pip.y

        drawing = (
            index_up and middle_down and ring_down and pinky_down
        )

        return jsonify({
            "hand": True,
            "drawing": drawing,
            "x": float(index_tip.x),
            "y": float(index_tip.y)
        })

    except Exception as e:
        return jsonify({
            "hand": False,
            "drawing": False,
            "error": str(e)
        }), 200


@app.route("/generate", methods=["POST"])
def generate():
    data = request.get_json(silent=True) or {}
    drawing = data.get("image")

    if not drawing:
        return jsonify({"error": "Draw an object before generating."}), 400

    try:
        optimized = optimize_sketch(drawing)
        model = analyze_with_gemini(optimized)
        return jsonify(model)

    except RuntimeError as e:
        return jsonify({"error": str(e)}), 500

    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except Exception:
        return jsonify({
            "error": "Unexpected error while generating the 3D model."
        }), 500


# ---------------------------------------------------------
# FRONTEND
# ---------------------------------------------------------

HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Air Sketch AI | Creative Intelligence Studio</title>

<script src="https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/three@0.160.0/examples/js/controls/OrbitControls.js"></script>

<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@400;500;600;700&display=swap');

* { box-sizing:border-box; }

:root {
  --bg:#10100e;
  --panel:#181715;
  --panel2:#1e1c19;
  --gold:#c7a56a;
  --gold2:#e3c58b;
  --white:#eeeae1;
  --muted:#87837b;
  --border:rgba(207,175,119,.18);
}

body {
  margin:0;
  background:
    radial-gradient(ellipse at 15% 0%, rgba(173,126,55,.08),transparent 40%),
    radial-gradient(ellipse at 90% 80%, rgba(173,126,55,.05),transparent 45%),
    var(--bg);
  color:var(--white);
  font-family:Inter,sans-serif;
  min-height:100vh;
}

button { font-family:inherit; cursor:pointer; }

header {
  height:76px;
  display:flex;
  justify-content:space-between;
  align-items:center;
  padding:0 5%;
  border-bottom:1px solid var(--border);
  background:rgba(17,16,14,.9);
}

.brand {
  display:flex;
  align-items:center;
  gap:13px;
}

.logo {
  width:40px;height:40px;
  border:1px solid var(--gold);
  border-radius:12px;
  display:grid;
  place-items:center;
  color:var(--gold2);
  font-family:"Space Grotesk";
  font-weight:bold;
  font-size:20px;
  box-shadow:0 0 22px rgba(199,165,106,.09);
}

.brand-name {
  font-family:"Space Grotesk";
  font-size:17px;
  letter-spacing:2px;
  font-weight:600;
}

.brand-sub {
  font-size:9px;
  color:var(--muted);
  letter-spacing:2.2px;
  margin-top:5px;
  text-transform:uppercase;
}

.header-right {
  display:flex;
  gap:20px;
  align-items:center;
  font-size:11px;
  color:var(--muted);
}

.connection {
  display:flex;align-items:center;gap:7px;
}

.dot {
  width:7px;height:7px;
  border-radius:50%;
  background:#777;
}

.dot.good { background:#bda06c;box-shadow:0 0 10px #bda06c66; }
.dot.bad { background:#8a4d3e; }

main {
  max-width:1550px;
  padding:30px 4%;
  margin:auto;
}

.hero {
  display:flex;
  justify-content:space-between;
  align-items:flex-end;
  margin-bottom:25px;
  gap:15px;
}

.eyebrow {
  font-size:10px;
  color:var(--gold);
  letter-spacing:3px;
  text-transform:uppercase;
  margin-bottom:10px;
}

h1 {
  font-family:"Space Grotesk";
  font-size:clamp(25px,3vw,36px);
  margin:0;
  font-weight:500;
  letter-spacing:-1px;
}

.hero p {
  color:var(--muted);
  font-size:12px;
  margin:10px 0 0;
  line-height:1.7;
}

.workspace {
  display:grid;
  grid-template-columns:minmax(340px, .85fr) minmax(400px,1.4fr);
  gap:18px;
}

.panel {
  background:linear-gradient(145deg,rgba(30,28,25,.97),rgba(19,18,17,.98));
  border:1px solid var(--border);
  border-radius:17px;
  overflow:hidden;
  box-shadow:0 16px 50px #0003;
}

.panel-header {
  padding:18px 20px;
  border-bottom:1px solid var(--border);
  display:flex;
  justify-content:space-between;
  align-items:center;
}

.panel-title {
  font-size:12px;
  letter-spacing:1.2px;
  text-transform:uppercase;
  font-weight:600;
}

.panel-tag {
  color:var(--gold);
  font-size:9px;
  letter-spacing:1px;
  border:1px solid var(--border);
  padding:6px 9px;
  border-radius:20px;
}

.camera-wrap {
  position:relative;
  margin:16px;
  background:#0a0908;
  border:1px solid #2d2923;
  border-radius:12px;
  overflow:hidden;
  aspect-ratio:4/3;
}

#video {
  width:100%;
  height:100%;
  object-fit:cover;
  display:none;
  transform:scaleX(-1);
}

#drawCanvas {
  position:absolute;
  inset:0;
  width:100%;
  height:100%;
  pointer-events:none;
}

.camera-placeholder {
  position:absolute;
  inset:0;
  display:flex;
  flex-direction:column;
  align-items:center;
  justify-content:center;
  gap:14px;
  background:
    radial-gradient(circle,rgba(193,155,86,.08),transparent 60%);
  text-align:center;
  padding:20px;
}

.camera-icon {
  font-size:28px;
  color:var(--gold);
  opacity:.8;
}

.camera-placeholder span {
  font-size:11px;
  color:var(--muted);
  line-height:1.7;
}

.camera-corner {
  position:absolute;
  width:20px;height:20px;
  border-color:var(--gold);
  opacity:.5;
}
.c1 {top:10px;left:10px;border-top:1px solid;border-left:1px solid;}
.c2 {top:10px;right:10px;border-top:1px solid;border-right:1px solid;}
.c3 {bottom:10px;left:10px;border-bottom:1px solid;border-left:1px solid;}
.c4 {bottom:10px;right:10px;border-bottom:1px solid;border-right:1px solid;}

.camera-label {
  position:absolute;
  left:12px;bottom:12px;
  font-size:9px;
  letter-spacing:1.5px;
  color:#e4c98d;
  background:#0008;
  padding:7px 9px;
  border-radius:5px;
}

.control-row {
  display:flex;
  gap:9px;
  padding:0 16px 14px;
}

.btn {
  padding:11px 15px;
  border-radius:9px;
  border:1px solid var(--border);
  background:#26231e;
  color:var(--white);
  font-size:11px;
  font-weight:500;
  transition:.2s;
}

.btn:hover {
  border-color:#b89456;
  background:#312a20;
  transform:translateY(-1px);
}

.btn.primary {
  background:linear-gradient(135deg,#c6a46a,#9b7948);
  color:#17130d;
  border:none;
  font-weight:700;
}

.btn.primary:hover {
  background:linear-gradient(135deg,#dfbf82,#bd9459);
}

.btn:disabled {
  opacity:.4;
  cursor:not-allowed;
  transform:none;
}

.instructions {
  margin:0 16px 16px;
  border:1px solid var(--border);
  background:#171512;
  border-radius:10px;
  padding:13px;
}

.instructions-title {
  font-size:10px;
  color:var(--gold);
  letter-spacing:1px;
  margin-bottom:9px;
}

.instructions p {
  font-size:10px;
  line-height:1.8;
  color:#a8a197;
  margin:0;
}

.statusbar {
  margin:0 16px 16px;
  padding:12px;
  border-radius:9px;
  display:flex;
  align-items:center;
  gap:9px;
  font-size:10px;
  color:#c4b89e;
  background:rgba(194,154,91,.06);
  border:1px solid rgba(194,154,91,.15);
}

.statusbar .dot { flex-shrink:0; }

.model-panel {
  min-height:570px;
  display:flex;
  flex-direction:column;
}

.model-header {
  display:flex;
  justify-content:space-between;
  align-items:center;
  flex-wrap:wrap;
  gap:10px;
}

.model-actions { display:flex; gap:8px; }

.viewport {
  flex:1;
  min-height:440px;
  margin:15px;
  position:relative;
  border-radius:12px;
  border:1px solid #302b23;
  overflow:hidden;
  background:
    radial-gradient(ellipse at 50% 40%,#28231b,#11100f 70%);
}

#threeView {
  position:absolute;
  inset:0;
}

#threeView canvas {
  width:100%;
  height:100%;
  display:block;
}

.view-empty {
  position:absolute;
  inset:0;
  display:flex;
  flex-direction:column;
  justify-content:center;
  align-items:center;
  gap:14px;
  pointer-events:none;
}

.view-empty .cube {
  font-size:40px;
  color:#b3935c;
  opacity:.6;
}

.view-empty strong {
  font-family:"Space Grotesk";
  font-size:13px;
  font-weight:500;
  letter-spacing:1px;
}

.view-empty small {
  font-size:10px;
  color:var(--muted);
}

.viewport-footer {
  position:absolute;
  bottom:12px;left:14px;right:14px;
  display:flex;
  justify-content:space-between;
  color:#8e8577;
  font-size:9px;
  letter-spacing:1px;
  pointer-events:none;
}

.model-info {
  margin:0 16px 16px;
  display:flex;
  gap:10px;
  align-items:center;
  color:var(--muted);
  font-size:10px;
}

.model-info span {
  color:var(--gold);
}

@media(max-width:1000px) {
  .workspace {grid-template-columns:1fr;}
  .model-panel {min-height:500px;}
}

@media(max-width:600px) {
  header {padding:0 18px;}
  main {padding:22px 14px;}
  .hero {display:block;}
  .header-right {gap:8px;font-size:9px;}
  .workspace {grid-template-columns:1fr;}
  .model-actions {width:100%;}
  .model-actions button {flex:1;}
  .viewport {min-height:350px;}
  .model-panel {min-height:430px;}
  .control-row button {flex:1;}
}
</style>
</head>

<body>

<header>
  <div class="brand">
    <div class="logo">A</div>
    <div>
      <div class="brand-name">AIR SKETCH AI</div>
      <div class="brand-sub">Creative Intelligence Studio</div>
    </div>
  </div>

  <div class="header-right">
    <div class="connection">
      <div id="camDot" class="dot"></div>
      <span id="camText">CAMERA OFF</span>
    </div>
    <div class="connection">
      <div id="aiDot" class="dot good"></div>
      <span>AI ENGINE</span>
    </div>
  </div>
</header>

<main>
  <div class="hero">
    <div>
      <div class="eyebrow">Spatial creation environment</div>
      <h1>Bring your imagination into 3D.</h1>
      <p>Draw naturally in the air. Let intelligence transform your sketch into geometry.</p>
    </div>
  </div>

  <div class="workspace">

    <!-- LEFT PANEL -->
    <section class="panel">
      <div class="panel-header">
        <div class="panel-title">Air drawing studio</div>
        <div class="panel-tag">LIVE TRACKING</div>
      </div>

      <div class="camera-wrap">
        <video id="video" autoplay muted playsinline></video>
        <canvas id="drawCanvas"></canvas>

        <div id="camPlaceholder" class="camera-placeholder">
          <div class="camera-icon">⌁</div>
          <strong>Camera workspace</strong>
          <span>Activate your camera to begin<br>drawing in the air</span>
        </div>

        <div class="camera-corner c1"></div>
        <div class="camera-corner c2"></div>
        <div class="camera-corner c3"></div>
        <div class="camera-corner c4"></div>
        <div class="camera-label">AIR DRAW / LIVE</div>
      </div>

      <div class="control-row">
        <button class="btn primary" id="startBtn">Start Camera</button>
        <button class="btn" id="clearBtn">Clear Canvas</button>
      </div>

      <div class="instructions">
        <div class="instructions-title">GESTURE GUIDE</div>
        <p>
          ☝ Raise your index finger and fold the other fingers to draw.<br>
          ✋ Open your hand or lower your index finger to stop drawing.<br>
          Move your hand slowly for smoother lines.
        </p>
      </div>

      <div class="statusbar">
        <div id="statusDot" class="dot"></div>
        <span id="statusText">Waiting for camera</span>
      </div>
    </section>

    <!-- RIGHT PANEL -->
    <section class="panel model-panel">
      <div class="panel-header model-header">
        <div class="panel-title">3D construction</div>
        <div class="model-actions">
          <button class="btn" id="resetViewBtn">Reset view</button>
          <button class="btn primary" id="generateBtn">Generate 3D</button>
        </div>
      </div>

      <div class="viewport">
        <div id="threeView"></div>
        <div id="viewEmpty" class="view-empty">
          <div class="cube">◇</div>
          <strong>Awaiting your sketch</strong>
          <small>Your AI-generated model will appear here</small>
        </div>
        <div class="viewport-footer">
          <span>ORBIT / DRAG</span>
          <span>ZOOM / SCROLL</span>
        </div>
      </div>

      <div class="model-info">
        <span id="modelDescription">No model generated</span>
        <span id="shapeCount"></span>
      </div>
    </section>

  </div>
</main>

<script>
const video = document.getElementById("video");
const canvas = document.getElementById("drawCanvas");
const ctx = canvas.getContext("2d", { alpha: true });
const placeholder = document.getElementById("camPlaceholder");

const startBtn = document.getElementById("startBtn");
const clearBtn = document.getElementById("clearBtn");
const generateBtn = document.getElementById("generateBtn");

const statusText = document.getElementById("statusText");
const statusDot = document.getElementById("statusDot");
const camDot = document.getElementById("camDot");
const camText = document.getElementById("camText");

let stream = null;
let tracking = false;
let trackingBusy = false;
let lastTrackTime = 0;
let previousPoint = null;
let strokes = 0;
let generationBusy = false;

function setStatus(message, good=false) {
  statusText.textContent = message;
  statusDot.className = "dot" + (good ? " good" : "");
}

function resizeCanvas() {
  const rect = canvas.getBoundingClientRect();
  const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
  canvas.width = Math.max(1, Math.floor(rect.width * ratio));
  canvas.height = Math.max(1, Math.floor(rect.height * ratio));
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
}
window.addEventListener("resize", resizeCanvas);
resizeCanvas();

async function startCamera() {
  if (stream) {
    stopCamera();
    return;
  }

  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: "user",
        width: { ideal: 640 },
        height: { ideal: 480 },
        frameRate: { ideal: 20, max: 24 }
      },
      audio: false
    });

    video.srcObject = stream;
    await video.play();

    video.style.display = "block";
    placeholder.style.display = "none";
    startBtn.textContent = "Stop Camera";

    camDot.className = "dot good";
    camText.textContent = "CAMERA ACTIVE";

    tracking = true;
    previousPoint = null;
    setStatus("Camera active — show your hand", true);

    requestAnimationFrame(trackLoop);
  } catch (err) {
    setStatus("Camera permission denied or unavailable");
    alert("Unable to access camera. Allow camera access in Chrome and try again.");
  }
}

function stopCamera() {
  tracking = false;
  previousPoint = null;

  if (stream) {
    stream.getTracks().forEach(t => t.stop());
    stream = null;
  }

  video.srcObject = null;
  video.style.display = "none";
  placeholder.style.display = "flex";

  startBtn.textContent = "Start Camera";
  camDot.className = "dot";
  camText.textContent = "CAMERA OFF";

  setStatus("Camera stopped");
}

startBtn.onclick = startCamera;

function drawLine(a, b) {
  const rect = canvas.getBoundingClientRect();

  const x1 = a.x * rect.width;
  const y1 = a.y * rect.height;
  const x2 = b.x * rect.width;
  const y2 = b.y * rect.height;

  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.lineWidth = 4;
  ctx.strokeStyle = "#e0b76e";
  ctx.shadowColor = "rgba(218,175,102,.5)";
  ctx.shadowBlur = 7;

  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();

  ctx.shadowBlur = 0;
}

function clearDrawing() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  previousPoint = null;
  strokes = 0;
  setStatus("Canvas cleared");
}
clearBtn.onclick = clearDrawing;

// Mirror coordinates to match mirrored webcam
async function trackLoop(timestamp) {
  if (!tracking) return;
  requestAnimationFrame(trackLoop);

  // Limit requests to ~8 per second
  if (timestamp - lastTrackTime < 120) return;
  if (trackingBusy || video.readyState < 2) return;

  lastTrackTime = timestamp;
  trackingBusy = true;

  try {
    const frameCanvas = document.createElement("canvas");
    frameCanvas.width = 320;
    frameCanvas.height = 240;

    const frameCtx = frameCanvas.getContext("2d", { alpha:false });
    frameCtx.drawImage(video, 0, 0, 320, 240);

    const image = frameCanvas.toDataURL("image/jpeg", 0.55);

    const response = await fetch("/track", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({image})
    });

    const data = await response.json();

    if (data.hand && data.drawing) {
      // Mirror the x position to match the mirrored video
      const point = { x: 1 - data.x, y: data.y };

      if (previousPoint) {
        drawLine(previousPoint, point);
      } else {
        strokes++;
      }

      previousPoint = point;
      setStatus("Drawing detected — move your index finger", true);
    } else {
      previousPoint = null;

      if (data.hand) setStatus("Hand detected — raise index finger", true);
      else setStatus("Show your hand to the camera");
    }
  } catch (e) {
    previousPoint = null;
  } finally {
    trackingBusy = false;
  }
}


// ---------------------------------------------------------
// THREE.JS VIEWPORT
// ---------------------------------------------------------

const host = document.getElementById("threeView");
const scene = new THREE.Scene();
scene.background = null;

const camera3D = new THREE.PerspectiveCamera(
  45, host.clientWidth / Math.max(host.clientHeight, 1), 0.1, 100
);
camera3D.position.set(6, 5, 8);

const renderer = new THREE.WebGLRenderer({
  antialias: false,
  alpha: true,
  powerPreference: "low-power"
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
renderer.setSize(host.clientWidth, host.clientHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.outputColorSpace = THREE.SRGBColorSpace;
host.appendChild(renderer.domElement);

const controls = new THREE.OrbitControls(camera3D, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;

scene.add(new THREE.AmbientLight(0xffffff, 1.1));

const keyLight = new THREE.DirectionalLight(0xffe0b0, 3);
keyLight.position.set(5, 8, 5);
keyLight.castShadow = true;
scene.add(keyLight);

const rimLight = new THREE.DirectionalLight(0xd5a45e, 1.4);
rimLight.position.set(-5, 3, -4);
scene.add(rimLight);

const fillLight = new THREE.PointLight(0xffffff, 1, 30);
fillLight.position.set(0, 4, 4);
scene.add(fillLight);

// Grid floor
const grid = new THREE.GridHelper(14, 28, 0x8e7042, 0x393229);
grid.position.y = -2.4;
scene.add(grid);

const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(200, 200),
  new THREE.ShadowMaterial({opacity:0.14})
);
floor.rotation.x = -Math.PI/2;
floor.position.y = -2.41;
floor.receiveShadow = true;
scene.add(floor);

const modelGroup = new THREE.Group();
scene.add(modelGroup);

function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera3D);
}
animate();

function resizeThree() {
  const w = host.clientWidth;
  const h = Math.max(host.clientHeight, 1);

  camera3D.aspect = w/h;
  camera3D.updateProjectionMatrix();
  renderer.setSize(w,h);
}
window.addEventListener("resize", resizeThree);

function clearModel() {
  while (modelGroup.children.length) {
    const obj = modelGroup.children.pop();
    obj.traverse(child => {
      if (child.geometry) child.geometry.dispose();
      if (child.material) {
        if (Array.isArray(child.material))
          child.material.forEach(m => m.dispose());
        else child.material.dispose();
      }
    });
  }
}

function createGeometry(shape) {
  switch(shape.type) {
    case "box":
      return new THREE.BoxGeometry(1, 1, 1);

    case "sphere":
      return new THREE.SphereGeometry(0.5, 20, 14);

    case "cylinder":
      return new THREE.CylinderGeometry(0.5, 0.5, 1, 20);

    case "cone":
      return new THREE.ConeGeometry(0.5, 1, 20);

    case "torus":
      return new THREE.TorusGeometry(0.38, 0.12, 10, 24);

    default:
      return new THREE.BoxGeometry(1,1,1);
  }
}

function constructModel(data) {
  clearModel();

  data.shapes.forEach((shape, index) => {
    const geometry = createGeometry(shape);

    const material = new THREE.MeshStandardMaterial({
      color: index % 3 === 0 ? 0xc5a36a : 0xd8d0bd,
      metalness: 0.72,
      roughness: 0.26
    });

    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(...shape.position);
    mesh.scale.set(...shape.scale);
    mesh.rotation.set(...shape.rotation);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    modelGroup.add(mesh);
  });

  document.getElementById("viewEmpty").style.display = "none";
  document.getElementById("modelDescription").textContent = data.description || "AI generated model";
  document.getElementById("shapeCount").textContent = data.shapes.length + " geometries";
}

function resetView() {
  camera3D.position.set(6,5,8);
  controls.target.set(0,0,0);
  controls.reset();
  controls.update();
}
document.getElementById("resetViewBtn").onclick = resetView;


// ---------------------------------------------------------
// GENERATE
// ---------------------------------------------------------

async function generateModel() {
  if (generationBusy) return;

  if (!stream) {
    alert("Please start your camera and draw an object first.");
    return;
  }

  if (strokes === 0) {
    alert("Your canvas is empty. Draw something before generating.");
    return;
  }

  generationBusy = true;
  generateBtn.disabled = true;
  generateBtn.textContent = "Analyzing...";

  setStatus("Capturing sketch");

  try {
    // Make a compact image on a white background
    const output = document.createElement("canvas");
    output.width = 512;
    output.height = 384;

    const octx = output.getContext("2d");
    octx.fillStyle = "#ffffff";
    octx.fillRect(0,0,512,384);

    // Drawing canvas may be HiDPI, scale it to output
    octx.drawImage(canvas, 0, 0, 512, 384);

    const image = output.toDataURL("image/jpeg",0.8);

    setStatus("Sending sketch to Gemini");

    const response = await fetch("/generate", {
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({image})
    });

    setStatus("Analyzing sketch and constructing 3D model");

    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.error || "Model generation failed.");
    }

    constructModel(data);
    setStatus("Generation completed", true);

  } catch (err) {
    setStatus("Generation failed");
    alert(err.message || "Unexpected error occurred");
  } finally {
    generationBusy = false;
    generateBtn.disabled = false;
    generateBtn.textContent = "Generate 3D";
  }
}
generateBtn.onclick = generateModel;

window.addEventListener("beforeunload", stopCamera);
</script>
</body>
</html>
"""

# ---------------------------------------------------------
# RUN
# ---------------------------------------------------------

if __name__ == "__main__":
    print("=" * 55)
    print(" AIR SKETCH AI - CREATIVE INTELLIGENCE STUDIO")
    print("=" * 55)
    print("Open Chrome at: http://127.0.0.1:5000")
    print("Press CTRL+C to stop.")
    print("=" * 55)

    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
