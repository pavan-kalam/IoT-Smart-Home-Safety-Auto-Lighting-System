# Python Web Server - Smart Home System

## Overview
This is the main web server for the Smart Home Safety & Auto-Lighting System. It handles:
- Receiving sensor data from ESP32 Board 1
- Sending control commands to ESP32 Board 2
- Web dashboard for user interaction
- PostgreSQL database for data storage
- Authentication and security

## Setup Instructions

### 1. Install PostgreSQL
```bash
# Ubuntu/Debian
sudo apt-get update
sudo apt-get install postgresql postgresql-contrib

# macOS (using Homebrew)
brew install postgresql
brew services start postgresql
```

### 2. Create Database and User
```bash
sudo -u postgres psql

# In PostgreSQL prompt:
CREATE DATABASE smart_home_db;
CREATE USER smart_home_user WITH PASSWORD 'smart_home_password';
GRANT ALL PRIVILEGES ON DATABASE smart_home_db TO smart_home_user;
\q
```

### 3. Install Python Dependencies
```bash
cd python_server
pip install -r requirements.txt
```

Or using virtual environment:
```bash
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 4. Configure Database
Edit `server.py` and update `POSTGRES_CONFIG` if needed:
```python
POSTGRES_CONFIG = {
    'host': 'localhost',
    'database': 'smart_home_db',
    'user': 'smart_home_user',
    'password': 'smart_home_password',  # Change this!
    'port': 5432
}
```

### 5. Change Secret Key
Edit `server.py` and change:
```python
app.secret_key = 'your-secret-key-change-in-production'  # Change this!
```

### 6. Run the Server
```bash
python server.py
```

The server will:
- Initialize the database with required tables
- Start on `http://0.0.0.0:8888`
- Default login: `admin` / `admin123` (⚠️ Change this!)

## API Endpoints

### For ESP32 Sensor Board (Board 1)
- `POST /api/sensor-data` - Receive sensor data

### For ESP32 Control Board (Board 2)
- `GET /api/control/commands` - Get control commands
- `POST /api/control/status` - Update control status

### For Web Dashboard
- `GET /api/system-state` - Get current system state
- `PUT /api/control/light` - Control light
- `PUT /api/control/buzzer` - Control buzzer/alerts
- `PUT /api/control/mode` - Switch auto/manual mode
- `PUT /api/control/brightness` - Set brightness
- `PUT /api/control/home-mode` - Set home/away mode
- `GET /api/events` - Get event log

## Security Features

1. **AES-128-CBC Encryption**: Sensor data encrypted with PKCS7 padding
2. **Password Hashing**: SHA-256 (consider bcrypt for production)
3. **Session Management**: Flask sessions for authentication
4. **SQL Injection Protection**: Parameterized queries with psycopg2

## Database Schema

### sensor_data
- Stores all sensor readings with timestamps
- Includes encrypted_data field for encrypted payloads

### users
- User authentication and authorization
- Tracks active sessions

### system_control
- Current system control state
- Commands for ESP32 Board 2

### event_log
- System events and alerts
- Timestamped log entries

## Troubleshooting

**Database connection error?**
- Check PostgreSQL is running: `sudo systemctl status postgresql`
- Verify credentials in POSTGRES_CONFIG
- Check database exists: `psql -U smart_home_user -d smart_home_db`

**Port already in use?**
- Change port in `server.py`: `app.run(host='0.0.0.0', port=8888)`
- Or kill process using port: `lsof -ti:8888 | xargs kill`

**ESP32 can't connect?**
- Check server is running and accessible
- Verify server URL in ESP32 code
- Check firewall settings

## Production Deployment

1. **Use Production WSGI Server**:
   ```bash
   pip install gunicorn
   gunicorn -w 4 -b 0.0.0.0:8888 server:app
   ```

2. **Use Environment Variables for Secrets**:
   ```python
   import os
   app.secret_key = os.environ.get('SECRET_KEY', 'default-key')
   POSTGRES_CONFIG['password'] = os.environ.get('DB_PASSWORD')
   ```

3. **Enable HTTPS**: Use reverse proxy (nginx) with SSL certificate

4. **Change Default Credentials**: Update admin password immediately

5. **Use Stronger Password Hashing**: Consider bcrypt or Argon2

