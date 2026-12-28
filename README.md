# AIML-Based Traffic Management System — Vadodara, Gujarat, India

A real-time AI/ML traffic monitoring dashboard, authentication system, and adaptive signal simulation platform built with **Flask**, **Flask-SocketIO**, **YOLOv8n + ByteTrack**, **OpenCV**, and **MongoDB (PyMongo)**.

- **URL:** `http://127.0.0.1:5005`
- **Health Check:** `http://127.0.0.1:5005/api/health`
- **Port:** `5005` ONLY (port `5000` is intentionally avoided and blocked)
- **Monitoring Location:** `Vadodara, Gujarat, India`
- **Database:** MongoDB (`traffic_management_system`) via `pymongo`

> **Important Scope Notice:** This system measures traffic only inside the field of view (FOV) of its connected camera (or uploaded demo video). It does **not** claim Vadodara-wide live traffic coverage, does **not** control public-road traffic lights, and does **not** perform automatic emergency-vehicle visual/siren recognition.

---

## Features

1. **Operator Authentication** (`/login`, `/signup`, `/forgot-password`, `/logout`) — Flask sessions, Werkzeug secure password hashing, duplicate email unique index, user roles (`operator` default), and protected dashboard (`/`).
2. **Dark Navy & Cyan Smart Traffic Dashboard** (Bootstrap 5 + Chart.js + SocketIO)
3. **Real YOLOv8n + ByteTrack Vehicle Detection** — COCO classes `2` (Car), `3` (Motorcycle), `5` (Bus), `7` (Truck) with persistent tracking IDs and duplicate-free virtual line crossing counts.
4. **Three Input Modes**:
   - **Mode A — Built-in MacBook Webcam** (`cv2.VideoCapture` via AVFoundation, default index `0`)
   - **Mode B — Future IP / CCTV Camera** (`rtsp://`, `rtsps://`, `http://` streams; credentials masked and never exposed to browser)
   - **Mode C — Recorded Demo Video** (MP4 / AVI / MOV upload, clearly labeled **`RECORDED VIDEO — NOT LIVE CAMERA`**)
5. **Live MJPEG Video Stream** (`GET /api/camera/stream`) with background worker thread & proper cleanup.
6. **Traffic Density Analysis** (`LOW`, `MEDIUM`, `HIGH`, `VERY HIGH`) from real vehicle count + bounding-box occupancy.
7. **4-Direction Adaptive Signal Simulation** (North / South / East / West) with fairness anti-starvation, yellow/all-red clearance, countdown timer, and manual override.
8. **Manual Emergency Priority Simulation** (Ambulance / Fire Brigade / Police) with MongoDB history.
9. **MongoDB Persistence** (`traffic_management_system`) with 10 indexed collections (`users`, `camera_sources`, `detection_sessions`, `vehicles`, `traffic_records`, `traffic_density`, `traffic_signals`, `signal_history`, `emergency_alerts`, `system_settings`).
10. **Analytics & CSV Export** strictly separating live-camera and recorded-video observations.

---

## macOS (Apple Silicon M1) Installation

### 1. Create & Activate Python Environment
```bash
cd "/Users/sahilkumarchaudhary/Documents/AIML Based Traffic Management System"
python3 -m venv .venv --system-site-packages
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Environment Variables
```bash
cp .env.example .env
```
Default MongoDB settings:
```env
HOST=127.0.0.1
PORT=5005
MONGODB_URI=mongodb://127.0.0.1:27017/
MONGODB_DATABASE=traffic_management_system
```
Set a strong random `SECRET_KEY` in `.env` and never commit `.env` to git.

### 3. Start MongoDB & Initialize Collections / Indexes
```bash
brew services start mongodb-community
python3 -m database.init_db
```
(`database/init_db.py` creates collections, indexes, and default signal/setting documents idempotently without overwriting existing data.)

### 4. Download YOLOv8n Weights (if not already present)
Ensure `ai/models/yolov8n.pt` exists:
```bash
python3 -c "from ultralytics import YOLO; YOLO('ai/models/yolov8n.pt')"
mv yolov8n.pt ai/models/yolov8n.pt
```

---

## Startup

```bash
source .venv/bin/activate
python3 app.py
```

Open in your browser:
- Login / Dashboard: `http://127.0.0.1:5005`
- Health API: `http://127.0.0.1:5005/api/health`

---

## Running Tests

Ensure local MongoDB is running (tests use an isolated temporary database `traffic_management_system_pytest_*` and drop only that test database afterward):

```bash
source .venv/bin/activate
pytest -v
```

---

## Troubleshooting (macOS M1)

- **MongoDB connection failed:**
  Verify MongoDB is running with `brew services list` and test with `mongosh --eval "db.adminCommand('ping')"`.
- **Webcam permission denied / black screen:**
  Open **System Settings → Privacy & Security → Camera** and allow your Terminal / IDE to access the camera.
- **`AI MODEL NOT READY`:**
  Verify `ai/models/yolov8n.pt` exists and `YOLO_MODEL_PATH` in `.env` points to it.
- **Low FPS on MacBook Air M1 CPU:**
  In Dashboard **Settings**, reduce **YOLO Image Size** to `480` or `320` and increase **Frame Skip** to `3` or `4`.
- **Port 5005 already in use:**
  Check with `lsof -i :5005` and stop the old process before restarting.
- **Legacy MySQL reference:**
  `database/schema.sql` is preserved untouched solely as historical reference from the pre-migration schema.
