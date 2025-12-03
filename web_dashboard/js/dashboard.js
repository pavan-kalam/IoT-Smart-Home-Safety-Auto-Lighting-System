// API Base URL
const API_BASE = '/api/v1';

// Get auth token from localStorage
let token = localStorage.getItem('authToken');
if (!token) {
    window.location.href = '/login';
}

// API Helper Functions
async function apiRequest(endpoint, method = 'GET', body = null) {
    const options = {
        method: method,
        headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${token}`
        }
    };
    
    if (body) {
        options.body = JSON.stringify(body);
    }
    
    const response = await fetch(`${API_BASE}${endpoint}`, options);
    
    if (response.status === 401) {
        // Unauthorized - redirect to login
        localStorage.removeItem('authToken');
        window.location.href = '/login';
        return null;
    }
    
    return response.json();
}

// Update Dashboard
async function updateDashboard() {
    try {
        const data = await apiRequest('/system-state');
        if (!data) return;
        
        // Update sensor values
        document.getElementById('temperature').textContent = data.sensors.temperature.toFixed(1) + '°C';
        document.getElementById('humidity').textContent = data.sensors.humidity.toFixed(1) + '%';
        
        // Motion
        document.getElementById('motion-status').textContent = data.sensors.pir_motion ? 'Motion Detected' : 'No Motion';
        let motionBadge = document.getElementById('motion-badge');
        motionBadge.textContent = data.sensors.pir_motion ? 'Active' : 'No Motion';
        motionBadge.className = 'status ' + (data.sensors.pir_motion ? 'active' : 'inactive');
        
        // Door
        document.getElementById('door-status').textContent = data.sensors.door_open ? 'Open' : 'Closed';
        let doorBadge = document.getElementById('door-badge');
        doorBadge.textContent = data.sensors.door_open ? 'Open' : 'Closed';
        doorBadge.className = 'status ' + (data.sensors.door_open ? 'warning' : 'active');
        
        // Flame
        document.getElementById('flame-status').textContent = data.sensors.flame_detected ? 'FIRE!' : 'Safe';
        let flameBadge = document.getElementById('flame-badge');
        flameBadge.textContent = data.sensors.flame_detected ? 'FIRE!' : 'Safe';
        flameBadge.className = 'status ' + (data.sensors.flame_detected ? 'danger' : 'active');
        
        // Air Quality
        document.getElementById('air-quality').textContent = data.sensors.air_quality;
        let airBadge = document.getElementById('air-badge');
        airBadge.textContent = data.sensors.air_quality > 2000 ? 'Poor' : 'Good';
        airBadge.className = 'status ' + (data.sensors.air_quality > 2000 ? 'warning' : 'active');
        
        // Light Level
        document.getElementById('light-level').textContent = data.sensors.light_level;
        let lightBadge = document.getElementById('light-badge');
        lightBadge.textContent = data.sensors.light_level < 1000 ? 'Dark' : 'Bright';
        lightBadge.className = 'status ' + (data.sensors.light_level < 1000 ? 'inactive' : 'active');
        
        // System state
        document.getElementById('light-status').textContent = 'Light: ' + (data.system.light_on ? 'ON' : 'OFF');
        document.getElementById('light-btn').textContent = data.system.light_on ? 'Turn Off' : 'Turn On';
        document.getElementById('light-btn').className = 'btn ' + (data.system.light_on ? 'active' : '');
        
        document.getElementById('mode-status').textContent = data.system.manual_mode ? 'Manual Mode Active' : 'Auto Mode Active';
        document.getElementById('mode-btn').textContent = data.system.manual_mode ? 'Manual' : 'Auto';
        
        document.getElementById('brightness-value').textContent = data.system.brightness_level + '%';
        document.getElementById('brightness-slider').value = data.system.brightness_level;
        
        document.getElementById('home-mode-status').textContent = data.system.home_mode ? 'Someone Home' : 'Away';
        document.getElementById('home-mode-btn').textContent = data.system.home_mode ? 'Home' : 'Away';
    } catch (err) {
        console.error('Error updating dashboard:', err);
    }
}

// Load Events
async function loadEvents() {
    try {
        const data = await apiRequest('/events');
        if (!data) return;
        
        let eventList = document.getElementById('event-list');
        eventList.innerHTML = '';
        data.events.reverse().forEach(event => {
            let div = document.createElement('div');
            div.className = 'event-item' + (event.includes('ALERT') || event.includes('ALARM') ? ' event-alert' : '');
            div.textContent = event;
            eventList.appendChild(div);
        });
    } catch (err) {
        console.error('Error loading events:', err);
    }
}

// Control Functions
async function toggleLight() {
    const currentState = document.getElementById('light-btn').textContent === 'Turn On';
    await apiRequest('/control/light', 'PUT', { state: !currentState });
    updateDashboard();
}

async function toggleMode() {
    const currentMode = document.getElementById('mode-btn').textContent === 'Auto';
    await apiRequest('/control/mode', 'PUT', { mode: currentMode ? 'manual' : 'auto' });
    updateDashboard();
}

async function setBrightness(value) {
    document.getElementById('brightness-value').textContent = value + '%';
    await apiRequest('/control/brightness', 'PUT', { brightness: parseInt(value) });
}

async function toggleHomeMode() {
    const currentMode = document.getElementById('home-mode-btn').textContent === 'Home';
    await apiRequest('/control/home-mode', 'PUT', { home_mode: !currentMode });
    updateDashboard();
}

async function logout() {
    await apiRequest('/auth/logout', 'POST');
    localStorage.removeItem('authToken');
    window.location.href = '/login';
}

// Initialize
setInterval(updateDashboard, 2000);
setInterval(loadEvents, 5000);
updateDashboard();
loadEvents();

