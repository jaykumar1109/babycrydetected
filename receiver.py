import socket
import numpy as np
import threading
from flask import Flask, render_template_string, jsonify, send_from_directory, request
import time
import os
import csv
import wave
from datetime import datetime
import requests
import json
import base64

# --- AUDIO & NETWORK CONFIGURATION ---
UDP_IP = "0.0.0.0"
UDP_PORT = 50005
SAMPLE_RATE = 16000
CHANNELS = 1

# --- API CONFIGURATION ---
# This is the URL where your cry analyzer API is running
# If it's a local HTML file, you might need to serve it or use a different approach
CRY_ANALYZER_API = "http://localhost:5001/api/analyze"  # Update this to your API endpoint
# OR if it's a file-based analyzer, we'll embed it directly

# --- AUTOMATED GLOBAL CONTROLS ---
recording_buffer = []
countdown_timer = 10
start_time = time.time()
current_block_id = 1
last_uploaded_status = "Waiting for first 10s block..."
ai_detection_result = "Analyzing..."
is_recording = False
manual_analysis_result = None

LOGS_DIR = "audio_logs"
CSV_FILE_PATH = "audio_log.csv"
MANUAL_LOGS_DIR = "manual_analysis"
UPLOAD_FOLDER = "uploads"

if not os.path.exists(LOGS_DIR):
    os.makedirs(LOGS_DIR)

if not os.path.exists(MANUAL_LOGS_DIR):
    os.makedirs(MANUAL_LOGS_DIR)

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

if not os.path.exists(CSV_FILE_PATH):
    with open(CSV_FILE_PATH, mode='w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(["Block ID", "Timestamp", "Duration (s)", "AI Analysis", "Audio File Path", "Cloud Status", "Type"])

app = Flask(__name__)

# --- CRY ANALYZER API INTEGRATION ---
def analyze_audio_with_api(file_path):
    """Send audio file to cry analyzer API for analysis"""
    try:
        # Read the audio file
        with open(file_path, 'rb') as f:
            audio_data = f.read()
        
        # Convert to base64 for JSON transmission
        audio_base64 = base64.b64encode(audio_data).decode('utf-8')
        
        # Prepare the request
        payload = {
            'audio_data': audio_base64,
            'filename': os.path.basename(file_path)
        }
        
        # Try to send to the API
        try:
            response = requests.post(
                CRY_ANALYZER_API,
                json=payload,
                timeout=10
            )
            if response.status_code == 200:
                result = response.json()
                return result.get('analysis', 'Analysis failed')
            else:
                print(f"API returned status {response.status_code}")
                # Fallback to basic analysis
                return analyze_audio_basic(file_path)
        except requests.exceptions.RequestException as e:
            print(f"API request failed: {e}")
            # Fallback to basic analysis
            return analyze_audio_basic(file_path)
            
    except Exception as e:
        print(f"Error in API analysis: {e}")
        return "Analysis Error"

def analyze_audio_basic(file_path):
    """Basic fallback analysis if API is not available"""
    try:
        import librosa
        y, sr = librosa.load(file_path, sr=SAMPLE_RATE)
        
        if len(y) == 0 or np.max(np.abs(y)) < 0.01:
            return "Silence / Ambient Noise"
            
        pitches, magnitudes = librosa.piptrack(y=y, sr=sr)
        sample_pitches = []
        for t in range(pitches.shape[1]):
            index = magnitudes[:, t].argmax()
            pitch = pitches[index, t]
            if pitch > 0:
                sample_pitches.append(pitch)
                
        if not sample_pitches:
            return "Normal Voice / Speech"
            
        avg_pitch = np.mean(sample_pitches)
        
        if 350 <= avg_pitch <= 650:
            return "🚨 BABY CRYING DETECTED"
        else:
            return "Normal Voice / Speech"
            
    except Exception as e:
        print(f"Basic analysis failed: {e}")
        return "Analysis Error"

# --- BACKGROUND FILE WRITER, AI ENGINE & CLOUD ---
def process_and_log_payload(audio_samples, block_num):
    global last_uploaded_status, ai_detection_result
    
    timestamp_str = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    wav_filename = f"{LOGS_DIR}/block_{block_num}_{timestamp_str}.wav"
    
    last_uploaded_status = f"💾 Saving & running AI analysis on Block #{block_num}..."
    
    audio_np = np.array(audio_samples, dtype=np.int16)
    
    # Save the WAV file locally
    try:
        with wave.open(wav_filename, 'wb') as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(audio_np.tobytes())
    except Exception as e:
        print(f"WAV Save Error: {e}")

    # Run the 10-second block through the AI analysis API
    ai_result = analyze_audio_with_api(wav_filename)
    ai_detection_result = ai_result
    print(f"\n[AI CLASSIFICATION] Block #{block_num} classified as: {ai_result}")

    # Append results directly into the CSV log columns
    try:
        with open(CSV_FILE_PATH, mode='a', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([block_num, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), 10.0, ai_result, wav_filename, "Synced", "Auto"])
    except Exception as e:
        print(f"CSV Logging Error: {e}")

    last_uploaded_status = f"🎉 Block #{block_num} Uploaded. AI Result: {ai_result}"

# --- UDP NETWORK RECEIVER LOOP ---
def udp_receiver_loop():
    global recording_buffer, countdown_timer, start_time, current_block_id, is_recording
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((UDP_IP, UDP_PORT))
    sock.settimeout(0.1)
    
    while True:
        if not is_recording:
            time.sleep(0.1)
            continue
            
        elapsed = time.time() - start_time
        countdown_timer = max(0, 10 - int(elapsed))
        
        if elapsed >= 10.0:
            if len(recording_buffer) > 0:
                upload_thread = threading.Thread(target=process_and_log_payload, args=(list(recording_buffer), current_block_id))
                upload_thread.start()
                current_block_id += 1
            
            recording_buffer.clear()
            start_time = time.time()
            countdown_timer = 10
            continue
            
        try:
            data, addr = sock.recvfrom(2048)
            if data:
                audio_data = np.frombuffer(data, dtype=np.int16)
                recording_buffer.extend(audio_data.tolist())
        except socket.timeout:
            pass

# --- VISUAL WEB DASHBOARD WITH CONTROLS ---
HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>ESP32 AI Baby Cry Monitor</title>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { 
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }
        .main-container { 
            max-width: 1200px; 
            margin: 0 auto;
        }
        .header {
            text-align: center;
            color: white;
            padding: 20px 0;
        }
        .header h1 {
            font-size: 2.5rem;
            margin-bottom: 10px;
            text-shadow: 2px 2px 4px rgba(0,0,0,0.3);
        }
        .header p {
            font-size: 1.1rem;
            opacity: 0.9;
        }
        .grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
            margin-top: 20px;
        }
        .card {
            background: white;
            border-radius: 15px;
            padding: 25px;
            box-shadow: 0 10px 30px rgba(0,0,0,0.2);
            transition: transform 0.3s ease;
        }
        .card:hover {
            transform: translateY(-5px);
        }
        .card-full {
            grid-column: 1 / -1;
        }
        .card h2 {
            color: #333;
            margin-bottom: 15px;
            font-size: 1.3rem;
            border-bottom: 2px solid #667eea;
            padding-bottom: 10px;
        }
        .status-indicator {
            display: flex;
            align-items: center;
            gap: 15px;
            margin: 15px 0;
        }
        .led {
            width: 20px;
            height: 20px;
            border-radius: 50%;
            display: inline-block;
        }
        .led.green { background: #2ecc71; box-shadow: 0 0 10px #2ecc71; }
        .led.red { background: #e74c3c; box-shadow: 0 0 10px #e74c3c; }
        .led.yellow { background: #f1c40f; box-shadow: 0 0 10px #f1c40f; }
        .led.gray { background: #95a5a6; box-shadow: 0 0 10px #95a5a6; }
        
        .timer {
            font-size: 72px;
            font-weight: bold;
            text-align: center;
            color: #2c3e50;
            margin: 10px 0;
        }
        .ai-result {
            font-size: 28px;
            font-weight: bold;
            text-align: center;
            padding: 20px;
            border-radius: 10px;
            margin: 15px 0;
            background: #f8f9fa;
        }
        .ai-result.crying { color: #e74c3c; background: #fde8e8; }
        .ai-result.normal { color: #2ecc71; background: #e8f8f0; }
        .ai-result.analyzing { color: #f39c12; background: #fef9e7; }
        
        .btn-group {
            display: flex;
            gap: 15px;
            margin: 20px 0;
            flex-wrap: wrap;
        }
        .btn {
            padding: 12px 30px;
            border: none;
            border-radius: 8px;
            font-size: 1rem;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.3s ease;
            flex: 1;
            min-width: 120px;
        }
        .btn-start {
            background: #2ecc71;
            color: white;
        }
        .btn-start:hover { background: #27ae60; transform: scale(1.05); }
        .btn-start:disabled {
            background: #95a5a6;
            cursor: not-allowed;
            transform: none;
        }
        .btn-stop {
            background: #e74c3c;
            color: white;
        }
        .btn-stop:hover { background: #c0392b; transform: scale(1.05); }
        .btn-stop:disabled {
            background: #95a5a6;
            cursor: not-allowed;
            transform: none;
        }
        .btn-analyze {
            background: #3498db;
            color: white;
        }
        .btn-analyze:hover { background: #2980b9; transform: scale(1.05); }
        .btn-analyze:disabled {
            background: #95a5a6;
            cursor: not-allowed;
            transform: none;
        }
        .btn-download {
            background: #9b59b6;
            color: white;
        }
        .btn-download:hover { background: #8e44ad; transform: scale(1.05); }
        
        .file-upload-area {
            border: 2px dashed #bdc3c7;
            border-radius: 10px;
            padding: 20px;
            text-align: center;
            margin: 15px 0;
            transition: all 0.3s ease;
        }
        .file-upload-area:hover {
            border-color: #3498db;
            background: #f7f9fc;
        }
        .file-upload-area input[type="file"] {
            display: none;
        }
        .file-upload-label {
            display: inline-block;
            padding: 10px 20px;
            background: #3498db;
            color: white;
            border-radius: 5px;
            cursor: pointer;
            transition: all 0.3s ease;
        }
        .file-upload-label:hover {
            background: #2980b9;
        }
        
        .log-list {
            max-height: 400px;
            overflow-y: auto;
            margin-top: 15px;
        }
        .log-entry {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 12px;
            border-bottom: 1px solid #ecf0f1;
            transition: background 0.2s ease;
        }
        .log-entry:hover {
            background: #f8f9fa;
        }
        .log-entry .info {
            flex: 1;
        }
        .log-entry .info strong {
            display: block;
            color: #2c3e50;
        }
        .log-entry .info small {
            color: #7f8c8d;
        }
        .log-entry .actions {
            display: flex;
            gap: 10px;
            align-items: center;
        }
        .log-entry .badge {
            padding: 4px 12px;
            border-radius: 20px;
            font-size: 0.8rem;
            font-weight: 600;
        }
        .badge.crying { background: #e74c3c; color: white; }
        .badge.normal { background: #2ecc71; color: white; }
        .badge.silence { background: #95a5a6; color: white; }
        .badge.auto { background: #3498db; color: white; }
        .badge.manual { background: #9b59b6; color: white; }
        
        audio {
            height: 35px;
            width: 150px;
        }
        
        .manual-result-box {
            background: #f8f9fa;
            border-radius: 10px;
            padding: 15px;
            margin: 15px 0;
            text-align: center;
        }
        
        @media (max-width: 768px) {
            .grid {
                grid-template-columns: 1fr;
            }
            .header h1 {
                font-size: 1.8rem;
            }
            .timer {
                font-size: 48px;
            }
            .ai-result {
                font-size: 20px;
            }
            .btn {
                min-width: 100px;
                padding: 10px 20px;
            }
        }
        
        .log-list::-webkit-scrollbar {
            width: 8px;
        }
        .log-list::-webkit-scrollbar-track {
            background: #f1f1f1;
            border-radius: 10px;
        }
        .log-list::-webkit-scrollbar-thumb {
            background: #888;
            border-radius: 10px;
        }
        .log-list::-webkit-scrollbar-thumb:hover {
            background: #555;
        }

        /* Integration with the HTML analyzer */
        .analyzer-iframe {
            width: 100%;
            height: 400px;
            border: none;
            border-radius: 10px;
            margin-top: 15px;
        }
    </style>
</head>
<body>
    <div class="main-container">
        <div class="header">
            <h1>👶 AI Baby Cry Monitor</h1>
            <p>Real-time audio monitoring with intelligent cry detection</p>
        </div>

        <div class="grid">
            <!-- Status Card -->
            <div class="card">
                <h2>📊 System Status</h2>
                <div class="status-indicator">
                    <span class="led" id="statusLed"></span>
                    <span id="statusText" style="font-weight: 600;">Stopped</span>
                </div>
                <div class="status-indicator">
                    <span>Block:</span>
                    <span id="blockInfo" style="font-weight: 600;">#0</span>
                </div>
                <div class="status-indicator">
                    <span>Timer:</span>
                    <span id="countdown" style="font-weight: 600;">10s</span>
                </div>
                <div class="status-indicator">
                    <span>Status:</span>
                    <span id="cloudStatus" style="font-weight: 600;">Idle</span>
                </div>
                <div class="status-indicator">
                    <span>Analyzer:</span>
                    <span id="analyzerStatus" style="font-weight: 600; color: #2ecc71;">✅ Connected</span>
                </div>
            </div>

            <!-- Controls Card -->
            <div class="card">
                <h2>🎮 Controls</h2>
                <div class="btn-group">
                    <button class="btn btn-start" id="startBtn" onclick="startRecording()">▶ Start</button>
                    <button class="btn btn-stop" id="stopBtn" onclick="stopRecording()" disabled>⏹ Stop</button>
                </div>
                
                <div class="file-upload-area">
                    <p style="margin-bottom: 10px; color: #7f8c8d;">📁 Upload audio file for manual analysis</p>
                    <label class="file-upload-label" for="fileInput">Choose WAV/MP3 File</label>
                    <input type="file" id="fileInput" accept=".wav,.mp3,.m4a" onchange="uploadFile(this)">
                    <div id="fileName" style="margin-top: 10px; color: #2c3e50; font-size: 0.9rem;"></div>
                </div>
                
                <div class="manual-result-box" id="manualResultBox" style="display: none;">
                    <h3 style="color: #333; margin-bottom: 10px;">Manual Analysis Result:</h3>
                    <div id="manualResult" class="ai-result analyzing">Analyzing...</div>
                </div>
            </div>

            <!-- Live AI Result Card -->
            <div class="card card-full">
                <h2>🤖 Live AI Analysis</h2>
                <div class="timer" id="timerDisplay">10s</div>
                <div id="aiResultDisplay" class="ai-result analyzing">⏳ Waiting for audio...</div>
            </div>

            <!-- History Card -->
            <div class="card card-full">
                <h2>📋 Recording History</h2>
                <div class="btn-group" style="margin: 10px 0;">
                    <button class="btn btn-download" onclick="downloadCSV()">📥 Download CSV</button>
                    <button class="btn btn-download" onclick="clearHistory()" style="background: #e67e22;">🗑 Clear History</button>
                </div>
                <div id="logList" class="log-list">
                    <p style="color: #95a5a6; text-align: center; padding: 20px;">No recordings yet</p>
                </div>
            </div>
        </div>
    </div>

    <script>
        let lastBlockCount = 0;
        let isRecording = false;

        function startRecording() {
            fetch('/api/start', { method: 'POST' })
                .then(res => res.json())
                .then(data => {
                    if (data.success) {
                        isRecording = true;
                        document.getElementById('startBtn').disabled = true;
                        document.getElementById('stopBtn').disabled = false;
                        document.getElementById('statusLed').className = 'led green';
                        document.getElementById('statusText').innerText = 'Recording';
                        document.getElementById('statusText').style.color = '#2ecc71';
                    }
                });
        }

        function stopRecording() {
            fetch('/api/stop', { method: 'POST' })
                .then(res => res.json())
                .then(data => {
                    if (data.success) {
                        isRecording = false;
                        document.getElementById('startBtn').disabled = false;
                        document.getElementById('stopBtn').disabled = true;
                        document.getElementById('statusLed').className = 'led gray';
                        document.getElementById('statusText').innerText = 'Stopped';
                        document.getElementById('statusText').style.color = '#95a5a6';
                    }
                });
        }

        function uploadFile(input) {
            const file = input.files[0];
            if (!file) return;
            
            const fileName = document.getElementById('fileName');
            fileName.innerHTML = `📄 ${file.name}`;
            
            const formData = new FormData();
            formData.append('audio_file', file);
            
            document.getElementById('manualResultBox').style.display = 'block';
            document.getElementById('manualResult').className = 'ai-result analyzing';
            document.getElementById('manualResult').innerText = '⏳ Analyzing...';
            
            fetch('/api/analyze_manual', {
                method: 'POST',
                body: formData
            })
            .then(res => res.json())
            .then(data => {
                document.getElementById('manualResult').innerText = data.result;
                if (data.result.includes('CRYING')) {
                    document.getElementById('manualResult').className = 'ai-result crying';
                } else if (data.result.includes('Normal')) {
                    document.getElementById('manualResult').className = 'ai-result normal';
                } else {
                    document.getElementById('manualResult').className = 'ai-result analyzing';
                }
                loadPlaybackHistory();
            })
            .catch(err => {
                document.getElementById('manualResult').innerText = '❌ Analysis failed';
                document.getElementById('manualResult').className = 'ai-result analyzing';
            });
        }

        function updateStatus() {
            fetch('/api/status')
                .then(res => res.json())
                .then(data => {
                    document.getElementById('countdown').innerText = data.timer + 's';
                    document.getElementById('timerDisplay').innerText = data.timer + 's';
                    document.getElementById('blockInfo').innerText = '#' + data.current_block;
                    document.getElementById('cloudStatus').innerText = data.cloud_status;
                    
                    const aiResult = document.getElementById('aiResultDisplay');
                    aiResult.innerText = data.ai_classification;
                    
                    if (data.ai_classification.includes('CRYING')) {
                        aiResult.className = 'ai-result crying';
                    } else if (data.ai_classification.includes('Normal')) {
                        aiResult.className = 'ai-result normal';
                    } else if (data.ai_classification.includes('Silence')) {
                        aiResult.className = 'ai-result analyzing';
                    } else {
                        aiResult.className = 'ai-result analyzing';
                    }
                    
                    if (data.current_block !== lastBlockCount) {
                        lastBlockCount = data.current_block;
                        loadPlaybackHistory();
                    }
                    
                    if (isRecording) {
                        document.getElementById('statusLed').className = 'led green';
                    }
                });
        }

        function loadPlaybackHistory() {
            fetch('/api/history')
                .then(res => res.json())
                .then(entries => {
                    const listElement = document.getElementById('logList');
                    if (entries.length === 0) {
                        listElement.innerHTML = "<p style='color:#95a5a6; text-align: center; padding: 20px;'>No recordings yet</p>";
                        return;
                    }
                    listElement.innerHTML = "";
                    entries.reverse().forEach(entry => {
                        const row = document.createElement('div');
                        row.className = 'log-entry';
                        const isCrying = entry.ai.includes('CRYING');
                        const badgeClass = isCrying ? 'crying' : 
                                         entry.ai.includes('Normal') ? 'normal' : 'silence';
                        const typeClass = entry.type === 'Manual' ? 'manual' : 'auto';
                        row.innerHTML = `
                            <div class="info">
                                <strong>Block #${entry.id}</strong>
                                <small>${entry.time}</small>
                                <span class="badge ${badgeClass}">${entry.ai}</span>
                                <span class="badge ${typeClass}">${entry.type || 'Auto'}</span>
                            </div>
                            <div class="actions">
                                <audio controls src="/audio/${entry.file}"></audio>
                                <button class="btn btn-analyze" onclick="analyzeExisting('${entry.file}', ${entry.id})" style="padding: 5px 15px; font-size: 0.8rem;">Re-analyze</button>
                            </div>
                        `;
                        listElement.appendChild(row);
                    });
                });
        }

        function analyzeExisting(filename, blockId) {
            fetch('/api/analyze_existing', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ filename: filename, block_id: blockId })
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    loadPlaybackHistory();
                    const result = document.getElementById('aiResultDisplay');
                    result.innerText = data.result;
                    if (data.result.includes('CRYING')) {
                        result.className = 'ai-result crying';
                    } else if (data.result.includes('Normal')) {
                        result.className = 'ai-result normal';
                    }
                }
            });
        }

        function downloadCSV() {
            window.location.href = '/api/download_csv';
        }

        function clearHistory() {
            if (confirm('Are you sure you want to clear all history? This will delete all audio files.')) {
                fetch('/api/clear_history', { method: 'POST' })
                    .then(res => res.json())
                    .then(data => {
                        if (data.success) {
                            loadPlaybackHistory();
                        }
                    });
            }
        }

        document.getElementById('statusLed').className = 'led gray';
        setInterval(updateStatus, 250);
        loadPlaybackHistory();

        window.addEventListener('beforeunload', function() {
            if (isRecording) {
                fetch('/api/stop', { method: 'POST' });
            }
        });

        // Check if cry analyzer is accessible
        function checkAnalyzer() {
            fetch('/api/check_analyzer')
                .then(res => res.json())
                .then(data => {
                    const status = document.getElementById('analyzerStatus');
                    if (data.available) {
                        status.innerText = '✅ Connected';
                        status.style.color = '#2ecc71';
                    } else {
                        status.innerText = '⚠️ Using Fallback';
                        status.style.color = '#f39c12';
                    }
                })
                .catch(() => {
                    const status = document.getElementById('analyzerStatus');
                    status.innerText = '❌ Using Fallback';
                    status.style.color = '#e74c3c';
                });
        }
        checkAnalyzer();
    </script>
</body>
</html>
"""

@app.route('/')
def home():
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/status')
def get_status():
    return jsonify({
        "timer": countdown_timer,
        "current_block": current_block_id,
        "cloud_status": last_uploaded_status,
        "ai_classification": ai_detection_result
    })

@app.route('/api/start', methods=['POST'])
def start_recording():
    global is_recording, recording_buffer, start_time, current_block_id
    if not is_recording:
        is_recording = True
        recording_buffer.clear()
        start_time = time.time()
        return jsonify({"success": True, "message": "Recording started"})
    return jsonify({"success": False, "message": "Already recording"})

@app.route('/api/stop', methods=['POST'])
def stop_recording():
    global is_recording
    if is_recording:
        is_recording = False
        return jsonify({"success": True, "message": "Recording stopped"})
    return jsonify({"success": False, "message": "Not recording"})

@app.route('/api/check_analyzer')
def check_analyzer():
    try:
        response = requests.get(CRY_ANALYZER_API.replace('/analyze', ''), timeout=2)
        return jsonify({"available": response.status_code == 200})
    except:
        return jsonify({"available": False})

@app.route('/api/analyze_manual', methods=['POST'])
def analyze_manual():
    if 'audio_file' not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    
    file = request.files['audio_file']
    if file.filename == '':
        return jsonify({"error": "No file selected"}), 400
    
    # Save the file
    timestamp_str = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    temp_filename = f"{MANUAL_LOGS_DIR}/manual_{timestamp_str}_{file.filename}"
    file.save(temp_filename)
    
    # Analyze with API
    result = analyze_audio_with_api(temp_filename)
    
    # Log to CSV
    try:
        with open(CSV_FILE_PATH, mode='a', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([
                "Manual", 
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"), 
                "N/A", 
                result, 
                temp_filename, 
                "Manual", 
                "Manual"
            ])
    except Exception as e:
        print(f"CSV Logging Error: {e}")
    
    return jsonify({
        "success": True,
        "result": result,
        "filename": os.path.basename(temp_filename)
    })

@app.route('/api/analyze_existing', methods=['POST'])
def analyze_existing():
    data = request.json
    filename = data.get('filename')
    block_id = data.get('block_id')
    
    if not filename:
        return jsonify({"error": "No filename provided"}), 400
    
    # Check in both directories
    file_path = os.path.join(LOGS_DIR, filename)
    if not os.path.exists(file_path):
        file_path = os.path.join(MANUAL_LOGS_DIR, filename)
    
    if not os.path.exists(file_path):
        return jsonify({"error": "File not found"}), 404
    
    # Analyze with API
    result = analyze_audio_with_api(file_path)
    
    # Update CSV
    try:
        rows = []
        with open(CSV_FILE_PATH, mode='r', encoding='utf-8') as f:
            reader = csv.reader(f)
            header = next(reader)
            for row in reader:
                if len(row) > 0 and str(row[0]) == str(block_id):
                    row[3] = result
                rows.append(row)
        
        with open(CSV_FILE_PATH, mode='w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
    except Exception as e:
        print(f"CSV Update Error: {e}")
    
    return jsonify({
        "success": True,
        "result": result
    })

@app.route('/api/history')
def get_history():
    entries = []
    if os.path.exists(CSV_FILE_PATH):
        try:
            with open(CSV_FILE_PATH, mode='r', encoding='utf-8') as f:
                reader = csv.reader(f)
                next(reader, None)
                for row in reader:
                    if len(row) >= 5:
                        entry = {
                            "id": row[0],
                            "time": row[1],
                            "ai": row[3],
                            "file": os.path.basename(row[4]),
                            "type": row[6] if len(row) > 6 else "Auto"
                        }
                        entries.append(entry)
        except Exception as e:
            print(f"History read error: {e}")
    return jsonify(entries)

@app.route('/api/download_csv')
def download_csv():
    if os.path.exists(CSV_FILE_PATH):
        return send_from_directory('.', CSV_FILE_PATH, as_attachment=True)
    return jsonify({"error": "CSV file not found"}), 404

@app.route('/api/clear_history', methods=['POST'])
def clear_history():
    try:
        for file in os.listdir(LOGS_DIR):
            file_path = os.path.join(LOGS_DIR, file)
            if os.path.isfile(file_path):
                os.remove(file_path)
        
        for file in os.listdir(MANUAL_LOGS_DIR):
            file_path = os.path.join(MANUAL_LOGS_DIR, file)
            if os.path.isfile(file_path):
                os.remove(file_path)
        
        with open(CSV_FILE_PATH, mode='w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["Block ID", "Timestamp", "Duration (s)", "AI Analysis", "Audio File Path", "Cloud Status", "Type"])
        
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/audio/<filename>')
def serve_audio(filename):
    file_path = os.path.join(LOGS_DIR, filename)
    if os.path.exists(file_path):
        return send_from_directory(LOGS_DIR, filename)
    file_path = os.path.join(MANUAL_LOGS_DIR, filename)
    if os.path.exists(file_path):
        return send_from_directory(MANUAL_LOGS_DIR, filename)
    return jsonify({"error": "File not found"}), 404

# --- NEW: Serve the cry-analyzer HTML file ---
@app.route('/cry-analyzer')
def serve_cry_analyzer():
    # Try to read the HTML file from the local path
    html_path = r'C:/Users/jayku/Downloads/cry-analyzer-test (1) (1).html'
    try:
        with open(html_path, 'r', encoding='utf-8') as f:
            return f.read()
    except FileNotFoundError:
        return """
        <h1>Cry Analyzer Not Found</h1>
        <p>Please place the cry-analyzer HTML file at: C:/Users/jayku/Downloads/cry-analyzer-test (1) (1).html</p>
        <p>Or update the path in the code.</p>
        """, 404

if __name__ == '__main__':
    network_thread = threading.Thread(target=udp_receiver_loop, daemon=True)
    network_thread.start()
    app.run(host='0.0.0.0', port=8080, debug=False)