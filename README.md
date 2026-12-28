# 🚦 AIML-Based Traffic Management System

### Vadodara Smart Traffic AI — Intelligent Traffic Monitoring & Management

An AI/ML-powered traffic monitoring and management dashboard built using **Python, Flask, Flask-SocketIO, YOLOv8n, ByteTrack, OpenCV, and MongoDB**.

The system detects and tracks vehicles from camera feeds or recorded videos, analyzes traffic density, simulates adaptive traffic signals, manages emergency priority requests, and provides analytics with CSV exports.

---

## 🌐 Project Information

| Details | Information |
|---|---|
| Project Name | AIML-Based Traffic Management System |
| Project Type | AI/ML + Full Stack Web Application |
| Backend | Python, Flask |
| Frontend | HTML, CSS, JavaScript, Bootstrap 5 |
| AI Model | YOLOv8n |
| Object Tracking | ByteTrack |
| Computer Vision | OpenCV |
| Real-time Communication | Flask-SocketIO |
| Database | MongoDB |
| Database Library | PyMongo |
| Charts | Chart.js |
| Development Platform | macOS (Apple Silicon M1) |
| Monitoring Location | Vadodara, Gujarat, India |
| Application Port | 5005 |

**Application URL:** http://127.0.0.1:5005

**Health Check:** http://127.0.0.1:5005/api/health

---

## ⚠️ Important Project Scope

This project monitors traffic only within the Field of View (FOV) of the connected camera or uploaded recorded video.

- It does not provide Vadodara-wide live traffic monitoring.
- It does not directly control real public-road traffic signals.
- Adaptive traffic signals operate as a simulation.
- Emergency vehicle priority is manually simulated.
- Automatic emergency vehicle recognition through visual or siren detection is not implemented.
- Recorded video observations are clearly distinguished from live camera observations.

---

## ✨ Key Features

### 1. Operator Authentication System

A secure authentication system for authorized dashboard access.

- User Registration (Signup)
- User Login and Logout
- Forgot Password page
- Flask session-based authentication
- Werkzeug password hashing
- MongoDB user storage
- Duplicate email prevention using a unique index
- Operator role by default
- Protected dashboard routes

### 2. Smart Traffic Dashboard

A modern dark navy and cyan dashboard providing an overview of traffic monitoring activities.

Dashboard information includes:

- Active vehicles in camera frame
- Total vehicle crossings
- Cars, motorcycles, buses and trucks
- AI model status
- Processing FPS
- Traffic density
- Intersection signal simulation
- Annotated AI video feed

### 3. AI-Based Vehicle Detection

Vehicle detection using the YOLOv8n deep learning model.

Supported COCO vehicle classes:

| COCO Class ID | Vehicle |
|---|---|
| 2 | Car |
| 3 | Motorcycle |
| 5 | Bus |
| 7 | Truck |

Features:

- Real-time object detection
- Bounding box visualization
- Confidence score display
- Persistent vehicle tracking IDs
- ByteTrack-based tracking
- Virtual line crossing detection
- Duplicate-free crossing counting

### 4. Multiple Video Input Modes

The system supports three input modes.

**Mode A — Built-in Webcam**

- Uses the MacBook built-in camera.
- OpenCV VideoCapture integration.
- AVFoundation backend on macOS.
- Default camera index: 0.

**Mode B — IP / CCTV Camera**

Supports compatible network streams:

- RTSP
- RTSPS
- HTTP video streams

Camera credentials should remain protected on the backend and must not be exposed to the browser.

**Mode C — Recorded Demo Video**

Supports recorded video processing:

- MP4
- AVI
- MOV

Recorded videos are explicitly labelled:

`RECORDED VIDEO — NOT LIVE CAMERA`

### 5. Live Video Streaming

- MJPEG video streaming.
- Flask API endpoint: `/api/camera/stream`
- Background processing worker.
- OpenCV frame processing.
- Proper camera resource cleanup.

### 6. Traffic Density Analysis

Traffic density is calculated using vehicle count and bounding-box occupancy within the camera's field of view.

Supported density levels:

- LOW
- MEDIUM
- HIGH
- VERY HIGH

The system also provides congestion information based on the monitored camera area.

### 7. Adaptive Traffic Signal Simulation

Four-direction intersection signal simulation:

- North
- South
- East
- West

Features:

- Dynamic green-light timing simulation
- Vehicle-density-based signal decisions
- Fairness and anti-starvation logic
- Yellow-light transition
- All-red clearance phase
- Countdown timer
- Manual signal override
- Signal history storage

**Note:** These signals are simulated and do not control actual public-road traffic lights.

### 8. Emergency Vehicle Priority

Manual emergency priority simulation for:

- Ambulance
- Fire Brigade
- Police

Features:

- Emergency vehicle registration
- Direction selection
- Priority request management
- Emergency alert status
- Active and cleared alert history
- MongoDB persistence

### 9. MongoDB Database Integration

The application uses MongoDB with PyMongo for persistent data storage.

Database name:

`traffic_management_system`

Collections:

| Collection | Purpose |
|---|---|
| users | User authentication and profiles |
| camera_sources | Camera source configuration |
| detection_sessions | Detection session history |
| vehicles | Detected vehicle records |
| traffic_records | Traffic monitoring records |
| traffic_density | Traffic density observations |
| traffic_signals | Current signal states |
| signal_history | Signal transition history |
| emergency_alerts | Emergency priority records |
| system_settings | Application settings |

MongoDB indexes are used where required for efficient querying and data management.

### 10. Analytics & Reports

The Analytics & Reports module provides insights based on stored MongoDB records.

Features:

- Vehicle Category Breakdown
- Live Camera vs Recorded Video comparison
- Hourly Traffic Volume
- Daily Vehicle Count
- Dataset filters
- Refresh functionality
- Separate live and recorded observations

Available dataset filters:

- All Records
- Live Camera Only
- Recorded Video Only

### 11. CSV Export

Download traffic monitoring data in CSV format.

Available exports:

- Vehicles CSV
- Sessions CSV
- Density CSV

The exported reports are generated from stored application records.

---

## 🛠️ Technology Stack

| Technology | Usage |
|---|---|
| Python 3 | Main programming language |
| Flask | Backend web framework |
| Flask-SocketIO | Real-time communication |
| YOLOv8n | Vehicle detection |
| ByteTrack | Object tracking |
| OpenCV | Video processing |
| MongoDB | NoSQL database |
| PyMongo | MongoDB integration |
| HTML5 | Web page structure |
| CSS3 | Dashboard styling |
| JavaScript | Frontend functionality |
| Bootstrap 5 | Responsive UI |
| Chart.js | Analytics charts |
| Werkzeug | Password hashing and security |

---

## 💻 Installation on macOS (Apple Silicon M1)

### Prerequisites

Install or configure:

- Python 3
- Homebrew
- MongoDB Community Server
- Git
- VS Code (recommended)

### Step 1: Clone or Open the Project

If using an existing local project:

```bash
cd "$HOME/Documents/AIML Based Traffic Management System"
```

### Step 2: Create and Activate Virtual Environment

```bash
python3 -m venv .venv --system-site-packages
source .venv/bin/activate
```

### Step 3: Install Dependencies

```bash
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables

Create the environment configuration file:

```bash
cp .env.example .env
```

Configure the following settings in `.env`:

```env
HOST=127.0.0.1
PORT=5005
DEBUG=false

SECRET_KEY=your_strong_random_secret_key

MONGODB_URI=mongodb://127.0.0.1:27017/
MONGODB_DATABASE=traffic_management_system
```

**Security:**
- Use a strong random secret key.
- Never upload `.env` to GitHub.
- Never expose database credentials or passwords.

### Step 5: Start MongoDB

```bash
brew services start mongodb-community
```

Check MongoDB status:

```bash
brew services list
```

Test the MongoDB connection:

```bash
mongosh --eval "db.adminCommand('ping')"
```

### Step 6: Initialize Database

```bash
python -m database.init_db
```

The initialization process should create the required collections, indexes and default configuration documents without overwriting existing application data.

### Step 7: Verify YOLOv8n Model

Ensure the model file exists:

```text
ai/models/yolov8n.pt
```

If the model file is missing, download the official YOLOv8n weights and place them in the required model directory.

---

## ▶️ Running the Project

### Step 1: Open the Project Directory

```bash
cd "$HOME/Documents/AIML Based Traffic Management System"
```

### Step 2: Activate Virtual Environment

```bash
source .venv/bin/activate
```

### Step 3: Start the Application

```bash
python app.py
```

### Step 4: Open the Browser

Visit:

**Application:**

http://127.0.0.1:5005

**Health Check:**

http://127.0.0.1:5005/api/health

Log in using your registered operator account.

### Production with Gunicorn and Socket.IO

Install the project dependencies, including the Gunicorn version in `requirements.txt`. Configure the production environment through the deployment platform's secret and environment settings:

- Set `APP_ENV=production`.
- Provide a stable, randomly generated `SECRET_KEY` with at least 32 characters.
- Set `SESSION_COOKIE_SECURE=true` and `CSRF_ENABLED=true`.
- Set `CORS_ALLOWED_ORIGINS` to the explicit HTTPS origin(s) serving the application; do not use `*`.
- Set `MONGODB_URI` and `MONGODB_DATABASE` for the production MongoDB deployment.
- Set `PORT` to the port Gunicorn should listen on (5005 if no other port is required).

Run one Gunicorn worker because camera, signal, traffic, and Socket.IO state is held in process memory. The gthread worker uses the existing `async_mode="threading"` Socket.IO implementation and `simple-websocket` dependency. Place a TLS-terminating reverse proxy in front of Gunicorn and expose the application only through that HTTPS endpoint.

From the project directory with the virtual environment activated, start the production process with:

```bash
gunicorn --worker-class gthread --workers 1 --threads 16 --timeout 120 --graceful-timeout 30 --bind "0.0.0.0:${PORT:-5005}" wsgi:app
```

Gunicorn imports `wsgi.py` in its worker process; the WSGI module creates the Flask and Socket.IO instances once for that process and registers the app cleanup callback for process exit. Keep one worker unless the application's shared state is moved to a cross-process design.

---

## 🧪 Testing

Run the test suite from the activated virtual environment:

```bash
pytest -v
```

Tests should use an isolated test database and must not delete or modify the actual development database.

---

## 🔧 Troubleshooting

### 1. MongoDB Connection Failed

Check whether MongoDB is running:

```bash
brew services list
```

Test the database connection:

```bash
mongosh --eval "db.adminCommand('ping')"
```

### 2. Port 5005 Already in Use

Find the process:

```bash
lsof -nP -iTCP:5005 -sTCP:LISTEN
```

Stop the old application process if necessary:

```bash
kill $(lsof -ti :5005)
```

Restart the application:

```bash
python app.py
```

**Important:** The project uses port 5005. Port 5000 is intentionally avoided.

### 3. Webcam Permission Denied

On macOS:

1. Open System Settings.
2. Select Privacy & Security.
3. Open Camera.
4. Allow Terminal or VS Code to access the camera.
5. Restart the application.

### 4. AI Model Not Ready

Verify that the YOLOv8n model exists:

```bash
ls -lh ai/models/yolov8n.pt
```

Check the model path configured in `.env`, if applicable.

### 5. Low FPS on MacBook Air M1

Try these dashboard settings:

- Reduce YOLO image size to 480 or 320.
- Increase frame skip to 3 or 4.
- Close unnecessary applications.
- Use a lower-resolution video input.

### 6. Database Verification

Open MongoDB shell:

```bash
mongosh
```

Select the project database:

```javascript
use traffic_management_system
```

View available collections:

```javascript
show collections
```

Count vehicle records:

```javascript
db.vehicles.countDocuments({})
```

Count emergency alerts:

```javascript
db.emergency_alerts.countDocuments({})
```

---

## 📊 Project Highlights

- AI-powered vehicle detection using YOLOv8n.
- Persistent multi-object tracking using ByteTrack.
- Computer vision-based traffic monitoring.
- Multiple video input modes.
- Traffic density estimation.
- Four-direction adaptive signal simulation.
- Manual emergency priority management.
- Secure operator authentication.
- MongoDB-based data persistence.
- Interactive analytics dashboard.
- CSV report generation.

---

## 🔮 Future Enhancements

Potential future improvements include:

- Automatic emergency vehicle recognition.
- Advanced traffic forecasting using machine learning.
- Multiple camera monitoring.
- Improved vehicle classification.
- Cloud-based deployment.
- Advanced reporting and visualization.
- Real-world traffic sensor integration.

---

## 👨‍💻 Project Purpose

The main objective of this project is to demonstrate how Artificial Intelligence, Machine Learning, Computer Vision and Full Stack Web Development can be integrated to build an intelligent traffic monitoring and management platform.

The system demonstrates vehicle detection, object tracking, traffic density analysis, adaptive signal simulation, emergency priority management and data-driven reporting.

---

**Project:** AIML-Based Traffic Management System

**Monitoring Location:** Vadodara, Gujarat, India

**Backend:** Flask + Python

**AI/ML:** YOLOv8n + ByteTrack

**Database:** MongoDB

**Application Port:** 5005
