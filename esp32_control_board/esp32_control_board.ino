/*
 * ESP32 Control Board (Board 2)
 * Receives sensor data from Sensor Board via ESP-NOW
 * Forwards sensor data to Python web server via WiFi/HTTP
 * Receives control commands from Python server
 * Controls relay (lights) and buzzer (alerts)
 * 
 * Features:
 * - ESP-NOW communication with Sensor Board (no WiFi needed for sensor data)
 * - WiFi for server communication (sensor data upload and command polling)
 * - WiFi credentials hardcoded in code (update WIFI_SSID and WIFI_PASSWORD)
 * - Server URL configurable via dashboard
 * - Works standalone (power-only USB) - Serial is optional for debugging
 * 
 * Controls:
 * - 5V 1-Channel Relay (for lights) - GPIO 25
 * - Active Buzzer (for alerts) - GPIO 26
 * 
 * SETUP INSTRUCTIONS:
 * 1. Upload this code to ESP32 Board 2 (Control Board) - use data port for first upload
 * 2. Check Serial Monitor for this board's MAC address (first time only)
 * 3. Update SENSOR_BOARD_MAC in sensor board code with this MAC address
 * 4. Update CONTROL_BOARD_MAC in this code with sensor board's MAC address
 * 5. Update WIFI_SSID and WIFI_PASSWORD below
 * 6. Configure Server URL in web dashboard
 * 7. After setup, can use power-only USB port - board works standalone
 */

 #include <WiFi.h>
 #include <esp_now.h>
 #include <HTTPClient.h>
 #include <ArduinoJson.h>
 #include <time.h>
 
 // Serial output helper - only prints if Serial is available (optional debugging)
 #define SERIAL_DEBUG true  // Set to false to disable all Serial output
 
 #if SERIAL_DEBUG
     #define DEBUG_PRINT(x) Serial.print(x)
     #define DEBUG_PRINTLN(x) Serial.println(x)
 #else
     #define DEBUG_PRINT(x)
     #define DEBUG_PRINTLN(x)
 #endif
 
 // Control Pins - Using Available Pins: D25, D26
 #define RELAY_PIN 25     // Relay Module IN (GPIO 25 - Digital Output)
 #define BUZZER_PIN 26    // Active Buzzer S (GPIO 26 - Digital Output)
 
 // ESP-NOW Configuration
 // REPLACE WITH YOUR SENSOR BOARD MAC ADDRESS (get from Serial Monitor)
 uint8_t sensorBoardMAC[] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};  // UPDATE THIS!
 
 // WiFi Configuration - UPDATE THESE VALUES IN CODE
 const char* WIFI_SSID = "Avengers";        // Change this to your WiFi network name
 const char* WIFI_PASSWORD = "Google@12345";  // Change this to your WiFi password
 
 // Server URL - Will be retrieved from server (configurable via dashboard)
 String serverUrl;  // e.g., "http://192.168.1.222:8888"
 
 // ESP-NOW data structure (must match sensor board)
 typedef struct struct_message {
     bool pir_motion;
     bool flame_detected;
     bool door_open;
     int air_quality;
     int sound_level;
     int light_level;
     float temperature;
     float humidity;
     unsigned long timestamp;
     bool is_encrypted;
 } struct_message;
 
 // Latest received sensor data
 struct_message latestSensorData;
 bool newSensorData = false;
 
 // System States
 bool lightOn = false;
 bool buzzerOn = false;
 bool manualMode = false;
 int brightnessLevel = 100;
 bool homeMode = true;
 
 // Timing
 unsigned long lastPollTime = 0;
 unsigned long lastStatusUpdate = 0;
 unsigned long lastSensorUpload = 0;
 unsigned long lastServerUrlRefresh = 0;
 unsigned long lastFailedPollTime = 0;
 int consecutiveFailures = 0;
 const unsigned long pollInterval = 1000;  // Poll server every 1 second
 const unsigned long statusUpdateInterval = 5000;  // Update status every 5 seconds
 const unsigned long sensorUploadInterval = 2000;  // Upload sensor data every 2 seconds
 const unsigned long serverUrlRefreshInterval = 30000;  // Refresh server URL every 30 seconds
 const int maxConsecutiveFailures = 3;  // Reset URL after 3 consecutive failures
 
 // ESP-NOW callback function
 void OnDataRecv(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
     if (len == sizeof(struct_message)) {
         memcpy(&latestSensorData, data, sizeof(latestSensorData));
         newSensorData = true;
         DEBUG_PRINTLN("📥 Sensor data received via ESP-NOW");
     }
 }
 
 void setup() {
     // Initialize Serial only if debugging is enabled
     #if SERIAL_DEBUG
         Serial.begin(115200);
         delay(1000); // Short delay for Serial to initialize (optional)
     #endif
     
     DEBUG_PRINTLN("ESP32 Control Board Starting...");
     DEBUG_PRINTLN("=================================");
     
     // Initialize ESP-NOW first (before WiFi)
     DEBUG_PRINTLN("\n=== Initializing ESP-NOW ===");
     WiFi.mode(WIFI_STA);
     
     // Print this board's MAC address (only first time when Serial is connected)
     DEBUG_PRINT("📡 Control Board MAC Address: ");
     DEBUG_PRINTLN(WiFi.macAddress());
     DEBUG_PRINTLN("⚠️ IMPORTANT: Copy this MAC address to Sensor Board code!");
     
     if (esp_now_init() != ESP_OK) {
         DEBUG_PRINTLN("❌ Error initializing ESP-NOW");
         ESP.restart();
     }
     
     // Register receive callback
     esp_now_register_recv_cb(OnDataRecv);
     
     // Add peer (Sensor Board)
     esp_now_peer_info_t peerInfo = {};
     memcpy(peerInfo.peer_addr, sensorBoardMAC, 6);
     peerInfo.channel = 0;
     peerInfo.encrypt = false;
     
     if (esp_now_add_peer(&peerInfo) != ESP_OK) {
         DEBUG_PRINTLN("❌ Failed to add Sensor Board as peer");
         DEBUG_PRINTLN("⚠️ Make sure SENSOR_BOARD_MAC is set correctly!");
         // Don't restart - board can still work, just won't receive ESP-NOW data
     } else {
         DEBUG_PRINTLN("✅ Sensor Board added as ESP-NOW peer");
     }
     
     DEBUG_PRINTLN("=== ESP-NOW Ready ===\n");
     
     // Connect to WiFi using hardcoded credentials
     DEBUG_PRINT("Connecting to WiFi: ");
     DEBUG_PRINTLN(WIFI_SSID);
     WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
     
     int attempts = 0;
     while (WiFi.status() != WL_CONNECTED && attempts < 30) {
         delay(1000);
         #if SERIAL_DEBUG
             if (attempts % 5 == 0) Serial.print(".");
         #endif
         attempts++;
     }
     
     if (WiFi.status() == WL_CONNECTED) {
         DEBUG_PRINTLN("\n✅ Connected to WiFi!");
         DEBUG_PRINT("IP Address: ");
         DEBUG_PRINTLN(WiFi.localIP());
     } else {
         DEBUG_PRINTLN("\n❌ WiFi connection failed!");
         DEBUG_PRINTLN("Please check:");
         DEBUG_PRINTLN("1. WIFI_SSID and WIFI_PASSWORD in code");
         DEBUG_PRINTLN("2. WiFi network is available");
         DEBUG_PRINTLN("3. WiFi password is correct");
         DEBUG_PRINTLN("Retrying in 10 seconds...");
         delay(10000);
         // Don't restart immediately - try to continue, WiFi might recover
     }
     
     // Get server URL from server (will be set via dashboard)
     // Try to get from server, if not available use default
     serverUrl = "";  // Will be retrieved from server
     DEBUG_PRINTLN("Server URL will be retrieved from server configuration");
     
     // Initialize pins
     pinMode(RELAY_PIN, OUTPUT);
     pinMode(BUZZER_PIN, OUTPUT);
     digitalWrite(RELAY_PIN, LOW);
     digitalWrite(BUZZER_PIN, LOW);  // Start with buzzer OFF
     
     DEBUG_PRINTLN("=================================");
     DEBUG_PRINTLN("Control Board initialized");
     DEBUG_PRINTLN("Relay: OFF");
     DEBUG_PRINTLN("Buzzer: OFF");
     DEBUG_PRINTLN("=================================");
     DEBUG_PRINTLN("⚠️ IMPORTANT: Configure Server URL in Dashboard!");
     DEBUG_PRINTLN("   Go to Dashboard → Control Board Configuration");
     DEBUG_PRINTLN("   Enter: http://192.168.1.222:8888");
     DEBUG_PRINTLN("=================================");
     
     // Visual feedback: Blink buzzer briefly to indicate board is ready
     // (only if buzzer is available - gives visual confirmation)
     digitalWrite(BUZZER_PIN, HIGH);
     delay(100);
     digitalWrite(BUZZER_PIN, LOW);
 }
 
 void loop() {
     unsigned long currentTime = millis();
     
     // Get server URL from server if not set (first time or after update)
     if (serverUrl.length() == 0 && WiFi.status() == WL_CONNECTED) {
         getServerUrlFromServer();
     }
     
     // Periodically refresh server URL (to pick up changes from dashboard)
     if (WiFi.status() == WL_CONNECTED && (currentTime - lastServerUrlRefresh >= serverUrlRefreshInterval)) {
         refreshServerUrl();
         lastServerUrlRefresh = currentTime;
     }
     
     // Upload sensor data to server if new data received via ESP-NOW
     if (newSensorData && WiFi.status() == WL_CONNECTED && serverUrl.length() > 0) {
         if (currentTime - lastSensorUpload >= sensorUploadInterval) {
             uploadSensorDataToServer();
             newSensorData = false;
             lastSensorUpload = currentTime;
         }
     }
     
     // Poll server for commands
     if (currentTime - lastPollTime >= pollInterval) {
         if (WiFi.status() == WL_CONNECTED && serverUrl.length() > 0) {
             bool success = pollServerCommands();
             if (success) {
                 consecutiveFailures = 0;  // Reset failure counter on success
             } else {
                 consecutiveFailures++;
                 lastFailedPollTime = currentTime;
                 
                 // If multiple consecutive failures, try to refresh server URL
                 if (consecutiveFailures >= maxConsecutiveFailures) {
                     DEBUG_PRINTLN("⚠️ Multiple poll failures detected. Refreshing server URL...");
                     refreshServerUrl();
                     consecutiveFailures = 0;  // Reset counter after refresh attempt
                 }
             }
         } else if (WiFi.status() != WL_CONNECTED) {
             DEBUG_PRINTLN("WiFi disconnected, attempting reconnect...");
             WiFi.reconnect();
         }
         lastPollTime = currentTime;
     }
     
     // Send status update to server
     if (currentTime - lastStatusUpdate >= statusUpdateInterval) {
         if (WiFi.status() == WL_CONNECTED && serverUrl.length() > 0) {
             sendStatusUpdate();
         }
         lastStatusUpdate = currentTime;
     }
     
     delay(10);
 }
 
 void refreshServerUrl() {
     // Try to get updated server URL from server
     // This allows picking up URL changes from dashboard
     
     // Try common server URLs first
     String possibleUrls[] = {
         "http://192.168.1.222:8888",
         "http://192.168.1.100:8888",
         "http://192.168.0.222:8888"
     };
     
     // Also try current URL if set
     if (serverUrl.length() > 0) {
         // Try current URL first
         HTTPClient http;
         String testUrl = serverUrl + "/api/control/commands";
         http.begin(testUrl);
         http.setTimeout(2000);
         
         int httpCode = http.GET();
         if (httpCode == HTTP_CODE_OK) {
             String payload = http.getString();
             StaticJsonDocument<256> doc;
             DeserializationError error = deserializeJson(doc, payload);
             
             if (!error && doc.containsKey("server_url")) {
                 String newUrl = doc["server_url"].as<String>();
                 if (newUrl != serverUrl && newUrl.length() > 0) {
                     serverUrl = newUrl;
                     DEBUG_PRINTLN("✅ Server URL refreshed: " + serverUrl);
                     http.end();
                     return;
                 }
             }
         }
         http.end();
     }
     
     // Try other common URLs
     for (int i = 0; i < 3; i++) {
         HTTPClient http;
         String testUrl = possibleUrls[i] + "/api/control/commands";
         http.begin(testUrl);
         http.setTimeout(2000);
         
         int httpCode = http.GET();
         if (httpCode == HTTP_CODE_OK) {
             String payload = http.getString();
             StaticJsonDocument<256> doc;
             DeserializationError error = deserializeJson(doc, payload);
             
             if (!error && doc.containsKey("server_url")) {
                 String newUrl = doc["server_url"].as<String>();
                 if (newUrl.length() > 0) {
                     serverUrl = newUrl;
                     DEBUG_PRINTLN("✅ Server URL retrieved: " + serverUrl);
                     http.end();
                     return;
                 }
             }
         }
         http.end();
     }
 }
 
 void getServerUrlFromServer() {
     // Initial server URL discovery
     refreshServerUrl();
     
     // If still not found, use default
     if (serverUrl.length() == 0) {
         DEBUG_PRINTLN("⚠️ Server URL not configured in dashboard!");
         DEBUG_PRINTLN("Please set Server URL in dashboard: Control Board Configuration");
         DEBUG_PRINTLN("Using default: http://192.168.1.222:8888");
         serverUrl = "http://192.168.1.222:8888";  // Default fallback
     }
 }
 
 bool pollServerCommands() {
     // First, try to get server URL from server if not set
     if (serverUrl.length() == 0) {
         getServerUrlFromServer();
         return false;
     }
     
     HTTPClient http;
     String url = serverUrl + "/api/control/commands";
     
     http.begin(url);
     http.setTimeout(3000);  // 3 second timeout
     int httpCode = http.GET();
     
     if (httpCode > 0) {
         if (httpCode == HTTP_CODE_OK) {
             String payload = http.getString();
             
             StaticJsonDocument<256> doc;
             DeserializationError error = deserializeJson(doc, payload);
             
             if (!error) {
                 // Update server URL if provided (from dashboard configuration)
                 if (doc.containsKey("server_url") && doc["server_url"].as<String>().length() > 0) {
                     String newServerUrl = doc["server_url"].as<String>();
                     if (newServerUrl != serverUrl && newServerUrl.length() > 0) {
                         serverUrl = newServerUrl;
                         DEBUG_PRINTLN("✅ Server URL updated from poll: " + serverUrl);
                     }
                 }
                 
                 // Update light control
                 bool newLightState = doc["light_on"] | false;
                 if (newLightState != lightOn) {
                     lightOn = newLightState;
                     digitalWrite(RELAY_PIN, lightOn ? HIGH : LOW);
                     DEBUG_PRINTLN("💡 Light: " + String(lightOn ? "ON" : "OFF"));
                 }
                 
                 // Update buzzer control
                 bool newBuzzerState = doc["buzzer_on"] | false;
                 if (newBuzzerState != buzzerOn) {
                     buzzerOn = newBuzzerState;
                     digitalWrite(BUZZER_PIN, buzzerOn ? HIGH : LOW);
                     DEBUG_PRINTLN("🔔 Buzzer: " + String(buzzerOn ? "ON" : "OFF"));
                 }
                 
                 // Update other settings (for future use)
                 manualMode = doc["manual_mode"] | false;
                 brightnessLevel = doc["brightness_level"] | 100;
                 homeMode = doc["home_mode"] | true;
                 
                 http.end();
                 return true;  // Success
             } else {
                 DEBUG_PRINTLN("⚠️ JSON parse error in poll response");
                 http.end();
                 return false;
             }
         } else {
             DEBUG_PRINTLN("⚠️ Server returned HTTP code: " + String(httpCode));
             http.end();
             return false;
         }
     } else {
         DEBUG_PRINTLN("❌ Error polling server: " + String(http.errorToString(httpCode).c_str()));
         http.end();
         return false;  // Failure
     }
 }
 
 void uploadSensorDataToServer() {
     // Forward sensor data received via ESP-NOW to Python server
     HTTPClient http;
     String url = serverUrl + "/api/sensor-data";
     
     http.begin(url);
     http.addHeader("Content-Type", "application/x-www-form-urlencoded");
     
     // Build POST data from received sensor data
     String postData = "pir_motion=" + String(latestSensorData.pir_motion ? "true" : "false") +
                       "&flame_detected=" + String(latestSensorData.flame_detected ? "true" : "false") +
                       "&door_open=" + String(latestSensorData.door_open ? "true" : "false") +
                       "&air_quality=" + String(latestSensorData.air_quality) +
                       "&sound_level=" + String(latestSensorData.sound_level) +
                       "&light_level=" + String(latestSensorData.light_level) +
                       "&temperature=" + String(latestSensorData.temperature, 1) +
                       "&humidity=" + String(latestSensorData.humidity, 1) +
                       "&timestamp=" + String(latestSensorData.timestamp) +
                       "&is_encrypted=" + String(latestSensorData.is_encrypted ? "true" : "false");
     
     // Send POST request
     int httpCode = http.POST(postData);
     if (httpCode > 0) {
         if (httpCode == HTTP_CODE_OK) {
             DEBUG_PRINTLN("✅ Sensor data uploaded to server");
         } else {
             DEBUG_PRINTLN("⚠️ Server response: " + String(httpCode));
         }
     } else {
         DEBUG_PRINTLN("❌ HTTP POST failed: " + String(http.errorToString(httpCode).c_str()));
     }
     http.end();
 }
 
 void sendStatusUpdate() {
     HTTPClient http;
     String url = serverUrl + "/api/control/status";
     
     http.begin(url);
     http.addHeader("Content-Type", "application/json");
     
     StaticJsonDocument<128> doc;
     doc["light_on"] = lightOn;
     doc["buzzer_on"] = buzzerOn;
     
     String payload;
     serializeJson(doc, payload);
     
     int httpCode = http.POST(payload);
     if (httpCode > 0) {
         // Status updated successfully
     } else {
         DEBUG_PRINTLN("Error updating status: " + String(http.errorToString(httpCode).c_str()));
     }
     
     http.end();
 }
 