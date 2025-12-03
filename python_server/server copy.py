import os
import json
import hashlib
import base64
import time
import requests
import math
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import Flask, request, jsonify, render_template, redirect, url_for, session, flash
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad
import threading
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2 import errors as psycopg2_errors
import smtplib
import ssl
from email.mime.text import MIMEText
import sys

# Setting up the Flask application
app = Flask(__name__)
app.secret_key = os.getenv('FLASK_SECRET_KEY', 'your-secret-key-change-in-production')

# Email notification configuration
EMAIL_ENABLED = os.getenv('EMAIL_ENABLED', 'false').lower() == 'true'
EMAIL_SMTP_SERVER = os.getenv('EMAIL_SMTP_SERVER', 'smtp.gmail.com')
EMAIL_SMTP_PORT = int(os.getenv('EMAIL_SMTP_PORT', '587'))
EMAIL_SENDER = os.getenv('EMAIL_SENDER', '')
EMAIL_SENDER_PASSWORD = os.getenv('EMAIL_SENDER_PASSWORD', '')
EMAIL_RECIPIENTS = [addr.strip() for addr in os.getenv('EMAIL_RECIPIENTS', '').split(',') if addr.strip()]

# Notification throttling (air quality every 5 minutes)
last_air_quality_notification = datetime.min
AIR_QUALITY_NOTIFICATION_INTERVAL = timedelta(minutes=5)
last_motion_light_time = None
current_buzzer_reason = None

# PostgreSQL Database configuration (from environment variables)
POSTGRES_CONFIG = {
    'host': os.getenv('POSTGRES_HOST', 'localhost'),
    'database': os.getenv('POSTGRES_DATABASE', 'smart_home_db'),
    'user': os.getenv('POSTGRES_USER', 'iotuser'),
    'password': os.getenv('POSTGRES_PASSWORD', 'iotpassword'),
    'port': int(os.getenv('POSTGRES_PORT', '5432'))
}

# Function to get PostgreSQL database connection
def get_db_connection():
    """Get PostgreSQL database connection"""
    try:
        conn = psycopg2.connect(**POSTGRES_CONFIG)
        return conn
    except psycopg2.OperationalError as e:
        print(f"❌ Database connection error: {e}")
        sys.exit(1)

def is_sensor_monitoring_enabled():
    """Return True if sensor board monitoring is enabled in DB"""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute('SELECT monitoring FROM sensor_board_control WHERE id = 1')
    row = cur.fetchone()
    conn.close()
    if row is None:
        return False
    return bool(row[0])

# AES encryption configuration (must match ESP32)
ENCRYPTION_KEY = b'MySecretKey12345'  # 16 bytes key for AES-128
BLOCK_SIZE = 16

# Initialize database with required tables
def init_database():
    """Initialize PostgreSQL database with required tables"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    # Create sensor data table
    cur.execute('''
        CREATE TABLE IF NOT EXISTS sensor_data (
            id SERIAL PRIMARY KEY,
            pir_motion BOOLEAN NOT NULL,
            flame_detected BOOLEAN NOT NULL,
            door_open BOOLEAN NOT NULL,
            air_quality INTEGER NOT NULL,
            sound_level INTEGER NOT NULL,
            light_level INTEGER NOT NULL,
            temperature DECIMAL(5,2) NOT NULL,
            humidity DECIMAL(5,2) NOT NULL,
            timestamp BIGINT NOT NULL,
            encrypted_data TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Create users table
    cur.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username VARCHAR(100) UNIQUE NOT NULL,
            password_hash VARCHAR(255) NOT NULL,
            role VARCHAR(50) DEFAULT 'user',
            active_sessions INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Create system control table (for ESP32 control board commands)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS system_control (
            id SERIAL PRIMARY KEY,
            light_on BOOLEAN DEFAULT FALSE,
            buzzer_on BOOLEAN DEFAULT FALSE,
            buzzer_manual_off BOOLEAN DEFAULT FALSE,
            manual_mode BOOLEAN DEFAULT FALSE,
            brightness_level INTEGER DEFAULT 100,
            home_mode BOOLEAN DEFAULT TRUE,
            control_board_server_url VARCHAR(255),
            buzzer_activated_at TIMESTAMP,
            light_activated_at TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Create sensor board control table (for ESP32 Board 1 commands)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS sensor_board_control (
            id SERIAL PRIMARY KEY,
            monitoring BOOLEAN DEFAULT FALSE,
            encryption_enabled BOOLEAN DEFAULT TRUE,
            upload_interval INTEGER DEFAULT 2000,
            wifi_ssid VARCHAR(100),
            wifi_password VARCHAR(100),
            server_url VARCHAR(255),
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Create event log table
    cur.execute('''
        CREATE TABLE IF NOT EXISTS event_log (
            id SERIAL PRIMARY KEY,
            event_type VARCHAR(50) NOT NULL,
            event_message TEXT NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Create sensor events table (for sensor events with actions)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS sensor_events (
            id SERIAL PRIMARY KEY,
            sensor_name VARCHAR(100) NOT NULL,
            sensor_information TEXT NOT NULL,
            action_taken TEXT NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Add buzzer_manual_off column if it doesn't exist (for existing databases)
    try:
        cur.execute('ALTER TABLE system_control ADD COLUMN IF NOT EXISTS buzzer_manual_off BOOLEAN DEFAULT FALSE')
    except Exception:
        pass
    
    # Add columns to sensor_board_control if they don't exist (for existing databases)
    try:
        cur.execute('ALTER TABLE sensor_board_control ADD COLUMN IF NOT EXISTS wifi_ssid VARCHAR(100)')
        cur.execute('ALTER TABLE sensor_board_control ADD COLUMN IF NOT EXISTS wifi_password VARCHAR(100)')
        cur.execute('ALTER TABLE sensor_board_control ADD COLUMN IF NOT EXISTS server_url VARCHAR(255)')
    except Exception:
        pass
    
    # Add control_board_server_url column if it doesn't exist
    try:
        cur.execute('ALTER TABLE system_control ADD COLUMN IF NOT EXISTS control_board_server_url VARCHAR(255)')
    except Exception:
        pass
    
    # Add activation timestamp columns if they don't exist
    try:
        cur.execute('ALTER TABLE system_control ADD COLUMN IF NOT EXISTS buzzer_activated_at TIMESTAMP')
        cur.execute('ALTER TABLE system_control ADD COLUMN IF NOT EXISTS light_activated_at TIMESTAMP')
    except Exception:
        pass
    
    # Create notifications table for dashboard/email alerts
    cur.execute('''
        CREATE TABLE IF NOT EXISTS notifications (
            id SERIAL PRIMARY KEY,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            notification_type VARCHAR(50) DEFAULT 'info',
            read BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Add read column if it doesn't exist
    try:
        cur.execute('ALTER TABLE notifications ADD COLUMN IF NOT EXISTS read BOOLEAN DEFAULT FALSE')
    except:
        pass
    
    # Add timing columns for buzzer and light
    try:
        cur.execute('ALTER TABLE system_control ADD COLUMN IF NOT EXISTS buzzer_activated_at TIMESTAMP')
        cur.execute('ALTER TABLE system_control ADD COLUMN IF NOT EXISTS light_activated_at TIMESTAMP')
    except Exception as e:
        # Columns might already exist, ignore error
        pass
    
    # Create sensor_events table if it doesn't exist (for existing databases)
    try:
        cur.execute('''
            CREATE TABLE IF NOT EXISTS sensor_events (
                id SERIAL PRIMARY KEY,
                sensor_name VARCHAR(100) NOT NULL,
                sensor_information TEXT NOT NULL,
                action_taken TEXT NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
    except Exception as e:
        # Table might already exist, ignore error
        pass
    
    # Create indexes for better performance
    cur.execute('CREATE INDEX IF NOT EXISTS idx_sensor_timestamp ON sensor_data(timestamp)')
    cur.execute('CREATE INDEX IF NOT EXISTS idx_event_timestamp ON event_log(timestamp)')
    cur.execute('CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)')
    
    # Insert default admin user if not exists
    admin_password = hash_password('admin123')
    cur.execute('''
        INSERT INTO users (username, password_hash, role) 
        VALUES (%s, %s, %s)
        ON CONFLICT (username) DO NOTHING
    ''', ('admin', admin_password, 'admin'))
    
    # Initialize system control with default values (all OFF initially)
    cur.execute('''
        INSERT INTO system_control (id, light_on, buzzer_on, buzzer_manual_off, manual_mode, brightness_level, home_mode, control_board_server_url)
        VALUES (1, FALSE, FALSE, FALSE, FALSE, 100, TRUE, '')
        ON CONFLICT (id) DO NOTHING
    ''')
    
    # Ensure buzzer and light start OFF (reset on startup)
    cur.execute('''
        UPDATE system_control 
        SET buzzer_on = FALSE, light_on = FALSE, buzzer_manual_off = FALSE
        WHERE id = 1
    ''')
    
    # Initialize sensor board control with default values
    cur.execute('''
        INSERT INTO sensor_board_control (id, monitoring, encryption_enabled, upload_interval)
        VALUES (1, FALSE, TRUE, 2000)
        ON CONFLICT (id) DO NOTHING
    ''')
    
    conn.commit()
    conn.close()
    print("✅ Database initialized successfully!")

# Password hashing functions
def hash_password(password):
    """Hash password using SHA-256"""
    return hashlib.sha256(password.encode()).hexdigest()

def verify_password(password, password_hash):
    """Verify password against hash"""
    return hash_password(password) == password_hash

# Decrypt data from ESP32
def decrypt_data(encrypted_data):
    """Decrypt AES-encrypted data from ESP32"""
    try:
        from urllib.parse import unquote
        encrypted_data = unquote(encrypted_data)
        encrypted_data = encrypted_data.strip().replace('\n', '').replace('\r', '').replace(' ', '+')
        
        if len(encrypted_data) % 4 != 0:
            encrypted_data += '=' * (4 - len(encrypted_data) % 4)
        
        combined_data = base64.b64decode(encrypted_data)
        
        if len(combined_data) < 16:
            print("Error: Encrypted data too short")
            return None
        
        iv = combined_data[:16]
        ciphertext = combined_data[16:]
        
        if len(ciphertext) % 16 != 0:
            print(f"Warning: Ciphertext length {len(ciphertext)} not multiple of 16")
            return None
        
        cipher = AES.new(ENCRYPTION_KEY, AES.MODE_CBC, iv)
        decrypted_padded = cipher.decrypt(ciphertext)
        
        try:
            decrypted = unpad(decrypted_padded, BLOCK_SIZE)
        except ValueError as e:
            print(f"Padding error: {e}")
            decrypted = decrypted_padded.rstrip(b'\x00')
            if len(decrypted) > 0:
                padding_length = decrypted[-1]
                if padding_length <= 16 and padding_length > 0:
                    decrypted = decrypted[:-padding_length]
        
        try:
            result = decrypted.decode('utf-8')
            return result
        except UnicodeDecodeError:
            result = decrypted.decode('utf-8', errors='replace')
            return result
        
    except Exception as e:
        print(f"Decryption error: {e}")
        return None

# Login required decorator
def login_required(f):
    """Decorator to require login for protected routes"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

# Routes
@app.route('/')
def index():
    """Redirect to dashboard if logged in, otherwise to login"""
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    """User login page"""
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT id, password_hash, role, active_sessions FROM users WHERE username = %s', (username,))
        user = cur.fetchone()
        conn.close()
        
        if user and verify_password(password, user['password_hash']):
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute('UPDATE users SET active_sessions = active_sessions + 1 WHERE id = %s', (user['id'],))
            conn.commit()
            conn.close()
            
            session['user_id'] = user['id']
            session['username'] = username
            session['role'] = user['role']
            flash('Login successful!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password!', 'error')
    
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    """User registration page - anyone can create an account"""
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        
        # Validation
        if not username or not password:
            flash('Username and password are required!', 'error')
            return render_template('register.html')
        
        if len(username) < 3:
            flash('Username must be at least 3 characters long!', 'error')
            return render_template('register.html')
        
        if len(password) < 6:
            flash('Password must be at least 6 characters long!', 'error')
            return render_template('register.html')
        
        if password != confirm_password:
            flash('Passwords do not match!', 'error')
            return render_template('register.html')
        
        # Check if username already exists
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('SELECT id FROM users WHERE username = %s', (username,))
        if cur.fetchone():
            conn.close()
            flash('Username already exists! Please choose a different username.', 'error')
            return render_template('register.html')
        
        # Create new user
        try:
            password_hash = hash_password(password)
            cur.execute('''
                INSERT INTO users (username, password_hash, role)
                VALUES (%s, %s, 'user')
                RETURNING id
            ''', (username, password_hash))
            user_id = cur.fetchone()[0]
            conn.commit()
            conn.close()
            
            flash('Account created successfully! Please login with your credentials.', 'success')
            log_event('INFO', f'New user registered: {username}')
            return redirect(url_for('login'))
        except Exception as e:
            conn.rollback()
            conn.close()
            print(f"Error creating user: {e}")
            flash('Error creating account. Please try again.', 'error')
            return render_template('register.html')
    
    return render_template('register.html')

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    """Forgot password page to reset user password"""
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')
        
        if not username or not new_password or not confirm_password:
            flash('All fields are required!', 'error')
            return render_template('forgot_password.html')
        
        if len(new_password) < 6:
            flash('Password must be at least 6 characters long!', 'error')
            return render_template('forgot_password.html')
        
        if new_password != confirm_password:
            flash('Passwords do not match!', 'error')
            return render_template('forgot_password.html')
        
        # Update password in database
        conn = get_db_connection()
        cur = conn.cursor()
        password_hash = hash_password(new_password)
        cur.execute('UPDATE users SET password_hash = %s WHERE username = %s', (password_hash, username))
        conn.commit()
        affected_rows = cur.rowcount
        conn.close()
        
        if affected_rows > 0:
            flash('Password updated successfully! Please login with your new password.', 'success')
            log_event('INFO', f'Password reset for user: {username}')
            return redirect(url_for('login'))
        else:
            flash('Username not found!', 'error')
            return render_template('forgot_password.html')
    
    return render_template('forgot_password.html')

@app.route('/logout')
def logout():
    """User logout"""
    if 'user_id' in session:
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute('UPDATE users SET active_sessions = GREATEST(active_sessions - 1, 0) WHERE id = %s', (session['user_id'],))
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Error updating active sessions on logout: {e}")
    
    session.clear()
    flash('Logged out successfully!', 'info')
    return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    """Main dashboard page"""
    return render_template('dashboard.html', 
                         username=session.get('username'),
                         role=session.get('role', 'user'))

@app.route('/visualization')
@login_required
def visualization():
    """Visualization page with real-time sensor graphs"""
    return render_template('visualization.html', 
                         username=session.get('username'),
                         role=session.get('role', 'user'))

# API Routes for ESP32 Sensor Board
@app.route('/api/sensor-data', methods=['POST'])
def receive_sensor_data():
    """Receive sensor data from ESP32 Board 1"""
    try:
        data = request.form
        
        # Extract raw values
        pir_motion = data.get('pir_motion', 'false').lower() == 'true'
        flame_detected = data.get('flame_detected', 'false').lower() == 'true'
        door_open = data.get('door_open', 'false').lower() == 'true'
        air_quality = int(data.get('air_quality', 0))
        sound_level = int(data.get('sound_level', 0))
        light_level = int(data.get('light_level', 0))
        temperature = float(data.get('temperature', 0))
        humidity = float(data.get('humidity', 0))
        timestamp = int(data.get('timestamp', 0))
        is_encrypted = data.get('is_encrypted', 'false').lower() == 'true'
        encrypted_data = data.get('encrypted_data', '')
        
        # Validate humidity range
        if humidity < 0.0:
            humidity = 0.0
        if humidity > 100.0:
            humidity = 100.0
        
        # Decrypt if encrypted
        if is_encrypted and encrypted_data:
            decrypted_json = decrypt_data(encrypted_data)
            if decrypted_json:
                try:
                    decrypted_data = json.loads(decrypted_json)
                    pir_motion = decrypted_data.get('pir_motion', pir_motion)
                    flame_detected = decrypted_data.get('flame_detected', flame_detected)
                    door_open = decrypted_data.get('door_open', door_open)
                    air_quality = int(decrypted_data.get('air_quality', air_quality))
                    sound_level = int(decrypted_data.get('sound_level', sound_level))
                    light_level = int(decrypted_data.get('light_level', light_level))
                    temperature = float(decrypted_data.get('temperature', temperature))
                    humidity = float(decrypted_data.get('humidity', humidity))
                    timestamp = int(decrypted_data.get('timestamp', timestamp))
                    if humidity < 0.0:
                        humidity = 0.0
                    if humidity > 100.0:
                        humidity = 100.0
                    print(f"✅ Successfully decrypted sensor data")
                except json.JSONDecodeError as e:
                    print(f"JSON decode error: {e}")
            else:
                print("⚠️ Failed to decrypt data, using unencrypted values")
        
        # If monitoring is disabled, ignore incoming data (prevents updates when stopped)
        if not is_sensor_monitoring_enabled():
            print("⏸️ Monitoring disabled - ignoring incoming sensor data")
            return jsonify({
                'status': 'ignored',
                'message': 'Monitoring stopped - data ignored'
            }), 200
        
        # Store sensor data in database
        # Use timezone-aware datetime
        if timestamp > 0:
            created_at_timestamp = datetime.fromtimestamp(timestamp, tz=timezone.utc).astimezone()
        else:
            created_at_timestamp = datetime.now(timezone.utc).astimezone()
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            INSERT INTO sensor_data (pir_motion, flame_detected, door_open, air_quality, sound_level, 
                                   light_level, temperature, humidity, timestamp, encrypted_data, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (pir_motion, flame_detected, door_open, air_quality, sound_level, light_level, 
              temperature, humidity, timestamp, encrypted_data, created_at_timestamp))
        conn.commit()
        conn.close()
        
        # Log all sensors in real-time (shows all sensors with their current readings)
        log_all_sensors(pir_motion, flame_detected, door_open, air_quality, sound_level, light_level, temperature, humidity)
        
        # Process all alerts and auto-controls (buzzer, lights, notifications)
        process_alerts_and_controls(pir_motion, flame_detected, door_open, air_quality, sound_level, light_level)
        
        sensor_payload = {
            "pir_motion": pir_motion,
            "flame_detected": flame_detected,
            "door_open": door_open,
            "air_quality": air_quality,
            "sound_level": sound_level,
            "light_level": light_level,
            "temperature": round(float(temperature), 2),
            "humidity": round(float(humidity), 2),
            "timestamp": timestamp,
            "encrypted": is_encrypted
        }
        
        print("📊 SENSOR DATA RECEIVED (ESP32 Board 1)")
        print(json.dumps(sensor_payload, indent=2))
        
        return jsonify({
            'status': 'success',
            'message': 'Data received and stored',
            'timestamp': timestamp
        })
        
    except Exception as e:
        print(f"❌ Error receiving sensor data: {e}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500

# API Routes for ESP32 Sensor Board (Board 1)
@app.route('/api/sensor-board/commands', methods=['GET'])
def get_sensor_board_commands():
    """Get control commands for ESP32 Board 1 (Sensor Board) - Called by ESP32"""
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT * FROM sensor_board_control WHERE id = 1')
        control = cur.fetchone()
        conn.close()
        
        if control:
            return jsonify({
                'monitoring': control['monitoring'],
                'encryption_enabled': control['encryption_enabled'],
                'upload_interval': control['upload_interval'],
                'wifi_ssid': control.get('wifi_ssid', ''),
                'wifi_password': control.get('wifi_password', ''),
                'server_url': control.get('server_url', '')
            })
        else:
            return jsonify({
                'monitoring': False,
                'encryption_enabled': True,
                'upload_interval': 2000,
                'wifi_ssid': '',
                'wifi_password': '',
                'server_url': ''
            })
    except Exception as e:
        print(f"❌ Error getting sensor board commands: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-board/status', methods=['POST'])
def update_sensor_board_status():
    """Receive status update from ESP32 Board 1"""
    try:
        data = request.get_json() or request.form
        
        monitoring_state = data.get('monitoring', False)
        encryption_state = data.get('encryption_enabled', True)
        
        conn = get_db_connection()
        cur = conn.cursor()
        # Update status but don't overwrite commands from dashboard
        # Only update if ESP32 reports different state (for sync)
        cur.execute('SELECT monitoring, encryption_enabled FROM sensor_board_control WHERE id = 1')
        current = cur.fetchone()
        if current:
            # Only update if there's a mismatch (ESP32 might be out of sync)
            if current[0] != monitoring_state or current[1] != encryption_state:
                cur.execute('''
                    UPDATE sensor_board_control 
                    SET monitoring = %s, encryption_enabled = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = 1
                ''', (monitoring_state, encryption_state))
                conn.commit()
        conn.close()
        
        return jsonify({'status': 'success'})
    except Exception as e:
        print(f"❌ Error updating sensor board status: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-board/monitoring', methods=['PUT'])
@login_required
def control_sensor_monitoring():
    """Start/Stop monitoring on ESP32 Sensor Board"""
    try:
        data = request.get_json()
        monitoring = data.get('monitoring', data.get('state', False))
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE sensor_board_control 
            SET monitoring = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (monitoring,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'📊 Sensor monitoring {"STARTED" if monitoring else "STOPPED"} (manual)')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-board/encryption', methods=['PUT'])
@login_required
def control_sensor_encryption():
    """Toggle encryption on ESP32 Sensor Board"""
    try:
        data = request.get_json()
        encryption_enabled = data.get('encryption_enabled', data.get('state', True))
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE sensor_board_control 
            SET encryption_enabled = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (encryption_enabled,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'🔐 Encryption {"ENABLED" if encryption_enabled else "DISABLED"} (manual)')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-board/wifi', methods=['PUT'])
@login_required
def update_sensor_wifi():
    """Update WiFi settings for ESP32 Sensor Board"""
    try:
        data = request.get_json()
        wifi_ssid = data.get('ssid', '')
        wifi_password = data.get('password', '')
        server_url = data.get('server_url', '')
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE sensor_board_control 
            SET wifi_ssid = %s, wifi_password = %s, server_url = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (wifi_ssid, wifi_password, server_url))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'📡 WiFi settings updated for Sensor Board')
        
        return jsonify({'status': 'ok', 'message': 'WiFi settings updated. ESP32 will reconnect on next poll.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-board/info', methods=['GET'])
@login_required
def get_sensor_board_info():
    """Get current Sensor Board status and configuration"""
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT * FROM sensor_board_control WHERE id = 1')
        control = cur.fetchone()
        conn.close()
        
        if control:
            return jsonify({
                'monitoring': control['monitoring'],
                'encryption_enabled': control['encryption_enabled'],
                'upload_interval': control['upload_interval'],
                'wifi_ssid': control.get('wifi_ssid', ''),
                'server_url': control.get('server_url', '')
            })
        else:
            return jsonify({
                'monitoring': False,
                'encryption_enabled': True,
                'upload_interval': 2000,
                'wifi_ssid': '',
                'server_url': ''
            })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-board/upload-interval', methods=['PUT'])
@login_required
def set_upload_interval():
    """Set upload interval for Sensor Board"""
    try:
        data = request.get_json()
        upload_interval = int(data.get('upload_interval', data.get('interval', 2000)))
        upload_interval = max(1000, min(10000, upload_interval))  # Clamp to 1000-10000ms
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE sensor_board_control 
            SET upload_interval = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (upload_interval,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'📊 Upload interval set to {upload_interval} ms')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# API Routes for ESP32 Control Board (Board 2)
@app.route('/api/control/commands', methods=['GET'])
def get_control_commands():
    """Get control commands for ESP32 Board 2 - Also returns server URL"""
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT * FROM system_control WHERE id = 1')
        control = cur.fetchone()
        conn.close()
        
        if control:
            response = {
                'light_on': control['light_on'],
                'buzzer_on': control.get('buzzer_on', False),
                'manual_mode': control['manual_mode'],
                'brightness_level': control['brightness_level'],
                'home_mode': control['home_mode']
            }
            # Include server URL if configured
            if control.get('control_board_server_url'):
                response['server_url'] = control['control_board_server_url']
            return jsonify(response)
        else:
            return jsonify({
                'light_on': False,
                'buzzer_on': False,
                'manual_mode': False,
                'brightness_level': 100,
                'home_mode': True
            })
    except Exception as e:
        print(f"❌ Error getting control commands: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/control/status', methods=['POST'])
def update_control_status():
    """Receive status update from ESP32 Board 2"""
    try:
        data = request.get_json() or request.form
        
        light_on = data.get('light_on', False)
        buzzer_on = data.get('buzzer_on', False)
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE system_control 
            SET light_on = %s, buzzer_on = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (light_on, buzzer_on))
        conn.commit()
        conn.close()
        
        return jsonify({'status': 'success'})
    except Exception as e:
        print(f"❌ Error updating control status: {e}")
        return jsonify({'error': str(e)}), 500

# API Routes for Dashboard
@app.route('/api/system-state', methods=['GET'])
@login_required
def get_system_state():
    """Get current system state for dashboard"""
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # Get latest sensor data
        cur.execute('''
            SELECT * FROM sensor_data
            ORDER BY timestamp DESC
            LIMIT 1
        ''')
        sensor = cur.fetchone()
        
        # Debug: Print air quality value if available
        if sensor and sensor.get('air_quality') is not None:
            print(f"DEBUG: Air quality raw value from DB: {sensor.get('air_quality')}, type: {type(sensor.get('air_quality'))}")
        
        # Get system control
        cur.execute('SELECT * FROM system_control WHERE id = 1')
        control = cur.fetchone()
        conn.close()
        
        if sensor and control:
            # Calculate air quality percentage and status
            # Get air quality value, handle None/NoneType
            air_quality_value = sensor.get('air_quality')
            if air_quality_value is None:
                air_quality_raw = 0
            else:
                try:
                    air_quality_raw = int(float(air_quality_value))
                except (ValueError, TypeError):
                    air_quality_raw = 0
            
            # MQ135 typically reads 0-4095 (12-bit ADC on ESP32)
            # Map to 0-100% where higher values = worse air quality (higher pollution)
            # Simple linear mapping: 0 = 0%, 4095 = 100%
            if air_quality_raw <= 0:
                air_quality_percent = 0
            else:
                # Map 0-4095 to 0-100%
                air_quality_percent = int(round((air_quality_raw / 4095.0) * 100))
                air_quality_percent = min(100, max(0, air_quality_percent))
            
            # Determine air quality status based on raw value
            # Thresholds: Excellent < 1000, Good < 2000, Moderate < 3000, Poor < 4000, Very Poor >= 4000
            if air_quality_raw < 1000:
                air_quality_status = 'Excellent'
            elif air_quality_raw < 2000:
                air_quality_status = 'Good'
            elif air_quality_raw < 3000:
                air_quality_status = 'Moderate'
            elif air_quality_raw < 4000:
                air_quality_status = 'Poor'
            else:
                air_quality_status = 'Very Poor'
            
            return jsonify({
                'sensors': {
                    'pir_motion': sensor['pir_motion'],
                    'flame_detected': sensor['flame_detected'],
                    'door_open': sensor['door_open'],
                    'air_quality': air_quality_raw,
                    'air_quality_raw': air_quality_raw,
                    'air_quality_percent': air_quality_percent,
                    'air_quality_status': air_quality_status,
                    'sound_level': sensor['sound_level'],
                    'light_level': sensor['light_level'],
                    'temperature': float(sensor['temperature']),
                    'humidity': float(sensor['humidity']),
                    'last_update': sensor['timestamp']
                },
                'system': {
                    'light_on': control['light_on'],
                    'buzzer_on': control.get('buzzer_on', False),
                    'manual_mode': control['manual_mode'],
                    'brightness_level': control['brightness_level'],
                    'home_mode': control['home_mode'],
                    'control_board_server_url': control.get('control_board_server_url', '')
                }
            })
        else:
            return jsonify({
                'sensors': {
                    'pir_motion': False,
                    'flame_detected': False,
                    'door_open': False,
                    'air_quality': 0,
                    'air_quality_raw': 0,
                    'air_quality_percent': 0,
                    'air_quality_status': 'Unknown',
                    'sound_level': 0,
                    'light_level': 0,
                    'temperature': 0.0,
                    'humidity': 0.0,
                    'last_update': 0
                },
                'system': {
                    'light_on': False,
                    'buzzer_on': False,
                    'manual_mode': False,
                    'brightness_level': 100,
                    'home_mode': True
                }
            })
    except Exception as e:
        print(f"❌ Error getting system state: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/control/light', methods=['PUT'])
@login_required
def control_light():
    """Control light on/off"""
    try:
        data = request.get_json()
        light_on = data.get('state', False)
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE system_control 
            SET light_on = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (light_on,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'💡 Light turned {"ON" if light_on else "OFF"} (manual)')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/control/buzzer', methods=['PUT'])
@login_required
def control_buzzer():
    """Control buzzer on/off (turn off alerts)"""
    try:
        data = request.get_json()
        buzzer_on = data.get('state', False)
        
        conn = get_db_connection()
        cur = conn.cursor()
        # Track if user manually turned off (so we don't auto-activate for non-critical alerts)
        cur.execute('''
            UPDATE system_control 
            SET buzzer_on = %s, buzzer_manual_off = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (buzzer_on, not buzzer_on))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'🔔 Buzzer turned {"ON" if buzzer_on else "OFF"} (manual)')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/control/mode', methods=['PUT'])
@login_required
def control_mode():
    """Switch between auto and manual mode"""
    try:
        data = request.get_json()
        mode = data.get('mode', 'auto')
        manual_mode = (mode == 'manual')
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE system_control 
            SET manual_mode = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (manual_mode,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'Mode: {"Manual" if manual_mode else "Auto"}')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/control/brightness', methods=['PUT'])
@login_required
def control_brightness():
    """Set brightness level"""
    try:
        data = request.get_json()
        brightness = int(data.get('brightness', 100))
        brightness = max(0, min(100, brightness))  # Clamp to 0-100
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE system_control 
            SET brightness_level = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (brightness,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'Brightness set to {brightness}%')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/control/home-mode', methods=['PUT'])
@login_required
def control_home_mode():
    """Set home/away mode"""
    try:
        data = request.get_json()
        home_mode = data.get('home_mode', True)
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE system_control 
            SET home_mode = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (home_mode,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'Home mode: {"Someone home" if home_mode else "Away"}')
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/control-board/server-url', methods=['PUT'])
@login_required
def set_control_board_server_url():
    """Set server URL for ESP32 Control Board (configurable via dashboard)"""
    try:
        data = request.get_json()
        server_url = data.get('server_url', '').strip()
        
        if not server_url:
            return jsonify({'error': 'Server URL is required'}), 400
        
        # Validate URL format
        if not (server_url.startswith('http://') or server_url.startswith('https://')):
            return jsonify({'error': 'Server URL must start with http:// or https://'}), 400
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            UPDATE system_control 
            SET control_board_server_url = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (server_url,))
        conn.commit()
        conn.close()
        
        log_event('CONTROL', f'Control Board Server URL updated: {server_url}')
        
        return jsonify({'status': 'ok', 'message': 'Server URL updated successfully'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/control-board/server-url', methods=['GET'])
@login_required
def get_control_board_server_url():
    """Get current server URL for ESP32 Control Board"""
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT control_board_server_url FROM system_control WHERE id = 1')
        control = cur.fetchone()
        conn.close()
        
        if control:
            return jsonify({
                'server_url': control.get('control_board_server_url', '')
            })
        else:
            return jsonify({'server_url': ''})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/events', methods=['GET'])
@login_required
def get_events():
    """Get event log with pagination"""
    try:
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 10, type=int)
        offset = (page - 1) * per_page
        
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # Get total count
        cur.execute('SELECT COUNT(*) as total FROM event_log')
        total = cur.fetchone()['total']
        
        # Get events for current page
        cur.execute('''
            SELECT event_type, event_message, timestamp
            FROM event_log
            ORDER BY timestamp DESC
            LIMIT %s OFFSET %s
        ''', (per_page, offset))
        events = cur.fetchall()
        conn.close()
        
        event_list = []
        for event in events:
            timestamp_str = event['timestamp'].strftime('%Y-%m-%d %H:%M:%S') if isinstance(event['timestamp'], datetime) else str(event['timestamp'])
            event_list.append({
                'type': event['event_type'],
                'message': event['event_message'],
                'timestamp': timestamp_str
            })
        
        total_pages = (total + per_page - 1) // per_page
        
        return jsonify({
            'events': event_list,
            'pagination': {
                'page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-events', methods=['GET'])
@login_required
def get_sensor_events():
    """Get latest sensor readings (one per sensor) for real-time updates"""
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # Check if table exists, create if not
        try:
            # Get the latest reading for each sensor (one row per sensor)
            cur.execute('''
                SELECT DISTINCT ON (sensor_name) 
                    sensor_name, sensor_information, action_taken, timestamp 
                FROM sensor_events 
                ORDER BY sensor_name, timestamp DESC
            ''')
        except psycopg2_errors.UndefinedTable:
            # Table doesn't exist, create it
            print("Creating sensor_events table...")
            cur.execute('''
                CREATE TABLE IF NOT EXISTS sensor_events (
                    id SERIAL PRIMARY KEY,
                    sensor_name VARCHAR(100) NOT NULL,
                    sensor_information TEXT NOT NULL,
                    action_taken TEXT NOT NULL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            conn.commit()
            cur.execute('''
                SELECT DISTINCT ON (sensor_name) 
                    sensor_name, sensor_information, action_taken, timestamp 
                FROM sensor_events 
                ORDER BY sensor_name, timestamp DESC
            ''')
        
        events = cur.fetchall()
        conn.close()
        
        # Convert to list of dicts
        event_list = []
        for event in events:
            event_list.append({
                'sensor_name': event['sensor_name'],
                'sensor_information': event['sensor_information'],
                'action_taken': event['action_taken'],
                'timestamp': event['timestamp'].isoformat() if event['timestamp'] else None
            })
        
        return jsonify({'sensor_events': event_list})
    except Exception as e:
        print(f"Error getting sensor events: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e), 'sensor_events': []}), 500

@app.route('/api/history/motion', methods=['GET'])
@login_required
def get_motion_history():
    """Get motion detection history"""
    try:
        limit = request.args.get('limit', 10, type=int)
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT timestamp, event_message
            FROM event_log
            WHERE event_message LIKE '%Motion%' OR event_message LIKE '%motion%' 
               OR event_message LIKE '%👁️%' OR event_message LIKE '%🚨 Motion%'
            ORDER BY timestamp DESC
            LIMIT %s
        ''', (limit,))
        events = cur.fetchall()
        conn.close()
        
        history = []
        for event in events:
            timestamp = event['timestamp']
            if timestamp:
                # Format timestamp - if timezone-aware, convert to ISO format; otherwise format as-is
                if isinstance(timestamp, datetime):
                    # Use ISO format which JavaScript can parse correctly
                    timestamp_str = timestamp.isoformat()
                else:
                    timestamp_str = str(timestamp)
            else:
                timestamp_str = None
            
            history.append({
                'timestamp': timestamp_str,
                'message': event['event_message']
            })
        
        return jsonify({'history': history})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/history/door', methods=['GET'])
@login_required
def get_door_history():
    """Get door open/close history"""
    try:
        limit = request.args.get('limit', 10, type=int)
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT timestamp, event_message
            FROM event_log
            WHERE event_message LIKE '%Door%' OR event_message LIKE '%door%' 
               OR event_message LIKE '%Window%' OR event_message LIKE '%window%'
               OR event_message LIKE '%🚪%' OR event_message LIKE '%🚨 Door%'
            ORDER BY timestamp DESC
            LIMIT %s
        ''', (limit,))
        events = cur.fetchall()
        conn.close()
        
        history = []
        for event in events:
            timestamp = event['timestamp']
            if timestamp:
                # Format timestamp - if timezone-aware, convert to ISO format; otherwise format as-is
                if isinstance(timestamp, datetime):
                    # Use ISO format which JavaScript can parse correctly
                    timestamp_str = timestamp.isoformat()
                else:
                    timestamp_str = str(timestamp)
            else:
                timestamp_str = None
            
            history.append({
                'timestamp': timestamp_str,
                'message': event['event_message']
            })
        
        return jsonify({'history': history})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/history/fire', methods=['GET'])
@login_required
def get_fire_history():
    """Get fire detection history"""
    try:
        limit = request.args.get('limit', 10, type=int)
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT timestamp, event_message
            FROM event_log
            WHERE event_message LIKE '%Fire%' OR event_message LIKE '%fire%' 
               OR event_message LIKE '%Flame%' OR event_message LIKE '%flame%'
               OR event_message LIKE '%🔥%'
            ORDER BY timestamp DESC
            LIMIT %s
        ''', (limit,))
        events = cur.fetchall()
        conn.close()
        
        history = []
        for event in events:
            timestamp = event['timestamp']
            if timestamp:
                # Format timestamp - if timezone-aware, convert to ISO format; otherwise format as-is
                if isinstance(timestamp, datetime):
                    # Use ISO format which JavaScript can parse correctly
                    timestamp_str = timestamp.isoformat()
                else:
                    timestamp_str = str(timestamp)
            else:
                timestamp_str = None
            
            history.append({
                'timestamp': timestamp_str,
                'message': event['event_message']
            })
        
        return jsonify({'history': history})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/notifications', methods=['GET'])
@login_required
def get_notifications():
    """Get recent notifications for dashboard"""
    try:
        limit = request.args.get('limit', 10, type=int)
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT id, title, message, notification_type, created_at, read
            FROM notifications
            ORDER BY created_at DESC
            LIMIT %s
        ''', (limit,))
        notifications = cur.fetchall()
        conn.close()
        
        notif_list = []
        for notif in notifications:
            notif_list.append({
                'id': notif['id'],
                'title': notif['title'],
                'message': notif['message'],
                'type': notif['notification_type'],
                'timestamp': notif['created_at'].isoformat() if notif['created_at'] else None,
                'read': notif['read']
            })
        
        return jsonify({'notifications': notif_list})
    except Exception as e:
        return jsonify({'error': str(e), 'notifications': []}), 500

@app.route('/api/notifications/<int:notif_id>/read', methods=['PUT'])
@login_required
def mark_notification_read(notif_id):
    """Mark notification as read"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('UPDATE notifications SET read = TRUE WHERE id = %s', (notif_id,))
        conn.commit()
        conn.close()
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/events/clear', methods=['DELETE'])
@login_required
def clear_events():
    """Clear all event logs"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('DELETE FROM event_log')
        conn.commit()
        conn.close()
        log_event('INFO', 'Event log cleared by user')
        return jsonify({'status': 'ok', 'message': 'Event log cleared'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/notifications/clear', methods=['DELETE'])
@login_required
def clear_notifications():
    """Clear all notifications"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('DELETE FROM notifications')
        conn.commit()
        conn.close()
        return jsonify({'status': 'ok', 'message': 'Notifications cleared'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/sensor-data/history', methods=['GET'])
@login_required
def get_sensor_data_history():
    """Get sensor data history for visualization (last N records)"""
    try:
        limit = request.args.get('limit', 50, type=int)
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT temperature, humidity, air_quality, sound_level, light_level, 
                   pir_motion, flame_detected, door_open, created_at
            FROM sensor_data
            ORDER BY created_at DESC
            LIMIT %s
        ''', (limit,))
        data = cur.fetchall()
        conn.close()
        
        # Reverse to get chronological order (oldest first)
        data = list(reversed(data))
        
        history = []
        for row in data:
            timestamp = row['created_at']
            if timestamp:
                if isinstance(timestamp, datetime):
                    timestamp_str = timestamp.isoformat()
                else:
                    timestamp_str = str(timestamp)
            else:
                timestamp_str = None
            
            history.append({
                'timestamp': timestamp_str,
                'temperature': float(row['temperature']),
                'humidity': float(row['humidity']),
                'air_quality': int(row['air_quality']),
                'sound_level': int(row['sound_level']),
                'light_level': int(row['light_level']),
                'pir_motion': bool(row['pir_motion']),
                'flame_detected': bool(row['flame_detected']),
                'door_open': bool(row['door_open'])
            })
        
        return jsonify({'data': history})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

def log_event(event_type, message):
    """Log event to database"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            INSERT INTO event_log (event_type, event_message)
            VALUES (%s, %s)
        ''', (event_type, message))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Error logging event: {e}")

def log_sensor_event(sensor_name, sensor_information, action_taken):
    """Log a sensor event with action taken"""
    try:
        # Ensure all values are strings and not None
        sensor_name = str(sensor_name) if sensor_name is not None else 'Unknown Sensor'
        sensor_information = str(sensor_information) if sensor_information is not None else 'N/A'
        action_taken = str(action_taken) if action_taken is not None else 'No action'
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            INSERT INTO sensor_events (sensor_name, sensor_information, action_taken) 
            VALUES (%s, %s, %s)
        ''', (sensor_name, sensor_information, action_taken))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Error logging sensor event for {sensor_name}: {e}")
        import traceback
        traceback.print_exc()

def log_all_sensors(pir_motion, flame_detected, door_open, air_quality, sound_level, light_level, temperature, humidity):
    """Log all sensors in real-time with their current readings"""
    try:
        # Ensure all values are valid (handle None/empty values)
        sound_level = int(sound_level) if sound_level is not None and str(sound_level).strip() != '' else 0
        air_quality = int(air_quality) if air_quality is not None and str(air_quality).strip() != '' else 0
        light_level = int(light_level) if light_level is not None and str(light_level).strip() != '' else 0
        temperature = float(temperature) if temperature is not None and str(temperature).strip() != '' else 0.0
        humidity = float(humidity) if humidity is not None and str(humidity).strip() != '' else 0.0
        
        # Get current system control state to determine actions
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT * FROM system_control WHERE id = 1')
        control = cur.fetchone()
        conn.close()
        
        if not control:
            control = {'buzzer_on': False, 'light_on': False, 'manual_mode': False, 'home_mode': True}
        
        # Thresholds
        LIGHT_THRESHOLD = 1000
        AIR_QUALITY_THRESHOLD = 2000
        SOUND_THRESHOLD = 2000  # Sound threshold for loud noise detection
        
        # Determine actions for each sensor
        actions = {}
        
        # PIR Motion Sensor
        if pir_motion:
            low_light = light_level < LIGHT_THRESHOLD
            if not control.get('manual_mode', False) and low_light:
                actions['pir'] = 'Light ON (auto - low light)'
            elif not control.get('home_mode', True):
                actions['pir'] = 'Buzzer ON, Light ON (away mode)'
            else:
                actions['pir'] = 'No action (normal conditions)'
        else:
            actions['pir'] = 'No action (no motion)'
        
        # Flame Sensor
        if flame_detected:
            actions['flame'] = 'Buzzer ON, Light ON'
        else:
            actions['flame'] = 'No action (no fire detected)'
        
        # MQ135 Air Quality Sensor
        if air_quality > AIR_QUALITY_THRESHOLD:
            actions['mq135'] = 'Buzzer ON, Light ON'
        else:
            actions['mq135'] = f'No action (normal: {air_quality} < {AIR_QUALITY_THRESHOLD})'
        
        # Reed Switch (Door Sensor)
        if door_open:
            low_light = light_level < LIGHT_THRESHOLD
            if not control.get('manual_mode', False) and low_light:
                actions['door'] = 'Light ON (auto - low light)'
            elif not control.get('home_mode', True):
                actions['door'] = 'Buzzer ON, Light ON (away mode)'
            else:
                actions['door'] = 'No action (normal conditions)'
        else:
            actions['door'] = 'No action (door closed)'
        
        # Sound Sensor
        if sound_level > SOUND_THRESHOLD:
            actions['sound'] = 'Buzzer ON, Light ON'
        else:
            actions['sound'] = f'No action (normal: {sound_level} < {SOUND_THRESHOLD})'
        
        # LDR Light Sensor
        if light_level < LIGHT_THRESHOLD:
            if control.get('light_on', False):
                actions['ldr'] = 'Light ON (low light detected)'
            else:
                actions['ldr'] = f'Light ready (low light: {light_level} < {LIGHT_THRESHOLD})'
        else:
            actions['ldr'] = f'No action (sufficient light: {light_level})'
        
        # DHT11 Temperature & Humidity Sensor
        actions['dht11'] = 'No action (monitoring only)'
        
        # Log all sensors (with individual error handling)
        try:
            log_sensor_event('PIR Motion Sensor', f'Motion: {"Detected" if pir_motion else "None"}', actions.get('pir', 'No action'))
        except Exception as e:
            print(f"Error logging PIR sensor: {e}")
        
        try:
            log_sensor_event('Flame Sensor', f'Fire: {"Detected" if flame_detected else "None"}', actions.get('flame', 'No action'))
        except Exception as e:
            print(f"Error logging Flame sensor: {e}")
        
        try:
            log_sensor_event('MQ135 Air Quality Sensor', f'Reading: {air_quality} (threshold: {AIR_QUALITY_THRESHOLD})', actions.get('mq135', 'No action'))
        except Exception as e:
            print(f"Error logging MQ135 sensor: {e}")
        
        try:
            log_sensor_event('Reed Switch (Door Sensor)', f'Door: {"Open" if door_open else "Closed"}', actions.get('door', 'No action'))
        except Exception as e:
            print(f"Error logging Door sensor: {e}")
        
        try:
            log_sensor_event('Sound Sensor', f'Level: {sound_level} (threshold: {SOUND_THRESHOLD})', actions.get('sound', 'No action'))
        except Exception as e:
            print(f"Error logging Sound sensor: {e}")
            import traceback
            traceback.print_exc()
        
        try:
            log_sensor_event('LDR Light Sensor', f'Light level: {light_level} (threshold: {LIGHT_THRESHOLD})', actions.get('ldr', 'No action'))
        except Exception as e:
            print(f"Error logging LDR sensor: {e}")
        
        try:
            log_sensor_event('DHT11 Temperature & Humidity', f'Temp: {temperature}°C, Humidity: {humidity}%', actions.get('dht11', 'No action'))
        except Exception as e:
            print(f"Error logging DHT11 sensor: {e}")
        
    except Exception as e:
        print(f"Error logging all sensors: {e}")
        import traceback
        traceback.print_exc()

def process_alerts_and_controls(pir_motion, flame_detected, door_open, air_quality, sound_level, light_level):
    """Process all alerts, auto-lighting, and buzzer activation"""
    try:
        global last_air_quality_notification, last_motion_light_time, current_buzzer_reason
        # Thresholds
        LIGHT_THRESHOLD = 1000  # LDR threshold for low light (0-4095, lower = darker)
        AIR_QUALITY_THRESHOLD = 2000  # MQ135 threshold for gas leak
        SOUND_THRESHOLD = 2000  # Sound threshold for loud noise (glass breaking, etc.)
        
        # Use timezone-aware datetime (local timezone)
        import time
        local_tz = time.tzname[0] if time.tzname else 'UTC'
        now = datetime.now(timezone.utc).astimezone()  # Get local timezone-aware datetime
        
        # Get current system control state
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT * FROM system_control WHERE id = 1')
        control = cur.fetchone()
        conn.close()
        
        if not control:
            return
        
        # Track alert conditions
        alert_conditions = []
        should_buzzer_on = False
        should_light_on = False
        away_mode_active = not control['home_mode']
        
        # Track alert types for different timeout handling
        # Motion: Buzzer 5s, Light 60s
        # Fire/Door: Both 30s
        motion_alert_active = False
        fire_door_alert_active = False
        buzzer_reason = None
        buzzer_priority = 0
        
        def set_buzzer_reason(reason, priority):
            nonlocal buzzer_reason, buzzer_priority
            if priority > buzzer_priority:
                buzzer_reason = reason
                buzzer_priority = priority
        
        # Track if motion/door/fire was detected in this cycle (for timeout tracking)
        motion_detected_this_cycle = pir_motion
        door_opened_this_cycle = door_open
        fire_detected_this_cycle = flame_detected
        
        # Check for fire
        if flame_detected:
            alert_conditions.append('FIRE DETECTED')
            should_buzzer_on = True
            should_light_on = True
            fire_door_alert_active = True  # Fire uses fire/door timeout (30s)
            set_buzzer_reason('door_fire', 3)
            log_event('ALERT', '🔥 Fire detected!')
            send_notification('Fire Alert', 'Fire detected in your home! Please check immediately.', 'fire')
        
        # Check for gas leak (throttle notifications to every 5 minutes)
        if air_quality > AIR_QUALITY_THRESHOLD:
            alert_conditions.append('GAS LEAK')
            should_buzzer_on = True
            should_light_on = True
            set_buzzer_reason('critical', 2)
            log_event('ALERT', f'⚠️ Gas leak detected! Air quality: {air_quality}')
            
            # Throttle air quality notifications to every 5 minutes
            global last_air_quality_notification
            if now - last_air_quality_notification >= AIR_QUALITY_NOTIFICATION_INTERVAL:
                send_notification('Gas Leak Alert', f'Gas leak detected! Air quality reading: {air_quality}', 'warning')
                last_air_quality_notification = now
                send_notification('Air Quality Alert', f'Gas leak detected! Air quality reading: {air_quality}', 'air_quality')
                last_air_quality_notification = now
        
        # Check for loud noise (glass breaking, etc.)
        if sound_level > SOUND_THRESHOLD:
            alert_conditions.append('LOUD NOISE')
            should_buzzer_on = True
            should_light_on = True
            set_buzzer_reason('critical', 2)
            log_event('ALERT', f'🔊 Loud noise detected! Sound level: {sound_level}')
            send_notification('Loud Noise Alert', f'Loud noise detected! Sound level: {sound_level}', 'sound')
        
        # Track motion-based light duration (auto mode only)
        motion_light_active = False
        
        # Check for motion
        # HOME MODE: Motion = Light ON (no buzzer, normal activity)
        # AWAY MODE: Motion = Buzzer ON + Light ON (security alert)
        if pir_motion:
            log_event('INFO', '👁️ Motion detected')
            send_notification('Motion Alert', 'Motion detected in your home', 'motion')
            alert_conditions.append('MOTION DETECTED')
            motion_alert_active = True
            set_buzzer_reason('motion', 1)
            
            # Motion triggers lights (auto mode only) and starts 60s timer
            if not control['manual_mode']:
                last_motion_light_time = now
                should_light_on = True
                motion_light_active = True
            
            if not control['home_mode']:
                # AWAY MODE: Security alert - buzzer and light
                should_buzzer_on = True
                should_light_on = True
                motion_alert_active = True
                alert_conditions.append('MOTION WHILE AWAY')
                log_event('ALERT', '🚨 Motion detected while away!')
                send_notification('Security Alert', 'Motion detected while system is in away mode', 'motion')
            else:
                # HOME MODE: Normal activity - only light (no buzzer)
                # Keep motion_alert_active = True so light timeout logic works
                should_buzzer_on = False  # No buzzer in HOME mode
                motion_alert_active = True  # Keep True for light timeout logic
        else:
            # Motion inactive - ensure buzzer is off unless other alerts require it
            motion_alert_active = False

        # Keep light on for 60 seconds after the last motion event (auto mode only)
        if last_motion_light_time and not control['manual_mode']:
            elapsed_since_motion = (now - last_motion_light_time).total_seconds()
            if elapsed_since_motion < MOTION_LIGHT_TIMEOUT:
                motion_light_active = True
                should_light_on = True
            else:
                motion_light_active = False
                last_motion_light_time = None
        
        # Check for door/window opening
        # HOME MODE: Door = Light ON (no buzzer, normal activity)
        # AWAY MODE: Door = Buzzer ON + Light ON (security alert)
        if door_open:
            log_event('INFO', '🚪 Door/Window opened')
            send_notification('Door Alert', 'Door or window has been opened', 'door')
            alert_conditions.append('DOOR OPENED')
            fire_door_alert_active = True  # Door uses fire/door timeout (30s)
            set_buzzer_reason('door_fire', 3)
            
            # HOME MODE: Door opening is normal activity - only light, no buzzer
            # AWAY MODE: Door opening is security alert - buzzer + light
            if not control['home_mode']:
                # AWAY MODE: Security alert - buzzer and light
                should_buzzer_on = True  # Buzzer ON when door opened in away mode
                should_light_on = True   # Light ON when door opened in away mode
                alert_conditions.append('DOOR OPEN WHILE AWAY')
                log_event('ALERT', '🚨 Door opened while away!')
                send_notification('Security Alert', 'Door or window opened while system is in away mode', 'door')
            else:
                # HOME MODE: Normal activity - only light (no buzzer)
                should_buzzer_on = False  # No buzzer in home mode for normal door opening
                should_light_on = True   # Light ON for convenience
            
            # Door opening triggers lights in low light (if not in manual mode)
            low_light = light_level < LIGHT_THRESHOLD
            if not control['manual_mode'] and low_light:
                should_light_on = True
        
        # Define timeouts based on alert type
        # Motion: Buzzer 5s, Light 60s
        # Fire/Door: Both 10s
        MOTION_BUZZER_TIMEOUT = 5   # seconds
        MOTION_LIGHT_TIMEOUT = 60   # seconds
        FIRE_DOOR_BUZZER_TIMEOUT = 10  # seconds
        FIRE_DOOR_LIGHT_TIMEOUT = 10   # seconds
        
        if buzzer_reason:
            should_buzzer_on = True
        
        motion_door_fire_alert = ('MOTION DETECTED' in alert_conditions) or ('DOOR OPENED' in alert_conditions) or \
                                 ('MOTION WHILE AWAY' in alert_conditions) or ('DOOR OPEN WHILE AWAY' in alert_conditions) or \
                                 ('FIRE DETECTED' in alert_conditions)
        away_alert_triggered = ('MOTION WHILE AWAY' in alert_conditions) or ('DOOR OPEN WHILE AWAY' in alert_conditions)
        
        # Determine which timeout to use based on current alert type
        # Priority: Fire/Door > Motion (if both active, use fire/door timeout)
        if fire_door_alert_active:
            buzzer_timeout = FIRE_DOOR_BUZZER_TIMEOUT
            light_timeout = FIRE_DOOR_LIGHT_TIMEOUT
        elif motion_alert_active:
            buzzer_timeout = MOTION_BUZZER_TIMEOUT
            light_timeout = MOTION_LIGHT_TIMEOUT
        else:
            # Default fallback
            buzzer_timeout = 5
            light_timeout = 30
        
        # Keep buzzer on based on alert type
        # For motion: buzzer ON for 5 seconds max, then turn off even if motion continues
        # For fire/door: buzzer turns off after 10 seconds (or when condition clears)
        # For air quality: buzzer stays ON as long as air quality is bad (no timeout)
        critical_alert_active = flame_detected or air_quality > AIR_QUALITY_THRESHOLD
        
        # For air quality: always keep ON as long as air quality is bad (no timeout)
        if air_quality > AIR_QUALITY_THRESHOLD:
            should_buzzer_on = True  # Keep buzzer on while air quality is bad
            should_light_on = True   # Keep light on while air quality is bad
        
        # Handle timeout logic for already-active buzzers
        if (motion_door_fire_alert or critical_alert_active) and control.get('buzzer_on', False) and control.get('buzzer_activated_at'):
            buzzer_activated = control['buzzer_activated_at']
            if isinstance(buzzer_activated, datetime):
                # Make sure buzzer_activated is timezone-aware
                if buzzer_activated.tzinfo is None:
                    buzzer_activated = buzzer_activated.replace(tzinfo=timezone.utc).astimezone()
                time_elapsed = (now - buzzer_activated).total_seconds()
                
                # Determine timeout based on alert type
                # Air quality is handled above, so skip it here
                if fire_door_alert_active and not (air_quality > AIR_QUALITY_THRESHOLD):
                    check_buzzer_timeout = FIRE_DOOR_BUZZER_TIMEOUT
                    # For fire/door: keep on if timeout hasn't passed and condition is still active
                    if time_elapsed < check_buzzer_timeout and (fire_detected_this_cycle or door_opened_this_cycle):
                        should_buzzer_on = True
                    else:
                        should_buzzer_on = False  # Turn off after timeout or if condition cleared
                elif motion_alert_active:
                    # For motion: buzzer ON for 5 seconds max, then turn off even if motion continues
                    check_buzzer_timeout = MOTION_BUZZER_TIMEOUT
                    if time_elapsed < check_buzzer_timeout and pir_motion:
                        should_buzzer_on = True  # Keep buzzer on for 5 seconds while motion is active
                    else:
                        should_buzzer_on = False  # Turn off after 5 seconds or when motion stops
                elif not (air_quality > AIR_QUALITY_THRESHOLD):
                    # Only apply timeout if not air quality alert
                    check_buzzer_timeout = buzzer_timeout
                    if time_elapsed < check_buzzer_timeout:
                        should_buzzer_on = True
        
        
        # Ensure air quality always sets buzzer and light ON (before activation check)
        if air_quality > AIR_QUALITY_THRESHOLD:
            should_buzzer_on = True
            should_light_on = True
        
        # Ensure motion always sets light ON in auto mode (before activation check)
        if not control['manual_mode'] and pir_motion:
            should_light_on = True
            # Set buzzer ON only in AWAY mode
            if not control['home_mode']:
                should_buzzer_on = True
        
        # Update buzzer state (only in AUTO mode - manual mode user has full control)
        if not control['manual_mode']:
            # Motion/door/fire alerts should always activate buzzer
            critical_alert = flame_detected or air_quality > AIR_QUALITY_THRESHOLD
            if should_buzzer_on and (critical_alert or motion_door_fire_alert or not control.get('buzzer_manual_off', False)):
                # Only activate if currently off or reason changed (avoid unnecessary updates)
                if not control.get('buzzer_on', False) or (buzzer_reason and current_buzzer_reason != buzzer_reason):
                    conn = get_db_connection()
                    cur = conn.cursor()
                    cur.execute('''
                        UPDATE system_control 
                        SET buzzer_on = TRUE, buzzer_activated_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                        WHERE id = 1
                    ''')
                    conn.commit()
                    conn.close()
                    current_buzzer_reason = buzzer_reason or current_buzzer_reason
                    log_event('ALERT', f'🔔 Buzzer activated - {", ".join(alert_conditions) if alert_conditions else "Alert condition"}')
                    print(f"🔔 DEBUG: Buzzer activated - should_buzzer_on={should_buzzer_on}, reason={buzzer_reason}, alerts={alert_conditions}")
                elif control.get('buzzer_on', False) and not control.get('buzzer_activated_at'):
                    # Update activation time if buzzer is on but time not set
                    conn = get_db_connection()
                    cur = conn.cursor()
                    cur.execute('''
                        UPDATE system_control 
                        SET buzzer_activated_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                        WHERE id = 1 AND buzzer_activated_at IS NULL
                    ''')
                    conn.commit()
                    conn.close()
                    if buzzer_reason:
                        current_buzzer_reason = buzzer_reason
            elif not should_buzzer_on and control.get('buzzer_on', False):
                # Turn off buzzer if conditions no longer met
                # In AUTO mode: Determine timeout based on last buzzer reason
                should_turn_off = False
                reason = current_buzzer_reason
                buzzer_activated = control.get('buzzer_activated_at')
                time_elapsed = None
                if buzzer_activated and isinstance(buzzer_activated, datetime):
                    if buzzer_activated.tzinfo is None:
                        buzzer_activated = buzzer_activated.replace(tzinfo=timezone.utc).astimezone()
                    time_elapsed = (now - buzzer_activated).total_seconds()
                
                if reason == 'motion':
                    # Turn off after 5 seconds or when motion stops
                    if time_elapsed is not None and time_elapsed >= MOTION_BUZZER_TIMEOUT:
                        should_turn_off = True
                    elif not pir_motion:
                        should_turn_off = True
                elif reason == 'door_fire':
                    if flame_detected or door_open:
                        should_turn_off = False
                    elif time_elapsed is not None and time_elapsed >= FIRE_DOOR_BUZZER_TIMEOUT:
                        should_turn_off = True
                elif reason == 'critical':
                    # For air quality: keep ON as long as air quality is bad (no timeout)
                    if air_quality > AIR_QUALITY_THRESHOLD:
                        should_turn_off = False  # Keep ON while air quality is bad
                    else:
                        should_turn_off = True  # Turn off when air quality improves
                else:
                    # Fallback to default timeout if reason unknown
                    if time_elapsed is not None and time_elapsed >= buzzer_timeout:
                        should_turn_off = True
                
                # In AUTO mode: Auto-turn off when conditions met
                if should_turn_off and not control.get('buzzer_manual_off', False):
                    # Turn off buzzer
                    conn = get_db_connection()
                    cur = conn.cursor()
                    cur.execute('''
                        UPDATE system_control 
                        SET buzzer_on = FALSE, buzzer_activated_at = NULL, updated_at = CURRENT_TIMESTAMP
                        WHERE id = 1
                    ''')
                    conn.commit()
                    conn.close()
                    log_event('AUTO', '🔔 Buzzer turned OFF (auto) - Motion stopped' if reason == 'motion'
                              else f'🔔 Buzzer turned OFF (auto) - Timeout: {FIRE_DOOR_BUZZER_TIMEOUT if reason in ("door_fire","critical") else buzzer_timeout}s elapsed')
                    current_buzzer_reason = None
        
        # For air quality: always keep light ON as long as air quality is bad (no timeout)
        if air_quality > AIR_QUALITY_THRESHOLD:
            should_light_on = True  # Keep light on while air quality is bad
        
        # Keep light on for minimum timeout if motion/door/fire was detected
        # For motion: light stays ON for 60 seconds from activation (even if motion stops)
        # For fire/door: light stays ON for 10 seconds
        if control.get('light_on', False) and control.get('light_activated_at'):
            light_activated = control['light_activated_at']
            if isinstance(light_activated, datetime):
                # Make sure light_activated is timezone-aware
                if light_activated.tzinfo is None:
                    light_activated = light_activated.replace(tzinfo=timezone.utc).astimezone()
                
                time_elapsed = (now - light_activated).total_seconds()
                
                # Determine if this light should follow the motion timeout window
                is_motion_light = motion_light_active
                
                # Determine which timeout to check
                # Air quality is handled above, so skip timeout check for it
                if air_quality > AIR_QUALITY_THRESHOLD:
                    should_light_on = True  # Keep light on while air quality is bad (no timeout)
                elif fire_door_alert_active:
                    check_light_timeout = FIRE_DOOR_LIGHT_TIMEOUT
                    # For fire/door: keep on if timeout hasn't passed and condition is still active
                    if time_elapsed < check_light_timeout and (fire_detected_this_cycle or door_opened_this_cycle):
                        should_light_on = True
                    elif time_elapsed < check_light_timeout:
                        should_light_on = True  # Keep on for timeout even if condition cleared
                    else:
                        should_light_on = False  # Turn off after timeout
                elif is_motion_light:
                    check_light_timeout = MOTION_LIGHT_TIMEOUT
                    # For motion: keep light on for 60 seconds from activation, even if motion stops
                    if time_elapsed < check_light_timeout:
                        should_light_on = True  # Keep light on for 60 seconds
                    else:
                        should_light_on = False  # Turn off after 60 seconds
                else:
                    check_light_timeout = light_timeout
                    # If motion/door/fire was detected and timeout hasn't passed, keep it on
                    if (motion_detected_this_cycle or door_opened_this_cycle or fire_detected_this_cycle):
                        if time_elapsed < check_light_timeout:
                            should_light_on = True  # Keep light on for minimum timeout
                    # If away alert was triggered, also keep it on for timeout
                    elif away_alert_triggered and time_elapsed < check_light_timeout:
                        should_light_on = True
        
        # Process auto-lighting (only if not in manual mode)
        if not control['manual_mode']:
            low_light = light_level < LIGHT_THRESHOLD
            
            # Lights should be on if:
            # 1. Any alert condition (fire, gas, noise, motion/door while away) - already set above
            # 2. Motion detected (always turn on light for motion in auto mode)
            # 3. Door opened in low light
            if pir_motion:
                should_light_on = True  # Always turn on light for motion in auto mode
            elif not should_light_on:
                if door_open and low_light:
                    should_light_on = True
            
            # Adjust brightness based on ambient light
            target_brightness = control['brightness_level']
            if should_light_on:
                # Map light_level (0-1000) to brightness (20-100%)
                # Lower light_level (darker) = higher brightness needed
                target_brightness = int(map_value(light_level, 0, LIGHT_THRESHOLD, 100, 20))
                target_brightness = max(20, min(100, target_brightness))  # Clamp to 20-100
            else:
                # If light should be off, keep current brightness for when it turns on again
                target_brightness = control['brightness_level']
            
            # Update light state if needed
            if should_light_on != control['light_on'] or (should_light_on and target_brightness != control['brightness_level']):
                conn = get_db_connection()
                cur = conn.cursor()
                if should_light_on:
                    # Light turning ON - set activation time
                    cur.execute('''
                        UPDATE system_control 
                        SET light_on = %s, brightness_level = %s, light_activated_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                        WHERE id = 1
                    ''', (should_light_on, target_brightness))
                else:
                    # Light turning OFF - clear activation time
                    cur.execute('''
                        UPDATE system_control 
                        SET light_on = %s, brightness_level = %s, light_activated_at = NULL, updated_at = CURRENT_TIMESTAMP
                        WHERE id = 1
                    ''', (should_light_on, target_brightness))
                conn.commit()
                conn.close()
                
                if should_light_on:
                    log_event('AUTO', f'💡 Light turned ON (auto) - Brightness: {target_brightness}%')
                    print(f"💡 DEBUG: Light turned ON - should_light_on={should_light_on}, brightness={target_brightness}%, motion={pir_motion}, home_mode={control['home_mode']}")
                else:
                    log_event('AUTO', '💡 Light turned OFF (auto) - Conditions no longer met')
                    print(f"💡 DEBUG: Light turned OFF - should_light_on={should_light_on}, motion={pir_motion}")
            elif not should_light_on and control.get('light_on', False):
                # Turn off light if conditions no longer met (after timeout period)
                # In AUTO mode: Auto-turn off when timeout passed and conditions clear
                should_turn_off_light = True
                
                # Check if timeout has passed and no alerts are active
                if control.get('light_activated_at') and isinstance(control.get('light_activated_at'), datetime):
                    light_activated = control['light_activated_at']
                    # Make sure light_activated is timezone-aware
                    if light_activated.tzinfo is None:
                        light_activated = light_activated.replace(tzinfo=timezone.utc).astimezone()
                    
                    time_elapsed = (now - light_activated).total_seconds()
                    
                    # Determine which timeout to check
                    # Check if this light was activated by motion
                    is_motion_light = motion_light_active
                    
                    if fire_door_alert_active:
                        check_light_timeout = FIRE_DOOR_LIGHT_TIMEOUT
                    elif is_motion_light:
                        check_light_timeout = MOTION_LIGHT_TIMEOUT
                    else:
                        check_light_timeout = light_timeout
                    
                    # Check if we should keep it on due to minimum timeout
                    # For motion: light stays on for 60 seconds even if motion stops
                    if is_motion_light:
                        if time_elapsed < check_light_timeout:
                            should_turn_off_light = False  # Keep on for 60 seconds from activation
                        else:
                            should_turn_off_light = True  # Turn off after 60 seconds
                    # For fire/door: keep on if condition is still active or timeout hasn't passed
                    elif fire_door_alert_active:
                        if (fire_detected_this_cycle or door_opened_this_cycle):
                            if time_elapsed < check_light_timeout:
                                should_turn_off_light = False  # Keep on if condition active and timeout not passed
                            else:
                                should_turn_off_light = True  # Turn off after timeout
                        elif time_elapsed < check_light_timeout:
                            should_turn_off_light = False  # Keep on for timeout even if condition cleared
                        else:
                            should_turn_off_light = True  # Turn off after timeout
                    # For other alerts
                    elif (motion_detected_this_cycle or door_opened_this_cycle or fire_detected_this_cycle):
                        if time_elapsed < check_light_timeout:
                            should_turn_off_light = False  # Keep on if timeout hasn't passed
                    elif time_elapsed < check_light_timeout:
                        # If timeout hasn't passed yet, keep it on
                        should_turn_off_light = False
                    
                    # Also check if any critical alerts are still active (but not for motion light)
                    if not is_motion_light:
                        # Air quality: always keep light ON while air quality is bad
                        if air_quality > AIR_QUALITY_THRESHOLD:
                            should_turn_off_light = False  # Don't turn off if air quality is bad
                        elif flame_detected or sound_level > SOUND_THRESHOLD:
                            should_turn_off_light = False  # Don't turn off if critical alert still active
                        elif (pir_motion or door_open) and light_level < LIGHT_THRESHOLD:
                            should_turn_off_light = False  # Don't turn off if motion/door in low light
                        # Check if motion/door is still active (for away mode)
                        elif (pir_motion or door_open) and away_mode_active:
                            should_turn_off_light = False  # Don't turn off if away alert still active
                
                # In AUTO mode: Auto-turn off when conditions clear (after minimum timeout)
                if should_turn_off_light:
                    # Double check: only turn off if no alerts or conditions are active
                    all_conditions_clear = not (flame_detected or air_quality > AIR_QUALITY_THRESHOLD or 
                                               sound_level > SOUND_THRESHOLD or 
                                               (pir_motion or door_open) or 
                                               light_level < LIGHT_THRESHOLD)
                    
                    if all_conditions_clear and should_turn_off_light:
                        # All conditions cleared, timeout passed - turn off light
                        conn = get_db_connection()
                        cur = conn.cursor()
                        cur.execute('''
                            UPDATE system_control 
                            SET light_on = FALSE, light_activated_at = NULL, updated_at = CURRENT_TIMESTAMP
                            WHERE id = 1
                        ''')
                        conn.commit()
                        conn.close()
                        log_event('AUTO', f'💡 Light turned OFF (auto) - Timeout: {light_timeout}s elapsed')
            elif should_light_on and control.get('light_on', False) and not control.get('light_activated_at'):
                # Update activation time if light is on but time not set
                conn = get_db_connection()
                cur = conn.cursor()
                cur.execute('''
                    UPDATE system_control 
                    SET light_activated_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                    WHERE id = 1 AND light_activated_at IS NULL
                ''')
                conn.commit()
                conn.close()
        
        # Also handle manual mode - if user manually controls light, respect that
        # But still activate for critical alerts (fire, gas)
        if control['manual_mode'] and (flame_detected or air_quality > AIR_QUALITY_THRESHOLD):
            # Critical alerts override manual mode for lights
            if not control.get('light_on', False):
                conn = get_db_connection()
                cur = conn.cursor()
                cur.execute('''
                    UPDATE system_control 
                    SET light_on = TRUE, updated_at = CURRENT_TIMESTAMP
                    WHERE id = 1
                ''')
                conn.commit()
                conn.close()
                log_event('ALERT', '💡 Light turned ON (critical alert override)')
        
        # Note: Auto-turn OFF logic is handled above in the main buzzer control section
        # This ensures buzzer stays on for minimum duration and respects all conditions
        
    except Exception as e:
        print(f"Error processing alerts and controls: {e}")

def send_email_notification(title, message):
    """Send email notification via SMTP if enabled."""
    if not EMAIL_ENABLED:
        return
    if not (EMAIL_SENDER and EMAIL_SENDER_PASSWORD and EMAIL_RECIPIENTS):
        print("⚠️ Email notification skipped: missing configuration.")
        return
    
    try:
        mime = MIMEText(message)
        mime['Subject'] = title
        mime['From'] = EMAIL_SENDER
        mime['To'] = ', '.join(EMAIL_RECIPIENTS)
        
        context = ssl.create_default_context()
        with smtplib.SMTP(EMAIL_SMTP_SERVER, EMAIL_SMTP_PORT) as server:
            server.starttls(context=context)
            server.login(EMAIL_SENDER, EMAIL_SENDER_PASSWORD)
            server.sendmail(EMAIL_SENDER, EMAIL_RECIPIENTS, mime.as_string())
    except Exception as e:
        print(f"Error sending email notification: {e}")


def send_notification(title, message, notification_type='info'):
    """Send notification (dashboard + optional email)."""
    try:
        print(f"📧 NOTIFICATION: {title} - {message}")
        
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('''
            INSERT INTO notifications (title, message, notification_type)
            VALUES (%s, %s, %s)
            RETURNING id
        ''', (title, message, notification_type))
        notification_id = cur.fetchone()[0]
        conn.commit()
        conn.close()
        
        send_email_notification(title, message)
        return notification_id
    except Exception as e:
        print(f"Error sending notification: {e}")
        return None

def map_value(value, from_min, from_max, to_min, to_max):
    """Map a value from one range to another"""
    if from_max == from_min:
        return to_min
    return to_min + (value - from_min) * (to_max - to_min) / (from_max - from_min)

if __name__ == '__main__':
    # Initialize database
    init_database()
    
    # Create templates directory if it doesn't exist
    os.makedirs('templates', exist_ok=True)
    os.makedirs('static', exist_ok=True)
    
    print("🚀 Starting Smart Home Monitoring Server...")
    print("📊 Dashboard will be available at: http://localhost:8888")
    print("🔐 Default login: admin / admin123")
    print("⚠️  Change default credentials in production!")
    
    app.run(host='0.0.0.0', port=8888, debug=False)

